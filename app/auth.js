var authForm = document.querySelector("[data-auth-form]");
var authStatus = document.querySelector("#auth-status");

async function requestJson(url, options) {
  var response = await fetch(url, options);
  var result = await response.json();
  if (!response.ok) {
    throw new Error(result.error || "The request could not be completed.");
  }
  return result;
}

authForm.addEventListener("submit", async function (event) {
  event.preventDefault();
  authStatus.textContent = "";
  authStatus.classList.remove("is-success");

  if (!authForm.reportValidity()) {
    return;
  }

  var submitButton = authForm.querySelector('button[type="submit"]');
  submitButton.disabled = true;
  var action = authForm.dataset.authForm;

  try {
    var result = await requestJson("/api/auth/" + action, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(Object.fromEntries(new FormData(authForm)))
    });

    authStatus.classList.add("is-success");
    if (action === "register") {
      document.querySelector("#registered-at").value = result.user.registered_at + " UTC";
      authForm.querySelector("#password").value = "";
    } else {
      authForm.querySelector("#password").value = "";
    }
    window.location.assign("/app/dashboard.html");
  } catch (error) {
    authStatus.textContent = error.message;
  } finally {
    submitButton.disabled = false;
  }
});
