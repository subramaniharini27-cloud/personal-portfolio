document.documentElement.classList.add("js-enabled");

var contactForm = document.querySelector("#contact-form");

if (contactForm) {
  var formStatus = document.querySelector("#form-status");
  var submitButton = contactForm.querySelector('button[type="submit"]');

  contactForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    formStatus.textContent = "Sending your message...";
    submitButton.disabled = true;

    try {
      var response = await fetch("/api/contact", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(Object.fromEntries(new FormData(contactForm)))
      });
      var result = await response.json();

      if (!response.ok) {
        throw new Error(result.error || "Unable to send your message.");
      }

      formStatus.textContent = result.message;
      contactForm.reset();
    } catch (error) {
      formStatus.textContent = error.message || "Unable to send your message. Please try again.";
    } finally {
      submitButton.disabled = false;
    }
  });
}

document.querySelectorAll(".site-nav").forEach(function (navigation) {
  var toggle = navigation.querySelector(".nav-toggle");
  var links = navigation.querySelector(".nav-links");

  if (!toggle || !links) {
    return;
  }

  function closeMenu() {
    navigation.classList.remove("is-open");
    toggle.setAttribute("aria-expanded", "false");
  }

  toggle.addEventListener("click", function () {
    var isExpanded = toggle.getAttribute("aria-expanded") === "true";
    toggle.setAttribute("aria-expanded", String(!isExpanded));
    navigation.classList.toggle("is-open", !isExpanded);
  });

  links.addEventListener("click", function (event) {
    if (event.target.closest("a")) {
      closeMenu();
    }
  });

  navigation.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      closeMenu();
      toggle.focus();
    }
  });

  document.addEventListener("click", function (event) {
    if (!navigation.contains(event.target)) {
      closeMenu();
    }
  });
});
