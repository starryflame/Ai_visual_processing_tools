/* AI 视觉处理工具集 · Web 工具页逻辑
   GET /api/webtools/{id} 取表单定义；POST /api/webtools/{id}/run 提交任务；
   轮询 GET /api/jobs/{jobId} 展示进度与日志；POST /api/jobs/{jobId}/cancel 取消。 */
(function () {
  "use strict";

  var toolId = "";
  var meta = null;
  var controls = {};      // 字段名 -> 读取值的函数 / DOM 元素
  var fieldBoxes = {};    // 字段名 -> 字段容器（用于按条件显示 / 隐藏）
  var jobId = null;
  var pollTimer = null;
  var running = false;
  var lastLogCount = -1;
  var lastStatus = "idle";
  var currentResult = null;

  var $ = function (id) { return document.getElementById(id); };

  var STATUS_TEXT = {
    idle: "待运行",
    running: "运行中",
    done: "已完成",
    error: "运行失败",
    cancelled: "已取消"
  };

  function esc(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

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

  function postJson(url, payload) {
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {})
    }).then(function (resp) {
      return resp.json().catch(function () { return {}; }).then(function (data) {
        if (!resp.ok || data.ok === false) {
          throw new Error((data && data.error) || ("请求失败（" + resp.status + "）"));
        }
        return data;
      });
    });
  }

  /* ---------------- 字段渲染 ---------------- */
  // 条件字段：field.when = { field: "控制字段名", in: ["值1", "值2"] } 或 { field, equals: "值" }
  function isFieldActive(field) {
    var cond = field && field.when;
    if (!cond || !cond.field) return true;
    var getter = controls[cond.field];
    var cur = getter ? String(getter()) : "";
    if (Object.prototype.hasOwnProperty.call(cond, "in")) {
      return (cond["in"] || []).map(String).indexOf(cur) !== -1;
    }
    if (cond.equals != null) return cur === String(cond.equals);
    return true;
  }

  function applyConditions() {
    if (!meta) return;
    (meta.fields || []).forEach(function (field) {
      var box = fieldBoxes[field.name];
      if (box) box.hidden = !isFieldActive(field);
    });
  }

  // 绝对路径判断：Windows 盘符（J:\ / J:/）、UNC（\\server\share）或 POSIX 根路径
  function isAbsolutePath(value) {
    return /^[A-Za-z]:[\\/]/.test(value) || /^\\\\[^\\]+\\[^\\]+/.test(value) || value.charAt(0) === "/";
  }

  function makePathControl(field) {
    var row = document.createElement("div");
    row.className = "field-row";

    var input = document.createElement("input");
    input.type = "text";
    input.className = "field-input mono";
    input.id = "f-" + field.name;
    input.value = field.default == null ? "" : field.default;
    if (field.placeholder) input.placeholder = field.placeholder;
    input.spellcheck = false;
    input.autocomplete = "off";
    row.appendChild(input);

    var pick = field.pick || "dir";
    var modes = pick === "both" ? ["dir", "file"] : [pick];
    modes.forEach(function (mode) {
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn ghost";
      var icon = mode === "file" ? "#i-file" : "#i-folder";
      var label = mode === "file" ? "选文件" : (pick === "both" ? "选文件夹" : "选文件夹");
      btn.innerHTML = '<svg class="ic"><use href="' + icon + '"/></svg><span>' + label + "</span>";
      btn.title = (mode === "file" ? "选择文件" : "选择文件夹") + "：" + field.label;
      btn.addEventListener("click", function () {
        if (btn.dataset.busy) return;
        btn.dataset.busy = "1";
        postJson("/api/dialog/pick", { mode: mode, title: field.label })
          .then(function (data) {
            if (!data.cancelled && data.path) {
              input.value = data.path;
              input.focus();
            }
          })
          .catch(function (err) {
            toast(err && err.message ? err.message : "无法打开系统对话框", "err");
          })
          .finally(function () { delete btn.dataset.busy; });
      });
      row.appendChild(btn);
    });

    controls[field.name] = function () { return input.value.trim(); };
    return row;
  }

  function makeControl(field) {
    var type = field.type || "text";
    if (type === "path") return makePathControl(field);

    if (type === "textarea") {
      var ta = document.createElement("textarea");
      ta.className = "field-textarea";
      ta.id = "f-" + field.name;
      ta.rows = 4;
      ta.value = field.default == null ? "" : field.default;
      if (field.placeholder) ta.placeholder = field.placeholder;
      controls[field.name] = function () { return ta.value.trim(); };
      return ta;
    }

    if (type === "select") {
      var wrap = document.createElement("div");
      wrap.className = "select-wrap";
      var sel = document.createElement("select");
      sel.className = "field-select";
      sel.id = "f-" + field.name;
      (field.options || []).forEach(function (opt) {
        var o = document.createElement("option");
        o.value = String(opt.value);
        o.textContent = opt.label;
        sel.appendChild(o);
      });
      if (field.default != null) sel.value = String(field.default);
      wrap.appendChild(sel);
      controls[field.name] = function () { return sel.value; };
      return wrap;
    }

    if (type === "checkbox") {
      var label = document.createElement("label");
      label.className = "check-row";
      var cb = document.createElement("input");
      cb.type = "checkbox";
      cb.id = "f-" + field.name;
      cb.checked = !!field.default;
      var txt = document.createElement("span");
      txt.textContent = field.help || "启用";
      label.appendChild(cb);
      label.appendChild(txt);
      controls[field.name] = function () { return cb.checked; };
      return label;
    }

    var input = document.createElement("input");
    input.type = type === "number" ? "number" : "text";
    input.className = "field-input" + (type === "number" ? " mono" : "");
    input.id = "f-" + field.name;
    if (field.default != null) input.value = field.default;
    if (field.placeholder) input.placeholder = field.placeholder;
    if (type === "number") {
      if (field.min != null) input.min = field.min;
      if (field.max != null) input.max = field.max;
      input.step = field.step != null ? field.step : (field.integer ? 1 : "any");
    }
    input.autocomplete = "off";
    input.spellcheck = false;
    controls[field.name] = function () {
      var raw = input.value.trim();
      if (type === "number") {
        if (raw === "") return "";
        var num = Number(raw);
        return isNaN(num) ? raw : num;
      }
      return raw;
    };
    return input;
  }

  function renderFields() {
    var wrap = $("fields");
    wrap.innerHTML = "";
    controls = {};
    fieldBoxes = {};
    (meta.fields || []).forEach(function (field) {
      var box = document.createElement("div");
      box.className = "field";
      box.dataset.field = field.name;
      fieldBoxes[field.name] = box;

      var label = document.createElement("label");
      label.className = "field-label";
      label.htmlFor = "f-" + field.name;
      label.innerHTML = "<span>" + esc(field.label || field.name) + "</span>" +
        (field.required ? '<span class="req">*</span>' : "");
      box.appendChild(label);

      box.appendChild(makeControl(field));

      if (field.help && field.type !== "checkbox") {
        var help = document.createElement("div");
        help.className = "field-help";
        help.textContent = field.help;
        box.appendChild(help);
      }
      wrap.appendChild(box);
    });
    applyConditions();
  }

  function resetFields() {
    if (!meta) return;
    (meta.fields || []).forEach(function (field) {
      var el = $("f-" + field.name);
      if (!el) return;
      var type = field.type || "text";
      if (type === "checkbox") el.checked = !!field.default;
      else el.value = field.default == null ? "" : field.default;
    });
    applyConditions();
    toast("已恢复默认参数", "ok");
  }

  function collectParams() {
    var params = {};
    if (!meta) return params;
    (meta.fields || []).forEach(function (field) {
      if (!isFieldActive(field)) return;  // 当前操作用不到的字段不提交
      var getter = controls[field.name];
      if (getter) params[field.name] = getter();
    });
    return params;
  }

  /* ---------------- 运行面板 ---------------- */
  function setState(status) {
    lastStatus = status;
    var badge = $("run-state");
    badge.className = "state-badge " + status;
    badge.textContent = STATUS_TEXT[status] || status;
  }

  function setProgress(progress, message) {
    var track = $("progress-track");
    var fill = $("progress-fill");
    var pct = $("run-percent");
    if (progress == null) {
      track.classList.add("indeterminate");
      fill.style.width = "";
      pct.textContent = lastStatus === "running" ? "处理中…" : "";
    } else {
      track.classList.remove("indeterminate");
      var v = Math.max(0, Math.min(100, Number(progress) || 0));
      fill.style.width = v + "%";
      pct.textContent = Math.round(v) + "%";
      track.setAttribute("aria-valuenow", String(Math.round(v)));
    }
    if (message != null) $("run-message").textContent = message;
  }

  function setRunning(flag) {
    running = flag;
    $("btn-run").disabled = flag;
    $("btn-run").querySelector("span").textContent = flag ? "运行中…" : "开始运行";
    $("btn-reset").disabled = flag;
    $("btn-cancel").hidden = !flag;
  }

  function renderLogs(logs) {
    var pre = $("log-pre");
    var list = logs || [];
    $("log-count").textContent = list.length + " 行";
    if (!list.length) return;
    // 仅在日志条数变化时重绘；保持滚动条贴底
    if (list.length === lastLogCount) return;
    lastLogCount = list.length;
    var nearBottom = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 40;
    var html = list.map(function (line) {
      var isErr = /^运行失败|Traceback|Error:|失败：/.test(line);
      return '<span' + (isErr ? ' class="log-err"' : "") + ">" + esc(line) + "</span>";
    }).join("\n");
    pre.innerHTML = html;
    if (nearBottom || running) pre.scrollTop = pre.scrollHeight;
  }

  function renderResult(result) {
    currentResult = result || null;
    var box = $("result-box");
    if (!result) { box.hidden = true; return; }
    var items = result.items || [];
    var listEl = $("result-list");
    listEl.innerHTML = "";
    items.forEach(function (pair) {
      var item = document.createElement("div");
      item.className = "result-item";
      var dt = document.createElement("dt");
      dt.textContent = pair[0];
      var value = pair[1] == null ? "" : String(pair[1]);
      var dd = document.createElement("dd");
      dd.textContent = value;
      dd.title = value;
      if (value.length > 24) item.classList.add("long");  // 长路径 / 长文本用更小的字号
      item.appendChild(dt);
      item.appendChild(dd);
      listEl.appendChild(item);
    });
    listEl.hidden = !items.length;

    var textWrap = $("result-text");
    if (result.text) {
      $("result-text-label").textContent = result.textLabel || "文本输出";
      $("result-pre").textContent = result.text;
      textWrap.hidden = false;
    } else {
      textWrap.hidden = true;
    }
    box.hidden = false;
  }

  function copyResult() {
    if (!currentResult) return;
    var lines = [];
    (currentResult.items || []).forEach(function (pair) {
      lines.push(pair[0] + "：" + pair[1]);
    });
    if (currentResult.text) {
      lines.push("");
      lines.push((currentResult.textLabel || "文本输出") + "：");
      lines.push(currentResult.text);
    }
    var text = lines.join("\n");
    var done = function () { toast("已复制运行结果", "ok"); };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done).catch(function () { fallbackCopy(text); });
    } else {
      fallbackCopy(text);
    }
  }

  function fallbackCopy(text) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); } catch (e) { /* ignore */ }
    ta.remove();
  }

  /* ---------------- 任务轮询 ---------------- */
  function applySnapshot(job) {
    if (!job) return;
    setState(job.status);
    setProgress(job.progress, job.message || "");
    if (job.progress == null && (job.status === "error" || job.status === "cancelled")) {
      $("progress-track").classList.remove("indeterminate");
      $("run-percent").textContent = "";
    }
    renderLogs(job.logs || []);

    var statusLine = $("status-text");
    if (job.status === "running" || job.status === "queued") {
      statusLine.textContent = "任务运行中 · 可随时取消，离开页面前会提示";
    } else if (job.status === "done") {
      statusLine.textContent = "任务已完成 · 可调整参数后再次运行";
    } else if (job.status === "error") {
      statusLine.textContent = "任务运行失败 · 查看日志了解详情";
    } else if (job.status === "cancelled") {
      statusLine.textContent = "任务已取消";
    }

    if (job.status === "done") {
      setRunning(false);
      stopPolling();
      renderResult(job.result || {});
      toast("任务完成", "ok");
    } else if (job.status === "error") {
      setRunning(false);
      stopPolling();
      $("run-message").textContent = "运行失败：" + (job.error || "未知错误");
      toast("运行失败：" + (job.error || "未知错误"), "err");
    } else if (job.status === "cancelled") {
      setRunning(false);
      stopPolling();
      toast("任务已取消", "ok");
    } else {
      setRunning(true);
      $("btn-cancel").hidden = !job.canCancel;
    }
  }

  function stopPolling() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function poll() {
    if (!jobId) return;
    fetch("/api/jobs/" + encodeURIComponent(jobId))
      .then(function (resp) { return resp.json(); })
      .then(function (data) {
        if (!data.ok) throw new Error(data.error || "任务状态获取失败");
        applySnapshot(data.job);
      })
      .catch(function (err) {
        stopPolling();
        setRunning(false);
        setState("error");
        $("run-message").textContent = err && err.message ? err.message : "无法获取任务状态";
        toast($("run-message").textContent, "err");
      });
  }

  function startPolling(id) {
    stopPolling();
    jobId = id;
    poll();
    pollTimer = setInterval(poll, 450);
  }

  /* ---------------- 提交 / 取消 ---------------- */
  function submitRun(ev) {
    if (ev) ev.preventDefault();
    if (running || !meta) return;
    var params = collectParams();

    // 基础必填校验（详细校验仍在后端）
    var missing = null;
    (meta.fields || []).forEach(function (field) {
      if (missing || !isFieldActive(field)) return;
      var v = params[field.name];
      if ((field.required || field.type === "path") && (v == null || String(v).trim() === "")) {
        missing = field;
      }
    });
    if (missing) {
      var el = $("f-" + missing.name);
      if (el) el.focus();
      toast("请填写「" + (missing.label || missing.name) + "」", "err");
      return;
    }

    // 绝对路径校验（字段带 absolute: true 时）
    var badPath = null;
    (meta.fields || []).forEach(function (field) {
      if (badPath || !isFieldActive(field) || !field.absolute) return;
      var val = String(params[field.name] == null ? "" : params[field.name]).trim();
      if (val && !isAbsolutePath(val)) badPath = field;
    });
    if (badPath) {
      var pathEl = $("f-" + badPath.name);
      if (pathEl) pathEl.focus();
      toast("「" + (badPath.label || badPath.name) + "」需要填写绝对路径", "err");
      return;
    }

    stopPolling();
    jobId = null;
    lastLogCount = -1;
    renderResult(null);
    $("log-pre").innerHTML = '<span class="log-placeholder">正在提交任务…</span>';
    $("log-count").textContent = "0 行";
    setState("running");
    setProgress(null, "正在提交任务…");
    setRunning(true);
    $("btn-cancel").hidden = true;

    postJson("/api/webtools/" + encodeURIComponent(toolId) + "/run", { params: params })
      .then(function (data) {
        $("log-pre").innerHTML = "";
        applySnapshot(data.job);
        if (data.job && data.job.id) startPolling(data.job.id);
      })
      .catch(function (err) {
        setRunning(false);
        setState("error");
        setProgress(0, "无法开始：" + (err && err.message ? err.message : "请求失败"));
        toast(err && err.message ? err.message : "无法开始运行", "err");
      });
  }

  function cancelRun() {
    if (!jobId || !running) return;
    var btn = $("btn-cancel");
    if (btn.dataset.busy) return;
    btn.dataset.busy = "1";
    postJson("/api/jobs/" + encodeURIComponent(jobId) + "/cancel", {})
      .then(function (data) {
        $("btn-cancel").hidden = true;
        $("run-message").textContent = "正在取消…";
        if (data.job) applySnapshot(data.job);
      })
      .catch(function (err) {
        toast(err && err.message ? err.message : "取消失败", "err");
      })
      .finally(function () { delete btn.dataset.busy; });
  }

  /* ---------------- 初始化 ---------------- */
  function applyMeta() {
    var tint = meta.iconColor || "#C8512F";
    document.title = meta.name + " · AI 视觉处理工具集";
    document.documentElement.style.setProperty("--tint", tint);  // 整页背景光晕 / 名片 / 图标统一用工具主色
    $("tool-name").textContent = meta.name;
    $("tool-sub").textContent = meta.subtitle || "WEB TOOL";
    $("tool-desc").textContent = meta.desc || "";
    $("tool-mark").textContent = meta.icon || "🧰";
    $("tool-mark").style.setProperty("--tint", tint);
    var crumb = $("crumb-tool");
    if (crumb) crumb.textContent = meta.name;
    $("tool-tags").innerHTML =
      '<span class="tag accent">WEB 工具</span>' +
      '<span class="tag">同标签页运行</span>' +
      '<span class="tag">无状态 · 可重复运行</span>';
    $("status-tool").textContent = "启动器 Web 工具 · " + (meta.subtitle || meta.id);
    $("status-tool").title = meta.path || "";
    renderFields();
  }

  function bind() {
    $("tool-form").addEventListener("submit", submitRun);
    // 条件字段联动：下拉框等控件变化后重新计算字段的显示 / 隐藏
    $("fields").addEventListener("change", applyConditions);
    $("btn-reset").addEventListener("click", resetFields);
    $("btn-cancel").addEventListener("click", cancelRun);
    $("btn-copy").addEventListener("click", copyResult);
    // 运行中离开页面时给出确认提示
    window.addEventListener("beforeunload", function (ev) {
      if (!running) return;
      ev.preventDefault();
      ev.returnValue = "";
      return "";
    });
  }

  function boot() {
    var parts = location.pathname.split("/").filter(Boolean);
    toolId = parts.length >= 2 && parts[0] === "t" ? decodeURIComponent(parts[1]) : "";
    bind();
    if (!toolId) {
      $("tool-desc").textContent = "地址里缺少工具 ID，请从工具箱重新打开。";
      return;
    }
    fetch("/api/webtools/" + encodeURIComponent(toolId))
      .then(function (resp) { return resp.json(); })
      .then(function (data) {
        if (!data.ok) throw new Error(data.error || "加载失败");
        meta = data.tool;
        applyMeta();
      })
      .catch(function (err) {
        var msg = err && err.message ? err.message : "无法加载工具信息";
        $("tool-desc").textContent = "加载失败：" + msg + "。请返回工具箱重试。";
        toast(msg, "err");
        return;
      });
    // 记录一次使用（用于工具箱卡片排序）
    postJson("/api/webtools/" + encodeURIComponent(toolId) + "/visit", {})
      .then(function (data) {
        if (data && data.usage) {
          var chip = $("click-chip");
          chip.hidden = false;
          chip.innerHTML = "已使用 <b>" + data.usage + "</b> 次";
        }
      })
      .catch(function () { /* 忽略 */ });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();