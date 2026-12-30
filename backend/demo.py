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
AUTH_SESSION_COOKIE_NAME = "lms_session"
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
    "/app": "app/login.html",
    "/app/": "app/login.html",
    "/app/register.html": "app/register.html",
    "/app/login.html": "app/login.html",
    "/app/dashboard.html": "app/dashboard.html",
    "/app/admin": "app/admin.html",
    "/app/admin/": "app/admin.html",
    "/app/admin.html": "app/admin.html",
    "/app/auth.css": "app/auth.css",
    "/app/auth.js": "app/auth.js",
    "/app/dashboard.css": "app/dashboard.css",
    "/app/dashboard.js": "app/dashboard.js",
    "/app/admin.css": "app/admin.css",
    "/app/admin.js": "app/admin.js",
}


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    password_hash = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PASSWORD_HASH_ITERATIONS
    )
    return salt, password_hash


def normalize_whatsapp(whatsapp):
    return "".join(character for character in whatsapp if character.isdigit())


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
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS auth_users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    whatsapp TEXT NOT NULL,
                    password_salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL,
                    registered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    is_banned INTEGER NOT NULL DEFAULT 0,
                    banned_at TEXT
                )
                """
            )
            user_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(auth_users)")
            }
            if "is_banned" not in user_columns:
                connection.execute(
                    "ALTER TABLE auth_users ADD COLUMN is_banned INTEGER NOT NULL DEFAULT 0"
                )
            if "banned_at" not in user_columns:
                connection.execute("ALTER TABLE auth_users ADD COLUMN banned_at TEXT")
            connection.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS auth_users_whatsapp_unique
                ON auth_users (
                    replace(
                        replace(
                            replace(
                                replace(
                                    replace(whatsapp, ' ', ''),
                                    '+', ''
                                ),
                                '-', ''
                            ),
                            '(', ''
                        ),
                        ')', ''
                    )
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS auth_sessions (
                    session_token_hash TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES auth_users(id),
                    expires_at INTEGER NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS auth_login_activity (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    email TEXT NOT NULL,
                    success INTEGER NOT NULL CHECK (success IN (0, 1)),
                    attempted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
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

    def _auth_user(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except CookieError:
            return None

        session_cookie = cookie.get(AUTH_SESSION_COOKIE_NAME)
        if session_cookie is None:
            return None

        token_hash = hashlib.sha256(session_cookie.value.encode("utf-8")).hexdigest()
        with closing(sqlite3.connect(DATABASE_PATH)) as connection:
            connection.row_factory = sqlite3.Row
            return connection.execute(
                """
                SELECT auth_users.id, auth_users.name, auth_users.email,
                       auth_users.whatsapp, auth_users.registered_at
                FROM auth_sessions
                JOIN auth_users ON auth_users.id = auth_sessions.user_id
                WHERE auth_sessions.session_token_hash = ?
                  AND auth_sessions.expires_at > ?
                  AND auth_users.is_banned = 0
                """,
                (token_hash, int(time.time())),
            ).fetchone()

    def _create_auth_session(self, connection, user_id):
        token = secrets.token_urlsafe(32)
        expires_at = int(time.time()) + SESSION_LIFETIME
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        connection.execute(
            "INSERT INTO auth_sessions (session_token_hash, user_id, expires_at) "
            "VALUES (?, ?, ?)",
            (token_hash, user_id, expires_at),
        )
        return token

    def _auth_session_cookie(self, token, max_age=SESSION_LIFETIME):
        return "{}={}; HttpOnly; SameSite=Strict; Path=/; Max-Age={}".format(
            AUTH_SESSION_COOKIE_NAME, token, max_age
        )

    def _require_admin(self):
        if self._admin_session() is not None:
            return True
        self._send_json(401, {"error": "Please sign in to manage messages."})
        return False

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ("/app/admin", "/app/admin/", "/app/admin.html"):
            if self._admin_session() is None:
                self.send_response(302)
                self.send_header("Location", "/admin.html?next=%2Fapp%2Fadmin")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return

        if path == "/app/dashboard.html":
            try:
                user = self._auth_user()
            except sqlite3.Error:
                logging.exception("Could not verify access to the learning dashboard")
                self.send_error(500, "Unable to verify your account right now.")
                return
            if user is None:
                self.send_response(302)
                self.send_header("Location", "/app/login.html")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return

        if path == "/api/auth/me":
            try:
                user = self._auth_user()
            except sqlite3.Error:
                logging.exception("Could not load the signed-in user")
                self._send_json(500, {"error": "Unable to load your account right now."})
                return
            if user is None:
                self._send_json(401, {"error": "Please sign in to continue."})
                return
            self._send_json(200, {"user": dict(user)})
            return

        if path == "/api/admin/users":
            if not self._require_admin():
                return
            try:
                with closing(sqlite3.connect(DATABASE_PATH)) as connection:
                    connection.row_factory = sqlite3.Row
                    users = connection.execute(
                        """
                        SELECT id, name, email, whatsapp, registered_at, is_banned, banned_at
                        FROM auth_users
                        ORDER BY registered_at DESC, id DESC
                        """
                    ).fetchall()
                user_list = [dict(user) for user in users]
                self._send_json(
                    200,
                    {
                        "users": user_list,
                        "total": len(user_list),
                        "active": sum(not user["is_banned"] for user in user_list),
                        "banned": sum(bool(user["is_banned"]) for user in user_list),
                    },
                )
            except sqlite3.Error:
                logging.exception("Could not load learner accounts")
                self._send_json(500, {"error": "Unable to load users right now."})
            return

        if path == "/api/admin/login-activity":
            if not self._require_admin():
                return
            try:
                with closing(sqlite3.connect(DATABASE_PATH)) as connection:
                    connection.row_factory = sqlite3.Row
                    activity = connection.execute(
                        """
                        SELECT auth_login_activity.id, auth_login_activity.user_id,
                               auth_login_activity.email, auth_login_activity.success,
                               auth_login_activity.attempted_at, auth_users.name
                        FROM auth_login_activity
                        LEFT JOIN auth_users
                          ON auth_users.id = auth_login_activity.user_id
                        ORDER BY auth_login_activity.id DESC
                        LIMIT 100
                        """
                    ).fetchall()
                self._send_json(
                    200,
                    {"activity": [dict(entry) for entry in activity]},
                )
            except sqlite3.Error:
                logging.exception("Could not load learner login activity")
                self._send_json(500, {"error": "Unable to load login activity right now."})
            return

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
        if path in ("/app/dashboard.html", "/app/admin", "/app/admin/", "/app/admin.html"):
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        path = urlsplit(self.path).path
        if path == "/api/auth/register":
            self._handle_auth_register()
            return
        if path == "/api/auth/login":
            self._handle_auth_login()
            return
        if path == "/api/auth/logout":
            self._handle_auth_logout()
            return
        if path.startswith("/api/admin/users/"):
            self._handle_admin_user_status(path)
            return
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

    def _handle_auth_register(self):
        data = self._read_json()
        if data is None:
            return

        name = data.get("name")
        email = data.get("email")
        whatsapp = data.get("whatsapp")
        password = data.get("password")
        if not all(isinstance(value, str) for value in (name, email, whatsapp, password)):
            self._send_json(400, {"error": "Complete all registration fields."})
            return

        name = name.strip()
        email = email.strip().lower()
        whatsapp = whatsapp.strip()
        whatsapp_digits = normalize_whatsapp(whatsapp)
        if (
            not name
            or len(name) > 100
            or not email
            or len(email) > 254
            or "@" not in email
            or any(character.isspace() for character in email)
            or not whatsapp
            or len(whatsapp) > 30
            or not 7 <= len(whatsapp_digits) <= 15
            or any(character not in "+-() 0123456789" for character in whatsapp)
            or len(password) < 8
            or len(password) > 1024
        ):
            self._send_json(400, {"error": "Check your details and use a password of at least 8 characters."})
            return

        salt, password_hash = hash_password(password)
        session_token = secrets.token_urlsafe(32)
        expires_at = int(time.time()) + SESSION_LIFETIME
        session_token_hash = hashlib.sha256(session_token.encode("utf-8")).hexdigest()
        try:
            with closing(sqlite3.connect(DATABASE_PATH)) as connection:
                connection.row_factory = sqlite3.Row
                with connection:
                    cursor = connection.execute(
                        """
                        INSERT INTO auth_users
                            (name, email, whatsapp, password_salt, password_hash)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (name, email, whatsapp, salt, password_hash),
                    )
                    user_id = cursor.lastrowid
                    user = connection.execute(
                        "SELECT id, name, email, whatsapp, registered_at "
                        "FROM auth_users WHERE id = ?",
                        (user_id,),
                    ).fetchone()
                    connection.execute(
                        "INSERT INTO auth_sessions (session_token_hash, user_id, expires_at) "
                        "VALUES (?, ?, ?)",
                        (session_token_hash, user_id, expires_at),
                    )
        except sqlite3.IntegrityError as error:
            if "auth_users.email" in str(error):
                self._send_json(409, {"error": "An account with this email already exists."})
                return
            if "auth_users_whatsapp_unique" in str(error):
                self._send_json(409, {"error": "An account with this WhatsApp number already exists."})
                return
            logging.exception("Could not create the authentication account")
            self._send_json(500, {"error": "Unable to create your account right now."})
            return
        except sqlite3.Error:
            logging.exception("Could not create the authentication account")
            self._send_json(500, {"error": "Unable to create your account right now."})
            return

        self._send_json(
            201,
            {"message": "Your account is ready.", "user": dict(user)},
            {"Set-Cookie": self._auth_session_cookie(session_token)},
        )

    def _handle_auth_login(self):
        data = self._read_json()
        if data is None:
            return
        email = data.get("email")
        password = data.get("password")
        if (
            not isinstance(email, str)
            or not isinstance(password, str)
            or len(email) > 254
            or len(password) > 1024
        ):
            self._send_json(400, {"error": "Enter a valid email and password."})
            return

        try:
            with closing(sqlite3.connect(DATABASE_PATH)) as connection:
                connection.row_factory = sqlite3.Row
                user = connection.execute(
                    "SELECT id, name, email, whatsapp, registered_at, is_banned, "
                    "password_salt, password_hash FROM auth_users WHERE email = ?",
                    (email.strip().lower(),),
                ).fetchone()
                if user is None:
                    salt = bytes(16)
                    expected_hash = bytes(32)
                else:
                    salt = user["password_salt"]
                    expected_hash = user["password_hash"]
                _, supplied_hash = hash_password(password, salt)
                password_matches = (
                    user is not None
                    and hmac.compare_digest(supplied_hash, expected_hash)
                )
                authenticated = password_matches and not user["is_banned"]

                with connection:
                    connection.execute(
                        """
                        INSERT INTO auth_login_activity (user_id, email, success)
                        VALUES (?, ?, ?)
                        """,
                        (
                            user["id"] if user is not None else None,
                            email.strip().lower(),
                            int(authenticated),
                        ),
                    )
                    if authenticated:
                        session_token = self._create_auth_session(connection, user["id"])
        except sqlite3.Error:
            logging.exception("Could not verify the authentication credentials")
            self._send_json(500, {"error": "Unable to sign in right now."})
            return

        if not authenticated:
            if user is not None and user["is_banned"] and password_matches:
                self._send_json(
                    403,
                    {"error": "This account has been suspended. Contact an administrator."},
                )
            else:
                self._send_json(401, {"error": "Incorrect email or password."})
            return

        public_user = {
            key: user[key]
            for key in ("id", "name", "email", "whatsapp", "registered_at")
        }
        self._send_json(
            200,
            {"message": "Signed in.", "user": public_user},
            {"Set-Cookie": self._auth_session_cookie(session_token)},
        )

    def _handle_auth_logout(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except CookieError:
            cookie = SimpleCookie()

        session_cookie = cookie.get(AUTH_SESSION_COOKIE_NAME)
        if session_cookie is not None:
            token_hash = hashlib.sha256(session_cookie.value.encode("utf-8")).hexdigest()
            try:
                with closing(sqlite3.connect(DATABASE_PATH)) as connection:
                    with connection:
                        connection.execute(
                            "DELETE FROM auth_sessions WHERE session_token_hash = ?",
                            (token_hash,),
                        )
            except sqlite3.Error:
                logging.exception("Could not end the authentication session")
                self._send_json(500, {"error": "Unable to sign out right now."})
                return

        self._send_json(
            200,
            {"message": "Signed out."},
            {"Set-Cookie": self._auth_session_cookie("", max_age=0)},
        )

    def _handle_admin_user_status(self, path):
        if not self._require_admin():
            return

        prefix = "/api/admin/users/"
        parts = path[len(prefix):].split("/")
        if (
            len(parts) != 2
            or not parts[0].isdecimal()
            or len(parts[0]) > 18
            or parts[1] not in ("ban", "unban")
        ):
            self._send_json(400, {"error": "Invalid user action."})
            return

        user_id = int(parts[0])
        is_ban = parts[1] == "ban"
        try:
            with closing(sqlite3.connect(DATABASE_PATH)) as connection:
                with connection:
                    cursor = connection.execute(
                        """
                        UPDATE auth_users
                        SET is_banned = ?, banned_at = CASE
                            WHEN ? = 1 THEN COALESCE(banned_at, CURRENT_TIMESTAMP)
                            ELSE NULL
                        END
                        WHERE id = ?
                        """,
                        (int(is_ban), int(is_ban), user_id),
                    )
                    if cursor.rowcount == 0:
                        self._send_json(404, {"error": "User not found."})
                        return
                    if is_ban:
                        connection.execute(
                            "DELETE FROM auth_sessions WHERE user_id = ?", (user_id,)
                        )
        except sqlite3.Error:
            logging.exception("Could not change learner account status")
            self._send_json(500, {"error": "Unable to update this account right now."})
            return

        message = "User banned." if is_ban else "User unbanned."
        self._send_json(200, {"message": message})

    def _handle_admin_user_delete(self, path):
        if not self._require_admin():
            return

        prefix = "/api/admin/users/"
        user_id_text = path[len(prefix):]
        if not user_id_text.isdecimal() or len(user_id_text) > 18:
            self._send_json(400, {"error": "Invalid user ID."})
            return

        user_id = int(user_id_text)
        try:
            with closing(sqlite3.connect(DATABASE_PATH)) as connection:
                with connection:
                    exists = connection.execute(
                        "SELECT 1 FROM auth_users WHERE id = ?", (user_id,)
                    ).fetchone()
                    if exists is None:
                        self._send_json(404, {"error": "User not found."})
                        return
                    connection.execute(
                        "DELETE FROM auth_sessions WHERE user_id = ?", (user_id,)
                    )
                    connection.execute(
                        "DELETE FROM auth_login_activity WHERE user_id = ?", (user_id,)
                    )
                    connection.execute("DELETE FROM auth_users WHERE id = ?", (user_id,))
        except sqlite3.Error:
            logging.exception("Could not delete learner account")
            self._send_json(500, {"error": "Unable to delete this account right now."})
            return

        self._send_json(200, {"message": "User deleted."})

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
        if path.startswith("/api/admin/users/"):
            self._handle_admin_user_delete(path)
            return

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
