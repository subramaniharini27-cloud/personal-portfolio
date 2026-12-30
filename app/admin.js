var adminCheck = document.querySelector("#admin-check");
var adminShell = document.querySelector("#admin-shell");
var adminAlert = document.querySelector("#admin-alert");
var userRows = document.querySelector("#user-rows");
var activityRows = document.querySelector("#activity-rows");
var allUsers = [];

async function requestJson(url, options) {
  var response = await fetch(url, options);
  var result = await response.json();
  if (!response.ok) {
    var error = new Error(result.error || "The request could not be completed.");
    error.status = response.status;
    throw error;
  }
  return result;
}

function setAlert(message, isError) {
  adminAlert.textContent = message;
  adminAlert.classList.toggle("is-error", Boolean(isError));
  adminAlert.hidden = !message;
}

function formatDate(value) {
  return value ? value + " UTC" : "—";
}

function makeCell(row, content) {
  var cell = document.createElement("td");
  cell.append(content);
  row.append(cell);
  return cell;
}

function renderUsers() {
  var search = document.querySelector("#user-search").value.trim().toLowerCase();
  var filter = document.querySelector("#user-filter").value;
  var visibleUsers = allUsers.filter(function (user) {
    var statusMatches = filter === "all"
      || (filter === "banned" && user.is_banned)
      || (filter === "active" && !user.is_banned);
    var searchMatches = !search
      || [user.name, user.email, user.whatsapp].some(function (value) {
        return value.toLowerCase().includes(search);
      });
    return statusMatches && searchMatches;
  });

  userRows.replaceChildren();
  visibleUsers.forEach(function (user) {
    var row = document.createElement("tr");

    var learnerCell = document.createElement("div");
    learnerCell.className = "user-cell";
    var name = document.createElement("strong");
    name.textContent = user.name;
    var email = document.createElement("span");
    email.textContent = user.email;
    learnerCell.append(name, email);
    makeCell(row, learnerCell);

    var whatsapp = document.createElement("span");
    whatsapp.textContent = user.whatsapp;
    makeCell(row, whatsapp);

    var registered = document.createElement("time");
    registered.textContent = formatDate(user.registered_at);
    makeCell(row, registered);

    var badge = document.createElement("span");
    badge.className = "status-badge " + (user.is_banned ? "status-banned" : "status-active");
    badge.textContent = user.is_banned ? "Banned" : "Active";
    makeCell(row, badge);

    var actions = document.createElement("div");
    actions.className = "row-actions";
    var statusButton = document.createElement("button");
    statusButton.className = "row-button";
    statusButton.type = "button";
    statusButton.dataset.action = user.is_banned ? "unban" : "ban";
    statusButton.dataset.userId = user.id;
    statusButton.textContent = user.is_banned ? "Unban" : "Ban";
    var deleteButton = document.createElement("button");
    deleteButton.className = "row-button row-button-danger";
    deleteButton.type = "button";
    deleteButton.dataset.action = "delete";
    deleteButton.dataset.userId = user.id;
    deleteButton.textContent = "Delete";
    actions.append(statusButton, deleteButton);
    makeCell(row, actions);

    userRows.append(row);
  });

  document.querySelector("#users-empty").hidden = visibleUsers.length > 0;
}

function renderActivity(activity) {
  activityRows.replaceChildren();
  activity.forEach(function (entry) {
    var row = document.createElement("tr");

    var account = document.createElement("div");
    account.className = "activity-account";
    var name = document.createElement("strong");
    name.textContent = entry.name || "Unregistered email";
    var email = document.createElement("small");
    email.textContent = entry.email;
    account.append(name, email);
    makeCell(row, account);

    var result = document.createElement("span");
    var successful = Boolean(entry.success);
    result.className = "result-badge " + (successful ? "result-success" : "result-failed");
    result.textContent = successful ? "Successful" : "Failed";
    makeCell(row, result);

    var attemptedAt = document.createElement("time");
    attemptedAt.textContent = formatDate(entry.attempted_at);
    makeCell(row, attemptedAt);

    activityRows.append(row);
  });
  document.querySelector("#activity-empty").hidden = activity.length > 0;
}

async function loadAdminData() {
  var results = await Promise.all([
    requestJson("/api/admin/users", { cache: "no-store" }),
    requestJson("/api/admin/login-activity", { cache: "no-store" })
  ]);
  allUsers = results[0].users;
  document.querySelector("#total-users").textContent = results[0].total;
  document.querySelector("#active-users").textContent = results[0].active;
  document.querySelector("#banned-users").textContent = results[0].banned;
  document.querySelector("#login-count").textContent = results[1].activity.length;
  document.querySelector("#nav-user-count").textContent = results[0].total;
  renderUsers();
  renderActivity(results[1].activity);
}

userRows.addEventListener("click", async function (event) {
  var button = event.target.closest("button[data-action]");
  if (!button) {
    return;
  }

  var user = allUsers.find(function (entry) {
    return String(entry.id) === button.dataset.userId;
  });
  if (!user) {
    setAlert("This account is no longer available. Refresh the list.", true);
    return;
  }

  var action = button.dataset.action;
  var prompt = action === "delete"
    ? "Permanently delete " + user.name + " and their login activity?"
    : (action === "ban"
      ? "Ban " + user.name + "? They will be signed out immediately."
      : "Restore sign-in access for " + user.name + "?");
  if (!window.confirm(prompt)) {
    return;
  }

  button.disabled = true;
  setAlert("", false);
  try {
    var url = action === "delete"
      ? "/api/admin/users/" + user.id
      : "/api/admin/users/" + user.id + "/" + action;
    var result = await requestJson(url, {
      method: action === "delete" ? "DELETE" : "POST"
    });
    await loadAdminData();
    setAlert(result.message, false);
  } catch (error) {
    if (error.status === 401) {
      window.location.replace("/admin.html?next=%2Fapp%2Fadmin");
      return;
    }
    setAlert(error.message, true);
    button.disabled = false;
  }
});

document.querySelector("#user-search").addEventListener("input", renderUsers);
document.querySelector("#user-filter").addEventListener("change", renderUsers);

document.querySelector("#refresh-button").addEventListener("click", async function (event) {
  var button = event.currentTarget;
  button.disabled = true;
  setAlert("", false);
  try {
    await loadAdminData();
    setAlert("User accounts and login activity refreshed.", false);
  } catch (error) {
    if (error.status === 401) {
      window.location.replace("/admin.html?next=%2Fapp%2Fadmin");
      return;
    }
    setAlert(error.message, true);
  } finally {
    button.disabled = false;
  }
});

document.querySelector("#admin-logout").addEventListener("click", async function (event) {
  var button = event.currentTarget;
  button.disabled = true;
  setAlert("", false);
  try {
    await requestJson("/api/admin/logout", { method: "POST" });
    window.location.replace("/admin.html?next=%2Fapp%2Fadmin");
  } catch (error) {
    setAlert(error.message, true);
    button.disabled = false;
  }
});

var adminSidebar = document.querySelector("#admin-sidebar");
var adminMobileMenu = document.querySelector("#admin-mobile-menu");
adminMobileMenu.addEventListener("click", function () {
  var isOpen = adminSidebar.classList.toggle("sidebar-open");
  adminMobileMenu.setAttribute("aria-expanded", String(isOpen));
});

adminSidebar.querySelectorAll(".admin-nav-link").forEach(function (link) {
  link.addEventListener("click", function () {
    adminSidebar.classList.remove("sidebar-open");
    adminMobileMenu.setAttribute("aria-expanded", "false");
  });
});

document.addEventListener("keydown", function (event) {
  if (event.key === "Escape") {
    adminSidebar.classList.remove("sidebar-open");
    adminMobileMenu.setAttribute("aria-expanded", "false");
  }
});

async function initializeAdminDashboard() {
  try {
    await loadAdminData();
    adminCheck.hidden = true;
    adminShell.hidden = false;
    setAlert("Administrator access verified.", false);
  } catch (error) {
    if (error.status === 401) {
      window.location.replace("/admin.html?next=%2Fapp%2Fadmin");
      return;
    }
    adminCheck.textContent = error.message;
  }
}

initializeAdminDashboard();
