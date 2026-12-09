"use strict";

/* ============================================================
   漫转写实 · 网页控制台
   ============================================================ */

const $ = (id) => document.getElementById(id);

// 用于确认浏览器实际加载到的是哪一版前端（排查缓存问题）
const A2R_BUILD = "2026-12-06-retry-3";
console.info(`[漫转写实] 前端已加载 ${A2R_BUILD} · 图片自动重试已启用`);

const state = {
  config: null,
  settings: null,
  localClient: true,
  viewer: { root: "", job: "", manual: false, detected: "", extras: [] },
  jobs: [],
  pairState: null,
  pairs: null,
  pairsJob: null,
  pairsAt: 0,
  viewing: null,
  lastPairKey: "",
  follow: true,
  autoResumeBusy: false,
  phase: "idle",
  prevPhase: "idle",
  lastStatus: null,
  logSeq: 0,
  serverEpoch: null,
  semiToken: null,
  suppressSemiToken: null,
  semiPrevFocus: null,
  dirTarget: null,
  modalPath: "",
  dirOpen: false,
  saveTimer: null,
  folderTimer: null,
  pollBusy: false,
  failures: 0,
  connected: true,
  immersive: false,
  sidebarOpen: false,
  drawerOpen: false,
  lightboxOpen: false,
  lightboxPrevFocus: null,
  startPending: false,
  navLast: 0,
  genAvg: null,
  genElapsedBase: null,
  genTickBase: 0,
};

const PHASE_LABEL = {
  idle: "空闲",
  running: "处理中",
  paused: "已暂停",
  waiting: "等待确认",
  stopping: "正在停止",
};

const ACTIVE_PHASES = new Set(["running", "paused", "waiting", "stopping"]);

/* ---------------- 基础工具 ---------------- */

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function fmtClock(d = new Date()) {
  const p = (x) => String(x).padStart(2, "0");
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

function fmtTime(ts, withDate = false) {
  if (!ts) return "—";
  const d = new Date(Number(ts) * 1000);
  if (Number.isNaN(d.getTime())) return "—";
  const p = (x) => String(x).padStart(2, "0");
  const now = new Date();
  const sameDay = d.toDateString() === now.toDateString();
  const hm = `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  if (!withDate && sameDay) return hm;
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${hm}`;
}

function fmtDur(ms) {
  if (!Number.isFinite(ms) || ms < 0) return "";
  const s = Math.floor(ms / 1000);
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  const r = s % 60;
  if (m < 60) return `${m}:${String(r).padStart(2, "0")}`;
  const h = Math.floor(m / 60);
  return `${h}:${String(m % 60).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
}

function imgURL(job, side, name, mtime) {
  return "/api/image?job=" + encodeURIComponent(job || "")
    + "&side=" + encodeURIComponent(side)
    + "&name=" + encodeURIComponent(name || "")
    + "&t=" + Math.round(Number(mtime) || 0);
}

function inputImgURL(name, mtime) {
  return "/api/input-image?name=" + encodeURIComponent(name || "")
    + "&t=" + Math.round(Number(mtime) || 0);
}

/* ---------------- 图片加载与自动重试 ---------------- */

const IMG_RETRY_DELAYS = [800, 1800, 4000, 8000];
// 图片请求可能挂起而不触发 error（例如文件还在写入/连接卡住），超时按失败处理
const IMG_LOAD_TIMEOUT = 12000;

/**
 * 加载图片，失败后按退避间隔自动重试。
 * opts: { onLoad, onRetry(attempt, max), onFail }
 */
function loadImage(img, url, opts = {}) {
  if (!img || !url) return;
  img._load = { url, opts };
  // 开始加载不同的地址后，之前那张图的"已加载"标记立即失效，
  // 避免加载失败恢复时误以为旧图就是当前地址而跳过重载
  if (img._loadBase && img._loadBase !== url) img._loadedBase = "";
  img._loadBase = url;
  const token = (img._loadToken || 0) + 1;
  img._loadToken = token;
  clearTimeout(img._retryTimer);
  img._retryTimer = null;
  clearTimeout(img._loadTimer);
  img._loadTimer = null;
  img._loadFirstAt = performance.now();
  let attempt = 0;
  let failHandled = false; // 同一次请求的 error 与超时只处理一次
  const stale = () => img._loadToken !== token;

  const clearLoadTimer = () => {
    clearTimeout(img._loadTimer);
    img._loadTimer = null;
  };

  const failed = () => {
    if (stale() || failHandled) return;
    failHandled = true;
    clearLoadTimer();
    if (attempt < IMG_RETRY_DELAYS.length) {
      const delay = IMG_RETRY_DELAYS[attempt];
      attempt += 1;
      clearTimeout(img._retryTimer);
      img._retryTimer = setTimeout(assign, delay);
      if (opts.onRetry) opts.onRetry(attempt, IMG_RETRY_DELAYS.length);
    } else {
      img.dataset.loadFailed = "1";
      console.warn(`[图片重试] ${img.id || img.alt || "image"} 多次重试仍失败，等待自动刷新`, url);
      if (opts.onFail) opts.onFail();
    }
  };

  const assign = () => {
    if (stale()) return;
    failHandled = false;
    img.dataset.loadFailed = "0";
    if (attempt === 0) {
      img.src = url;
    } else {
      const sep = url.includes("?") ? "&" : "?";
      img.src = `${url}${sep}retry=${attempt}&_=${Date.now()}`;
      console.info(
        `[图片重试] ${img.id || img.alt || "image"} 第 ${attempt}/${IMG_RETRY_DELAYS.length} 次`,
        img.src,
      );
    }
    img._wantedSrc = img.src;
    img._loadStartedAt = performance.now();
    clearLoadTimer();
    img._loadTimer = setTimeout(failed, IMG_LOAD_TIMEOUT);
  };

  img.onload = () => {
    if (stale()) return;
    failHandled = false;
    clearTimeout(img._retryTimer);
    img._retryTimer = null;
    clearLoadTimer();
    img._loadStartedAt = 0;
    img._loadFirstAt = 0;
    img._loadedSrc = img.src;
    img._wantedSrc = img.src;
    img._loadedBase = url;
    delete img.dataset.loadFailed;
    if (opts.onLoad) opts.onLoad();
  };

  img.onerror = failed;
  assign();
}

/** 取消某张图片的待定重试，避免切换图片后旧请求回写状态 */
function cancelImageLoad(img) {
  if (!img) return;
  img._loadToken = (img._loadToken || 0) + 1;
  clearTimeout(img._retryTimer);
  img._retryTimer = null;
  clearTimeout(img._loadTimer);
  img._loadTimer = null;
  img._loadStartedAt = 0;
  img._loadFirstAt = 0;
  img._wantedSrc = "";
  img._loadedSrc = "";
  img._loadBase = "";
  img._loadedBase = "";
  img.onload = null;
  img.onerror = null;
  img._load = null;
  delete img.dataset.loadFailed;
}

function retryImage(img) {
  if (!img || !img._load) return false;
  loadImage(img, img._load.url, img._load.opts);
  return true;
}

/** 连接恢复或服务重启后，只重试当前处于失败状态的图片 */
function retryFailedImages(ids) {
  for (const id of ids) {
    const img = $(id);
    if (img && img.dataset.loadFailed === "1") retryImage(img);
  }
}

async function getJSON(url, timeout = 12000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  try {
    const r = await fetch(url, { cache: "no-store", signal: controller.signal });
    if (!r.ok) throw new Error("HTTP " + r.status);
    return await r.json();
  } finally {
    clearTimeout(timer);
  }
}

async function postJSON(url, data, timeout = 20000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  try {
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data || {}),
      cache: "no-store",
      signal: controller.signal,
    });
    if (!r.ok) throw new Error("HTTP " + r.status);
    return await r.json();
  } finally {
    clearTimeout(timer);
  }
}

function toast(text, kind = "info", ms = 4200) {
  const box = $("toasts");
  while (box.children.length >= 4) box.removeChild(box.firstChild);
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = text;
  box.appendChild(el);
  requestAnimationFrame(() => el.classList.add("show"));
  setTimeout(() => {
    el.classList.remove("show");
    setTimeout(() => el.remove(), 260);
  }, ms);
}

function setSaveState(text, isError = false) {
  const el = $("save-state");
  el.textContent = text;
  el.classList.toggle("error", isError);
}

function isEditable(el) {
  if (!el) return false;
  const tag = el.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT"
    || el.isContentEditable;
}

/* ---------------- 启动 ---------------- */

async function boot() {
  initImageZoom();
  initLightbox();
  bindEvents();
  initGroupDrawers();
  initPrivacyCover();
  syncSidebarInert();
  setDrawerInert(true);
  initLogEmpty();
  pollComfy();
  setInterval(pollComfy, 15000);
  setInterval(tickElapsed, 500);
  setInterval(updateGenProgress, 200);
  setInterval(autoFollowOutput, 12000);
  setInterval(recoverStalledPreview, 5000);
  pollStatus();
  pollPairs();

  try {
    const cfg = await getJSON("/api/config");
    applyConfig(cfg);
    toast("参数已加载，可以开始处理", "ok", 2600);
  } catch (e) {
    setNet(false);
    toast("无法读取配置，请确认服务端仍在运行", "err", 8000);
    setTimeout(async () => {
      try {
        const cfg = await getJSON("/api/config");
        applyConfig(cfg);
        setNet(true);
      } catch (_) { /* 保持重试由状态轮询负责 */ }
    }, 4000);
  }
}

function applyConfig(cfg) {
  state.config = cfg;
  state.localClient = cfg.local_client !== false;
  state.viewer = cfg.viewer || { root: "", job: "", manual: false, detected: "", extras: [] };
  if (!Array.isArray(state.viewer.extras)) state.viewer.extras = [];
  state.serverEpoch = cfg.server_epoch;

  // 远程省流模式：隐藏历史目录与对比组入口，只保留控制台与实时预览
  document.body.classList.toggle("remote-mode", !state.localClient);
  const remoteTag = $("remote-tag");
  if (remoteTag) remoteTag.classList.toggle("hidden", state.localClient);
  if (!state.localClient) {
    state.follow = true;
    state.viewer.manual = false;
    state.viewer.extras = [];
  }

  // 处理模式
  const modeSel = $("mode");
  modeSel.innerHTML = "";
  for (const m of cfg.modes || []) {
    const o = document.createElement("option");
    o.value = m;
    o.textContent = m;
    modeSel.appendChild(o);
  }

  // 工作流
  const wfSel = $("workflow");
  wfSel.innerHTML = "";
  for (const wf of cfg.workflows || []) {
    const o = document.createElement("option");
    o.value = wf.name;
    o.textContent = wf.name;
    wfSel.appendChild(o);
  }

  applySettingsToUI(cfg.settings);
  state.settings = { ...cfg.settings };
  applyWorkflowUI({ preferSaved: true });
  renderPresets("main");
  if (state.semiToken) renderPresets("semi");

  updateBrowseUI();
  if (state.localClient) {
    loadJobs(state.viewer.job || "", { quiet: true });
  } else {
    // 远程模式跳过历史目录扫描，只轮询当前输出的实时预览
    refreshPairState(true);
  }
  refreshInputCount();
  initLogEmpty();
  setSaveState(`已载入上次参数 · ${fmtClock(new Date())}`);
  if (cfg.settings && cfg.settings.start_index > 0 && cfg.settings.resume_file) {
    toast(`已恢复断点：索引 ${cfg.settings.start_index}`, "info", 4000);
  }
}

function applySettingsToUI(s) {
  if (!s) return;
  $("in-folder").value = s.input_folder || "";
  $("out-folder").value = s.output_folder || "";
  $("comfy-input-folder").value = s.comfy_input_folder || "";
  $("control-pool-folder").value = s.control_pool_folder || "";
  $("chk-control-pool").checked = s.control_pool_enabled !== false;
  $("prompt").value = s.prompt || "";
  setSelectValue($("mode"), s.process_mode);
  // 工作流文件被删掉后服务端不再下发该选项，不要把失效的工作流名加回下拉框
  const wfSel = $("workflow");
  if ([...wfSel.options].some((o) => o.value === s.workflow)) {
    setSelectValue(wfSel, s.workflow);
  } else if (wfSel.options.length) {
    wfSel.value = wfSel.options[0].value;
  }
  $("steps").value = s.steps != null ? s.steps : 9;
  $("resize").value = s.resize_longest_edge != null ? s.resize_longest_edge : 2048;
  $("resolution").value = s.resolution != null ? s.resolution : 1536;
  $("chk-shuffle").checked = !!s.shuffle_order;
  $("start-index").value = s.start_index != null ? s.start_index : 0;
  $("rail-mode-label").textContent = s.process_mode || "全自动模式";
}

function setSelectValue(sel, value) {
  if (value == null) return;
  if (![...sel.options].some((o) => o.value === value)) {
    const o = document.createElement("option");
    o.value = value;
    o.textContent = value;
    sel.appendChild(o);
  }
  sel.value = value;
}

function applyWorkflowUI({ preferSaved = false } = {}) {
  if (!state.config) return;
  const wf = currentWorkflow();
  $("row-lora").classList.toggle("hidden", !wf || !wf.has_lora);
  $("row-steps").classList.toggle("hidden", !wf || !wf.has_steps);
  $("row-checkpoint").classList.toggle("hidden", !wf || !wf.has_checkpoint);
  $("row-resolution").classList.toggle("hidden", !wf || !wf.has_resolution);
  if (wf) {
    $("steps-hint").textContent = wf.steps_node
      ? `整数 · 节点 ${wf.steps_node}` : "";
    $("resolution-hint").textContent = wf.has_resolution
      ? "输入分辨率 · 0 = 原始尺寸 · 默认 1536" : "";
  }

  let changed = false;
  if (wf && wf.has_lora) {
    const files = state.config.loras[wf.name] || [];
    const warning = state.config.lora_warnings[wf.name] || "";
    const saved = preferSaved
      ? (state.settings && state.settings.lora) || $("lora").value || ""
      : $("lora").value;
    const picked = chooseModel(files, saved, wf.lora_default || "", warning);
    changed = fillSelect($("lora"), files, picked, warning);
    $("lora-warning").textContent = warning
      || (files.length ? "" : "未找到 LoRA 模型，请检查模型目录");
    $("lora-warning").classList.toggle("hidden", !$("lora-warning").textContent);
  } else {
    $("lora-warning").textContent = "";
  }

  if (wf && wf.has_checkpoint) {
    const files = state.config.checkpoints || [];
    const warning = state.config.checkpoint_warning || "";
    const saved = preferSaved
      ? (state.settings && state.settings.checkpoint) || $("checkpoint").value || ""
      : $("checkpoint").value;
    const fallback = state.config.checkpoint_default || "";
    const picked = chooseModel(files, saved, fallback, warning);
    changed = fillSelect($("checkpoint"), files, picked, warning) || changed;
    $("checkpoint-warning").textContent = warning
      || (files.length ? "" : "未找到 Checkpoint 模型");
    $("checkpoint-warning").classList.toggle("hidden", !$("checkpoint-warning").textContent);
  } else {
    $("checkpoint-warning").textContent = "";
  }
  return changed;
}

function currentWorkflow() {
  if (!state.config) return null;
  const name = $("workflow").value;
  return (state.config.workflows || []).find((w) => w.name === name) || null;
}

function chooseModel(files, saved, fallback, warning) {
  if (saved && files.includes(saved)) return saved;
  if (warning && saved) return saved; // 模型目录暂时不可用时保留已保存的选择
  if (fallback && files.includes(fallback)) return fallback;
  return files[0] || saved || "";
}

/** 填充下拉框，返回选中值是否发生变化 */
function fillSelect(sel, items, picked, warning) {
  const before = sel.value;
  const values = Array.isArray(items) ? [...items] : [];
  let target = picked || "";
  if (target && !values.includes(target)) values.unshift(target);
  if (!values.length) {
    sel.innerHTML = "";
    const o = document.createElement("option");
    o.value = "";
    o.textContent = warning ? "（模型目录不可用）" : "（无可用模型）";
    sel.appendChild(o);
    sel.value = "";
    return before !== "";
  }
  sel.innerHTML = "";
  for (const v of values) {
    const o = document.createElement("option");
    o.value = v;
    o.textContent = v;
    sel.appendChild(o);
  }
  if (!values.includes(target)) target = values[0];
  sel.value = target;
  return before !== sel.value;
}

/* ---------------- 参数收集与保存 ---------------- */

function collectSettings() {
  return {
    input_folder: $("in-folder").value.trim(),
    output_folder: $("out-folder").value.trim(),
    comfy_input_folder: $("comfy-input-folder").value.trim(),
    control_pool_folder: $("control-pool-folder").value.trim(),
    control_pool_enabled: $("chk-control-pool").checked,
    prompt: $("prompt").value,
    workflow: $("workflow").value,
    lora: $("lora").value || "",
    checkpoint: $("checkpoint").value || "",
    steps: Math.round(clampNumber(parseFloat($("steps").value), 1, 200, 9)),
    resize_longest_edge: Math.round(clampNumber(parseFloat($("resize").value), 256, 8192, 2048)),
    resolution: Math.round(clampNumber(parseFloat($("resolution").value), 0, 4096, 1536)),
    shuffle_order: $("chk-shuffle").checked,
    process_mode: $("mode").value || "全自动模式",
    start_index: Math.max(0, Math.floor(clampNumber(parseFloat($("start-index").value), 0, 999999, 0))),
  };
}

function clampNumber(v, min, max, fallback) {
  if (!Number.isFinite(v)) return fallback;
  return Math.min(max, Math.max(min, v));
}

function saveSoon() {
  clearTimeout(state.saveTimer);
  state.saveTimer = setTimeout(saveSettings, 500);
}

async function saveSettings() {
  state.saveTimer = null;
  if (!state.config) return;
  const s = collectSettings();
  state.settings = { ...(state.settings || {}), ...s };
  setSaveState("保存中…");
  try {
    const d = await postJSON("/api/batch-settings", s);
    if (!d.ok) {
      setSaveState("保存失败", true);
      toast(d.error || "保存参数失败", "err");
      return;
    }
    mergeServerMeta(d.settings);
    setSaveState(`已保存 ${fmtClock(new Date())}`);
  } catch (e) {
    setSaveState("保存失败（连接中断）", true);
  }
}

function mergeServerMeta(settings) {
  if (!settings || !state.settings) return;
  state.settings.input_count = settings.input_count;
  state.settings.start_max = settings.start_max;
  state.settings.resume_file = settings.resume_file;
  state.settings.last_run = settings.last_run;
  state.settings.updated = settings.updated;
  updateFolderHints();
}

async function onShuffleChanged() {
  // 立即保存（跳过防抖），后端据此重排执行顺序和对比图顺序
  clearTimeout(state.saveTimer);
  state.saveTimer = null;
  await saveSettings();
  // 切换顺序后服务端会按断点文件重定位起始索引，这里同步回界面
  try {
    const r = await getJSON("/api/batch-settings", 6000);
    if (r.ok) {
      if (document.activeElement !== $("start-index")) {
        $("start-index").value = r.settings.start_index;
      }
      mergeServerMeta(r.settings);
      if (state.settings) {
        state.settings.start_index = r.settings.start_index;
        state.settings.shuffle_order = r.settings.shuffle_order;
      }
    }
  } catch (e) { /* 同步失败不影响继续使用 */ }
  updateFolderHints();
  toast($("chk-shuffle").checked
    ? "已启用固定乱序执行" : "已恢复按文件名顺序", "ok", 2600);
  await refreshPairState(true);
  const pairs = await ensurePairs(true);
  if (state.drawerOpen) renderPairList(pairs);
  updateNavFromCache();
}

function updateFolderHints() {
  const s = state.settings || {};
  const count = s.input_count;
  const folder = $("in-folder").value.trim();
  const hint = $("in-count");
  if (!folder) {
    hint.textContent = "—";
    hint.classList.remove("warn");
  } else if (count == null) {
    hint.textContent = "正在统计图片…";
    hint.classList.remove("warn");
  } else if (count < 0) {
    hint.textContent = "目录不存在或无法读取";
    hint.classList.add("warn");
  } else if (count === 0) {
    hint.textContent = "目录中没有支持的图片（.jpg/.jpeg/.png/.webp）";
    hint.classList.add("warn");
  } else {
    hint.textContent = `共 ${count} 张图片 · 索引 0–${count - 1}`;
    hint.classList.remove("warn");
  }

  const startEl = $("start-hint");
  if (count > 0) {
    const idx = Number($("start-index").value) || 0;
    const valid = idx >= 0 && idx < count;
    const resume = (valid && idx > 0 && s.resume_file)
      ? ` · 断点 ${s.resume_file}` : "";
    startEl.textContent = `${valid ? `将处理第 ${idx + 1} 张` : "索引超出范围"}${resume}`;
    startEl.classList.toggle("warn", !valid);
  } else {
    startEl.textContent = "0 = 从第一张开始";
    startEl.classList.remove("warn");
  }
  $("start-index").max = count > 0 ? String(count - 1) : "";
}

/** 扫描输出文件夹，自动填入第一个尚未生成的图片索引 */
async function autoResumeIndex() {
  if (state.autoResumeBusy) return;
  const input = $("in-folder").value.trim();
  const output = $("out-folder").value.trim();
  if (!input) return toast("请先选择输入文件夹", "warn");
  if (!output) return toast("请先选择输出文件夹", "warn");

  state.autoResumeBusy = true;
  const btn = $("btn-auto-resume");
  const oldText = btn.textContent;
  btn.disabled = true;
  btn.textContent = "扫描中…";
  try {
    const d = await postJSON("/api/resume-index", {
      input_folder: input,
      output_folder: output,
      shuffle_order: $("chk-shuffle").checked,
    }, 120000);
    if (!d.ok) return toast(d.error || "扫描失败", "err", 6000);
    if (d.all_done) {
      toast(`输出文件夹里 ${d.total} 张已全部生成，无需续跑`, "info", 6000);
      return;
    }
    $("start-index").value = d.index;
    if (!state.settings) state.settings = {};
    state.settings.start_index = d.index;
    if (d.settings) mergeServerMeta(d.settings);
    updateFolderHints();
    toast(`已完成 ${d.processed}/${d.total} 张，已填入第 ${d.index + 1} 张`
      + `（索引 ${d.index}）`, "ok", 6000);
  } catch (e) {
    toast("扫描失败（连接中断）", "err", 6000);
  } finally {
    state.autoResumeBusy = false;
    btn.textContent = oldText;
    btn.disabled = false;
  }
}

async function refreshInputCount() {
  const folder = $("in-folder").value.trim();
  if (!folder) {

    if (state.settings) {
      state.settings.input_count = 0;
      state.settings.start_max = 0;
      state.settings.resume_file = "";
    }
    updateFolderHints();
    return;
  }
  try {
    const d = await getJSON("/api/input-list?folder=" + encodeURIComponent(folder), 8000);
    if ($("in-folder").value.trim() !== folder) return; // 用户已换成另一个目录
    if (!state.settings) state.settings = {};
    if (d.ok) {
      state.settings.input_count = d.count;
      state.settings.start_max = Math.max(0, d.count - 1);
    } else {
      state.settings.input_count = -1;
    }
    updateFolderHints();
  } catch (e) {
    /* 保持原提示，等保存响应再更新 */
  }
}

/* ---------------- 运行控制 ---------------- */

async function startRun() {
  if (state.startPending) return;
  if (state.phase !== "idle") return;
  const s = collectSettings();
  if (!s.input_folder) return toast("请先选择输入文件夹", "err");
  if (!s.output_folder) return toast("请先选择输出文件夹", "err");

  state.startPending = true;
  $("btn-start").disabled = true;
  $("btn-start").textContent = "正在启动…";
  try {
    const d = await postJSON("/api/run/start", { settings: s });
    if (!d.ok) {
      toast(d.error || "启动失败", "err", 6500);
      return;
    }
    state.follow = true;
    $("chk-follow").checked = true;
    state.lastPairKey = "";
    state.semiToken = null;
    toast("已开始处理", "ok");
    if (!state.viewer.manual && s.output_folder) {
      setViewerRoot(s.output_folder, s.output_folder, false);
      persistViewer();
      loadJobs(s.output_folder, { quiet: true });
    }
    await syncAfterRunStart();
    pollComfy();
    pollStatusNow();
  } catch (e) {
    toast("启动请求失败，请检查服务端连接", "err", 6000);
  } finally {
    state.startPending = false;
    if (!state.lastStatus || state.lastStatus.phase === "idle") {
      $("btn-start").disabled = false;
      $("btn-start").textContent = "▶ 开始处理";
    }
  }
}

async function syncAfterRunStart() {
  try {
    const d = await getJSON("/api/batch-settings", 6000);
    if (d.ok && state.settings) {
      state.settings.start_index = d.settings.start_index;
      mergeServerMeta(d.settings);
    }
  } catch (e) { /* ignore */ }
}

async function pauseRun() {
  try {
    const d = await postJSON("/api/run/pause", {});
    if (!d.ok) return toast(d.error || "暂停失败", "err");
  } catch (e) {
    toast("暂停请求失败", "err");
  }
  pollStatusNow();
}

async function resumeRun() {
  try {
    const d = await postJSON("/api/run/resume", {});
    if (!d.ok) return toast(d.error || "继续失败", "err");
  } catch (e) {
    toast("继续请求失败", "err");
  }
  pollStatusNow();
}

async function stopRun() {
  if (!window.confirm("确定停止处理吗？\n当前图片会中断，断点会保留，下次可从同一张继续。")) {
    return;
  }
  try {
    const d = await postJSON("/api/run/stop", {});
    if (!d.ok) return toast(d.error || "停止失败", "err");
    toast("正在停止，请稍候…", "warn");
  } catch (e) {
    toast("停止请求失败", "err");
  }
  pollStatusNow();
}

/* ---------------- 状态轮询 ---------------- */

function pollStatusNow() {
  setTimeout(pollStatus, 0);
}

async function pollStatus() {
  if (state.pollBusy) {
    setTimeout(pollStatus, 700);
    return;
  }
  state.pollBusy = true;
  let delay = 1000;
  try {
    let d = await getJSON(`/api/status?since=${state.logSeq}`, 12000);
    if (state.serverEpoch != null && d.server_epoch !== state.serverEpoch) {
      // 服务端重启：日志序号和运行状态都从零开始
      state.serverEpoch = d.server_epoch;
      state.logSeq = 0;
      clearLogDisplay();
      d = await getJSON("/api/status?since=0", 12000);
      // 重启期间加载失败的图片不会自己恢复，这里统一重试并刷新预览
      retryFailedImages(["img-input", "img-output", "semi-img-in",
                         "semi-img-out", "semi-next-img", "lightbox-img"]);
      refreshPairState(true);
    } else if (state.serverEpoch == null) {
      state.serverEpoch = d.server_epoch;
    }
    state.failures = 0;
    setNet(true);
    handleStatus(d);
  } catch (e) {
    state.failures += 1;
    setNet(false);
    delay = 2000;
    if (state.failures === 2) {
      toast("与服务器断开连接，正在自动重试…", "err", 6000);
    }
  } finally {
    state.pollBusy = false;
    setTimeout(pollStatus, document.hidden ? 2600 : delay);
  }
}

function handleStatus(d) {
  const prev = state.prevPhase;
  state.lastStatus = d;
  state.phase = d.phase;
  state.prevPhase = d.phase;

  appendLogs(d.logs || []);
  state.logSeq = Number(d.last_seq) || state.logSeq;

  updatePhaseUI(d);
  updateRunCard(d);
  updateDock(d);
  syncControls(d);
  syncGenProgress(d);

  // 运行结束的瞬间：同步断点参数 + 刷新预览
  if (ACTIVE_PHASES.has(prev) && d.phase === "idle") {
    onRunFinished(d);
  }

  if (d.waiting_semi && d.semi) {
    if (state.semiToken === d.semi.token) {
      // 已经打开，保留用户正在编辑的提示词
    } else if (state.suppressSemiToken === d.semi.token) {
      // 本次决定已提交，等后台把 waiting_semi 清掉，避免弹窗重开
    } else {
      openSemi(d);
    }
  } else if (!d.waiting_semi) {
    state.suppressSemiToken = null;
    if (state.semiToken) closeSemi();
  }
}

async function onRunFinished(d) {
  try {
    const r = await getJSON("/api/batch-settings", 6000);
    if (r.ok) {
      if (document.activeElement !== $("start-index")) {
        $("start-index").value = r.settings.start_index;
      }
      mergeServerMeta(r.settings);
      if (state.settings) state.settings.start_index = r.settings.start_index;
      updateFolderHints();
    }
  } catch (e) { /* ignore */ }

  if (d.completed) {
    toast(`处理完成：${d.last_summary || ""}`, "ok", 7000);
  } else if (d.total > 0) {
    toast(`已停止：${d.last_summary || ""}`, "warn", 7000);
  }
  setSaveState(`已更新 ${fmtClock(new Date())}`);

  // 有失败时自动展开日志分组，方便直接看到原因
  if ((Number(d.fail) || 0) > 0) {
    setGroupCollapsed("log", false);
    const box = $("log-box");
    requestAnimationFrame(() => { box.scrollTop = box.scrollHeight; });
  }
  if (state.follow) {
    state.lastPairKey = "";
    refreshPairState(true);
    ensurePairs(true);
  }
}

function updatePhaseUI(d) {
  const phase = d.phase || "idle";
  const pill = $("phase-pill");
  pill.className = `phase-pill ${phase}`;
  $("phase-text").textContent = PHASE_LABEL[phase] || "空闲";
  document.body.dataset.phase = phase;
  const cmp = $("compare");
  cmp.classList.toggle("running", phase === "running");
  cmp.classList.toggle("waiting", phase === "waiting");
  cmp.classList.toggle("stopping", phase === "stopping");
}

/** 空闲且本次服务进程没有运行记录时，用持久化的上次进度填充卡片 */
function idleHistory(d) {
  if ((d.phase || "idle") !== "idle" || Number(d.total)) return null;
  const s = state.settings || {};
  const lr = s.last_run;
  if (lr && typeof lr === "object" && Number(lr.total) > 0) {
    const total = Math.max(0, Math.floor(Number(lr.total) || 0));
    const done = lr.completed
      ? total
      : Math.max(0, Math.min(total, Math.floor(Number(lr.resumed_at) || 0)));
    return {
      total, done, completed: !!lr.completed, fromLastRun: true,
      success: Math.max(0, Number(lr.success) || 0),
      fail: Math.max(0, Number(lr.fail) || 0),
      finishedAt: Number(lr.finished_at) || 0,
    };
  }
  // 旧状态文件没有 last_run 时，退回用断点索引估算
  const total = Math.max(0, Math.floor(Number(s.input_count) || 0));
  if (!total) return null;
  let start = Number($("start-index").value);
  if (!Number.isFinite(start)) start = Number(s.start_index) || 0;
  start = Math.max(0, Math.min(total, Math.floor(start) || 0));
  return {
    total, done: start, completed: false, fromLastRun: false,
    success: 0, fail: 0, finishedAt: 0,
  };
}

function updateRunCard(d) {
  const phase = d.phase || "idle";
  const total = Number(d.total) || 0;
  const index = Number(d.index) || 0;
  // 本次服务进程还没跑过任务时，用持久化的上次运行摘要填充进度
  const hist = total ? null : idleHistory(d);

  $("rail-phase-text").textContent = PHASE_LABEL[phase] || "空闲";
  $("rail-phase-text").className = phase;

  $("run-stats").textContent = total
    ? `成功 ${d.success} · 失败 ${d.fail}`
    : (hist && hist.fromLastRun
      ? `上次 成功 ${hist.success} · 失败 ${hist.fail}`
      : "—");

  const bar = $("rail-progress");
  if (phase === "waiting" || phase === "paused") bar.className = "progress " + phase;
  else if (phase === "stopping") bar.className = "progress stopping";
  else if (phase === "running") bar.className = "progress running";
  else if (phase === "idle" && d.completed) {
    bar.className = (Number(d.fail) || 0) > 0
      ? "progress warn-done"
      : "progress completed";
  } else if (phase === "idle" && hist) {
    bar.className = hist.completed ? "progress completed" : "progress";
  } else bar.className = "progress";

  const pct = total
    ? Math.min(100, Math.max(0, Number(d.progress) || 0))
    : (hist && hist.total ? Math.min(100, hist.done / hist.total * 100) : 0);
  $("rail-progress-fill").style.width = pct + "%";

  let text = "准备就绪";
  if (total) {
    if (phase === "running") {
      text = `${Math.min(index + 1, total)}/${total} · ${d.current_file || ""}`;
    } else if (phase === "waiting") {
      text = `等待确认 · ${Math.min(index + 1, total)}/${total}`;
    } else if (phase === "paused") {
      text = `已暂停 · ${Math.min(index + 1, total)}/${total}`;
    } else if (phase === "stopping") {
      text = "正在停止…";
    } else {
      text = d.last_summary || (d.completed ? "全部完成" : "准备就绪");
    }
  } else if (hist) {
    text = hist.completed
      ? `上次完成：共 ${hist.total} 张`
      : `上次进度 ${hist.done}/${hist.total} · 下次从第 ${hist.done + 1} 张继续`;
  }
  $("rail-progress-text").textContent = text;
  $("rail-progress-text").title = (hist && hist.finishedAt)
    ? `${text} · ${fmtTime(hist.finishedAt)}`
    : text;
  updateElapsed(d);

  const startBtn = $("btn-start");
  if (state.startPending) {
    startBtn.textContent = "正在启动…";
  } else if (phase === "idle") {
    startBtn.textContent = "▶ 开始处理";
  } else if (phase === "waiting") {
    startBtn.textContent = "等待确认…";
  } else if (phase === "stopping") {
    startBtn.textContent = "正在停止…";
  } else {
    startBtn.textContent = "● 处理中";
  }
}

function updateElapsed(d = state.lastStatus) {
  const el = $("rail-elapsed");
  if (!d || !d.running) {
    el.textContent = "";
    return;
  }
  const now = Date.now() / 1000;
  const parts = [];
  if (d.current_started) parts.push(`本张 ${fmtDur((now - d.current_started) * 1000)}`);
  if (d.started_at) parts.push(`总计 ${fmtDur((now - d.started_at) * 1000)}`);
  el.textContent = parts.join(" · ");
}

function tickElapsed() {
  updateElapsed(state.lastStatus);
}

function syncGenProgress(d) {
  state.genAvg = Number(d.avg_seconds) > 0 ? Number(d.avg_seconds) : null;
  if (d.current_elapsed != null && Number.isFinite(Number(d.current_elapsed))) {
    state.genElapsedBase = Math.max(0, Number(d.current_elapsed));
    state.genTickBase = performance.now();
  } else {
    state.genElapsedBase = null;
  }
  updateGenProgress();
}

/** 生成进度线：按本次平均生成时间预测当前这张的完成进度 */
function updateGenProgress() {
  const bar = $("gen-progress");
  const fill = $("gen-progress-fill");
  const label = $("gen-progress-label");
  if (!bar || !fill) return;

  const active = state.genElapsedBase != null;
  bar.classList.toggle("hidden", !active);
  if (!active) {
    bar.classList.remove("indeterminate", "overtime");
    fill.style.width = "0%";
    if (label) label.textContent = "";
    return;
  }

  const elapsed = state.genElapsedBase
    + (performance.now() - state.genTickBase) / 1000;
  const avg = state.genAvg;
  if (!avg || avg <= 0) {
    // 本次还没有完成任何一张，先显示流动的等待线
    bar.classList.add("indeterminate");
    bar.classList.remove("overtime");
    fill.style.width = "";
    if (label) label.textContent = "";
    return;
  }

  bar.classList.remove("indeterminate");
  const ratio = Math.max(0, Math.min(1, elapsed / avg));
  fill.style.width = (ratio * 100).toFixed(2) + "%";
  const overtime = elapsed > avg;
  bar.classList.toggle("overtime", overtime);
  if (label) {
    label.textContent = overtime
      ? "即将完成…"
      : `≈ ${Math.max(1, Math.ceil(avg - elapsed))}s`;
  }
}

function updateDock(d) {
  const phase = d.phase || "idle";
  $("dock-phase-text").textContent = PHASE_LABEL[phase] || "空闲";
  const total = Number(d.total) || 0;
  const hist = total ? null : idleHistory(d);
  let text = "准备就绪";
  if (total) {
    if (phase === "idle") text = d.last_summary || (d.completed ? "全部完成" : "准备就绪");
    else if (phase === "waiting") text = `待确认 · ${Math.min(d.index + 1, total)}/${total}`;
    else if (phase === "paused") text = `已暂停 · ${Math.min(d.index + 1, total)}/${total}`;
    else if (phase === "stopping") text = "正在停止…";
    else text = `${Math.min(d.index + 1, total)}/${total} · ${d.current_file || ""}`;
  } else if (hist) {
    text = hist.completed
      ? `上次完成 · ${hist.total} 张`
      : `上次进度 ${hist.done}/${hist.total}`;
  }
  $("dock-stats").textContent = text;
  const pct = total
    ? Math.min(100, Math.max(0, Number(d.progress) || 0))
    : (hist && hist.total ? Math.min(100, hist.done / hist.total * 100) : 0);
  $("dock-fill").style.width = pct + "%";

  const btn = $("dock-action");
  if (phase === "running") { btn.textContent = "暂停"; btn.disabled = false; }
  else if (phase === "paused") { btn.textContent = "继续"; btn.disabled = false; }
  else if (phase === "waiting") { btn.textContent = "待确认"; btn.disabled = true; }
  else if (phase === "stopping") { btn.textContent = "停止中"; btn.disabled = true; }
  else { btn.textContent = "开始"; btn.disabled = false; }
}

function syncControls(d) {
  const locked = d.running;
  for (const id of ["in-folder", "out-folder", "comfy-input-folder",
    "control-pool-folder", "mode", "workflow", "start-index", "chk-shuffle",
    "chk-control-pool"]) {
    $(id).disabled = locked;
  }
  document.querySelectorAll('[data-browse="input"],[data-browse="output"],[data-browse="comfy-input"],[data-browse="control-pool"]').forEach((b) => {
    b.disabled = locked;
  });
  $("btn-auto-resume").disabled = locked || !!state.autoResumeBusy;
  $("btn-reload").disabled = locked;
  $("btn-start").disabled = locked || state.startPending;
  $("btn-pause").disabled = !locked || d.paused || d.waiting_semi || d.stopping;
  $("btn-resume").disabled = !locked || !d.paused || d.stopping;
  $("btn-stop").disabled = !locked || d.stopping;
  $("rail-mode-label").textContent = $("mode").value || "全自动模式";
}

function setNet(ok) {
  const was = state.connected;
  if (state.connected === ok && $("net-banner").classList.contains("hidden") === ok) return;
  state.connected = ok;
  $("server-dot").className = "dot " + (ok ? "online" : "offline");
  $("server-pill").className = "server-pill " + (ok ? "" : "offline");
  $("server-text").textContent = ok ? "已连接" : "连接中断";
  $("net-banner").classList.toggle("hidden", ok);
  if (ok && !was) {
    // 服务恢复后刷新当前预览并重试失败图片，避免停留在失败占位直到手动刷新
    refreshPairState(true);
    retryFailedImages(["semi-img-in", "semi-img-out",
                       "semi-next-img", "lightbox-img"]);
  }
}

async function pollComfy() {
  try {
    const d = await getJSON("/api/comfy-status", 8000);
    $("comfy-dot").className = "dot " + (d.ok ? "online" : "offline");
    $("comfy-text").textContent = (d.ok ? "ComfyUI 在线 · " : "ComfyUI 离线 · ")
      + (d.address || "");
    $("comfy-line").title = d.error || "";
  } catch (e) {
    $("comfy-dot").className = "dot offline";
    $("comfy-text").textContent = "ComfyUI 状态未知";
  }
}

/* ---------------- 日志 ---------------- */

function initLogEmpty() {
  const lines = $("log-lines");
  if (lines.children.length === 0) {
    const empty = document.createElement("div");
    empty.className = "log-empty";
    empty.id = "log-empty";
    empty.textContent = "暂无日志。开始处理后，每张图片的进度与结果会显示在这里。";
    lines.appendChild(empty);
  }
}

function appendLogs(lines) {
  if (!lines || !lines.length) return;
  const box = $("log-box");
  const list = $("log-lines");
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 30;
  const empty = $("log-empty");
  if (empty) empty.remove();
  for (const line of lines) {
    const row = document.createElement("div");
    row.className = "log-line " + (line.kind || "info");
    const time = document.createElement("span");
    time.className = "log-time";
    time.textContent = fmtTime(line.t);
    const text = document.createElement("span");
    text.className = "log-text";
    text.textContent = line.text;
    row.append(time, text);
    list.appendChild(row);
  }
  while (list.children.length > 800) list.removeChild(list.firstChild);
  if (atBottom) box.scrollTop = box.scrollHeight;
}

function clearLogDisplay() {
  $("log-lines").innerHTML = "";
  initLogEmpty();
}

/* ---------------- 对比组浏览 ---------------- */

async function pollPairs() {
  await refreshPairState(false);
  setTimeout(pollPairs, document.hidden ? 4200 : 1600);
}

async function refreshPairState(force = false) {
  // 本机未选择目录时无需轮询；远程模式由服务端定位当前输出目录
  if (!state.viewer.job && state.localClient) {
    updateStageInfo(null);
    if (!state.viewing) renderEmpty("选择输出文件夹后，这里会自动显示对比图");
    updateNavButtons([], -1);
    return;
  }
  const jobNow = state.viewer.job;
  // 非跟随时告诉服务端当前看的是哪一对，拿回它的最新状态
  const viewName = (!state.follow && state.viewing) ? state.viewing.name : "";
  try {
    const d = await getJSON(
      `/api/state?root=${encodeURIComponent(state.viewer.root)}`
      + `&job=${encodeURIComponent(state.viewer.job)}`
      + (viewName ? `&view=${encodeURIComponent(viewName)}` : ""), 12000);
    if (jobNow !== state.viewer.job) return; // 期间切换了任务文件夹
    // 远程模式服务端只返回当前输出目录的最新一张，这里同步目录用于拼图片 URL
    if (!state.localClient) {
      state.viewer.job = d.job || "";
      state.viewer.root = d.root || state.viewer.job;
    }
    state.pairState = d;
    updateStageInfo(d);
    if (state.follow) {
      const latest = d.latest;
      if (!latest) {
        renderEmpty();
        state.lastPairKey = "";
      } else {
        const key = `${latest.name}@${Math.round(latest.max_mtime || 0)}`;
        if (force || key !== state.lastPairKey) {
          state.lastPairKey = key;
          cachePairRecord(latest);
          renderPair(latest, { flash: !force });
          updateNavFromCache();
        }
      }
    } else if (state.viewing && d.view_pair
               && state.viewing.name === viewName) {
      // 停在还没生成 target 的那一对等待时，生成完成后原地刷新
      const vp = d.view_pair;
      if (force || pairStateKey(vp) !== pairStateKey(state.viewing)) {
        cachePairRecord(vp);
        renderPair(vp, { flash: true });
      }
    }
  } catch (e) {
    updateStageInfo(null);
  }
}

/* ---------------- 预览卡住自动恢复 ---------------- */

function previewStalled() {
  const now = performance.now();
  return ["img-input", "img-output"].some((id) => {
    const img = $(id);
    if (!img) return false;
    if (img.dataset.loadFailed === "1") return true;
    const first = Number(img._loadFirstAt || 0);
    // 目标图一直没加载成功（哪怕旧的图还在、naturalWidth 不为 0），
    // 超过 20 秒也视为卡住，避免浏览器挂起却不触发 error
    return !!(img._wantedSrc && img._loadedSrc !== img._wantedSrc
      && first && now - first > 20000);
  });
}

let previewRecoveryTimer = null;
let previewRecoveryAt = 0;
let previewRecoveryBusy = false;

/** 自动执行与「刷新对比组」按钮相同的刷新；10 秒内最多触发一次 */
async function runPreviewRecovery() {
  if (previewRecoveryBusy) return;
  previewRecoveryBusy = true;
  previewRecoveryAt = Date.now();
  console.warn("[预览恢复] 预览图加载异常，自动执行刷新对比组");
  try {
    await refreshPairState(true);
  } catch (e) {
    /* 保持安静，下一轮看门狗会继续尝试 */
  } finally {
    previewRecoveryBusy = false;
  }
}

function schedulePreviewRecovery(delay = 1200) {
  if (previewRecoveryTimer || previewRecoveryBusy) return;
  const wait = Math.max(delay, 10000 - (Date.now() - previewRecoveryAt));
  previewRecoveryTimer = setTimeout(() => {
    previewRecoveryTimer = null;
    runPreviewRecovery();
  }, wait);
}

/** 主预览重试失败或请求长时间挂起时，自动执行刷新对比组 */
function recoverStalledPreview() {
  if (document.hidden) return;
  if (!state.viewer.job && state.localClient) return;
  if (!previewStalled()) return;
  schedulePreviewRecovery(0);
}

/** 判断一对记录是否有可见变化（target 从无到有，或图片被重新生成） */
function pairStateKey(p) {
  return [
    p.name,
    p.has_control ? 1 : 0,
    p.has_target ? 1 : 0,
    p.control_from_input ? 1 : 0,
    p.control_name || "",
    p.target_name || "",
    Math.round((p.control_mtime || 0) * 1000),
    Math.round((p.target_mtime || 0) * 1000),
  ].join("|");
}

/** 把最新记录同步进缓存的对比组列表，避免马上翻页又显示旧状态 */
function cachePairRecord(pair) {
  if (!state.pairs || state.pairsJob !== state.viewer.job) return;
  const i = state.pairs.findIndex((p) => p.name === pair.name);
  if (i >= 0) state.pairs[i] = pair;
  // 顺序也可能变了，下次翻页时重新拉一遍完整列表
  state.pairsAt = 0;
}

function updateStageInfo(d) {
  const job = state.viewer.job;
  const local = state.localClient;
  let text = local ? "未选择对比图目录" : "远程访问 · 等待处理输出…";
  let count = 0;
  if (job && d) {
    if (!d.exists) {
      text = local ? "任务文件夹不存在或已被删除" : "远程访问 · 尚未找到输出目录";
    } else if (!d.count) {
      text = local ? "共 0 组对比图 · 等待处理输出…" : "远程访问 · 等待处理输出…";
    } else {
      count = d.count;
      if (local) {
        text = `共 ${d.count} 组 · 最新 ${d.latest ? d.latest.name : "—"}`
          + ` · 更新于 ${d.latest ? fmtTime(d.latest.max_mtime) : "—"}`;
      } else {
        text = `实时预览 · ${d.latest ? d.latest.name : "—"}`
          + ` · 更新于 ${d.latest ? fmtTime(d.latest.max_mtime) : "—"}`;
      }
    }
  } else if (job) {
    text = local ? "正在读取对比图…" : "远程访问 · 正在读取实时预览…";
  }
  $("stage-info").textContent = text;
  $("stage-info").title = text;
  $("pair-badge").textContent = String(count);

  const now = new Date();
  $("status-bar").textContent = !local
    ? "远程省流模式：仅保留控制台与实时预览，历史记录和对比组浏览已关闭"
    : (job
      ? `${text} · 扫描 ${fmtClock(now)} · ↑↓ 切换 · Tab 沉浸/全屏 · 双击图片全屏`
      : "先在左侧选择输出文件夹，或指定一个包含 control/ 与 target/ 的目录");
}

function renderPair(pair, { flash = true } = {}) {
  resetImageZooms();
  state.viewing = pair;
  renderSide("input", "control", pair);
  renderSide("output", "target", pair);
  $("meta-input").textContent = pair.name + (pair.control_mtime ? " · " + fmtTime(pair.control_mtime) : "");
  $("meta-output").textContent = pair.name + (pair.target_mtime ? " · " + fmtTime(pair.target_mtime) : "");
  updateNavFromCache();
  if (flash) flashCompare();
}

function renderSide(id, side, pair) {
  const img = $("img-" + id);
  const ph = $("ph-" + id);
  const has = pair["has_" + side];
  if (has) {
    ph.classList.add("hidden");
    img.classList.remove("hidden");
    // 还没生成的图没有 control 副本，左侧直接用输入文件夹里的原图
    const url = (side === "control" && pair.control_from_input)
      ? inputImgURL(pair.control_name, pair.control_mtime)
      : imgURL(state.viewer.job, side, pair[side + "_name"], pair[side + "_mtime"]);
    // 自动刷新重绘同一对图时，已经成功加载且地址没变的一侧保持原样，
    // 不再重新请求，避免图片闪一下或者被重试请求"顶掉"
    if (img._loadedBase === url && img.naturalWidth > 0) {
      ph.classList.add("hidden");
      img.classList.remove("hidden");
      return;
    }
    loadImage(img, url, {
      onLoad: () => {
        img.classList.remove("hidden");
        ph.classList.add("hidden");
      },
      onRetry: (n, max) => {
        img.classList.add("hidden");
        ph.textContent = `图片加载失败，正在自动重试…（${n}/${max}）`;
        ph.classList.remove("hidden");
        // 同时自动执行「刷新对比组」，不必等到重试全部用完
        schedulePreviewRecovery();
      },
      onFail: () => {
        img.classList.add("hidden");
        ph.textContent = "图片加载失败，正在自动恢复…";
        ph.classList.remove("hidden");
        schedulePreviewRecovery();
      },
    });
  } else {
    cancelImageLoad(img);
    img.classList.add("hidden");
    img.removeAttribute("src");
    ph.textContent = side === "control" ? "原图缺失"
      : (pair.control_from_input ? "尚未生成" : "生成图缺失");
    ph.classList.remove("hidden");
  }
}

function renderEmpty(msg) {
  resetImageZooms();
  state.viewing = null;
  for (const id of ["input", "output"]) {
    const img = $("img-" + id);
    cancelImageLoad(img);
    img.classList.add("hidden");
    img.removeAttribute("src");
    const ph = $("ph-" + id);
    ph.textContent = msg || "等待处理…暂无图片";
    ph.classList.remove("hidden");
  }
  $("meta-input").textContent = "—";
  $("meta-output").textContent = "—";
  updateNavButtons([], -1);
}

function flashCompare() {
  const cmp = $("compare");
  cmp.classList.remove("flash");
  void cmp.offsetWidth;
  cmp.classList.add("flash");
  setTimeout(() => cmp.classList.remove("flash"), 1100);
}

async function ensurePairs(force = false) {
  if (!state.localClient) return []; // 远程省流模式不拉取整个对比组列表
  if (!state.viewer.job) return [];
  const now = Date.now();
  if (!force && state.pairs && state.pairsJob === state.viewer.job && now - state.pairsAt < 2500) {
    return state.pairs;
  }
  const jobNow = state.viewer.job;
  try {
    const d = await getJSON("/api/pairs?job=" + encodeURIComponent(state.viewer.job));
    if (jobNow !== state.viewer.job) return state.pairs || [];
    state.pairs = d.pairs || [];
    state.pairsJob = state.viewer.job;
    state.pairsAt = now;
    $("drawer-count").textContent = String(state.pairs.length);
    return state.pairs;
  } catch (e) {
    return state.pairs || [];
  }
}

/** 与原查看器一样：未手动指定目录时，定期跟随输出文件夹 */
async function autoFollowOutput() {
  if (!state.localClient) return; // 远程模式由 /api/state 自动定位输出目录
  if (state.viewer.manual || state.phase !== "idle") return;
  try {
    const d = await getJSON("/api/autodetect", 6000);
    if (!d.ok || !d.root) return;
    if (d.root === state.viewer.root) return;
    setViewerRoot(d.root, d.job || d.root, false);
    await loadJobs(d.job || d.root, { quiet: true });
  } catch (e) { /* 服务暂不可用，静默重试 */ }
}

function updateNavButtons(pairs, idx) {
  const has = Array.isArray(pairs) && pairs.length > 0;
  $("btn-prev").disabled = !has || idx <= 0;
  $("edge-prev").disabled = !has || idx <= 0;
  $("btn-next").disabled = !has || idx >= pairs.length - 1;
  $("edge-next").disabled = !has || idx >= pairs.length - 1;
}

function updateNavFromCache() {
  if (!state.pairs || state.pairsJob !== state.viewer.job) return;
  if (!state.viewing) {
    updateNavButtons(state.pairs, -1);
    return;
  }
  const idx = state.pairs.findIndex((p) => p.name === state.viewing.name);
  updateNavButtons(state.pairs, idx);
}

async function navigate(offset) {
  if (!state.localClient) return; // 远程模式不支持逐对浏览
  if (!state.viewer.job) return toast("请先选择对比图目录", "err");
  // 优先用短缓存，键盘连续切换时不必每次都重新扫描整个目录
  const pairs = await ensurePairs(false);
  if (!pairs.length) {
    updateNavButtons([], -1);
    return toast("暂无可浏览的对比图", "warn");
  }
  let idx = state.viewing
    ? pairs.findIndex((p) => p.name === state.viewing.name)
    : -1;
  if (idx < 0) idx = 0;
  idx = Math.max(0, Math.min(pairs.length - 1, idx + offset));
  renderPair(pairs[idx]);
  updateNavButtons(pairs, idx);
  setFollow(false);
}

function setFollow(on) {
  state.follow = !!on;
  $("chk-follow").checked = state.follow;
}

function initFitMode() {
  let saved = null;
  try { saved = localStorage.getItem("a2r_fit_mode"); } catch (e) { /* ignore */ }
  setFitMode(saved === "cover" ? "cover" : "contain", false);
  // 只绑定工具栏的适应/铺满按钮：#compare 容器本身也有 data-fit 属性，
  // 用裸 [data-fit] 会把点击图片也当成切换布局
  document.querySelectorAll(".fit-switch [data-fit]").forEach((btn) => {
    btn.addEventListener("click", () => setFitMode(btn.dataset.fit));
  });
}

function setFitMode(mode, persist = true) {
  const fit = mode === "cover" ? "cover" : "contain";
  // 布局真正切换时才还原缩放，重复点击当前模式不影响放大状态
  if ($("compare").dataset.fit !== fit) resetImageZooms();
  $("compare").dataset.fit = fit;
  document.querySelectorAll(".fit-switch [data-fit]").forEach((btn) => {
    const active = btn.dataset.fit === fit;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", active ? "true" : "false");
  });
  if (persist) {
    try { localStorage.setItem("a2r_fit_mode", fit); } catch (e) { /* ignore */ }
  }
}

/* ---------------- 对比组抽屉 ---------------- */

function setDrawerInert(inert) {
  const drawer = $("drawer");
  drawer.inert = !!inert;
  if (inert) drawer.setAttribute("aria-hidden", "true");
  else drawer.removeAttribute("aria-hidden");
}

async function openDrawer() {
  if (!state.localClient) return; // 远程模式不提供对比组列表
  closeSidebar({ keepScrim: true });
  state.drawerOpen = true;
  $("drawer").classList.add("open");
  setDrawerInert(false);
  updateScrim();
  $("pair-list").innerHTML = '<div class="drawer-empty">加载中…</div>';
  const pairs = await ensurePairs(true);
  renderPairList(pairs);
  // 列表现在是"旧→新"，当前查看的一对可能靠近末尾，打开时滚到可见位置
  const active = $("pair-list").querySelector(".pair-item.active");
  if (active) active.scrollIntoView({ block: "center" });
  setTimeout(() => $("pair-search").focus(), 240);
}

function closeDrawer() {
  state.drawerOpen = false;
  $("drawer").classList.remove("open");
  setDrawerInert(true);
  updateScrim();
}

function renderPairList(pairs) {
  const box = $("pair-list");
  const q = $("pair-search").value.trim().toLowerCase();
  const filtered = (pairs || []).filter((p) => !q || p.name.toLowerCase().includes(q));
  $("drawer-count").textContent = q
    ? `${filtered.length}/${(pairs || []).length}`
    : String((pairs || []).length);
  if (!filtered.length) {
    box.innerHTML = `<div class="drawer-empty">${q ? "没有匹配的文件名" : "暂无对比图"}</div>`;
    return;
  }
  const frag = document.createDocumentFragment();
  for (const p of filtered) {
    const item = document.createElement("button");
    item.type = "button";
    item.className = "pair-item" + (state.viewing && state.viewing.name === p.name ? " active" : "");
    const inSrc = p.control_from_input
      ? inputImgURL(p.control_name, p.control_mtime)
      : imgURL(state.viewer.job, "control", p.control_name, p.control_mtime);
    const inThumb = p.has_control
      ? `<span class="thumb in"><img loading="lazy" decoding="async" src="${inSrc}" alt=""></span>`
      : '<span class="thumb missing">缺</span>';
    const outThumb = p.has_target
      ? `<span class="thumb out"><img loading="lazy" decoding="async" src="${imgURL(state.viewer.job, "target", p.target_name, p.target_mtime)}" alt=""></span>`
      : '<span class="thumb missing">缺</span>';
    const chipC = p.has_control ? '<span class="chip ok">原✓</span>' : '<span class="chip miss">原缺</span>';
    const chipT = p.has_target
      ? '<span class="chip ok">生✓</span>'
      : `<span class="chip miss">${p.control_from_input ? "未生成" : "生缺"}</span>`;
    item.innerHTML = `
      <span class="pair-thumbs">${inThumb}${outThumb}</span>
      <span class="pair-info">
        <span class="pair-name" title="${esc(p.name)}">${esc(p.name)}</span>
        <span class="pair-time">${fmtTime(p.max_mtime, true)}</span>
        <span class="chips">${chipC}${chipT}</span>
      </span>`;
    item.addEventListener("click", () => {
      renderPair(p);
      setFollow(false);
      closeDrawer();
    });
    frag.appendChild(item);
  }
  box.innerHTML = "";
  box.appendChild(frag);
}

/* ---------------- 浏览目录 / 任务文件夹 ---------------- */

function setViewerRoot(root, job, manual) {
  state.viewer.root = root || "";
  state.viewer.job = job || "";
  state.viewer.manual = !!manual;
  state.pairs = null;
  state.pairsJob = null;
  state.viewing = null;
  state.lastPairKey = "";
  updateBrowseUI();
}

function normPath(p) {
  return String(p || "").trim().replace(/[\\/]+$/, "").toLowerCase();
}

function isExtraJob(job) {
  const key = normPath(job);
  if (!key) return false;
  return (state.viewer.extras || []).some((e) => normPath(e) === key);
}

function updateExtraControls() {
  const btn = $("btn-remove-extra");
  if (btn) btn.disabled = !isExtraJob(state.viewer.job);
}

function updateBrowseUI() {
  $("browse-root").textContent = state.viewer.root || "—";
  $("browse-root").title = state.viewer.root || "";
  const tag = $("browse-mode");
  const extra = isExtraJob(state.viewer.job);
  tag.textContent = extra ? "临时目录"
    : (state.viewer.manual ? "手动目录" : "自动跟随");
  tag.classList.toggle("manual", extra || !!state.viewer.manual);
  $("btn-browse-output").disabled = !$("out-folder").value.trim();
  updateExtraControls();
}

async function persistViewer() {
  if (!state.localClient) return; // 远程模式不写入共享的对比浏览设置
  try {
    await postJSON("/api/save", {
      root: state.viewer.root,
      job: state.viewer.job,
      manual: state.viewer.manual,
      extras: state.viewer.extras || [],
    }, 8000);
  } catch (e) { /* 浏览状态不是关键数据 */ }
}

async function loadJobs(prefer, { quiet = false } = {}) {
  if (!state.localClient) return; // 远程模式不扫描历史任务目录
  const root = state.viewer.root;
  let jobs = [];
  if (root) {
    try {
      const d = await getJSON("/api/jobs?root=" + encodeURIComponent(root));
      jobs = d.jobs || [];
    } catch (e) {
      if (!quiet) toast("读取任务文件夹失败", "err");
      return;
    }
  }
  state.jobs = jobs;

  // 根目录扫描出的任务 + 手动临时加入的目录，合并成一个下拉列表
  const combined = jobs.slice();
  for (const extra of state.viewer.extras || []) {
    if (!combined.some((j) => normPath(j) === normPath(extra))) {
      combined.push(extra);
    }
  }

  const sel = $("sel-job");
  sel.innerHTML = "";
  if (!combined.length) {
    const o = document.createElement("option");
    o.value = "";
    o.textContent = root ? "（未找到任务文件夹）" : "（未选择目录）";
    sel.appendChild(o);
    state.viewer.job = "";
    updateStageInfo(null);
    renderEmpty(root ? "该目录下还没有 control/ 或 target/ 文件夹"
      : "选择输出文件夹后，这里会自动显示对比图");
    updateBrowseUI();
    return;
  }

  for (const j of combined) {
    const o = document.createElement("option");
    o.value = j;
    const name = j.split(/[\\/]/).filter(Boolean).pop() || j;
    if (j === root) o.textContent = "（根目录本身）";
    else if (isExtraJob(j)) o.textContent = name + "（临时）";
    else o.textContent = name;
    o.title = j;
    sel.appendChild(o);
  }

  let pick = combined[0];
  if (prefer) {
    const hit = combined.find((j) => normPath(j) === normPath(prefer));
    if (hit) pick = hit;
  }
  sel.value = pick;
  state.viewer.job = pick;
  updateBrowseUI();
  state.pairs = null;
  state.pairsJob = null;
  state.viewing = null;
  state.lastPairKey = "";
  await refreshPairState(true);
  await ensurePairs(true);
  updateNavFromCache();
}

async function addExtraJob(path) {
  const p = (path || "").trim();
  if (!p) return;
  // 只接受本身含 control/ 或 target/ 的文件夹（检查失败时照常加入）
  let isJob = true;
  try {
    const d = await getJSON("/api/jobs?root=" + encodeURIComponent(p), 20000);
    if (d && d.ok) isJob = !!d.is_job;
  } catch (e) { /* 检查失败也照常加入 */ }
  if (!isJob) {
    toast("该文件夹下没有 control/ 或 target/ 子目录，未加入列表", "warn", 6500);
    return;
  }
  const extras = state.viewer.extras || (state.viewer.extras = []);
  if (!extras.some((e) => normPath(e) === normPath(p))) {
    extras.push(p);
    if (extras.length > 30) extras.splice(0, extras.length - 30);
  }
  await persistViewer();
  await loadJobs(p, { quiet: true });
  toast("已临时加入对比目录列表", "ok", 2600);
}

async function removeCurrentExtra() {
  const job = state.viewer.job;
  if (!isExtraJob(job)) return;
  const key = normPath(job);
  state.viewer.extras = (state.viewer.extras || []).filter(
    (e) => normPath(e) !== key);
  await persistViewer();
  await loadJobs(state.viewer.root, { quiet: true });
  toast("已从列表移除临时目录", "ok", 2400);
}

/* ---------------- 目录选择弹窗 ---------------- */

function openDirModal(target) {
  state.dirTarget = target;
  state.dirOpen = true;
  const titles = {
    input: "选择输入文件夹",
    output: "选择输出文件夹",
    "comfy-input": "选择 ComfyUI input 文件夹",
    "control-pool": "选择统一原图库",
    browse: "选择对比图根目录",
    "browse-extra": "选择要临时加入的对比目录",
  };
  $("dir-modal-title").textContent = titles[target] || "选择文件夹";
  const current = target === "input" ? $("in-folder").value.trim()
    : target === "output" ? $("out-folder").value.trim()
      : target === "comfy-input" ? $("comfy-input-folder").value.trim()
        : target === "control-pool" ? $("control-pool-folder").value.trim()
          : target === "browse-extra" ? (state.viewer.job || state.viewer.root)
            : state.viewer.root;
  state.modalPath = current || "";
  $("dir-path").value = state.modalPath;
  $("dir-modal").classList.remove("hidden");
  updateScrim();
  loadDirs();
}

function closeDirModal() {
  state.dirOpen = false;
  state.dirTarget = null;
  $("dir-modal").classList.add("hidden");
  updateScrim();
}

async function loadDirs() {
  const list = $("dir-list");
  list.innerHTML = '<div class="dir-empty">加载中…</div>';
  try {
    const d = await getJSON("/api/dirs?path=" + encodeURIComponent(state.modalPath || ""));
    if (!d.ok) {
      // 保留输入框里的原始路径，方便直接修改重试
      list.innerHTML = `<div class="dir-empty">${esc(d.error || "目录不存在")}</div>`;
      $("btn-dir-parent").disabled = !parentPath(state.modalPath);
      $("btn-dir-choose").disabled = true;
      return;
    }
    state.modalPath = d.path || "";
    $("dir-path").value = state.modalPath;
    $("btn-dir-choose").disabled = !state.modalPath;
    $("btn-dir-parent").disabled = !d.parent;
    list.innerHTML = "";
    if (!d.entries.length) {
      list.innerHTML = '<div class="dir-empty">（空文件夹）</div>';
      return;
    }
    for (const entry of d.entries) {
      const item = document.createElement("div");
      item.className = "dir-item" + (d.drive ? " drive" : "");
      item.textContent = d.drive ? entry : "📁 " + entry;
      item.addEventListener("click", () => {
        state.modalPath = d.drive ? entry : joinPath(state.modalPath, entry);
        loadDirs();
      });
      list.appendChild(item);
    }
  } catch (e) {
    list.innerHTML = '<div class="dir-empty">读取目录失败</div>';
  }
}

function dirJump() {
  const p = $("dir-path").value.trim();
  if (!p) return;
  state.modalPath = p;
  loadDirs();
}

/** 请求服务端弹出系统文件夹选择窗口；path 为空字符串表示用户取消 */
async function requestNativeFolder(initial) {
  return await postJSON("/api/pick-folder", { path: initial || "" }, 600000);
}

async function pickNativeInModal() {
  const btn = $("btn-dir-native");
  const target = state.dirTarget;
  if (btn.disabled) return;
  btn.disabled = true;
  try {
    const d = await requestNativeFolder(state.modalPath || "");
    if (!d.ok) return toast(d.error || "系统选择失败", "warn", 6500);
    if (!d.path) return; // 用户取消
    if (!state.dirOpen || state.dirTarget !== target) return;
    state.modalPath = d.path;
    chooseDir();
  } catch (e) {
    toast("系统文件夹选择失败", "err", 6000);
  } finally {
    btn.disabled = false;
  }
}

/** 「＋ 添加目录」：直接弹系统窗口选文件夹，失败时退回内置浏览器 */
async function pickExtraFolder() {
  const btn = $("btn-add-extra");
  if (btn.disabled) return;
  btn.disabled = true;
  toast("请在弹出的系统窗口中选择文件夹…", "info", 3200);
  try {
    const d = await requestNativeFolder(state.viewer.job || state.viewer.root || "");
    if (!d.ok) {
      toast(d.error || "无法打开系统文件夹选择窗口", "warn", 6500);
      openDirModal("browse-extra");
      return;
    }
    if (!d.path) return; // 用户取消
    await addExtraJob(d.path);
  } catch (e) {
    toast("系统文件夹选择失败，改用内置目录浏览器", "err", 6000);
    openDirModal("browse-extra");
  } finally {
    btn.disabled = false;
  }
}

function joinPath(a, b) {
  if (!a) return b;
  return a.replace(/[\\/]+$/, "") + "\\" + b;
}

function parentPath(p) {
  p = (p || "").replace(/[\\/]+$/, "");
  if (!p) return "";
  if (/^[A-Za-z]:$/.test(p)) return "";
  const i = Math.max(p.lastIndexOf("\\"), p.lastIndexOf("/"));
  return i < 0 ? "" : p.slice(0, i);
}

function chooseDir() {
  if (!state.modalPath) return;
  const path = state.modalPath;
  const target = state.dirTarget;
  closeDirModal();
  if (target === "input") {
    $("in-folder").value = path;
    refreshInputCount();
    saveSoon();
  } else if (target === "output") {
    $("out-folder").value = path;
    onOutputCommitted();
  } else if (target === "comfy-input") {
    $("comfy-input-folder").value = path;
    saveSoon();
  } else if (target === "control-pool") {
    $("control-pool-folder").value = path;
    saveSoon();
  } else if (target === "browse") {
    setViewerRoot(path, path, true);
    persistViewer();
    loadJobs(path);
  } else if (target === "browse-extra") {
    addExtraJob(path);
  }
}

function onOutputCommitted() {
  saveSoon();
  updateBrowseUI();
  const out = $("out-folder").value.trim();
  if (!out) return;
  if (!state.viewer.manual) {
    setViewerRoot(out, out, false);
    persistViewer();
    loadJobs(out, { quiet: true });
  }
}

/* ---------------- 提示词预设 ---------------- */

function renderPresets(target) {
  const box = $(target === "semi" ? "semi-presets" : "presets");
  const presets = (state.config && state.config.presets) || [];
  box.innerHTML = "";
  if (!presets.length) {
    box.innerHTML = '<span class="empty">暂无预设，输入提示词后点「存为预设」</span>';
    return;
  }
  for (const p of presets) {
    const chip = document.createElement("span");
    chip.className = "preset";
    chip.title = p;
    const label = document.createElement("button");
    label.type = "button";
    label.className = "preset-label";
    label.textContent = p;
    label.addEventListener("click", () => {
      if (target === "semi") {
        $("semi-prompt").value = p;
      } else {
        $("prompt").value = p;
        saveSoon();
      }
    });
    const del = document.createElement("button");
    del.type = "button";
    del.className = "preset-del";
    del.textContent = "×";
    del.title = "删除此预设";
    del.setAttribute("aria-label", `删除预设 ${p}`);
    del.addEventListener("click", (e) => {
      e.stopPropagation();
      deletePreset(p);
    });
    chip.append(label, del);
    box.appendChild(chip);
  }
}

async function addPreset(source) {
  const text = (source === "semi" ? $("semi-prompt").value : $("prompt").value).trim();
  if (!text) return toast("提示词为空，无法保存为预设", "warn");
  if ((state.config.presets || []).includes(text)) {
    return toast("这条预设已存在", "warn");
  }
  try {
    const d = await postJSON("/api/presets", { action: "add", text });
    if (!d.ok) return toast(d.error || "保存预设失败", "err");
    state.config.presets = d.presets;
    renderPresets("main");
    if (state.semiToken) renderPresets("semi");
    toast("已保存为预设", "ok", 2200);
  } catch (e) {
    toast("保存预设失败", "err");
  }
}

async function deletePreset(text) {
  if (!window.confirm(`删除预设「${text}」？`)) return;
  try {
    const d = await postJSON("/api/presets", { action: "delete", text });
    if (!d.ok) return toast(d.error || "删除失败", "err");
    state.config.presets = d.presets;
    renderPresets("main");
    if (state.semiToken) renderPresets("semi");
  } catch (e) {
    toast("删除预设失败", "err");
  }
}

/* ---------------- 半自动确认 ---------------- */

function openSemi(d) {
  const semi = d.semi;
  closeDrawer();
  closeSidebar();
  state.semiToken = semi.token;
  state.semiPrevFocus = document.activeElement;

  const completed = Math.min(Number(semi.next_index) || 0, Number(semi.total) || 0);
  const total = Number(semi.total) || 0;
  $("semi-title").textContent = completed >= total
    ? "全部图片已完成"
    : `第 ${completed}/${total} 张已完成`;
  const currentName = (semi.last_result && semi.last_result.input_name)
    || (d.last_result && d.last_result.input_name) || "";
  $("semi-subtitle").textContent = currentName
    ? `本次完成：${currentName} · 提示词修改会用于重新生成或后续图片`
    : "检查本次结果，决定下一步；提示词修改会用于重新生成或后续图片";
  $("semi-stats").textContent = `成功 ${d.success} · 失败 ${d.fail}`;

  $("semi-prompt").value = semi.prompt || "";
  renderPresets("semi");

  const result = semi.last_result || d.last_result;
  const outputFolder = d.output_folder
    || (state.settings && state.settings.output_folder) || "";
  const empty = $("semi-result-empty");
  const figIn = $("semi-fig-in");
  const figOut = $("semi-fig-out");
  const imgIn = $("semi-img-in");
  const imgOut = $("semi-img-out");
  if (result && result.ok && result.output_name) {
    figIn.classList.remove("hidden");
    figOut.classList.remove("hidden");
    empty.classList.add("hidden");
    if (result.control_name) {
      $("semi-cap-in").textContent = `原图 · ${result.control_name}`;
      figIn.classList.remove("hidden");
      loadImage(imgIn, imgURL(outputFolder, "control", result.control_name, result.control_mtime), {
        onLoad: () => figIn.classList.remove("hidden"),
        onFail: () => figIn.classList.add("hidden"),
      });
    } else {
      cancelImageLoad(imgIn);
      imgIn.removeAttribute("src");
      figIn.classList.add("hidden");
    }
    $("semi-cap-out").textContent = `生成图 · ${result.output_name}`;
    figOut.classList.remove("hidden");
    loadImage(imgOut, imgURL(outputFolder, "target", result.output_name, result.output_mtime), {
      onLoad: () => figOut.classList.remove("hidden"),
      onFail: () => figOut.classList.add("hidden"),
    });
  } else {
    cancelImageLoad(imgIn);
    cancelImageLoad(imgOut);
    imgIn.removeAttribute("src");
    imgOut.removeAttribute("src");
    figIn.classList.add("hidden");
    figOut.classList.add("hidden");
    empty.classList.remove("hidden");
    empty.textContent = result
      ? `本次生成失败：${result.message || "未知错误"}`
      : "本次没有生成结果";
  }

  const nextFile = semi.next_file || "";
  const nextImg = $("semi-next-img");
  if (nextFile) {
    $("semi-next-name").textContent = nextFile;
    $("semi-next-after").textContent = semi.after_file
      ? `之后：${semi.after_file}`
      : "这是最后一张";
    nextImg.classList.remove("hidden");
    $("semi-next-empty").classList.add("hidden");
    loadImage(nextImg, inputImgURL(nextFile, semi.next_mtime), {
      onLoad: () => {
        nextImg.classList.remove("hidden");
        $("semi-next-empty").classList.add("hidden");
      },
      onRetry: (n, max) => {
        nextImg.classList.add("hidden");
        const emptyBox = $("semi-next-empty");
        emptyBox.textContent = `预览加载失败，正在自动重试…（${n}/${max}）`;
        emptyBox.classList.remove("hidden");
      },
      onFail: () => {
        nextImg.classList.add("hidden");
        const emptyBox = $("semi-next-empty");
        emptyBox.textContent = "预览加载失败，请稍后重试";
        emptyBox.classList.remove("hidden");
      },
    });
  } else {
    cancelImageLoad(nextImg);
    nextImg.removeAttribute("src");
    nextImg.classList.add("hidden");
    $("semi-next-empty").textContent = "没有更多图片";
    $("semi-next-empty").classList.remove("hidden");
    $("semi-next-name").textContent = "—";
    $("semi-next-after").textContent = "没有更多待处理的图片";
  }

  $("btn-semi-next").textContent = completed >= total
    ? "✓ 完成并结束"
    : "✓ 满意，下一张";
  setSemiButtonsDisabled(false);

  $("semi-modal").classList.remove("hidden");
  updateScrim();
  setTimeout(() => $("semi-card").focus(), 40);
}

function closeSemi() {
  state.semiToken = null;
  $("semi-modal").classList.add("hidden");
  updateScrim();
  if (state.semiPrevFocus && document.contains(state.semiPrevFocus)) {
    try { state.semiPrevFocus.focus(); } catch (e) { /* ignore */ }
  }
  state.semiPrevFocus = null;
}

function setSemiButtonsDisabled(disabled) {
  for (const id of ["btn-semi-retry", "btn-semi-next", "btn-semi-stop"]) {
    $(id).disabled = disabled;
  }
}

async function semiDecide(action) {
  if (!state.semiToken) return;
  const prompt = $("semi-prompt").value;
  setSemiButtonsDisabled(true);
  try {
    const d = await postJSON("/api/semi", { action, prompt });
    if (!d.ok) {
      setSemiButtonsDisabled(false);
      return toast(d.error || "提交失败", "err");
    }
    // 防止轮询在后台清掉 waiting 之前把弹窗重新打开
    state.suppressSemiToken = state.semiToken;
    // 与原逻辑一致：对话框里的提示词会写回主界面
    $("prompt").value = prompt;
    if (state.settings) state.settings.prompt = prompt;
    closeSemi();
    if (action === "retry") toast("正在重新生成当前图片…", "warn");
    else if (action === "next") toast("继续下一张", "ok", 2000);
    else toast("正在停止…", "warn");
    pollStatusNow();
  } catch (e) {
    setSemiButtonsDisabled(false);
    toast("提交失败，请检查服务端连接", "err");
  }
}

/* ---------------- 侧栏 / 抽屉 / 遮罩 / 沉浸 ---------------- */

function isNarrow() {
  return window.matchMedia("(max-width: 1180px)").matches;
}

/** 移动端收起的侧栏不应进入焦点/读屏顺序 */
function syncSidebarInert() {
  const sidebar = $("sidebar");
  const hidden = isNarrow() && !sidebar.classList.contains("open")
    && !document.body.classList.contains("immersive");
  sidebar.inert = hidden;
  if (hidden) sidebar.setAttribute("aria-hidden", "true");
  else sidebar.removeAttribute("aria-hidden");
}

function openSidebar() {
  if (isNarrow()) {
    closeDrawer();
    state.sidebarOpen = true;
    $("sidebar").classList.add("open");
    syncSidebarInert();
    updateScrim();
  } else {
    document.body.classList.remove("rail-collapsed");
  }
}

function closeSidebar({ keepScrim = false } = {}) {
  state.sidebarOpen = false;
  $("sidebar").classList.remove("open");
  syncSidebarInert();
  if (!keepScrim) updateScrim();
}

function toggleSidebar() {
  if (isNarrow()) {
    if ($("sidebar").classList.contains("open")) closeSidebar();
    else openSidebar();
  } else {
    document.body.classList.toggle("rail-collapsed");
  }
}

function updateScrim() {
  const any = state.sidebarOpen || state.drawerOpen;
  $("scrim").classList.toggle("show", any);
  document.body.classList.toggle("modal-open", any || state.dirOpen || !!state.semiToken);
}

function toggleImmersive(force) {
  const next = force == null ? !state.immersive : !!force;
  state.immersive = next;
  document.body.classList.toggle("immersive", next);
  $("btn-immersive-exit").classList.toggle("hidden", !next);
  // Tab 与浏览器全屏联动：进入沉浸即进入全屏，退出沉浸即退出全屏
  if (next) enterBrowserFullscreen();
  else exitBrowserFullscreen();
}

/* ---------------- 浏览器全屏 ---------------- */

function isBrowserFullscreen() {
  return !!(document.fullscreenElement || document.webkitFullscreenElement);
}

function exitBrowserFullscreen() {
  if (!isBrowserFullscreen()) return;
  try {
    const p = document.exitFullscreen
      ? document.exitFullscreen()
      : document.webkitExitFullscreen && document.webkitExitFullscreen();
    if (p && p.catch) p.catch(() => { /* 忽略退出失败 */ });
  } catch (e) { /* 忽略 */ }
}

function enterBrowserFullscreen() {
  if (isBrowserFullscreen()) return;
  const el = document.documentElement;
  try {
    const p = el.requestFullscreen
      ? el.requestFullscreen({ navigationUI: "hide" })
      : el.webkitRequestFullscreen && el.webkitRequestFullscreen();
    if (p && p.catch) p.catch(() => toast("浏览器不允许进入全屏", "warn"));
  } catch (e) {
    toast("当前浏览器不支持全屏", "warn");
  }
}

/* ---------------- 左侧参数分组（抽屉） ---------------- */

const GROUP_COLLAPSE_KEY = "a2r_group_collapsed";

function readGroupCollapseState() {
  try {
    const saved = JSON.parse(localStorage.getItem(GROUP_COLLAPSE_KEY) || "{}");
    return saved && typeof saved === "object" ? saved : {};
  } catch (e) {
    return {};
  }
}

function saveGroupCollapseState() {
  const saved = {};
  for (const group of document.querySelectorAll(".group[data-group]")) {
    saved[group.dataset.group] = group.classList.contains("collapsed");
  }
  try { localStorage.setItem(GROUP_COLLAPSE_KEY, JSON.stringify(saved)); } catch (e) { /* ignore */ }
}

function setGroupCollapsed(target, collapsed, { persist = true } = {}) {
  const group = typeof target === "string"
    ? document.querySelector(`.group[data-group="${target}"]`)
    : target;
  if (!group || !group.classList.contains("group")) return;
  collapsed = !!collapsed;
  group.classList.toggle("collapsed", collapsed);
  const toggle = group.querySelector(".group-toggle");
  if (toggle) toggle.setAttribute("aria-expanded", collapsed ? "false" : "true");
  // 收起时把焦点移出隐藏区域，避免键盘焦点落在不可见控件上
  const body = group.querySelector(".group-body");
  if (collapsed && body && body.contains(document.activeElement)) {
    document.activeElement.blur();
  }
  if (persist) saveGroupCollapseState();
}

function initGroupDrawers() {
  const saved = readGroupCollapseState();
  const narrow = window.innerWidth < 900;
  for (const group of document.querySelectorAll(".group[data-group]")) {
    const key = group.dataset.group;
    // 窄屏默认收起日志分组，其余分组默认展开
    const collapsed = key in saved ? !!saved[key] : (narrow && key === "log");
    setGroupCollapsed(group, collapsed, { persist: false });

    const head = group.querySelector(".group-head");
    if (!head) continue;
    // 整行可点击；行内动作按钮（存为预设 / 清空显示 / 回到输出）不触发折叠
    head.addEventListener("click", (e) => {
      const hit = e.target.closest("button, a, input, select, textarea");
      if (hit && !hit.classList.contains("group-toggle")) return;
      setGroupCollapsed(group, !group.classList.contains("collapsed"));
    });
  }
}

/* ---------------- 隐私遮挡 ---------------- */

// 离开页面（切标签页 / 最小化 / 切到其他窗口）后布防；
// 重新回到本页时默认遮住对比图，点击一次遮罩恢复显示。
let privacyArmed = false;
let privacyCovered = false;
let privacyClickGuardUntil = 0;

function showPrivacyCover() {
  if (!privacyArmed) return;
  privacyArmed = false;
  if (privacyCovered) return;
  // 全屏预览同样属于隐私画面，回到页面时先收起
  closeLightbox();
  privacyCovered = true;
  // 通过点击窗口本身唤回焦点时，这一次点击可能正好落在遮罩上，
  // 短暂忽略，避免刚回来就被这一下点击立刻揭开
  privacyClickGuardUntil = performance.now() + 300;
  $("privacy-cover").classList.add("show");
}

function hidePrivacyCover() {
  if (!privacyCovered) return;
  privacyCovered = false;
  $("privacy-cover").classList.remove("show");
}

function initPrivacyCover() {
  $("privacy-cover").addEventListener("click", () => {
    if (performance.now() < privacyClickGuardUntil) return;
    hidePrivacyCover();
  });

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") privacyArmed = true;
    else showPrivacyCover();
  });
  window.addEventListener("blur", () => { privacyArmed = true; });
  window.addEventListener("focus", showPrivacyCover);

  // 在后台标签页里加载页面时也布防，切回来先看到遮挡
  if (document.visibilityState === "hidden") privacyArmed = true;
}

/* ---------------- 图片全屏预览 ---------------- */

function openLightbox(img) {
  if (!img || state.lightboxOpen) return;
  const src = img.currentSrc || img.getAttribute("src");
  if (!src) return;
  const box = $("lightbox");
  if (!box) return;
  state.lightboxOpen = true;
  state.lightboxPrevFocus = document.activeElement;
  const view = $("lightbox-img");
  view.alt = img.alt || "全屏预览";
  box.classList.remove("hidden");
  loadImage(view, src, {
    onFail: () => {
      closeLightbox();
      toast("全屏预览加载失败，请稍后重试", "err");
    },
  });
  resetImageZoom(view);
  const closeBtn = $("btn-lightbox-close");
  if (closeBtn) {
    try { closeBtn.focus({ preventScroll: true }); }
    catch (e) { closeBtn.focus(); }
  }
}

function closeLightbox() {
  if (!state.lightboxOpen) return;
  state.lightboxOpen = false;
  $("lightbox").classList.add("hidden");
  // 清掉图片源与待定重试，避免关闭后仍占用解码资源
  const view = $("lightbox-img");
  cancelImageLoad(view);
  view.removeAttribute("src");
  const prev = state.lightboxPrevFocus;
  state.lightboxPrevFocus = null;
  if (prev && typeof prev.focus === "function" && document.contains(prev)) {
    try { prev.focus({ preventScroll: true }); }
    catch (e) { /* ignore */ }
  }
}

function initLightbox() {
  // 全屏预览内保留滚轮缩放与放大后的拖动平移
  setupImageZoom($("lightbox-img"));

  // 主对比图、半自动确认图与下一张预览都支持双击全屏
  for (const id of ["img-input", "img-output",
                    "semi-img-in", "semi-img-out", "semi-next-img"]) {
    const img = $(id);
    if (!img) continue;
    img.addEventListener("dblclick", (e) => {
      if (!img.getAttribute("src")) return;
      e.preventDefault();
      openLightbox(img);
    });
  }

  const box = $("lightbox");
  if (!box) return;
  // 全屏中再次双击（图片或背景）还原；单击背景也还原，便于触屏操作
  box.addEventListener("dblclick", (e) => {
    e.preventDefault();
    closeLightbox();
  });
  box.addEventListener("click", (e) => {
    if (e.target === box) closeLightbox();
  });
  $("btn-lightbox-close").addEventListener("click", closeLightbox);
}

/* ---------------- 图片滚轮缩放 ---------------- */

const imageZoomResets = [];
const imageZoomResetters = new WeakMap();
const MAX_ZOOM = 6;

function resetImageZooms() {
  for (const reset of imageZoomResets) reset();
}

function resetImageZoom(img) {
  const reset = imageZoomResetters.get(img);
  if (reset) reset();
}

function initImageZoom() {
  for (const id of ["img-input", "img-output"]) setupImageZoom($(id));
}

// 为任意图片容器启用滚轮缩放 + 拖动平移（主对比图与全屏预览共用）
function setupImageZoom(img) {
  if (!img) return;
  const wrap = img.parentElement;
  if (!wrap) return;
  const badge = wrap.querySelector(".zoom-badge");
  let scale = 1;
  let tx = 0;
  let ty = 0;
  let dragging = false;
  let dragPointer = null;
  let dragStartX = 0;
  let dragStartY = 0;
  let dragStartTx = 0;
  let dragStartTy = 0;

  const apply = () => {
    if (scale <= 1.0001) {
      scale = 1;
      tx = 0;
      ty = 0;
      img.style.transform = "";
      img.style.transformOrigin = "";
      img.classList.remove("zoomed", "dragging");
      if (badge) {
        badge.classList.add("hidden");
        badge.textContent = "100%";
      }
      return;
    }
    // 限制平移范围：放大后的图片始终盖满面板，不会被拖出留白
    const cs = getComputedStyle(wrap);
    const padX = (parseFloat(cs.paddingLeft) || 0)
      + (parseFloat(cs.paddingRight) || 0);
    const padY = (parseFloat(cs.paddingTop) || 0)
      + (parseFloat(cs.paddingBottom) || 0);
    const boxW = wrap.clientWidth - padX;
    const boxH = wrap.clientHeight - padY;
    tx = Math.min(0, Math.max(boxW * (1 - scale), tx));
    ty = Math.min(0, Math.max(boxH * (1 - scale), ty));
    // 以图片左上角为变换原点，用 translate 补偿，实现"以光标为中心"缩放
    img.style.transformOrigin = "0 0";
    img.style.transform =
      `translate(${tx.toFixed(2)}px, ${ty.toFixed(2)}px) scale(${scale.toFixed(4)})`;
    img.classList.add("zoomed");
    if (badge) {
      badge.classList.remove("hidden");
      badge.textContent = Math.round(scale * 100) + "%";
    }
  };

  const reset = () => {
    scale = 1;
    tx = 0;
    ty = 0;
    dragging = false;
    dragPointer = null;
    apply();
  };
  imageZoomResets.push(reset);
  imageZoomResetters.set(img, reset);

  wrap.addEventListener("wheel", (e) => {
    if (!img.src || !img.naturalWidth || e.ctrlKey) return;
    if (!e.deltaY) return;
    e.preventDefault();

    const rect = wrap.getBoundingClientRect();
    const cs = getComputedStyle(wrap);
    const padL = parseFloat(cs.paddingLeft) || 0;
    const padT = parseFloat(cs.paddingTop) || 0;
    const cx = e.clientX - rect.left - padL;
    const cy = e.clientY - rect.top - padT;

    let dy = e.deltaY;
    if (e.deltaMode === 1) dy *= 16;        // 行模式（Firefox）
    else if (e.deltaMode === 2) dy *= 100;  // 页模式
    const next = Math.min(
      MAX_ZOOM, Math.max(1, scale * Math.exp(-dy * 0.0015)));
    if (Math.abs(next - scale) < 0.0001) return;

    // 光标下的图片位置在缩放前后保持不动：
    // 渲染位置 = translate + scale * 原坐标，反推出新的 translate
    const k = next / scale;
    tx = cx * (1 - k) + tx * k;
    ty = cy * (1 - k) + ty * k;
    scale = next;
    apply();
  }, { passive: false });

  // 放大后按住鼠标拖动平移
  img.addEventListener("pointerdown", (e) => {
    if (scale <= 1 || e.button !== 0) return;
    dragging = true;
    dragPointer = e.pointerId;
    dragStartX = e.clientX;
    dragStartY = e.clientY;
    dragStartTx = tx;
    dragStartTy = ty;
    img.classList.add("dragging");
    try { img.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
    e.preventDefault();
  });

  img.addEventListener("pointermove", (e) => {
    if (!dragging || e.pointerId !== dragPointer) return;
    tx = dragStartTx + (e.clientX - dragStartX);
    ty = dragStartTy + (e.clientY - dragStartY);
    apply();
  });

  const endDrag = (e) => {
    if (!dragging || (e && e.pointerId !== dragPointer)) return;
    dragging = false;
    dragPointer = null;
    img.classList.remove("dragging");
  };
  img.addEventListener("pointerup", endDrag);
  img.addEventListener("pointercancel", endDrag);
  img.addEventListener("lostpointercapture", endDrag);

  img.addEventListener("load", reset);
  // 还原缩放：点击比例徽标
  if (badge) badge.addEventListener("click", reset);
  // 面板尺寸变化（窗口缩放 / 侧栏开合 / 沉浸模式）后像素偏移会失效，直接还原
  if (typeof ResizeObserver === "function") {
    new ResizeObserver(reset).observe(wrap);
  }
}

/* ---------------- 事件绑定 ---------------- */

function bindEvents() {
  // 顶栏
  $("btn-sidebar").addEventListener("click", toggleSidebar);
  $("btn-sidebar-close").addEventListener("click", () => closeSidebar());
  $("btn-drawer").addEventListener("click", () => {
    if (state.drawerOpen) closeDrawer();
    else openDrawer();
  });
  $("btn-drawer-close").addEventListener("click", closeDrawer);
  $("btn-drawer-refresh").addEventListener("click", async () => {
    const pairs = await ensurePairs(true);
    renderPairList(pairs);
  });
  $("pair-search").addEventListener("input", () => {
    renderPairList(state.pairs || []);
  });
  // 对比组缩略图保持懒加载：只对已出现在列表里的失败图片自动重试
  $("pair-list").addEventListener("error", (e) => {
    const img = e.target;
    if (!(img instanceof HTMLImageElement)) return;
    const tries = Number(img.dataset.retryTries || 0);
    if (tries >= 4) return;
    img.dataset.retryTries = String(tries + 1);
    const delay = Math.min(1500 * Math.pow(2, tries), 12000);
    setTimeout(() => {
      try {
        const u = new URL(img.getAttribute("src") || img.src, location.href);
        u.searchParams.set("retry", img.dataset.retryTries);
        u.searchParams.set("_", String(Date.now()));
        img.src = u.href;
        console.info(`[缩略图重试] 第 ${img.dataset.retryTries}/4 次`, img.src);
      } catch (err) { /* ignore */ }
    }, delay);
  }, true);
  $("btn-immersive").addEventListener("click", () => toggleImmersive());
  $("btn-immersive-exit").addEventListener("click", () => toggleImmersive(false));
  $("scrim").addEventListener("click", () => {
    closeDrawer();
    closeSidebar();
  });

  // 文件夹
  for (const btn of document.querySelectorAll("[data-browse]")) {
    btn.addEventListener("click", () => openDirModal(btn.dataset.browse));
  }
  $("in-folder").addEventListener("input", () => {
    clearTimeout(state.folderTimer);
    state.folderTimer = setTimeout(refreshInputCount, 400);
    saveSoon();
  });
  $("in-folder").addEventListener("change", () => {
    clearTimeout(state.folderTimer);
    refreshInputCount();
    saveSoon();
  });
  $("out-folder").addEventListener("input", () => {
    saveSoon();
    updateBrowseUI();
  });
  $("out-folder").addEventListener("change", onOutputCommitted);
  $("comfy-input-folder").addEventListener("input", saveSoon);
  $("comfy-input-folder").addEventListener("change", saveSoon);
  $("control-pool-folder").addEventListener("input", saveSoon);
  $("control-pool-folder").addEventListener("change", saveSoon);
  $("chk-control-pool").addEventListener("change", saveSoon);
  for (const id of ["in-folder", "out-folder", "comfy-input-folder",
    "control-pool-folder"]) {
    $(id).addEventListener("keydown", (e) => {
      if (e.key === "Enter") $(id).blur();
    });
  }

  // 提示词
  $("prompt").addEventListener("input", saveSoon);
  $("btn-add-preset").addEventListener("click", () => addPreset("main"));

  // 处理顺序：固定乱序开关
  $("chk-shuffle").addEventListener("change", onShuffleChanged);

  // 模型与参数
  $("mode").addEventListener("change", () => {
    $("rail-mode-label").textContent = $("mode").value;
    saveSoon();
  });
  $("workflow").addEventListener("change", () => {
    applyWorkflowUI({ preferSaved: false });
    saveSoon();
  });
  $("lora").addEventListener("change", saveSoon);
  $("checkpoint").addEventListener("change", saveSoon);
  $("steps").addEventListener("change", saveSoon);
  $("resize").addEventListener("change", saveSoon);
  $("resolution").addEventListener("change", saveSoon);
  $("start-index").addEventListener("input", () => {
    updateFolderHints();
    saveSoon();
  });
  $("start-index").addEventListener("change", () => {
    updateFolderHints();
    saveSoon();
  });
  $("btn-auto-resume").addEventListener("click", autoResumeIndex);
  $("btn-refresh-lora").addEventListener("click", () => refreshModels("lora"));
  $("btn-refresh-checkpoint").addEventListener("click", () => refreshModels("checkpoint"));

  // 运行
  $("btn-start").addEventListener("click", startRun);
  $("btn-pause").addEventListener("click", pauseRun);
  $("btn-resume").addEventListener("click", resumeRun);
  $("btn-stop").addEventListener("click", stopRun);
  $("dock-action").addEventListener("click", () => {
    if (state.phase === "running") pauseRun();
    else if (state.phase === "paused") resumeRun();
    else if (state.phase === "idle") startRun();
  });
  $("dock-open").addEventListener("click", openSidebar);

  // 日志
  $("btn-log-clear").addEventListener("click", clearLogDisplay);

  // 对比图
  $("btn-prev").addEventListener("click", () => navigate(-1));
  $("btn-next").addEventListener("click", () => navigate(1));
  $("edge-prev").addEventListener("click", () => navigate(-1));
  $("edge-next").addEventListener("click", () => navigate(1));
  $("btn-pairs-refresh").addEventListener("click", async () => {
    if (!state.viewer.job) return toast("请先选择对比图目录", "err");
    await refreshPairState(true);
    ensurePairs(true);
    updateNavFromCache();
  });
  $("chk-follow").addEventListener("change", () => {
    state.follow = $("chk-follow").checked;
    if (state.follow) {
      state.lastPairKey = "";
      refreshPairState(true);
      ensurePairs(true);
    }
  });
  $("sel-job").addEventListener("change", async () => {
    state.viewer.job = $("sel-job").value || "";
    updateBrowseUI();
    state.pairs = null;
    state.pairsJob = null;
    state.viewing = null;
    state.lastPairKey = "";
    persistViewer();
    await refreshPairState(true);
    await ensurePairs(true);
    updateNavFromCache();
  });
  $("btn-jobs-refresh").addEventListener("click", () => loadJobs(state.viewer.job));
  $("btn-choose-root").addEventListener("click", () => openDirModal("browse"));
  $("btn-add-extra").addEventListener("click", pickExtraFolder);
  $("btn-remove-extra").addEventListener("click", removeCurrentExtra);
  $("btn-browse-output").addEventListener("click", () => {
    const out = $("out-folder").value.trim();
    if (!out) return toast("还没有设置输出文件夹", "warn");
    setViewerRoot(out, out, false);
    persistViewer();
    loadJobs(out);
  });

  // 重新读取磁盘上的参数状态
  $("btn-reload").addEventListener("click", async () => {
    if (state.phase !== "idle") return toast("处理中不能重新读取参数", "warn");
    clearTimeout(state.saveTimer);
    state.saveTimer = null;
    try {
      const cfg = await getJSON("/api/config?reload=1", 20000);
      applyConfig(cfg);
      closeSemi();
      toast("已重新读取保存的参数", "ok");
    } catch (e) {
      toast("读取失败，请检查连接", "err");
    }
  });

  // 目录弹窗
  $("btn-dir-close").addEventListener("click", closeDirModal);
  $("btn-dir-parent").addEventListener("click", () => {
    state.modalPath = parentPath(state.modalPath);
    loadDirs();
  });
  $("btn-dir-go").addEventListener("click", dirJump);
  $("dir-path").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      dirJump();
    }
  });
  $("btn-dir-native").addEventListener("click", pickNativeInModal);
  $("btn-dir-choose").addEventListener("click", chooseDir);
  $("dir-modal").addEventListener("click", (e) => {
    if (e.target === $("dir-modal")) closeDirModal();
  });

  // 半自动
  $("btn-semi-retry").addEventListener("click", () => semiDecide("retry"));
  $("btn-semi-next").addEventListener("click", () => semiDecide("next"));
  $("btn-semi-stop").addEventListener("click", () => semiDecide("stop"));

  // 键盘
  document.addEventListener("keydown", (e) => {
    if (e.isComposing || e.defaultPrevented) return;

    // 全屏预览打开时只响应 Esc，避免 Tab / 方向键误触其他功能
    if (state.lightboxOpen) {
      if (e.key === "Escape") {
        e.preventDefault();
        closeLightbox();
      } else if (e.key === "Tab") {
        // 焦点留在预览内，读屏与键盘用户仍可用关闭按钮
        e.preventDefault();
      }
      return;
    }

    if (e.key === "Escape") {
      if (state.dirOpen) { closeDirModal(); return; }
      if (state.drawerOpen) { closeDrawer(); return; }
      if (state.sidebarOpen) { closeSidebar(); return; }
      if (state.immersive) { toggleImmersive(false); return; }
    }

    // Tab 切换沉浸模式，并联动进入/退出浏览器全屏
    // （输入框、弹窗、抽屉内保持原生 Tab 焦点导航）
    if (e.key === "Tab"
        && !e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey
        && !isEditable(e.target)
        && !state.dirOpen && !state.semiToken
        && !state.drawerOpen && !state.sidebarOpen) {
      e.preventDefault();
      toggleImmersive();
      return;
    }

    // ↑ / ↓ 切换上一对 / 下一对（远程省流模式不支持逐对浏览）
    if ((e.key === "ArrowUp" || e.key === "ArrowDown")
        && state.localClient
        && !e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey
        && !isEditable(e.target)
        && !state.dirOpen && !state.semiToken && !state.drawerOpen) {
      if (!state.viewer.job) return;
      e.preventDefault();
      if (state.pairState && state.pairState.count === 0) return;
      // 长按连发时限流，避免每帧都重新扫描/加载
      const now = Date.now();
      if (now - state.navLast < 140) return;
      state.navLast = now;
      navigate(e.key === "ArrowUp" ? -1 : 1);
      return;
    }

    if ((e.ctrlKey || e.metaKey) && (e.key === "b" || e.key === "B")
        && !isEditable(e.target)) {
      e.preventDefault();
      toggleSidebar();
    }
  });

  window.addEventListener("resize", () => {
    if (!isNarrow()) closeSidebar();
    syncSidebarInert();
    updateFolderHints();
  });

  initFitMode();
}

async function refreshModels(kind) {
  try {
    let url;
    if (kind === "lora") {
      const wf = currentWorkflow();
      if (!wf || !wf.has_lora) return;
      url = `/api/models?kind=lora&workflow=${encodeURIComponent(wf.name)}&force=1`;
    } else {
      url = "/api/models?kind=checkpoint&force=1";
    }
    const d = await getJSON(url, 20000);
    if (!d.ok) return toast(d.error || "刷新失败", "err");
    if (kind === "lora") {
      state.config.loras[d.workflow] = d.files;
      if (d.warning) state.config.lora_warnings[d.workflow] = d.warning;
      else delete state.config.lora_warnings[d.workflow];
    } else {
      state.config.checkpoints = d.files;
      state.config.checkpoint_warning = d.warning || "";
    }
    applyWorkflowUI({ preferSaved: true });
    saveSoon();
    if (d.warning) toast(d.warning, "warn", 6000);
    else toast(`已刷新，共 ${d.files.length} 个模型`, "ok", 2400);
  } catch (e) {
    toast("刷新模型列表失败", "err");
  }
}

/* ---------------- 启动 ---------------- */

boot();
