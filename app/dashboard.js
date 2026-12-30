var dashboard = document.querySelector("#dashboard");
var authCheck = document.querySelector("#auth-check");
var accountButton = document.querySelector("#account-button");
var accountMenu = document.querySelector("#account-menu");
var logoutButton = document.querySelector("#logout-button");
var dashboardStatus = document.querySelector("#dashboard-status");
var mobileMenuButton = document.querySelector("#mobile-menu");
var sidebar = document.querySelector("#sidebar");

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

function initials(name) {
  return name
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map(function (part) { return part.charAt(0); })
    .join("")
    .toUpperCase();
}

function formatRegisteredAt(value) {
  var date = new Date(value.replace(" ", "T") + "Z");
  if (Number.isNaN(date.getTime())) {
    return value + " UTC";
  }
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "UTC"
  }).format(date) + " UTC";
}

function setAccount(user) {
  var avatarText = initials(user.name) || "LS";
  document.querySelector("#header-avatar").textContent = avatarText;
  document.querySelector("#menu-avatar").textContent = avatarText;
  document.querySelector("#header-name").textContent = user.name;
  document.querySelector("#welcome-name").textContent = user.name.split(/\s+/)[0];
  document.querySelector("#account-name").textContent = user.name;
  document.querySelector("#account-email").textContent = user.email;
  document.querySelector("#account-whatsapp").textContent = user.whatsapp;
  document.querySelector("#account-registered").textContent = formatRegisteredAt(user.registered_at);
  document.querySelector("#today-date").textContent = new Intl.DateTimeFormat(undefined, {
    weekday: "short",
    month: "short",
    day: "numeric"
  }).format(new Date());
}

function closeAccountMenu() {
  accountMenu.hidden = true;
  accountButton.setAttribute("aria-expanded", "false");
}

accountButton.addEventListener("click", function () {
  accountMenu.hidden = !accountMenu.hidden;
  accountButton.setAttribute("aria-expanded", String(!accountMenu.hidden));
});

document.addEventListener("click", function (event) {
  if (!event.target.closest(".account-control")) {
    closeAccountMenu();
  }
});

document.addEventListener("keydown", function (event) {
  if (event.key === "Escape") {
    closeAccountMenu();
    sidebar.classList.remove("sidebar-open");
    mobileMenuButton.setAttribute("aria-expanded", "false");
  }
});

mobileMenuButton.addEventListener("click", function () {
  var isOpen = sidebar.classList.toggle("sidebar-open");
  mobileMenuButton.setAttribute("aria-expanded", String(isOpen));
});

sidebar.querySelectorAll(".side-link").forEach(function (link) {
  link.addEventListener("click", function () {
    sidebar.classList.remove("sidebar-open");
    mobileMenuButton.setAttribute("aria-expanded", "false");
  });
});

logoutButton.addEventListener("click", async function () {
  logoutButton.disabled = true;
  dashboardStatus.hidden = true;
  try {
    await requestJson("/api/auth/logout", { method: "POST" });
    window.location.replace("/app/login.html");
  } catch (error) {
    dashboardStatus.textContent = error.message;
    dashboardStatus.hidden = false;
    logoutButton.disabled = false;
  }
});

async function loadDashboard() {
  try {
    var result = await requestJson("/api/auth/me", { cache: "no-store" });
    setAccount(result.user);
    authCheck.hidden = true;
    dashboard.hidden = false;
  } catch (error) {
    if (error.status === 401) {
      window.location.replace("/app/login.html");
      return;
    }
    authCheck.textContent = "Unable to verify your account right now. Refresh the page to try again.";
  }
}

loadDashboard();
