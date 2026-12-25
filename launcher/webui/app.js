/* AI 视觉处理工具集 · 启动器前端逻辑
   数据来源：GET /api/tools；启动：POST /api/launch；退出：POST /api/shutdown */
(function () {
  "use strict";

  var UI_TYPE = {
    gui: { cls: "gui", label: "GUI", text: "GUI 界面" },
    web: { cls: "web", label: "WEB", text: "网页应用" },
    cli: { cls: "cli", label: "CLI", text: "命令行" }
  };

  var ALL = "__all__";

  var state = {
    tools: [],
    categories: [],
    activeCat: ALL,
    keyword: "",
    root: "",
    loaded: false
  };

  var $ = function (id) { return document.getElementById(id); };

  function esc(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  /* ---------- 排序：按使用频次，没用过的保持配置原顺序 ---------- */
  function sortedCategories() {
    var sum = {};
    state.categories.forEach(function (c) { sum[c] = 0; });
    state.tools.forEach(function (t) {
      sum[t.category] = (sum[t.category] || 0) + t.usage;
    });
    return state.categories
      .map(function (c, i) { return { c: c, i: i, sum: sum[c] || 0 }; })
      .sort(function (a, b) { return b.sum - a.sum || a.i - b.i; })
      .map(function (x) { return x.c; });
  }

  function sortedTools(list) {
    return list
      .map(function (t, i) { return { t: t, i: i }; })
      .sort(function (a, b) { return b.t.usage - a.t.usage || a.i - b.i; })
      .map(function (x) { return x.t; });
  }

  function matches(tool, keyword) {
    if (!keyword) return true;
    return (
      tool.name.toLowerCase().indexOf(keyword) !== -1 ||
      tool.desc.toLowerCase().indexOf(keyword) !== -1 ||
      tool.category.toLowerCase().indexOf(keyword) !== -1 ||
      tool.path.toLowerCase().indexOf(keyword) !== -1
    );
  }

  function visibleTools(keyword) {
    return state.tools.filter(function (t) {
      if (state.activeCat !== ALL && t.category !== state.activeCat) return false;
      return matches(t, keyword);
    });
  }

  /* ---------- 渲染 ---------- */
  function renderNav() {
    var nav = $("cat-nav");
    var html = "";
    html += navItem(ALL, "全部工具", state.tools.length);
    sortedCategories().forEach(function (cat) {
      var n = state.tools.filter(function (t) { return t.category === cat; }).length;
      html += navItem(cat, cat, n);
    });
    nav.innerHTML = html;
    nav.querySelectorAll(".cat-item").forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.activeCat = btn.dataset.cat;
        render();
      });
    });
  }

  function navItem(cat, label, count) {
    var active = state.activeCat === cat ? " active" : "";
    return (
      '<button type="button" class="cat-item' + active + '" data-cat="' + esc(cat) + '">' +
      '<span class="cat-name">' + esc(label) + "</span>" +
      '<span class="cat-count">' + count + "</span>" +
      "</button>"
    );
  }

  function badgeHtml(ui) {
    var b = UI_TYPE[ui] || UI_TYPE.cli;
    return '<span class="badge ' + b.cls + '">' + b.label + "</span>";
  }

  function cardHtml(t) {
    var usageCls = t.usage ? " used" : "";
    var isWebTool = !!t.webTool;
    var usageText = t.usage
      ? (isWebTool ? "已使用 " : "已启动 ") + t.usage + " 次"
      : (isWebTool ? "尚未使用" : "尚未启动");
    var disabled = t.exists ? "" : " disabled";
    var btnLabel = t.exists ? (isWebTool ? "打开" : "启动") : "文件缺失";
    var btnIcon = isWebTool ? "#i-arrow-right" : "#i-play";
    return (
      '<article class="card' + (t.exists ? "" : " missing") + '" data-path="' + esc(t.path) + '" data-web-tool="' + esc(t.webTool || "") + '" style="--tint:' + esc(t.iconColor) + '">' +
      '<span class="card-bar" aria-hidden="true"></span>' +
      '<div class="card-head">' +
      '<span class="card-icon" aria-hidden="true">' + t.icon + "</span>" +
      badgeHtml(t.ui) +
      "</div>" +
      '<h3 class="card-name">' + esc(t.name) + "</h3>" +
      '<p class="card-desc" title="' + esc(t.desc) + '">' + esc(t.desc) + "</p>" +
      '<div class="card-foot">' +
      '<span class="card-usage' + usageCls + '">' + usageText + "</span>" +
      '<button type="button" class="btn btn-launch" data-path="' + esc(t.path) + '" data-web-tool="' + esc(t.webTool || "") + '"' + disabled + ">" +
      btnLabel +
      '<svg class="ic sm"><use href="' + btnIcon + '"/></svg>' +
      "</button>" +
      "</div>" +
      "</article>"
    );
  }

  function sectionMeta(list) {
    var gui = 0, web = 0, cli = 0;
    list.forEach(function (t) {
      if (t.ui === "web") web++;
      else if (t.ui === "gui") gui++;
      else cli++;
    });
    var parts = [];
    if (gui) parts.push("GUI " + gui);
    if (web) parts.push("网页 " + web);
    if (cli) parts.push("脚本 " + cli);
    return parts.join(" · ");
  }

  function render() {
    if (!state.loaded) return;
    var keyword = state.keyword.trim().toLowerCase();
    var list = visibleTools(keyword);
    var sectionsEl = $("sections");
    var emptyEl = $("empty");
    var html = "";

    if (!list.length) {
      sectionsEl.innerHTML = "";
      emptyEl.hidden = false;
    } else {
      emptyEl.hidden = true;
      var catOrder = sortedCategories().filter(function (c) {
        return state.activeCat === ALL || c === state.activeCat;
      });
      if (!keyword) {
        // 无搜索：按分类分组展示
        catOrder.forEach(function (cat) {
          var group = sortedTools(list.filter(function (t) { return t.category === cat; }));
          if (!group.length) return;
          html +=
            '<section class="section">' +
            '<div class="section-head">' +
            '<span class="section-dot"></span>' +
            '<h3 class="section-title">' + esc(cat) + "</h3>" +
            '<span class="section-count">' + group.length + "</span>" +
            '<span class="section-meta">' + sectionMeta(group) + "</span>" +
            "</div>" +
            '<div class="cards">' + group.map(cardHtml).join("") + "</div>" +
            "</section>";
        });
      } else {
        // 搜索中：跨分类按使用频次平铺
        var flat = sortedTools(list.slice());
        html +=
          '<section class="section">' +
          '<div class="section-head">' +
          '<span class="section-dot"></span>' +
          '<h3 class="section-title">搜索结果</h3>' +
          '<span class="section-count">' + flat.length + "</span>" +
          '<span class="section-meta">' + sectionMeta(flat) + "</span>" +
          "</div>" +
          '<div class="cards">' + flat.map(cardHtml).join("") + "</div>" +
          "</section>";
      }
      sectionsEl.innerHTML = html;
    }

    // 标题与副标题
    var titleEl = $("view-title");
    var subEl = $("view-sub");
    if (keyword) {
      titleEl.textContent = "搜索 “" + state.keyword.trim() + "”";
      subEl.textContent = "找到 " + list.length + " 个工具" + (state.activeCat !== ALL ? "（限 “" + state.activeCat + "”）" : "");
    } else if (state.activeCat === ALL) {
      titleEl.textContent = "全部工具";
      subEl.textContent = "共 " + state.tools.length + " 个工具 · 卡片按启动次数排序，常用的自动靠前";
    } else {
      titleEl.textContent = state.activeCat;
      subEl.textContent = "共 " + list.length + " 个工具 · " + sectionMeta(list) + " · 按启动次数排序";
    }

    renderStatus(list.length, !!keyword);
  }

  function renderStatus(visibleCount, searching) {
    var gui = 0, web = 0, cli = 0;
    state.tools.forEach(function (t) {
      if (t.ui === "web") web++;
      else if (t.ui === "gui") gui++;
      else cli++;
    });
    var text =
      "共 <b>" + state.tools.length + "</b> 个工具" +
      " · GUI 界面 <b>" + gui + "</b>" +
      " · 网页工具 <b>" + web + "</b>" +
      " · 命令行 <b>" + cli + "</b>";
    if (searching) text += " · 当前可见 <b>" + visibleCount + "</b>";
    $("status-text").innerHTML = text;
  }

  /* ---------- 启动 ---------- */
  function launch(path, btn) {
    if (btn.dataset.busy) return;
    btn.dataset.busy = "1";
    fetch("/api/launch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: path })
    })
      .then(function (resp) { return resp.json(); })
      .then(function (data) {
        if (!data.ok) throw new Error(data.error || "启动失败");
        var tool = state.tools.find(function (t) { return t.path === path; });
        if (tool) tool.usage = data.usage;
        var card = btn.closest(".card");
        if (card) {
          var usageEl = card.querySelector(".card-usage");
          usageEl.textContent = "已启动 " + data.usage + " 次";
          usageEl.classList.add("used");
          card.classList.remove("just-launched");
          void card.offsetWidth; // 重新触发动画
          card.classList.add("just-launched");
        }
        toast("正在启动：" + data.name, "ok");
      })
      .catch(function (err) {
        toast(err && err.message ? err.message : "启动失败", "err");
      })
      .finally(function () {
        delete btn.dataset.busy;
      });
  }

  /* ---------- Toast ---------- */
  function toast(message, type) {
    var wrap = $("toast-wrap");
    var el = document.createElement("div");
    el.className = "toast " + (type === "err" ? "err" : "ok");
    el.innerHTML =
      '<svg class="ic"><use href="' + (type === "err" ? "#i-warning" : "#i-check") + '"/></svg>' +
      "<span></span>";
    el.querySelector("span").textContent = message;
    wrap.appendChild(el);
    setTimeout(function () {
      el.classList.add("out");
      setTimeout(function () { el.remove(); }, 280);
    }, 2600);
  }

  /* ---------- 退出 ---------- */
  function openQuitModal() {
    $("quit-modal").hidden = false;
    $("quit-cancel").focus();
  }

  function closeQuitModal() {
    $("quit-modal").hidden = true;
  }

  function confirmQuit() {
    var btn = $("quit-confirm");
    btn.disabled = true;
    btn.textContent = "正在退出…";
    fetch("/api/shutdown", { method: "POST" })
      .then(function () { return true; })
      .catch(function () { return true; }) // 服务可能已先断开，同样视为已退出
      .then(function () {
        setTimeout(function () {
          $("quit-modal").hidden = true;
          $("quit-screen").hidden = false;
        }, 500);
      });
  }

  /* ---------- 事件绑定 ---------- */
  function bind() {
    var input = $("search-input");
    var clearBtn = $("search-clear");

    input.addEventListener("input", function () {
      state.keyword = input.value;
      clearBtn.hidden = !input.value;
      render();
    });

    function clearSearch() {
      input.value = "";
      state.keyword = "";
      clearBtn.hidden = true;
      render();
      input.focus();
    }
    clearBtn.addEventListener("click", clearSearch);
    $("btn-empty-clear").addEventListener("click", clearSearch);

    // 主区点击：委托给启动按钮（Web 工具直接在当前标签页内打开工具页）
    $("sections").addEventListener("click", function (ev) {
      var btn = ev.target.closest(".btn-launch");
      if (!btn || btn.disabled) return;
      if (btn.dataset.webTool) {
        location.href = "/t/" + encodeURIComponent(btn.dataset.webTool);
        return;
      }
      launch(btn.dataset.path, btn);
    });

    $("btn-quit").addEventListener("click", openQuitModal);
    $("quit-cancel").addEventListener("click", closeQuitModal);
    $("quit-confirm").addEventListener("click", confirmQuit);
    $("quit-modal").addEventListener("click", function (ev) {
      if (ev.target === $("quit-modal")) closeQuitModal();
    });

    // 键盘：/ 聚焦搜索，Esc 清空搜索 / 关闭弹窗
    document.addEventListener("keydown", function (ev) {
      var tag = (ev.target && ev.target.tagName) || "";
      var typing = tag === "INPUT" || tag === "TEXTAREA";
      if (ev.key === "/" && !typing) {
        ev.preventDefault();
        input.focus();
        input.select();
      } else if (ev.key === "Escape") {
        if (!$("quit-modal").hidden) {
          closeQuitModal();
        } else if (typing && input.value) {
          clearSearch();
        }
      }
    });
  }

  /* ---------- 启动加载 ---------- */
  function boot() {
    bind();
    fetch("/api/tools")
      .then(function (resp) { return resp.json(); })
      .then(function (data) {
        if (!data.ok) throw new Error(data.error || "加载失败");
        state.tools = data.tools || [];
        state.categories = data.categories || [];
        state.root = data.root || "";
        state.loaded = true;
        $("stat-chip").innerHTML = "<b>" + state.tools.length + "</b> 个工具";
        $("status-root").textContent = state.root;
        $("status-root").title = "项目根目录：" + state.root;
        renderNav();
        render();
      })
      .catch(function (err) {
        $("view-sub").textContent = "加载失败：" + (err && err.message ? err.message : "无法连接本地服务");
        toast("加载工具清单失败，请确认启动器窗口仍在运行", "err");
      });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();