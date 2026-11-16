// Applies the stored theme before the first paint (ADR-0006). A classic, blocking script in
// <head>, loaded from this origin: no inline script, so a CSP without 'unsafe-inline' allows it.
// Key and values repeat src/shared/theme/theme.ts; theme.test.ts checks that they agree.
(function () {
  try {
    var theme = window.localStorage.getItem("benchpress.theme");
    if (theme === "light" || theme === "dark") {
      document.documentElement.setAttribute("data-theme", theme);
    }
  } catch (error) {
    // Storage blocked: the theme follows the system.
  }
})();
