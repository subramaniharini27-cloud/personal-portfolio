import argparse
import getpass
import hashlib
import hmac
import json
import logging
import mimetypes
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATABASE_PATH = Path(__file__).resolve().parent / "contact_messages.db"
MAX_REQUEST_SIZE = 16_384
PASSWORD_HASH_ITERATIONS = 600_000
SESSION_LIFETIME = 8 * 60 * 60
SESSION_COOKIE_NAME = "portfolio_admin_session"
SESSIONS = {}
SESSIONS_LOCK = threading.Lock()
STATIC_FILES = {
    "/": "index.html",
    "/index.html": "index.html",
    "/about.html": "about.html",
    "/devops.html": "devops.html",
    "/contact.html": "contact.html",
    "/admin.html": "admin.html",
    "/styles.css": "styles.css",
    "/script.js": "script.js",
    "/admin.js": "admin.js",
}


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    password_hash = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PASSWORD_HASH_ITERATIONS
    )
    return salt, password_hash


def create_admin(username, password):
    if not username or len(username) > 80 or not password or len(password) > 1024:
        raise ValueError("Username or password is empty or too long.")

    salt, password_hash = hash_password(password)
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        with connection:
            cursor = connection.execute(
                "INSERT OR IGNORE INTO admin_users (username, password_salt, password_hash) "
                "VALUES (?, ?, ?)",
                (username, salt, password_hash),
            )
    return cursor.rowcount == 1


def initialize_database():
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        with connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS contacts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL,
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS admin_users (
                    username TEXT PRIMARY KEY,
                    password_salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL
                )
                """
            )


class ContactRequestHandler(BaseHTTPRequestHandler):
    def _send_json(self, status, payload, headers=None):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        if self.headers.get_content_type() != "application/json":
            self._send_json(415, {"error": "Send the request as JSON."})
            return None

        try:
            request_size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(400, {"error": "Invalid request."})
            return None

        if request_size <= 0 or request_size > MAX_REQUEST_SIZE:
            self._send_json(400, {"error": "The request is too large or empty."})
            return None

        try:
            data = json.loads(self.rfile.read(request_size).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"error": "Invalid JSON request."})
            return None

        if not isinstance(data, dict):
            self._send_json(400, {"error": "Invalid request data."})
            return None
        return data

    def _admin_session(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except CookieError:
            return None

        session_cookie = cookie.get(SESSION_COOKIE_NAME)
        if session_cookie is None:
            return None

        session_id = session_cookie.value
        now = time.time()
        with SESSIONS_LOCK:
            session = SESSIONS.get(session_id)
            if session is None:
                return None
            if session[1] <= now:
                del SESSIONS[session_id]
                return None
            return session[0]

    def _require_admin(self):
        if self._admin_session() is not None:
            return True
        self._send_json(401, {"error": "Please sign in to manage messages."})
        return False

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/admin/messages":
            if not self._require_admin():
                return
            try:
                with closing(sqlite3.connect(DATABASE_PATH)) as connection:
                    connection.row_factory = sqlite3.Row
                    messages = connection.execute(
                        "SELECT id, name, email, message, created_at "
                        "FROM contacts ORDER BY id DESC"
                    ).fetchall()
                self._send_json(200, {"messages": [dict(message) for message in messages]})
            except sqlite3.Error:
                logging.exception("Could not load contact messages")
                self._send_json(500, {"error": "Unable to load messages right now."})
            return

        filename = STATIC_FILES.get(path)
        if filename is None:
            self.send_error(404)
            return

        file_path = PROJECT_ROOT / filename
        body = file_path.read_bytes()
        content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in (
            "application/javascript",
            "application/json",
        ):
            content_type += "; charset=utf-8"

        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        path = urlsplit(self.path).path
        if path == "/api/admin/login":
            self._handle_admin_login()
            return
        if path == "/api/admin/logout":
            self._handle_admin_logout()
            return
        if path != "/api/contact":
            self._send_json(404, {"error": "Not found."})
            return

        self._handle_contact()

    def _handle_contact(self):
        data = self._read_json()
        if data is None:
            return
        name = data.get("name")
        email = data.get("email")
        message = data.get("message")
        if not all(isinstance(value, str) for value in (name, email, message)):
            self._send_json(400, {"error": "Please provide your name, email, and message."})
            return

        name = name.strip()
        email = email.strip()
        message = message.strip()
        if (
            not name
            or len(name) > 100
            or not email
            or len(email) > 254
            or "@" not in email
            or any(character.isspace() for character in email)
            or not message
            or len(message) > 5000
        ):
            self._send_json(400, {"error": "Please check the contact details and try again."})
            return

        try:
            with closing(sqlite3.connect(DATABASE_PATH)) as connection:
                with connection:
                    connection.execute(
                        "INSERT INTO contacts (name, email, message) VALUES (?, ?, ?)",
                        (name, email, message),
                    )
        except sqlite3.Error:
            logging.exception("Could not save contact message")
            self._send_json(500, {"error": "Unable to save your message right now."})
            return

        self._send_json(201, {"message": "Thanks! Your message has been sent."})

    def _handle_admin_login(self):
        data = self._read_json()
        if data is None:
            return
        username = data.get("username")
        password = data.get("password")
        if (
            not isinstance(username, str)
            or not isinstance(password, str)
            or len(username) > 80
            or len(password) > 1024
        ):
            self._send_json(400, {"error": "Enter a valid username and password."})
            return

        try:
            with closing(sqlite3.connect(DATABASE_PATH)) as connection:
                row = connection.execute(
                    "SELECT password_salt, password_hash FROM admin_users WHERE username = ?",
                    (username,),
                ).fetchone()
        except sqlite3.Error:
            logging.exception("Could not verify admin credentials")
            self._send_json(500, {"error": "Unable to sign in right now."})
            return

        if row is None:
            salt = bytes(16)
            expected_hash = bytes(32)
        else:
            salt, expected_hash = row
        _, supplied_hash = hash_password(password, salt)
        if row is None or not hmac.compare_digest(supplied_hash, expected_hash):
            self._send_json(401, {"error": "Incorrect username or password."})
            return

        session_id = secrets.token_urlsafe(32)
        expires_at = time.time() + SESSION_LIFETIME
        with SESSIONS_LOCK:
            expired = [
                key for key, value in SESSIONS.items() if value[1] <= time.time()
            ]
            for key in expired:
                del SESSIONS[key]
            SESSIONS[session_id] = (username, expires_at)

        self._send_json(
            200,
            {"message": "Signed in."},
            {
                "Set-Cookie": (
                    "{}={}; HttpOnly; SameSite=Strict; Path=/; Max-Age={}".format(
                        SESSION_COOKIE_NAME, session_id, SESSION_LIFETIME
                    )
                )
            },
        )

    def _handle_admin_logout(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except CookieError:
            cookie = SimpleCookie()
        session_cookie = cookie.get(SESSION_COOKIE_NAME)
        if session_cookie is not None:
            with SESSIONS_LOCK:
                SESSIONS.pop(session_cookie.value, None)
        self._send_json(
            200,
            {"message": "Signed out."},
            {"Set-Cookie": "{}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0".format(SESSION_COOKIE_NAME)},
        )

    def do_DELETE(self):
        path = urlsplit(self.path).path
        prefix = "/api/admin/messages/"
        if not path.startswith(prefix):
            self._send_json(404, {"error": "Not found."})
            return
        if not self._require_admin():
            return

        message_id = path[len(prefix):]
        if not message_id.isdecimal() or len(message_id) > 18:
            self._send_json(400, {"error": "Invalid message ID."})
            return

        try:
            with closing(sqlite3.connect(DATABASE_PATH)) as connection:
                with connection:
                    cursor = connection.execute(
                        "DELETE FROM contacts WHERE id = ?", (int(message_id),)
                    )
            if cursor.rowcount == 0:
                self._send_json(404, {"error": "Message not found."})
                return
        except sqlite3.Error:
            logging.exception("Could not delete contact message")
            self._send_json(500, {"error": "Unable to delete the message right now."})
            return

        self._send_json(200, {"message": "Message deleted."})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--create-admin",
        action="store_true",
        help="Create the first admin account with password hashing",
    )
    args = parser.parse_args()
    initialize_database()
    if args.create_admin:
        username = input("Admin username: ").strip()
        password = getpass.getpass("Admin password: ")
        confirmation = getpass.getpass("Confirm admin password: ")
        if password != confirmation:
            parser.error("Passwords do not match.")
        try:
            if create_admin(username, password):
                print("Admin account created with a salted PBKDF2 password hash.")
            else:
                parser.error("That admin username already exists.")
        except ValueError as error:
            parser.error(str(error))
        return

    server = ThreadingHTTPServer(("127.0.0.1", 8000), ContactRequestHandler)
    print("Portfolio running at http://127.0.0.1:8000 (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping portfolio server.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
