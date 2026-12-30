document.documentElement.classList.add("js-enabled");

var loginSection = document.querySelector("#login-section");
var loginForm = document.querySelector("#login-form");
var loginStatus = document.querySelector("#login-status");
var dashboard = document.querySelector("#dashboard");
var adminStatus = document.querySelector("#admin-status");
var messageList = document.querySelector("#message-list");
var messageDetail = document.querySelector("#message-detail");
var selectedMessageId = null;

function setAdminStatus(message) {
  adminStatus.textContent = message;
}

async function requestJson(url, options) {
  var response = await fetch(url, options);
  var result = await response.json();
  if (!response.ok) {
    throw new Error(result.error || "The request could not be completed.");
  }
  return result;
}

function showMessageDetails(message) {
  selectedMessageId = message.id;
  document.querySelector("#detail-name").textContent = message.name;
  document.querySelector("#detail-email").textContent = message.email;
  document.querySelector("#detail-date").textContent = message.created_at + " UTC";
  document.querySelector("#detail-message").textContent = message.message;
  messageDetail.hidden = false;
}

function createMessageItem(message) {
  var item = document.createElement("li");
  item.className = "message-card";

  var summary = document.createElement("div");
  summary.className = "message-summary";

  var sender = document.createElement("strong");
  sender.textContent = message.name;
  var email = document.createElement("span");
  email.textContent = message.email;
  var date = document.createElement("time");
  date.textContent = message.created_at + " UTC";
  summary.append(sender, email, date);

  var actions = document.createElement("div");
  actions.className = "message-actions";

  var viewButton = document.createElement("button");
  viewButton.className = "admin-button";
  viewButton.type = "button";
  viewButton.textContent = "View";
  viewButton.addEventListener("click", function () {
    showMessageDetails(message);
  });

  var deleteButton = document.createElement("button");
  deleteButton.className = "admin-button admin-button-danger";
  deleteButton.type = "button";
  deleteButton.textContent = "Delete";
  deleteButton.addEventListener("click", async function () {
    if (!window.confirm("Delete this message permanently?")) {
      return;
    }

    deleteButton.disabled = true;
    try {
      await requestJson("/api/admin/messages/" + message.id, { method: "DELETE" });
      if (selectedMessageId === message.id) {
        messageDetail.hidden = true;
        selectedMessageId = null;
      }
      await loadMessages();
    } catch (error) {
      deleteButton.disabled = false;
      setAdminStatus(error.message);
    }
  });

  actions.append(viewButton, deleteButton);
  item.append(summary, actions);
  return item;
}

async function loadMessages() {
  var result = await requestJson("/api/admin/messages");
  messageList.replaceChildren();
  result.messages.forEach(function (message) {
    messageList.append(createMessageItem(message));
  });
  if (result.messages.length === 0) {
    var emptyMessage = document.createElement("li");
    emptyMessage.className = "empty-messages";
    emptyMessage.textContent = "There are no contact messages yet.";
    messageList.append(emptyMessage);
  }
  setAdminStatus(result.messages.length + " message(s).");
}

async function showDashboard() {
  loginSection.hidden = true;
  dashboard.hidden = false;
  try {
    await loadMessages();
    if (new URLSearchParams(window.location.search).get("next") === "/app/admin") {
      window.location.replace("/app/admin");
      return;
    }
  } catch (error) {
    dashboard.hidden = true;
    loginSection.hidden = false;
    loginStatus.textContent = error.message;
  }
}

loginForm.addEventListener("submit", async function (event) {
  event.preventDefault();
  var submitButton = loginForm.querySelector('button[type="submit"]');
  submitButton.disabled = true;
  loginStatus.textContent = "";

  try {
    await requestJson("/api/admin/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(Object.fromEntries(new FormData(loginForm)))
    });
    loginForm.reset();
    loginStatus.textContent = "";
    await showDashboard();
    if (!dashboard.hidden) {
      setAdminStatus("Login successful. " + adminStatus.textContent);
    }
  } catch (error) {
    loginStatus.textContent = error.message;
  } finally {
    submitButton.disabled = false;
  }
});

document.querySelector("#logout-button").addEventListener("click", async function () {
  try {
    await requestJson("/api/admin/logout", { method: "POST" });
  } catch (error) {
    setAdminStatus(error.message);
  }
  dashboard.hidden = true;
  loginSection.hidden = false;
  messageDetail.hidden = true;
  selectedMessageId = null;
  loginStatus.textContent = "You have signed out.";
});

requestJson("/api/admin/messages")
  .then(showDashboard)
  .catch(function () {
    loginSection.hidden = false;
  });
