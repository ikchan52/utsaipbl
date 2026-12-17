(function () {
  try {
    var saved = localStorage.getItem("lorenk_theme");
    var prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    var theme = saved === "dark" || saved === "light" ? saved : (prefersDark ? "dark" : "light");
    document.documentElement.setAttribute("data-theme", theme);

    var sidebarCollapsed = localStorage.getItem("lorenk_sidebar_collapsed") === "true";
    document.documentElement.setAttribute("data-sidebar", sidebarCollapsed ? "collapsed" : "expanded");
  } catch (_e) {}
})();
