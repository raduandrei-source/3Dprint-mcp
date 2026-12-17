(function () {
  var d = document.documentElement, t = null;
  try { t = localStorage.getItem("printmcp-docs-theme"); } catch (e) {}
  if (t !== "light" && t !== "dark") t = d.getAttribute("data-theme");
  d.setAttribute("data-theme", (t === "light" || t === "dark") ? t : "dark");
})();
