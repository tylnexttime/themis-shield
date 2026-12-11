/* Light or dark: the system setting first; a choice made in the sidebar is remembered in this browser.
   Loaded as a plain script in <head> so a remembered choice applies before the first paint. The only thing ever
   stored is the word "light" or "dark" under one key; choosing "System" removes it. Nothing else is stored. */
(function () {
  "use strict";
  var KEY = "themis-theme";
  var root = document.documentElement;
  function stored() {
    try {
      var value = window.localStorage.getItem(KEY);
      return value === "light" || value === "dark" ? value : "system";
    } catch (error) {
      return "system";
    }
  }
  function apply(choice) {
    if (choice === "light" || choice === "dark") root.setAttribute("data-theme", choice);
    else root.removeAttribute("data-theme");
  }
  function remember(choice) {
    try {
      if (choice === "light" || choice === "dark") window.localStorage.setItem(KEY, choice);
      else window.localStorage.removeItem(KEY);
    } catch (error) {
      /* Storage refused: the choice lasts for this page only. */
    }
  }
  apply(stored());
  document.addEventListener("DOMContentLoaded", function () {
    var current = stored();
    var inputs = document.querySelectorAll('input[name="theme"]');
    for (var i = 0; i < inputs.length; i++) {
      var input = inputs[i];
      input.checked = input.value === current;
      input.addEventListener("change", function (event) {
        if (!event.target.checked) return;
        remember(event.target.value);
        apply(event.target.value);
      });
    }
  });
})();
