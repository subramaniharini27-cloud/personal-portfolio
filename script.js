document.documentElement.classList.add("js-enabled");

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
