/* AI 视觉处理工具集 · 启动器主题切换（浅色暖纸 / 深色）
   放在 <head> 里同步执行：先写入 data-theme，避免页面先闪一下浅色再变深色。 */
(function () {
  "use strict";
  var KEY = "toolkit.theme";
  var root = document.documentElement;
  var theme = "light";
  try {
    theme = localStorage.getItem(KEY) === "dark" ? "dark" : "light";
  } catch (e) { /* 隐私模式下读不到就用浅色 */ }
  root.dataset.theme = theme;

  function apply(next) {
    var dark = next === "dark";
    root.dataset.theme = dark ? "dark" : "light";
    var use = document.getElementById("theme-icon");
    if (use) use.setAttribute("href", dark ? "#i-sun" : "#i-moon");
    var btn = document.getElementById("btn-theme");
    if (btn) {
      var label = dark ? "切换到浅色主题" : "切换到深色主题";
      btn.title = label;
      btn.setAttribute("aria-label", label);
      btn.setAttribute("aria-pressed", dark ? "true" : "false");
    }
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", dark ? "#1A1916" : "#F2EFE9");
  }

  document.addEventListener("DOMContentLoaded", function () {
    theme = root.dataset.theme === "dark" ? "dark" : "light";
    apply(theme);
    var btn = document.getElementById("btn-theme");
    if (!btn) return;
    btn.addEventListener("click", function () {
      theme = theme === "dark" ? "light" : "dark";
      try { localStorage.setItem(KEY, theme); } catch (e) { /* ignore */ }
      apply(theme);
    });
  });
})();