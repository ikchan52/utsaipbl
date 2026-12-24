(function () {
  try {
    var saved = localStorage.getItem("lorenk_theme");
    var theme = saved === "dark" || saved === "light" ? saved : "light";
    document.documentElement.setAttribute("data-theme", theme);

    var sidebarCollapsed = localStorage.getItem("lorenk_sidebar_collapsed") === "true";
    document.documentElement.setAttribute("data-sidebar", sidebarCollapsed ? "collapsed" : "expanded");
  } catch (_e) {}
})();
