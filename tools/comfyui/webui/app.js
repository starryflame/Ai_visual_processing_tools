"use strict";

/* ============================================================
   漫转写实 · 网页控制台
   ============================================================ */

const $ = (id) => document.getElementById(id);

// 用于确认浏览器实际加载到的是哪一版前端（排查缓存问题）
const A2R_BUILD = "2026-12-16-generation-order-live-insert-36";
console.info(`[漫转写实] 前端已加载 ${A2R_BUILD} · 对比组始终按生成顺序，即时预览的新图插在当前预览图之后`);

const state = {
  config: null,
  settings: null,
  localClient: true,
  // 浏览目标：mode = output（跟输出文件夹）/ custom（用户指定的文件夹）
  viewer: { mode: "output", custom: "", root: "", job: "", detected: "" },
  pairState: null,
  pairs: null,
  pairsJob: null,
  pairsAt: 0,
  viewing: null,
  lastPairKey: "",
  // 即时预览：新图出现时把最新一张覆盖显示在当前画面，导航坐标不动；
  // 同时记下「插在当前预览图之后」的本次会话位置（livePins）
  livePreview: false,
  // 即时预览期间新图的插入位置：[{name, after}]，按出现顺序依次插入；
  // 关闭即时预览 / 切目录 / 刷新页面即清空，回到纯生成顺序。
  livePins: [],
  // 自动播放：按设定秒数自动切下一张。播放期间即时预览暂停、删除屏蔽，
  // 全屏（沉浸）与重生成照旧可用。
  autoplay: { on: false, secs: 5, timer: null, ui: null, deadline: 0 },
  // 正在被覆盖显示的最新组名字（空 = 没有覆盖）
  overlayName: "",
  // 导航坐标：覆盖显示时仍是「之前看的那张」，上下键以它为准
  anchor: null,
  autoResumeBusy: false,
  phase: "idle",
  prevPhase: "idle",
  lastStatus: null,
  logSeq: 0,
  serverEpoch: null,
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
  // 主对比区当前只看单侧："input" / "output"；空 = 两侧对比
  compareSolo: "",
  startPending: false,
  navLast: 0,
  genAvg: null,
  genElapsedBase: null,
  genTickBase: 0,
  priority: [],
  priorityActive: null,
  prioritySig: "",
  requeuePending: false,
  pairListSig: "",
  // 附加文件夹队列（来自状态接口/配置）：前一组跑完自动接续下一组
  folderQueue: [],
  folderQueueSig: "",
  // 删除确认弹窗：待删的对比组 + 弹窗前的焦点（关闭后还原）
  delAsk: null,
  delFocus: null,
  // 重生成确认弹窗：待重新生成的对比组 + 弹窗前的焦点 + 初始提示词
  reqAsk: null,
  reqFocus: null,
  reqPromptBase: "",
};

const PHASE_LABEL = {
  idle: "空闲",
  running: "处理中",
  paused: "已暂停",
  stopping: "正在停止",
};

const ACTIVE_PHASES = new Set(["running", "paused", "stopping"]);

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

function imgURL(job, side, name, mtime, w) {
  return "/api/image?job=" + encodeURIComponent(job || "")
    + "&side=" + encodeURIComponent(side)
    + "&name=" + encodeURIComponent(name || "")
    + "&t=" + Math.round(Number(mtime) || 0)
    + (w ? "&w=" + w : "");
}

/** 给 URL 追加查询参数（只用于内部地址，不处理 hash） */
function withParams(url, params) {
  const sep = url.includes("?") ? "&" : "?";
  return url + sep + Object.entries(params)
    .map(([k, v]) => `${k}=${encodeURIComponent(v)}`)
    .join("&");
}

/**
 * 预览图的分级尺寸：第 0 次尝试用最清晰的一档，之后每次重试降一档。
 * 只用于 control（原图）侧——生成图 target 一律发原图，要按原分辨率看质量。
 * 远程（手机、外网隧道）从 1600px 的 JPEG 起步，几百 KB 就能出画面，
 * 不会出现"传一半被掐断、再从头重传"。
 * 本机返回 null：本机走回环/千兆，服务端也只会原样发送，不带 w 参数。
 */
function previewWidths(side) {
  if (side !== "control") return null;
  return state.localClient ? null : [1600, 1200, 900, 720, 640];
}

function inputImgURL(name, mtime) {
  return "/api/input-image?name=" + encodeURIComponent(name || "")
    + "&t=" + Math.round(Number(mtime) || 0);
}

// 对比组抽屉专用缩略图：192px 小图 + mtime 缓存，滚动时按需加载
function thumbURL(job, side, name, mtime, w = 192) {
  return "/api/thumb?job=" + encodeURIComponent(job || "")
    + "&side=" + encodeURIComponent(side)
    + "&name=" + encodeURIComponent(name || "")
    + "&t=" + Math.round(Number(mtime) || 0)
    + "&w=" + w;
}

/* ---------------- 图片加载与自动重试 ---------------- */

const IMG_RETRY_DELAYS = [800, 1800, 4000, 8000];
// 图片请求可能挂起而不触发 error（例如文件还在写入/连接卡住），超时按失败处理
const IMG_LOAD_TIMEOUT = 12000;
// 生成图永远是原图（单张 5~8MB 的 PNG），慢链路需要更长时间才传得完；
// 用 12 秒卡会把"其实还在传"的连接直接掐断、再从零重来，反而更慢。
const IMG_LOAD_TIMEOUT_TARGET = 30000;
// 远程流式下载：只要还在持续收到字节就不算超时，连续这么久一个字节都没有
// 才判定连接已死。慢链路下这是"能把一张图传完"的关键——总时长一刀切
// 无论设多长都会误杀，而空闲时长能准确区分"在慢慢传"和"真的断了"。
const IMG_STREAM_IDLE = 15000;
const IMG_STREAM_IDLE_TARGET = 20000;

function fmtBytes(n) {
  const v = Number(n) || 0;
  if (v < 1024) return `${v} B`;
  if (v < 1048576) return `${(v / 1024).toFixed(v < 102400 ? 1 : 0)} KB`;
  return `${(v / 1048576).toFixed(2)} MB`;
}

/** 掐掉这张图上还挂着的流式连接 */
function abortImageFetch(img) {
  if (!img || !img._abort) return;
  const ctrl = img._abort;
  img._abort = null;
  try { ctrl.abort(); } catch (e) { /* ignore */ }
}

/** 远程慢链路的下载进度胶囊，浮在图片上，不占布局、不挡操作 */
function showDlBadge(img, text) {
  const wrap = img && img.parentElement;
  if (!wrap) return;
  let el = wrap.querySelector(".dl-badge");
  if (!el) {
    el = document.createElement("span");
    el.className = "dl-badge";
    wrap.appendChild(el);
  }
  el.textContent = text;
}

function hideDlBadge(img) {
  const wrap = img && img.parentElement;
  const el = wrap && wrap.querySelector(".dl-badge");
  if (el) el.remove();
}

/**
 * 加载图片，失败后按退避间隔自动重试。
 * opts: { onLoad, onRetry(attempt, max), onFail, onProgress(pct, got, total),
 *         widths, timeout, stream, idleTimeout }
 * widths: 每一档尝试用的 max_side（null 表示原图），重试时逐级变小，
 *         慢速链路下先拿到小图总比一直转圈强。
 * timeout: 单次尝试的总超时毫秒数（非流式路径生效）。
 * stream: true 走 fetch 流式下载，只按「多久没有新字节」判死，
 *         并能回调已下载字节数；远程访问用这条路径。
 */
function loadImage(img, url, opts = {}) {
  if (!img || !url) return;
  // 换地址 / 重新加载前，先掐掉上一次可能还在传的连接，避免重复占带宽
  abortImageFetch(img);
  img._load = { url, opts };
  // 开始加载不同的地址后，之前那张图的"已加载"标记立即失效，
  // 避免加载失败恢复时误以为旧图就是当前地址而跳过重载
  if (img._loadBase && img._loadBase !== url) img._loadedBase = "";
  img._loadBase = url;
  const timeoutMs = Number(opts.timeout) > 0 ? Number(opts.timeout) : IMG_LOAD_TIMEOUT;
  const stream = !!opts.stream;
  const idleMs = Number(opts.idleTimeout) > 0 ? Number(opts.idleTimeout) : IMG_STREAM_IDLE;
  // 看门狗阈值跟着走，否则大图还没传完就被"卡住自动恢复"打断重来
  img._stallAfterMs = (stream ? idleMs : timeoutMs) * 2;
  const token = (img._loadToken || 0) + 1;
  img._loadToken = token;
  clearTimeout(img._retryTimer);
  img._retryTimer = null;
  clearTimeout(img._loadTimer);
  img._loadTimer = null;
  img._loadFirstAt = performance.now();
  let attempt = 0;
  let failHandled = false; // 同一次请求的 error / 超时 / 空闲中断只处理一次
  let logicalSrc = "";     // 这次请求的真实 URL（流式时 img.src 会是 blob:）
  const stale = () => img._loadToken !== token;

  const widthFor = (n) => {
    const widths = opts.widths;
    if (!widths || !widths.length) return null;
    const w = widths[Math.min(n, widths.length - 1)];
    return w || null;
  };

  const clearLoadTimer = () => {
    clearTimeout(img._loadTimer);
    img._loadTimer = null;
  };

  const failed = () => {
    if (stale() || failHandled) return;
    failHandled = true;
    clearLoadTimer();
    hideDlBadge(img);
    if (attempt < IMG_RETRY_DELAYS.length) {
      const delay = IMG_RETRY_DELAYS[attempt];
      attempt += 1;
      clearTimeout(img._retryTimer);
      img._retryTimer = setTimeout(assign, delay);
      if (opts.onRetry) opts.onRetry(attempt, IMG_RETRY_DELAYS.length);
    } else {
      img.dataset.loadFailed = "1";
      img._partial = null;          // 彻底放弃，别把半截数据留在内存里
      console.warn(`[图片重试] ${img.id || img.alt || "image"} 多次重试仍失败，等待自动刷新`, url);
      if (opts.onFail) opts.onFail();
    }
  };

  /** 流式下载到 Blob 再交给 img：可以边下边显示字节数，且不会被总时长误杀 */
  const streamToBlob = (target, w) => {
    const ctrl = new AbortController();
    img._abort = ctrl;
    // 同一张图确认失败后重试时，用 Range 接着上次已收到的字节续传。
    // 慢链路最怕"传到 90% 被掐断又从 0 开始"，续传把这段损失直接抹掉。
    const key = `${url}|${w || ""}`;
    let partial = (img._partial && img._partial.key === key)
      ? img._partial
      : { key, chunks: [], got: 0 };
    img._partial = partial;
    const resumeAt = partial.got;
    let idleTimer = null;
    const armIdle = () => {
      clearTimeout(idleTimer);
      idleTimer = setTimeout(() => {
        idleTimer = null;
        console.warn(`[图片下载] ${idleMs}ms 没有收到新数据，判定连接已断`, target);
        try { ctrl.abort(); } catch (e) { /* ignore */ }
        failed();
      }, idleMs);
    };
    armIdle();

    const finish = (blob) => {
      clearTimeout(idleTimer);
      idleTimer = null;
      if (stale()) return;
      img._partial = null;
      let href = "";
      try { href = URL.createObjectURL(blob); } catch (e) { href = ""; }
      if (!href) { failed(); return; }
      const prev = img._objectURL;
      img._objectURL = href;
      img.src = href;
      // 旧 blob 先留着（img 可能还在显示它），几秒后再回收
      if (prev && prev !== href) {
        setTimeout(() => {
          try { URL.revokeObjectURL(prev); } catch (e) { /* ignore */ }
        }, 3000);
      }
    };

    const req = { cache: "default", signal: ctrl.signal };
    if (resumeAt > 0) req.headers = { Range: `bytes=${resumeAt}-` };

    fetch(target, req)
      .then(async (r) => {
        if (!r.ok) throw new Error("HTTP " + r.status);
        const type = r.headers.get("Content-Type") || "image/jpeg";
        let base = 0;
        let total = Number(r.headers.get("Content-Length") || 0);
        if (resumeAt > 0) {
          const m2 = /^bytes (\d+)-(\d+)\/(\d+)$/.exec(r.headers.get("Content-Range") || "");
          if (r.status === 206 && m2 && Number(m2[1]) === resumeAt) {
            base = resumeAt;                       // 续传生效，从上次断点接着算
            total = Number(m2[3]) || total;
          } else {
            partial.chunks = [];                   // 服务端没认这个 Range，整份重来
            partial.got = 0;
          }
        }
        const reader = r.body && typeof r.body.getReader === "function"
          ? r.body.getReader() : null;
        if (!reader) {
          const buf = new Uint8Array(await r.arrayBuffer());
          partial.chunks.push(buf);
          partial.got += buf.length;
          finish(new Blob(partial.chunks, { type }));
          return;
        }
        let received = 0;
        let lastTick = 0;
        for (;;) {
          const { done, value } = await reader.read();
          if (stale()) {
            try { reader.cancel(); } catch (e) { /* ignore */ }
            clearTimeout(idleTimer);
            idleTimer = null;
            return;
          }
          if (done) break;
          if (value && value.length) {
            partial.chunks.push(value);
            partial.got += value.length;
            received += value.length;
            img._loadFirstAt = performance.now(); // 有字节进来就不算卡住
            armIdle();
            const now = performance.now();
            const doneSoFar = base + received;
            // 完整到达的那一批不回调，避免缓存命中瞬间闪一下"100%"
            if (now - lastTick > 150 && !(total > 0 && doneSoFar >= total)) {
              lastTick = now;
              if (opts.onProgress) {
                const pct = total > 0
                  ? Math.min(99, Math.round((doneSoFar / total) * 100)) : 0;
                opts.onProgress(pct, doneSoFar, total);
              }
            }
          }
        }
        finish(new Blob(partial.chunks, { type }));
      })
      .catch((err) => {
        clearTimeout(idleTimer);
        idleTimer = null;
        if (stale()) return;
        if (err && err.name === "AbortError" && failHandled) return;
        failed();
      });
  };

  const assign = () => {
    if (stale()) return;
    failHandled = false;
    img.dataset.loadFailed = "0";
    clearLoadTimer();
    abortImageFetch(img);
    const w = widthFor(attempt);
    const sized = w ? withParams(url, { w }) : url;
    const target = attempt === 0 ? sized : withParams(sized, { retry: attempt, _: Date.now() });
    logicalSrc = target;
    img._wantedSrc = target;
    img._loadStartedAt = performance.now();
    img._loadFirstAt = performance.now();
    if (attempt > 0) {
      console.info(
        `[图片重试] ${img.id || img.alt || "image"} 第 ${attempt}/${IMG_RETRY_DELAYS.length} 次${w ? `（${w}px）` : ""}`,
        target,
      );
    }
    if (stream) {
      streamToBlob(target, w);
      return;
    }
    img.src = target;
    clearLoadTimer();
    img._loadTimer = setTimeout(failed, timeoutMs);
  };

  img.onload = () => {
    if (stale()) return;
    failHandled = false;
    clearTimeout(img._retryTimer);
    img._retryTimer = null;
    clearLoadTimer();
    img._abort = null;
    img._loadStartedAt = 0;
    img._loadFirstAt = 0;
    hideDlBadge(img);
    // 流式下载时 img.src 是 blob: 地址，逻辑地址仍是原始 URL；
    // 统一记逻辑地址，看门狗和「同一张不重复请求」的判断才对得上
    img._loadedSrc = logicalSrc || img.src;
    img._wantedSrc = img._loadedSrc;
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
  abortImageFetch(img);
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
  img._partial = null;
  delete img.dataset.loadFailed;
  hideDlBadge(img);
  if (img._objectURL) {
    const prev = img._objectURL;
    img._objectURL = "";
    setTimeout(() => {
      try { URL.revokeObjectURL(prev); } catch (e) { /* ignore */ }
    }, 3000);
  }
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

/** 页面结构与脚本版本自检：浏览器缓存错位时（旧 index.html 配新 app.js），
 *  后面的绑定会取不到元素，表现成「按钮点了没反应」，这里直接说明原因。 */
function checkAssetFreshness() {
  const need = ["btn-autoplay", "autoplay-secs", "autoplay-hud",
    "browse-path", "btn-browse-mode", "chk-live"];
  const missing = need.filter((id) => !$(id));
  if (!missing.length) return;
  console.warn("[漫转写实] 页面结构与脚本版本不一致，缺少元素：", missing.join(", "));
  toast(`页面是旧版本（缺少 ${missing.join("、")}），请按 Ctrl+F5 强制刷新`,
    "err", 15000);
}

async function boot() {
  checkAssetFreshness();
  restoreLivePref();     // 即时预览开关（默认关闭）
  restoreAutoplaySecs(); // 自动播放的秒数（播放状态本身不恢复，避免一进页面就自动切）
  initImageZoom();
  initCompareLayout();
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
  const v = cfg.viewer || {};
  state.viewer = {
    mode: v.mode === "custom" ? "custom" : "output",
    custom: typeof v.custom === "string" ? v.custom : "",
    root: typeof v.root === "string" ? v.root : "",
    job: typeof v.job === "string" ? v.job : "",
    detected: typeof v.detected === "string" ? v.detected : "",
  };
  state.serverEpoch = cfg.server_epoch;

  // 远程访问与本机功能一致，仅保留一个「远程」标识方便区分来源
  document.body.classList.toggle("remote-mode", !state.localClient);
  const remoteTag = $("remote-tag");
  if (remoteTag) remoteTag.classList.toggle("hidden", state.localClient);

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
  applyDefaultOutputHints();
  applyWorkflowUI({ preferSaved: true });
  renderPresets("main");

  // 浏览目标：输出模式直接跟输出文件夹；自定义模式用记住的路径
  updateBrowseUI();
  applyBrowseTarget({ persist: false });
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
  renderFolderQueue(Array.isArray(s.folder_queue) ? s.folder_queue : []);
}

/* ---------------- 附加文件夹队列 ---------------- */

function renderFolderQueue(list) {
  if (Array.isArray(list)) {
    const sig = JSON.stringify(list);
    if (sig === state.folderQueueSig) return;
    state.folderQueueSig = sig;
    state.folderQueue = list;
  }
  const queue = Array.isArray(state.folderQueue) ? state.folderQueue : [];
  const countEl = $("folder-queue-count");
  if (countEl) countEl.textContent = queue.length ? `${queue.length} 个待处理` : "0 个待处理";
  const box = $("folder-queue-list");
  if (!box) return;
  box.classList.toggle("hidden", !queue.length);
  box.innerHTML = "";
  queue.forEach((pair, i) => {
    const item = document.createElement("div");
    item.className = "fq-item";
    const no = document.createElement("span");
    no.className = "fq-no";
    no.textContent = String(i + 1);
    const paths = document.createElement("div");
    paths.className = "fq-paths";
    const pin = document.createElement("span");
    pin.className = "fq-path mono";
    pin.textContent = pair.input_folder || "";
    pin.title = "输入：" + (pair.input_folder || "");
    const arrow = document.createElement("span");
    arrow.className = "fq-arrow";
    arrow.textContent = "→";
    const pout = document.createElement("span");
    pout.className = "fq-path mono";
    pout.textContent = pair.output_folder || "";
    pout.title = "输出：" + (pair.output_folder || "");
    paths.append(pin, arrow, pout);
    const del = document.createElement("button");
    del.className = "icon-btn tiny fq-del";
    del.type = "button";
    del.dataset.queueIndex = String(i);
    del.title = "从队列移除";
    del.setAttribute("aria-label", `移除队列第 ${i + 1} 项`);
    del.innerHTML = '<svg class="ic"><use href="#i-x"/></svg>';
    item.append(no, paths, del);
    box.appendChild(item);
  });
}

async function addFolderQueue() {
  const inp = $("queue-in-folder").value.trim();
  const out = $("queue-out-folder").value.trim();
  if (!inp) return toast("请先填写要加入队列的输入文件夹", "warn");
  const btn = $("btn-queue-add");
  if (btn.disabled) return;
  btn.disabled = true;
  const old = btn.textContent;
  btn.textContent = "加入中…";
  try {
    const d = await postJSON("/api/folder-queue/add", { input_folder: inp, output_folder: out });
    if (!d.ok) return toast(d.error || "加入队列失败", "err", 5200);
    renderFolderQueue(d.folder_queue || []);
    if (state.lastStatus) state.lastStatus.folder_queue = d.folder_queue || [];
    $("queue-in-folder").value = "";
    $("queue-out-folder").value = "";
    if (d.auto_started) {
      toast(`已加入并自动开始处理：${inp}`, "ok", 4600);
      pollStatusNow();
    } else if (d.auto_error) {
      toast(`已加入队列，但自动开始失败：${d.auto_error}`, "warn", 7000);
    } else {
      toast(`已加入队列（共 ${(d.folder_queue || []).length} 个待处理），当前文件夹跑完后自动接续`, "ok", 4200);
    }
    if (document.activeElement !== $("queue-out-folder")) $("queue-in-folder").focus();
  } catch (e) {
    toast("加入队列失败（连接中断）", "err", 5000);
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

async function removeFolderQueue(index) {
  try {
    const d = await postJSON("/api/folder-queue/remove", { index });
    if (!d.ok) return toast(d.error || "移除失败", "err", 4200);
    renderFolderQueue(d.folder_queue || []);
    if (state.lastStatus) state.lastStatus.folder_queue = d.folder_queue || [];
    toast("已从队列移除", "info", 2400);
  } catch (e) {
    toast("移除失败（连接中断）", "err", 4600);
  }
}

/** 文件夹队列接续到下一组时，把界面上的当前输入/输出文件夹同步过去 */
function syncActiveFolders(d) {
  if (!d.running || d.priority_only || d.queued_batch) return;
  const inp = String(d.input_folder || "").trim();
  const out = String(d.output_folder || "").trim();
  if (!inp || !out) return;
  const changedIn = normalizeFolderPath(inp) !== normalizeFolderPath($("in-folder").value);
  const changedOut = normalizeFolderPath(out) !== normalizeFolderPath($("out-folder").value);
  if (!changedIn && !changedOut) return;
  if (changedIn) $("in-folder").value = inp;
  if (changedOut) $("out-folder").value = out;
  if (state.settings) {
    if (changedIn) state.settings.input_folder = inp;
    if (changedOut) state.settings.output_folder = out;
    state.settings.start_index = 0;
    state.settings.resume_file = "";
  }
  $("start-index").value = 0;
  clearTimeout(state.folderTimer);
  refreshInputCount();
  updateFolderHints();
  updateBrowseUI();
  if (changedOut && browseMode() === "output") applyBrowseTarget();
  if (changedIn) toast(`已自动切换到下一个文件夹：${inp}`, "info", 4500);
  else if (changedOut) toast(`已使用默认输出文件夹：${out}`, "info", 4200);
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

/* ---------------- 默认输出目录与提示 ---------------- */

function defaultOutputRoot() {
  const root = state.config && typeof state.config.default_output_root === "string"
    ? state.config.default_output_root : "";
  return (root || "J:\\save\\现实\\test").replace(/[\\/]+$/, "");
}

function defaultOutputForInput(input) {
  const p = normalizeFolderPath(input);
  if (!p) return "";
  const parts = p.split(/[\\/]+/).filter(Boolean);
  const name = parts[parts.length - 1] || "";
  if (!name || /^[A-Za-z]:$/.test(name)) return "";
  return defaultOutputRoot() + "\\" + name;
}

function applyDefaultOutputHints() {
  const root = defaultOutputRoot();
  const outInp = $("out-folder");
  if (outInp) outInp.placeholder = `留空默认 ${root}\\<输入文件夹同名>`;
  const qOut = $("queue-out-folder");
  if (qOut) qOut.placeholder = "输出文件夹（可留空，默认同上）";
  const fqHint = $("fq-hint");
  if (fqHint) {
    fqHint.textContent = `可添加多组；前一组跑完自动接续下一组，运行中也能随时添加；输出留空默认 ${root}\\<输入文件夹同名>`;
  }
  updateFolderHints();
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

  // 输出文件夹留空时展示默认落点（<root>/<输入文件夹同名>）
  const outHint = $("out-hint");
  if (outHint) {
    const outVal = $("out-folder").value.trim();
    if (!outVal && folder) {
      const def = defaultOutputForInput(folder);
      outHint.textContent = def
        ? `输出留空 → 默认写入 ${def}；目录内自动写入 task_info.json（启动时间、模型、提示词等，随参数实时更新）`
        : "生成图与原图副本会分开放置";
      outHint.classList.remove("warn");
    } else {
      outHint.textContent = "生成图与原图副本会分开放置；目录内自动写入 task_info.json（启动时间、模型、提示词等，随参数实时更新）";
      outHint.classList.remove("warn");
    }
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
    const skipped = Number(d.skipped) || 0;
    const skipNote = skipped > 0
      ? `；进度之前有 ${skipped} 张缺口（索引 ${d.gap_indexes.join("、")}`
        + `${skipped > 20 ? " …" : ""}）不会自动重做`
      : "";
    if (d.all_done) {
      toast(`输出文件夹里 ${d.total} 张已全部生成，无需续跑`, "info", 6000);
      return;
    }
    if (d.at_end) {
      // 后面都已生成，只剩中间缺口：不能把索引指过去（会把后面的重做一遍）
      toast(`后续已全部生成，只剩中间 ${Number(d.gaps)} 张缺口`
        + `（最早索引 ${d.first_missing_index}）；起始索引保持不变。`
        + `确实要补这些缺口，就手动把起始索引设成 ${d.first_missing_index}`,
        "warn", 9000);
      return;
    }
    $("start-index").value = d.index;
    if (!state.settings) state.settings = {};
    state.settings.start_index = d.index;
    if (d.settings) mergeServerMeta(d.settings);
    updateFolderHints();
    toast(`已完成 ${d.processed}/${d.total} 张，已填入第 ${d.index + 1} 张`
      + `（索引 ${d.index}）${skipNote}`, "ok", 6500);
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
  const cur = state.lastStatus || {};
  // 仅插队重生成运行期间（且还没排上批量任务）允许点开始：排队等重生成结束
  const queueBehindPriority = !!(cur.running && cur.priority_only
    && !cur.queued_batch && cur.phase !== "stopping");
  if (state.phase !== "idle" && !queueBehindPriority) return;
  const s = collectSettings();
  const pendingQueue = Array.isArray(cur.folder_queue) ? cur.folder_queue.length
    : (Array.isArray(state.settings && state.settings.folder_queue)
      ? state.settings.folder_queue.length : 0);
  if (!s.input_folder && !pendingQueue) return toast("请先选择输入文件夹", "err");

  state.startPending = true;
  $("btn-start").disabled = true;
  $("btn-start").textContent = "正在启动…";
  let started = false;
  try {
    const d = await postJSON("/api/run/start", { settings: s });
    if (!d.ok) {
      toast(d.error || "启动失败", "err", 6500);
      return;
    }
    started = true;
    if (d.queued) {
      toast("已排队：插队重生成结束后自动开始批量处理", "info", 5200);
    } else {
      // 清掉最新组快照，让下一轮轮询把新出现的组补进抽屉列表（不跳位置）。
      state.lastPairKey = "";
      toast("已开始处理", "ok");
    }
    // 输出模式：开始处理时把浏览目标对齐到这次的输出文件夹；
    // 自定义模式不动，继续看用户指定的那个文件夹。
    if (s.output_folder) {
      $("out-folder").value = s.output_folder;
      if (browseMode() === "output") await applyBrowseTarget();
    }
    await syncAfterRunStart();
    pollComfy();
    pollStatusNow();
  } catch (e) {
    toast("启动请求失败，请检查服务端连接", "err", 6000);
  } finally {
    state.startPending = false;
    if (!started) {
      if (state.lastStatus) {
        updateRunCard(state.lastStatus);
        syncControls(state.lastStatus);
      } else {
        $("btn-start").disabled = false;
        $("btn-start").textContent = "▶ 开始处理";
      }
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
  const queued = !!(state.lastStatus && state.lastStatus.queued_batch);
  const msg = queued
    ? "确定停止处理吗？\n当前图片会中断，排队中的批量任务也会取消；断点会保留，下次可从同一张继续。"
    : "确定停止处理吗？\n当前图片会中断，断点会保留，下次可从同一张继续。";
  if (!window.confirm(msg)) {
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
      retryFailedImages(["img-input", "img-output", "lightbox-img"]);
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
  const wasQueued = !!(state.lastStatus && state.lastStatus.queued_batch);
  state.lastStatus = d;
  state.phase = d.phase;
  state.prevPhase = d.phase;

  appendLogs(d.logs || []);
  state.logSeq = Number(d.last_seq) || state.logSeq;

  updatePhaseUI(d);
  syncActiveFolders(d);
  if (Array.isArray(d.folder_queue)) renderFolderQueue(d.folder_queue);
  updateRunCard(d);
  updateDock(d);
  updatePriorityBar(d);
  syncControls(d);
  syncGenProgress(d);

  // 运行结束的瞬间：同步断点参数 + 刷新预览
  if (ACTIVE_PHASES.has(prev) && d.phase === "idle") {
    onRunFinished(d);
  }
  // 排队状态变化提示：重生成结束后排队批量任务自动接手 / 被取消
  if (wasQueued && !d.queued_batch) {
    if (d.running && !d.priority_only) {
      toast("排队的批量任务已自动开始处理", "ok", 4200);
    } else if (!d.running) {
      toast("排队中的批量任务已取消", "warn", 4200);
    }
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
  } else if (d.priority_only) {
    toast(`已停止：${d.last_summary || "插队重生成"}`, "warn", 7000);
  }
  setSaveState(`已更新 ${fmtClock(new Date())}`);

  // 有失败时自动展开日志分组，方便直接看到原因
  if ((Number(d.fail) || 0) > 0) {
    setGroupCollapsed("log", false);
    const box = $("log-box");
    requestAnimationFrame(() => { box.scrollTop = box.scrollHeight; });
  }
  // 任务结束只刷新数据，不挪浏览位置：以前这里清 lastPairKey + 强制刷新，
  // 结果正在看历史图也会被一把拉到最新一张。是否跳到最新只由用户点
  // 「刷新」按钮决定，这里连列表都只做增量刷新。
  refreshPairState();
  ensurePairs(true).then((pairs) => {
    if (state.drawerOpen && state.viewer.job) renderPairList(pairs);
  });
}

function updatePhaseUI(d) {
  const phase = d.phase || "idle";
  const pill = $("phase-pill");
  pill.className = `phase-pill ${phase}`;
  $("phase-text").textContent = PHASE_LABEL[phase] || "空闲";
  document.body.dataset.phase = phase;
  const cmp = $("compare");
  cmp.classList.toggle("running", phase === "running");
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
  const prioActive = d.priority_active;
  const prioCount = Array.isArray(d.priority) ? d.priority.length : 0;
  const prioritySession = !!prioActive || !!d.priority_only;
  const queuedBatch = !!d.queued_batch;
  // 本次服务进程还没跑过任务时，用持久化的上次运行摘要填充进度；
  // 插队运行有自己的摘要，不借用主批次的历史进度
  const hist = (total || prioritySession) ? null : idleHistory(d);

  $("rail-phase-text").textContent = PHASE_LABEL[phase] || "空闲";
  $("rail-phase-text").className = phase;

  $("run-stats").textContent = total
    ? `成功 ${d.success} · 失败 ${d.fail}`
    : (prioActive || d.priority_only)
      ? `插队成功 ${Number(d.priority_done) || 0} · 失败 ${Number(d.priority_fail) || 0}`
      : (hist && hist.fromLastRun
        ? `上次 成功 ${hist.success} · 失败 ${hist.fail}`
        : "—");

  const bar = $("rail-progress");
  if (phase === "paused") bar.className = "progress " + phase;
  else if (phase === "stopping") bar.className = "progress stopping";
  else if (phase === "running") bar.className = "progress running";
  else if (phase === "idle" && d.completed) {
    const failed = (Number(d.fail) || 0)
      + (Number(d.priority_fail) || 0);
    bar.className = failed > 0
      ? "progress warn-done"
      : "progress completed";
  } else if (phase === "idle" && hist) {
    bar.className = hist.completed ? "progress completed" : "progress";
  } else bar.className = "progress";

  const pct = total
    ? Math.min(100, Math.max(0, Number(d.progress) || 0))
    : prioritySession
      ? 0
      : (hist && hist.total ? Math.min(100, hist.done / hist.total * 100) : 0);
  $("rail-progress-fill").style.width = pct + "%";

  let text = "准备就绪";
  if (total) {
    if (phase === "running") {
      text = prioActive
        ? `${Math.min(index + 1, total)}/${total} · 插队重生成 ${prioActive.name}`
        : `${Math.min(index + 1, total)}/${total} · ${d.current_file || ""}`;
    } else if (phase === "paused") {
      text = `已暂停 · ${Math.min(index + 1, total)}/${total}`;
    } else if (phase === "stopping") {
      text = "正在停止…";
    } else {
      text = d.last_summary || (d.completed ? "全部完成" : "准备就绪");
      if (prioCount) text += ` · 待执行 ${prioCount} 张`;
    }
  } else if (prioActive) {
    text = `插队重生成 · ${prioActive.name}`
      + (queuedBatch ? " · 批量已排队" : "");
  } else if (prioCount) {
    text = `待执行 ${prioCount} 张 · ${phase === "running" ? "准备中" : "等待开始"}`
      + (queuedBatch ? " · 批量已排队" : "");
  } else if (queuedBatch) {
    text = `批量任务已排队 · 共 ${queuedBatch.total} 张`;
  } else if (d.priority_only && d.last_summary) {
    text = d.last_summary;
  } else if (hist) {
    text = hist.completed
      ? `上次完成：共 ${hist.total} 张`
      : `上次进度 ${hist.done}/${hist.total} · 下次从第 ${hist.done + 1} 张继续`;
  }
  const fqCount = Array.isArray(d.folder_queue) ? d.folder_queue.length : 0;
  if (fqCount > 0 && !queuedBatch) text += ` · 队列 ${fqCount} 个文件夹`;
  $("rail-progress-text").textContent = text;
  $("rail-progress-text").title = (hist && hist.finishedAt)
    ? `${text} · ${fmtTime(hist.finishedAt)}`
    : text;
  updateElapsed(d);

  const startBtn = $("btn-start");
  const priorityOnlyRun = !!d.priority_only && !!d.running;
  if (state.startPending) {
    startBtn.textContent = "正在启动…";
    startBtn.title = "";
  } else if (queuedBatch) {
    startBtn.textContent = "● 批量已排队";
    startBtn.title = "插队重生成结束后会自动开始排队中的批量任务；点停止可取消";
  } else if (phase === "idle") {
    startBtn.textContent = "▶ 开始处理";
    startBtn.title = "";
  } else if (phase === "stopping") {
    startBtn.textContent = "正在停止…";
    startBtn.title = "";
  } else if (priorityOnlyRun) {
    startBtn.textContent = "▶ 开始处理（排队）";
    startBtn.title = "当前正在插队重生成：点击后批量任务排队，等重生成结束自动开始";
  } else {
    startBtn.textContent = "● 处理中";
    startBtn.title = "";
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
  const prioActive = d.priority_active;
  const prioCount = Array.isArray(d.priority) ? d.priority.length : 0;
  const prioritySession = !!prioActive || !!d.priority_only;
  const queuedBatch = !!d.queued_batch;
  const hist = (total || prioritySession) ? null : idleHistory(d);
  let text = "准备就绪";
  if (total) {
    if (phase === "idle") {
      text = d.last_summary || (d.completed ? "全部完成" : "准备就绪");
      if (prioCount) text += ` · 待执行 ${prioCount} 张`;
    } else if (phase === "paused") text = `已暂停 · ${Math.min(d.index + 1, total)}/${total}`;
    else if (phase === "stopping") text = "正在停止…";
    else if (prioActive) text = `插队 · ${prioActive.name}`;
    else text = `${Math.min(d.index + 1, total)}/${total} · ${d.current_file || ""}`;
  } else if (prioActive) {
    text = `插队 · ${prioActive.name}` + (queuedBatch ? " · 批量已排队" : "");
  } else if (prioCount) {
    text = `待执行 ${prioCount} 张` + (queuedBatch ? " · 批量已排队" : "");
  } else if (queuedBatch) {
    text = `批量已排队 · ${queuedBatch.total} 张`;
  } else if (d.priority_only && d.last_summary) {
    text = d.last_summary;
  } else if (hist) {
    text = hist.completed
      ? `上次完成 · ${hist.total} 张`
      : `上次进度 ${hist.done}/${hist.total}`;
  }
  $("dock-stats").textContent = text;
  const pct = total
    ? Math.min(100, Math.max(0, Number(d.progress) || 0))
    : prioritySession
      ? 0
      : (hist && hist.total ? Math.min(100, hist.done / hist.total * 100) : 0);
  $("dock-fill").style.width = pct + "%";

  const btn = $("dock-action");
  const priorityOnlyRun = !!d.priority_only && !!d.running;
  if (queuedBatch && phase !== "stopping") { btn.textContent = "已排队"; btn.disabled = true; }
  else if (priorityOnlyRun && !d.stopping) { btn.textContent = "开始"; btn.disabled = false; }
  else if (phase === "running") { btn.textContent = "暂停"; btn.disabled = false; }
  else if (phase === "paused") { btn.textContent = "继续"; btn.disabled = false; }
  else if (phase === "stopping") { btn.textContent = "停止中"; btn.disabled = true; }
  else { btn.textContent = "开始"; btn.disabled = false; }
}

function syncControls(d) {
  const active = !!d.running;
  const priorityOnly = active && !!d.priority_only;
  const queuedBatch = !!d.queued_batch;
  // 仅插队重生成运行期间（尚未排队批量任务、也不在停止中）照常解锁批量参数，
  // 方便边等重生成边配好批量任务并点「开始处理」排队
  const priorityConfigurable = priorityOnly && !queuedBatch && !d.stopping;
  const locked = active && !priorityConfigurable;
  for (const id of ["in-folder", "out-folder", "comfy-input-folder",
    "control-pool-folder", "workflow", "start-index", "chk-shuffle",
    "chk-control-pool"]) {
    $(id).disabled = locked;
  }
  document.querySelectorAll('[data-browse="input"],[data-browse="output"],[data-browse="comfy-input"],[data-browse="control-pool"]').forEach((b) => {
    b.disabled = locked;
  });
  $("btn-auto-resume").disabled = locked || !!state.autoResumeBusy;
  $("btn-reload").disabled = active;
  $("btn-start").disabled = locked || state.startPending;
  $("btn-pause").disabled = !active || d.paused || d.stopping;
  // 只有暂停态展示「继续」；其它状态直接隐藏，不占位也不留一个灰掉的按钮
  const canResume = active && !!d.paused && !d.stopping;
  $("btn-resume").disabled = !canResume;
  $("btn-resume").classList.toggle("hidden", !canResume);
  $("btn-stop").disabled = !active || d.stopping;
  updateRequeueButton();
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
    retryFailedImages(["img-input", "img-output", "lightbox-img"]);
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
  // 未选择目录时无需轮询（远程首次进入由服务端回填当前输出目录）
  if (!state.viewer.job && state.localClient) {
    updateStageInfo(null);
    if (!state.viewing) renderEmpty("选择输出文件夹后，这里会自动显示对比图");
    updateNavButtons([], -1);
    return;
  }
  const jobNow = state.viewer.job;
  // 始终告诉服务端当前看的是哪一对，拿回它的最新状态。
  // 被重生成的可能不是最新那一组，得靠 view_pair 原地刷新
  const viewName = state.viewing ? state.viewing.name : "";
  let listDirty = false;
  try {
    const d = await getJSON(
      `/api/state?root=${encodeURIComponent(state.viewer.root)}`
      + `&job=${encodeURIComponent(state.viewer.job)}`
      + (viewName ? `&view=${encodeURIComponent(viewName)}` : ""), 12000);
    if (jobNow !== state.viewer.job) return; // 期间切换了任务文件夹
    // 服务端会把自动识别的输出目录回填到 job/root，这里同步用于拼图片 URL
    if (!state.viewer.job && d.job) {
      state.viewer.job = d.job;
      state.viewer.root = d.root || d.job;
    }
    state.pairState = d;
    updateStageInfo(d);
    // 列表始终按生成顺序；自动刷新不会跟随或跳到最新——
    // 只有用户主动点「刷新」按钮才跳。
    const latest = d.latest;
    let latestChanged = false;
    if (latest) {
      const key = `${latest.name}@${Math.round(latest.max_mtime || 0)}`;
      if (key !== state.lastPairKey) {
        state.lastPairKey = key;
        listDirty = true;
        latestChanged = true;
      }
    } else if (state.lastPairKey) {
      state.lastPairKey = "";
      listDirty = true;
      latestChanged = true;
    }

    // 即时预览（开关开启）：最新一张有变化时，把画面覆盖成它，
    // 导航坐标仍停在原先看的那张，同时把新图插到当前预览图后面
    // （showLatestOverlay 记录插入位置），按 ↑↓ 从旧坐标切的下一张就是它。
    // 自动播放期间不生效：正在按顺序一张张看，不能被新图反复插进来打乱。
    if (state.livePreview && !state.autoplay.on && latestChanged && latest
        && state.viewing && state.viewing.name !== latest.name
        && !isPairPending(state.viewing.name)) {
      await showLatestOverlay(latest);
      if (jobNow !== state.viewer.job) return;
    }

    if (!state.viewing) {
      // 还没有画面（刚进页面 / 刚切目录）：先填一张，之后位置就交给你
      if (latest) {
        cachePairRecord(latest);
        renderPair(latest, { flash: false });
        updateNavFromCache();
      } else {
        renderEmpty();
        // 最后一张被删除时列表缓存也要跟着清掉，否则抽屉还留着已删的组
        if (state.pairs && state.pairs.length) {
          const pairs = await ensurePairs(true);
          if (jobNow !== state.viewer.job) return;
          if (state.drawerOpen) renderPairList(pairs);
        }
      }
    } else if (d.view_pair && state.viewing.name === viewName) {
      // 正在看的那一组被重新生成（mtime 变化）或强制刷新：原地更新内容，
      // 浏览位置绝不被拉走——刷新 ≠ 跳最新
      if (force || pairStateKey(d.view_pair) !== pairStateKey(state.viewing)) {
        const prevViewing = state.viewing;
        cachePairRecord(d.view_pair);
        // 当前组被重生成：新生成图写入 target。若正「只看原图」，
        // 生成图那侧是隐藏的，画面看起来毫无变化，自动切到只看生成图。
        if (targetUpdated(prevViewing, d.view_pair)) revealGeneratedOutput();
        // 正在显示的是「即时预览覆盖的最新图」时，刷新内容不能把导航坐标挪到最新
        renderPair(d.view_pair, { flash: true, keepAnchor: !!state.overlayName });
        listDirty = true;
      }
    } else if (viewName && !d.view_pair) {
      // 正在重新生成的那一对：target 在生成过程中会被重写，扫描时会短暂
      // 看不到它。这不是被删除，保持当前画面等新图出来，
      // 不要把浏览位置跳到相邻一张（生成完再原地刷新）。
      if (!isPairPending(viewName)) {
        // 覆盖显示的最新一张被删掉：先退回原来的导航坐标，别停在已删的画面上
        if (state.overlayName && state.overlayName === viewName) {
          state.overlayName = "";
          const back = state.anchor;
          const pairs = await ensurePairs(true);
          if (jobNow !== state.viewer.job) return;
          if (state.drawerOpen) renderPairList(pairs);
          const bi = back ? pairs.findIndex((p) => p.name === back.name) : -1;
          if (bi >= 0) {
            renderPair(pairs[bi], { flash: false });
            updateNavButtons(pairs, bi);
            // 覆盖图被删同样是删除，别让下一轮轮询把它上面的新图再覆盖上来
            syncLatestKey(pairs);
          } else if (pairs.length) {
            renderPair(pairs[pairs.length - 1], { flash: false });
            updateNavButtons(pairs, pairs.length - 1);
            syncLatestKey(pairs);
          } else {
            state.lastPairKey = "";
            renderEmpty("这一组已删除，目录里没有其他对比图");
            updateNavButtons([], -1);
            updateRequeueButton();
          }
          return;
        }
        // 正在看的这一对已被删除（可能是别的浏览器删的）：就近切到相邻一张
        const stale = state.pairs || [];
        let oldIdx = stale.findIndex((x) => x.name === viewName);
        const pairs = await ensurePairs(true);
        if (jobNow !== state.viewer.job) return;
        if (state.drawerOpen) renderPairList(pairs);
        if (!pairs.length) {
          state.lastPairKey = "";
          renderEmpty("这一组已删除，目录里没有其他对比图");
          updateNavButtons([], -1);
          updateRequeueButton();
        } else {
          if (oldIdx < 0) oldIdx = pairs.findIndex((x) => x.name === viewName);
          // 列表里也找不到这一组，多半只是扫描瞬时没命中（target 正在重写），
          // 保持当前画面别动；以前这里会取「最后一组」，看起来就像莫名跳到最新
          if (oldIdx >= 0) {
            const i = Math.min(oldIdx, pairs.length - 1);
            renderPair(pairs[i], { flash: false });
            updateNavButtons(pairs, i);
            // 别处删掉了最新那组也属于「删除」，不该触发即时预览跳最新
            syncLatestKey(pairs);
          }
        }
      }
    }

    // 抽屉打开时按需重排：列表始终是生成顺序（新的在末尾，重生成的会
    // 按新时间排到末尾）；正在拖拽列表时先记下来，松手后一次性补上
    if (listDirty && state.drawerOpen) {
      const pairs = await ensurePairs(true);
      if (jobNow !== state.viewer.job || !state.drawerOpen) return;
      if (pairListSignature(pairs) !== state.pairListSig) {
        if ($("pair-list").classList.contains("dragging")) {
          vl.deferred = pairs;
        } else {
          renderPairList(pairs);
        }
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
    // 超过各自阈值也视为卡住，避免浏览器挂起却不触发 error。
    // 生成图原图很大，阈值由 loadImage 按超时写成 _stallAfterMs，别用一刀切的 20 秒。
    return !!(img._wantedSrc && img._loadedSrc !== img._wantedSrc
      && first && now - first > (Number(img._stallAfterMs) || 20000));
  });
}

let previewRecoveryTimer = null;
let previewRecoveryAt = 0;
let previewRecoveryBusy = false;

/** 自动执行一次强制刷新数据（只刷新，不跳最新）；10 秒内最多触发一次 */
async function runPreviewRecovery() {
  if (previewRecoveryBusy) return;
  previewRecoveryBusy = true;
  previewRecoveryAt = Date.now();
  console.warn("[预览恢复] 预览图加载异常，自动强制刷新数据（不跳最新）");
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

/** 主预览重试失败或请求长时间挂起时，自动强制刷新数据（不跳最新） */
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
  // 生成时间可能变了（重生成），下次翻页时重新拉一遍完整列表并排回生成顺序
  state.pairsAt = 0;
}

function updateStageInfo(d) {
  const job = state.viewer.job;
  const local = state.localClient;
  let text = "未选择对比图目录";
  let count = 0;
  if (job && d) {
    if (!d.exists) {
      text = "任务文件夹不存在或已被删除";
    } else if (!d.count) {
      text = "共 0 组对比图 · 等待处理输出…";
    } else {
      count = d.count;
      text = `共 ${d.count} 组 · 最新 ${d.latest ? d.latest.name : "—"}`
        + ` · 更新于 ${d.latest ? fmtTime(d.latest.max_mtime) : "—"}`;
    }
  } else if (job) {
    text = "正在读取对比图…";
  }
  $("stage-info").textContent = text;
  $("stage-info").title = text;
  $("pair-badge").textContent = String(count);

  const now = new Date();
  const liveText = state.livePreview
    ? (state.autoplay.on ? " · 即时预览暂停（播放中）"
      : (state.overlayName ? " · 即时预览：覆盖最新（插在当前图后）" : " · 即时预览"))
    : "";
  const playText = state.autoplay.on
    ? ` · 自动播放 ${state.autoplay.secs}s（剩余 ${autoplayRemaining()}s · Esc 停止 · 删除已屏蔽）`
    : "";
  const delText = state.autoplay.on ? "" : " · Backspace 删除（弹窗确认）";
  $("status-bar").textContent = (job
    ? `${text} · 生成顺序${liveText}${playText} · 扫描 ${fmtClock(now)} · ↑↓ 切换 · 空格 重生成 · Tab 沉浸/全屏${delText}`
    : "先在左侧选择输出文件夹，或指定一个包含 control/ 与 target/ 的目录")
    + (local ? "" : " · 远程访问（图片经转发链路传输）");
}

function renderPair(pair, { flash = true, keepAnchor = false } = {}) {
  resetImageZooms();
  // 正常切图：导航坐标跟着走，覆盖显示结束。
  // keepAnchor：即时预览覆盖展示最新图，坐标仍留在之前看的那张。
  if (!keepAnchor) {
    state.overlayName = "";
    state.anchor = pair;
  } else if (!state.anchor || state.anchor.name === pair.name) {
    state.anchor = pair; // 没有旧坐标可用时，只能以这一张为准
  }
  state.viewing = pair;
  // 确认框还开着时切到了别的对比组（抽屉点选或跳最新）：收起，避免删错/重生成错对象
  if (state.delAsk && state.delAsk.name !== pair.name) closeDeleteConfirm();
  if (state.reqAsk && state.reqAsk.name !== pair.name) closeRequeueConfirm();
  renderSide("input", "control", pair);
  renderSide("output", "target", pair);
  updateCompareOrientation();
  $("meta-input").textContent = pair.name + (pair.control_mtime ? " · " + fmtTime(pair.control_mtime) : "");
  $("meta-output").textContent = pair.name + (pair.target_mtime ? " · " + fmtTime(pair.target_mtime) : "");
  updateNavFromCache();
  updateRequeueButton();
  if (flash) flashCompare();
}

/** 即时预览：把最新一张覆盖显示到当前画面，导航坐标保持不动；
 *  同时把这一组插到「当前屏幕上这张」之后（列表与 ↑↓ 顺序），
 *  之后按 ↑↓ 从旧坐标切时，下一张就是新图。 */
async function showLatestOverlay(pair) {
  const afterPair = state.viewing;   // 覆盖前的当前预览图（插入锚点）
  // 正在「只看原图」时生成图一侧被隐藏，即时预览的新图会完全看不见，
  // 画面像卡住一样；自动切到「只看生成图」把新图露出来。
  revealGeneratedOutput();
  if (!state.anchor || state.anchor.name === pair.name) {
    // 没有旧坐标（或本来就在看最新）：按普通切图处理
    renderPair(pair, { flash: true });
    return;
  }
  pinAfterPreview(pair, afterPair);
  state.overlayName = pair.name;
  cachePairRecord(pair);
  renderPair(pair, { flash: true, keepAnchor: true });
  // 列表缓存也要跟上（applyLivePins 会把新组排在当前预览图后面），
  // 否则按 ↑↓ 时列表里还没有刚出现的这组
  await ensurePairs(true);
  if (state.drawerOpen) renderPairList(state.pairs || []);
  updateNavFromCache();
  if (state.pairState) updateStageInfo(state.pairState);
}

function renderSide(id, side, pair) {
  const img = $("img-" + id);
  const ph = $("ph-" + id);
  const has = pair["has_" + side];
  if (has) {
    ph.classList.add("hidden");
    img.classList.remove("hidden");
    // 对比组只展示已生成的条目，两侧都直接走输出文件夹里的文件
    const url = imgURL(state.viewer.job, side, pair[side + "_name"], pair[side + "_mtime"]);
    // 自动刷新重绘同一对图时，已经成功加载且地址没变的一侧保持原样，
    // 不再重新请求，避免图片闪一下或者被重试请求"顶掉"
    if (img._loadedBase === url && img.naturalWidth > 0) {
      ph.classList.add("hidden");
      img.classList.remove("hidden");
      return;
    }
    loadImage(img, url, {
      widths: previewWidths(side),
      // 生成图发原图，允许更长的单次加载时间
      timeout: side === "target" ? IMG_LOAD_TIMEOUT_TARGET : IMG_LOAD_TIMEOUT,
      // 远程走流式下载：能显示已下载多少，且只按「多久没新字节」判死
      stream: !state.localClient,
      idleTimeout: side === "target" ? IMG_STREAM_IDLE_TARGET : IMG_STREAM_IDLE,
      onProgress: (pct, got, total) => {
        showDlBadge(img, total > 0
          ? `下载中 ${pct}% · ${fmtBytes(got)} / ${fmtBytes(total)}`
          : `下载中 ${fmtBytes(got)}`);
      },
      onLoad: () => {
        img.classList.remove("hidden");
        ph.classList.add("hidden");
        updateCompareOrientation();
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
    ph.textContent = side === "control" ? "原图缺失" : "生成图缺失";
    ph.classList.remove("hidden");
  }
}

function renderEmpty(msg) {
  resetImageZooms();
  // 没有可播放的画面了：自动播放安静停下，别留一个空转的计时器
  if (state.autoplay.on) stopAutoplay("", { quiet: true });
  state.viewing = null;
  state.anchor = null;
  state.overlayName = "";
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
  updateRequeueButton();
  updateCompareOrientation();
}

/* ---------------- 插队重生成 ---------------- */

function updateRequeueButton() {
  const btn = $("btn-requeue");
  if (!btn) return;
  const pair = state.viewing;
  // 已有这组的任务（排队中 / 正在重新生成）就别再显示可点，避免重复添加
  const queued = !!(pair && isPairPending(pair.name));
  const disabled = state.requeuePending || queued
    || state.phase === "stopping"
    || !state.viewer.job || !pair || !pair.has_control;
  btn.disabled = disabled;
  btn.textContent = state.requeuePending ? "加入中…"
    : (queued ? "⏳ 已在队列" : "⏭ 重生成");
  btn.title = queued
    ? `「${pair.name}」已在待执行列表或正在重新生成，不会重复添加`
    : (!pair || !pair.has_control)
      ? "当前对比组没有可用的原图"
      : `将「${pair.name}」的原图加入待执行列表，重新生成并覆盖对应生成图（插队为下一张）；快捷键：空格`;
}

async function requeueCurrent(pair = state.viewing, promptOverride = "") {
  if (state.requeuePending) return;
  if (!state.viewer.job) return toast("请先选择对比图目录", "warn");
  if (!pair) return toast("当前没有可重新生成的对比组", "warn");
  if (!pair.has_control) return toast("这一对没有原图，无法重新生成", "warn");
  if (state.phase === "stopping") return toast("任务正在停止，请稍后再试", "warn");

  state.requeuePending = true;
  updateRequeueButton();
  try {
    const payload = {
      job: state.viewer.job,
      name: pair.name,
      control_name: pair.control_name || "",
      from_input: !!pair.control_from_input,
      settings: collectSettings(),
    };
    // 弹窗里改过的提示词只随这一条任务提交，不写回右侧参数
    const override = String(promptOverride || "").trim();
    if (override) payload.prompt = override;
    const d = await postJSON("/api/requeue", payload);
    if (!d.ok) return toast(d.error || "加入待执行失败", "err", 6500);
    // 服务端发现已有这张的任务时返回 duplicate，不新增，只用 warn 提示
    const suffix = !d.duplicate && override ? " · 本次使用修改后的提示词" : "";
    toast((d.message || `已加入待执行：${pair.name}`) + suffix,
      d.duplicate ? "warn" : "ok", 5200);
    state.prioritySig = "";
    pollStatusNow();
  } catch (e) {
    toast("加入待执行失败（连接中断）", "err", 6000);
  } finally {
    state.requeuePending = false;
    updateRequeueButton();
  }
}

/** 打开居中的重生成确认框：防止误触，只有点按钮 / 再按一次空格 / 方向键切图才消失 */
function openRequeueConfirm(pair) {
  if (!state.viewer.job) return toast("请先选择对比图目录", "warn");
  if (!pair) return toast("当前没有可重新生成的对比组", "warn");
  if (state.reqAsk && state.reqAsk.name === pair.name) return;
  // 已有这组的任务就不再弹确认框，免得确认完发现是重复添加
  if (isPairPending(pair.name)) {
    return toast(`「${pair.name}」已在待执行列表或正在重新生成，不会重复添加`, "warn", 3600);
  }
  if (state.delAsk) closeDeleteConfirm();   // 两个确认框互斥
  if (!pair.has_control) return toast("这一对没有原图，无法重新生成", "warn");
  if (state.phase === "stopping") return toast("任务正在停止，请稍后再试", "warn");
  if (state.requeuePending) return;
  state.reqAsk = pair;
  state.reqFocus = document.activeElement;
  $("req-name").textContent = pair.name;
  // 预填当前提示词作为基准：不修改就跟随右侧参数；改过才只对本张生效
  const basePrompt = ($("prompt") && $("prompt").value) || "";
  state.reqPromptBase = basePrompt;
  $("req-prompt").value = basePrompt;
  if ($("req-preset-new")) $("req-preset-new").value = "";
  renderPresets("req");
  // 缩略图与删除确认框同源，核对时能直接看清是哪两张
  setDelThumb($("req-img-control"), pair.control_name
    ? thumbURL(state.viewer.job, "control", pair.control_name, pair.control_mtime, 360)
    : "");
  setDelThumb($("req-img-target"), pair.target_name
    ? thumbURL(state.viewer.job, "target", pair.target_name, pair.target_mtime, 360)
    : "");
  $("req-modal").classList.remove("hidden");
  updateScrim();
  // 默认焦点在「取消」：进页面顺手敲空格不会误重生成
  requestAnimationFrame(() => {
    if (state.reqAsk) $("btn-req-cancel").focus();
  });
}

function closeRequeueConfirm() {
  if (!state.reqAsk) return;
  state.reqAsk = null;
  state.reqPromptBase = "";
  $("req-modal").classList.add("hidden");
  updateScrim();
  const back = state.reqFocus;
  state.reqFocus = null;
  if (back && back.isConnected && typeof back.focus === "function") {
    try { back.focus({ preventScroll: true }); } catch (e) { /* ignore */ }
  }
}

/** 真正执行重生成：点「确认重生成」或弹窗里再按一次空格 */
function confirmRequeuePrompt() {
  const pair = state.reqAsk;
  if (!pair) return;
  const typed = String(($("req-prompt") && $("req-prompt").value) || "").trim();
  const base = String(state.reqPromptBase || "").trim();
  // 留空或与当前提示词一致：视为未修改，沿用执行时的当前提示词
  const override = typed && typed !== base ? typed : "";
  closeRequeueConfirm();
  requeueCurrent(pair, override);
}

/** 空格触发重生成前的可用性判断（与按钮 disabled 条件一致） */
function requeueBlockedReason() {
  if (state.requeuePending) return "正好在加入待执行，请稍等";
  if (state.phase === "stopping") return "任务正在停止，请稍后再试";
  if (!state.viewer.job) return "请先选择对比图目录";
  if (!state.viewing) return "当前没有可重新生成的对比组";
  if (isPairPending(state.viewing.name)) {
    return `「${state.viewing.name}」已在待执行列表或正在重新生成，不会重复添加`;
  }
  if (!state.viewing.has_control) return "这一对没有原图，无法重新生成";
  return "";
}

function prioritySignature(items, active) {
  const parts = [active
    ? `a${active.id}:${active.name}:${active.prompt ? "p" : ""}`
    : "a"];
  for (const it of items) {
    parts.push(`${it.id}:${it.name}:${it.prompt ? "p" : ""}`);
  }
  return parts.join("|");
}

/** 这一组是否正在重新生成（排队中或正在出图） */
function isPairPending(name) {
  if (!name) return false;
  const act = state.priorityActive;
  if (act && act.name === name) return true;
  return (state.priority || []).some((it) => it && it.name === name);
}

/** 同步服务端插队队列：待执行条与每个任务的移除按钮 */
function updatePriorityBar(d) {
  const items = Array.isArray(d.priority) ? d.priority : [];
  const active = d.priority_active || null;
  state.priority = items;
  state.priorityActive = active;
  const bar = $("priority-bar");
  if (!bar) return;
  const show = items.length > 0 || !!active;
  bar.classList.toggle("hidden", !show);
  if (!show) {
    if (state.prioritySig !== "") {
      state.prioritySig = "";
      $("priority-items").innerHTML = "";
    }
    return;
  }
  const sig = prioritySignature(items, active);
  if (sig === state.prioritySig) return;
  state.prioritySig = sig;

  const box = $("priority-items");
  box.innerHTML = "";
  if (active) {
    const chip = document.createElement("span");
    chip.className = "priority-chip active";
    chip.title = `正在插队生成：${active.name}`;
    const name = document.createElement("span");
    name.className = "pname";
    name.textContent = active.name;
    chip.append("生成中 · ", name);
    if (active.prompt) {
      const mark = document.createElement("span");
      mark.className = "pnote";
      mark.textContent = "改词";
      mark.title = "本次任务使用了单独修改的提示词";
      chip.appendChild(mark);
    }
    box.appendChild(chip);
  }
  for (const it of items) {
    const chip = document.createElement("span");
    chip.className = "priority-chip";
    chip.title = `待执行：${it.name}\n${it.job || ""}`
      + (it.prompt ? `\n本次提示词：${it.prompt}` : "");
    const name = document.createElement("span");
    name.className = "pname";
    name.textContent = it.name;
    if (it.prompt) {
      const mark = document.createElement("span");
      mark.className = "pnote";
      mark.textContent = "改词";
      mark.title = "本次任务使用了单独修改的提示词";
      chip.appendChild(mark);
    }
    const del = document.createElement("button");
    del.type = "button";
    del.className = "prio-del";
    del.title = "从待执行列表移除";
    del.setAttribute("aria-label", `移除 ${it.name}`);
    del.dataset.priorityRemove = String(it.id);
    del.textContent = "✕";
    chip.append(name, del);
    box.appendChild(chip);
  }
}

async function removePriorityItem(id) {
  try {
    const d = await postJSON("/api/requeue/remove", { id: Number(id) });
    if (!d.ok) return toast(d.error || "移除失败", "err");
    state.prioritySig = "";
    pollStatusNow();
  } catch (e) {
    toast("移除失败（连接中断）", "err");
  }
}

async function clearPriority() {
  const count = state.priority.length;
  if (!count) return;
  if (!window.confirm(`清空待执行列表（${count} 张）？正在生成的一张不会中断。`)) {
    return;
  }
  try {
    const d = await postJSON("/api/requeue/clear", {});
    if (!d.ok) return toast(d.error || "清空失败", "err");
    state.prioritySig = "";
    pollStatusNow();
    toast(`已清空待执行列表（${d.removed || 0} 张）`, "ok", 3000);
  } catch (e) {
    toast("清空失败（连接中断）", "err");
  }
}

function flashCompare() {
  const cmp = $("compare");
  cmp.classList.remove("flash");
  void cmp.offsetWidth;
  cmp.classList.add("flash");
  setTimeout(() => cmp.classList.remove("flash"), 1100);
}

/** 生成时间：优先用目标图，其次两张里较新的那张 */
function pairTimeValue(p) {
  return p.target_mtime || p.max_mtime || p.control_mtime || 0;
}

/** 生成顺序：完全按生成时间（target 旧→新，同时间按文件名），没有其它排序模式 */
function generationOrder(list) {
  const arr = Array.isArray(list) ? list.slice() : [];
  arr.sort((a, b) => {
    const d = pairTimeValue(a) - pairTimeValue(b);
    if (d) return d;
    const an = String(a.name).toLowerCase();
    const bn = String(b.name).toLowerCase();
    return an < bn ? -1 : an > bn ? 1 : 0;
  });
  return arr;
}

/** 在生成顺序的基础上套用即时预览的插入位置：
 *  即时预览期间新生成的组排在当时「当前预览图」的后面，
 *  多次生成按出现先后依次接上（G1 后是 G2）；锚点被删就退回生成顺序末尾。 */
function applyLivePins(list) {
  const arr = generationOrder(list);
  if (!state.livePreview || !state.livePins.length) return arr;
  const names = new Set(arr.map((p) => p.name));
  state.livePins = state.livePins.filter((pin) => names.has(pin.name));
  for (const pin of state.livePins) {
    const i = arr.findIndex((p) => p.name === pin.name);
    if (i < 0) continue;
    const [item] = arr.splice(i, 1);
    const at = (pin.after && pin.after !== pin.name)
      ? arr.findIndex((p) => p.name === pin.after) : -1;
    if (at < 0) arr.push(item);
    else arr.splice(at + 1, 0, item);
  }
  return arr;
}

/** 即时预览出现新图时，记下它插在当前预览图之后（同一组被重生成则以最新位置为准） */
function pinAfterPreview(pair, afterPair) {
  if (!state.livePreview || !pair || !afterPair || pair.name === afterPair.name) return;
  state.livePins = state.livePins.filter((pin) => pin.name !== pair.name);
  state.livePins.push({ name: pair.name, after: afterPair.name });
}

/** 清掉即时预览的插入位置，恢复纯生成顺序（关闭开关 / 切换目录时用） */
function clearLivePins() {
  const had = state.livePins.length > 0;
  state.livePins = [];
  if (!had || !state.pairs) return;
  state.pairs = applyLivePins(state.pairs);
  state.pairsAt = 0;
  if (state.drawerOpen) renderPairList(state.pairs);
  updateNavFromCache();
}

async function ensurePairs(force = false) {
  if (!state.viewer.job) return [];
  const now = Date.now();
  if (!force && state.pairs && state.pairsJob === state.viewer.job && now - state.pairsAt < 2500) {
    return state.pairs;
  }
  const jobNow = state.viewer.job;
  try {
    const d = await getJSON("/api/pairs?job=" + encodeURIComponent(state.viewer.job));
    if (jobNow !== state.viewer.job) return state.pairs || [];
    state.pairs = applyLivePins(d.pairs || []);
    state.pairsJob = state.viewer.job;
    state.pairsAt = now;
    $("drawer-count").textContent = String(state.pairs.length);
    return state.pairs;
  } catch (e) {
    return state.pairs || [];
  }
}

/** 输出模式下定期跟随输出文件夹；自定义模式保持用户选的目录 */
async function autoFollowOutput() {
  if (browseMode() === "custom" || state.phase !== "idle") return;
  const out = $("out-folder").value.trim();
  if (!out) return;
  if (normPath(out) === normPath(state.viewer.job)) return;
  await applyBrowseTarget();
}

/** 画面上「第 X / N 组」位置胶囊：跟随浏览坐标（即时预览覆盖时仍显示原坐标的序号） */
function updatePositionIndicator(pairs, idx) {
  const el = $("view-pos");
  if (!el) return;
  const total = Array.isArray(pairs) ? pairs.length : 0;
  if (idx >= 0 && idx < total) {
    el.innerHTML = `第 <b>${idx + 1}</b> / ${total} 组`;
    el.classList.remove("hidden");
  } else {
    el.classList.add("hidden");
  }
}

function updateNavButtons(pairs, idx) {
  const has = Array.isArray(pairs) && pairs.length > 0;
  $("btn-prev").disabled = !has || idx <= 0;
  $("edge-prev").disabled = !has || idx <= 0;
  $("btn-next").disabled = !has || idx >= pairs.length - 1;
  $("edge-next").disabled = !has || idx >= pairs.length - 1;
  updatePositionIndicator(pairs, idx);
}

/** 导航基准：覆盖显示时用旧坐标（anchor），否则就是当前显示的这张 */
function navBase() {
  return (state.overlayName && state.anchor) ? state.anchor : state.viewing;
}

/** 按生成时间取列表里最新的一组 */
function latestOf(pairs) {
  let best = null;
  for (const p of (pairs || [])) {
    if (!best || pairTimeValue(p) >= pairTimeValue(best)) best = p;
  }
  return best;
}

/** 把「最新一组」快照同步到当前列表。
 *  删除也是列表变化（最新那组被删掉、或删的是别的一组），但这不是「新图生成」，
 *  不清掉 lastPairKey 就会在下一轮轮询里被当成新图出现，触发即时预览把画面
 *  拉到最新一张——这正是「删完图莫名其妙跳到最新」的原因。 */
function syncLatestKey(pairs) {
  const latest = latestOf(pairs);
  state.lastPairKey = latest
    ? `${latest.name}@${Math.round(latest.max_mtime || 0)}`
    : "";
}

function updateNavFromCache() {
  if (!state.pairs || state.pairsJob !== state.viewer.job) return;
  const base = navBase();
  if (!base) {
    updateNavButtons(state.pairs, -1);
    return;
  }
  const idx = state.pairs.findIndex((p) => p.name === base.name);
  updateNavButtons(state.pairs, idx);
}

/** 立刻跳到时间上最新的一组：只由用户主动点「刷新」按钮调用，
 *  任何自动刷新（任务结束、预览恢复、断线重连、新组出现）都不得改变浏览位置。
 *  返回最终落到的对比组（无图时返回 null）。 */
async function jumpToLatest() {
  if (!state.viewer.job) return null;
  const pairs = await ensurePairs(true);
  if (!pairs.length) {
    updateNavButtons([], -1);
    return null;
  }
  // 直接按生成时间取最大的一张（不依赖列表里的插入位置）
  let latest = pairs[0];
  for (const p of pairs) {
    if (pairTimeValue(p) >= pairTimeValue(latest)) latest = p;
  }
  state.lastPairKey = `${latest.name}@${Math.round(latest.max_mtime || 0)}`;
  const same = !!(state.viewing && state.viewing.name === latest.name
    && pairStateKey(state.viewing) === pairStateKey(latest));
  if (!same) renderPair(latest, { flash: false });
  // 这是明确的「跳到最新」操作：坐标也挪过去，覆盖显示到此结束
  state.anchor = latest;
  state.overlayName = "";
  updateNavFromCache();
  if (state.drawerOpen) renderPairList(pairs);
  restartAutoplayIfOn();
  return latest;
}

async function navigate(offset) {
  if (!state.viewer.job) return toast("请先选择对比图目录", "err");
  // 优先用短缓存，键盘连续切换时不必每次都重新扫描整个目录
  const pairs = await ensurePairs(false);
  if (!pairs.length) {
    updateNavButtons([], -1);
    return toast("暂无可浏览的对比图", "warn");
  }
  // 覆盖显示时以旧坐标为基准：新图生成不该把上下键的基准换到最新那张
  const base = navBase();
  let idx = base ? pairs.findIndex((p) => p.name === base.name) : -1;
  if (idx < 0 && state.viewing) {
    idx = pairs.findIndex((p) => p.name === state.viewing.name);
  }
  if (idx < 0) idx = 0;
  idx = Math.max(0, Math.min(pairs.length - 1, idx + offset));
  // renderPair 默认会把坐标同步为新图，覆盖显示随之结束
  renderPair(pairs[idx]);
  updateNavFromCache();
  restartAutoplayIfOn();   // 手动切图后倒计时重新起算
}

/* ---------------- 即时预览（覆盖显示最新一张，插在当前预览图之后） ---------------- */

const LIVE_PREF_KEY = "a2r_live_preview";

function saveLivePref() {
  try { localStorage.setItem(LIVE_PREF_KEY, state.livePreview ? "1" : "0"); } catch (e) { /* ignore */ }
}

function restoreLivePref() {
  let saved = null;
  try { saved = localStorage.getItem(LIVE_PREF_KEY); } catch (e) { /* ignore */ }
  // 默认关闭：不改变原有的「刷新才跳最新」习惯，需要时自己打开
  state.livePreview = saved === "1";
  updateLiveButton();
}

/** 工具栏上的开关状态（样式用） */
function updateLiveButton() {
  const el = $("chk-live");
  if (!el) return;
  const playing = !!state.autoplay.on;
  el.checked = !!state.livePreview;
  // 自动播放期间即时预览不生效：勾选框置灰但不清掉用户原来的选择，停止后自动恢复
  el.disabled = playing;
  const label = el.closest(".switch");
  if (label) {
    label.classList.toggle("live-on", !!state.livePreview && !playing);
    label.classList.toggle("live-paused", playing);
    label.title = playing
      ? "自动播放期间即时预览不生效（已暂停），停止播放后按原来的设置恢复"
      : "即时预览：开启后，新图生成时立刻覆盖显示在当前画面，并把这一组插在当前预览图之后（按 ↑↓ 从原位置继续切，下一张就是新图）；关闭或刷新页面后恢复纯生成顺序。选择会被记住";
  }
}

function setLivePreview(on) {
  const next = !!on;
  const changed = state.livePreview !== next;
  state.livePreview = next;
  updateLiveButton();
  if (!changed) return;
  saveLivePref();
  if (!next) {
    // 关闭时如果正覆盖着最新图：保留画面，把坐标挪到看得见的这张，
    // 否则之后按 ↑↓ 还会从看不见的旧坐标算起，容易发懵
    if (state.overlayName) {
      state.anchor = state.viewing;
      state.overlayName = "";
    }
    // 关掉即时预览：清掉插队位置，列表回到纯生成顺序
    clearLivePins();
    if (state.pairs) state.pairs = generationOrder(state.pairs);
    updateNavFromCache();
    if (state.drawerOpen) renderPairList(state.pairs || []);
  } else {
    // 新开启：从纯生成顺序开始，之后生成的新图才插到当前预览图后面
    state.livePins = [];
  }
  if (!next) toast("已关闭即时预览：恢复生成顺序，新图不再覆盖当前画面", "warn", 2600);
  else toast("已开启即时预览：新图覆盖显示，并插在当前预览图之后", "ok", 3000);
  if (state.pairState) updateStageInfo(state.pairState);
}

/* ---------------- 自动播放（每 N 秒自动下一张） ---------------- */

const AUTOPLAY_SECS_KEY = "a2r_autoplay_secs";
const AUTOPLAY_MIN_SECS = 1;
const AUTOPLAY_MAX_SECS = 600;
const AUTOPLAY_DEFAULT_SECS = 5;

/** 把输入框里的内容解析成合法秒数，非法返回 null */
function parseAutoplaySecs(raw) {
  const m = String(raw == null ? "" : raw).replace(",", ".").match(/\d+(?:\.\d+)?/);
  if (!m) return null;
  const n = Number(m[0]);
  if (!Number.isFinite(n) || n < AUTOPLAY_MIN_SECS || n > AUTOPLAY_MAX_SECS) return null;
  return Math.round(n * 10) / 10;
}

function saveAutoplaySecs() {
  try { localStorage.setItem(AUTOPLAY_SECS_KEY, String(state.autoplay.secs)); } catch (e) { /* ignore */ }
}

function restoreAutoplaySecs() {
  let saved = null;
  try { saved = localStorage.getItem(AUTOPLAY_SECS_KEY); } catch (e) { /* ignore */ }
  const n = parseAutoplaySecs(saved);
  state.autoplay.secs = n == null ? AUTOPLAY_DEFAULT_SECS : n;
  const el = $("autoplay-secs");
  if (el) el.value = String(state.autoplay.secs);
  updateAutoplayUI();
}

function autoplayRemaining() {
  if (!state.autoplay.on) return 0;
  return Math.max(0, Math.ceil((state.autoplay.deadline - Date.now()) / 1000));
}

/** 这一拍该不该跳：弹窗、目录弹窗、全屏预览打开时先让一让 */
function isAutoplayBlocked() {
  return !!(state.delAsk || state.reqAsk || state.dirOpen || state.lightboxOpen
    || document.hidden);
}

function clearAutoplayTimers() {
  if (state.autoplay.timer) { clearTimeout(state.autoplay.timer); state.autoplay.timer = null; }
  if (state.autoplay.ui) { clearInterval(state.autoplay.ui); state.autoplay.ui = null; }
}

/** 重新起算（启动 / 手动切图 / 一拍结束都走这里） */
function scheduleAutoplay() {
  clearAutoplayTimers();
  if (!state.autoplay.on) return;
  const ms = Math.max(200, Math.round(state.autoplay.secs * 1000));
  state.autoplay.deadline = Date.now() + ms;
  state.autoplay.timer = setTimeout(autoplayTick, ms);
  state.autoplay.ui = setInterval(updateAutoplayUI, 400);
  updateAutoplayUI();
}

/** 手动操作（↑↓、抽屉点选、跳最新）后把倒计时推后，刚点完不会被立刻切走 */
function restartAutoplayIfOn() {
  if (state.autoplay.on) scheduleAutoplay();
}

async function autoplayTick() {
  state.autoplay.timer = null;
  if (!state.autoplay.on) return;
  if (isAutoplayBlocked()) { scheduleAutoplay(); return; }
  await autoplayAdvance();
}

/** 前进一张（到末尾就停）：顺序沿用当前列表（生成顺序 + 即时预览插入） */
async function autoplayAdvance() {
  const job = state.viewer.job;
  if (!job) return stopAutoplay("请先选择对比图目录");
  const pairs = await ensurePairs(false);
  if (job !== state.viewer.job || !state.autoplay.on) return;
  if (!pairs.length) return stopAutoplay("目录里没有可播放的对比图");
  const base = navBase();
  let idx = base ? pairs.findIndex((p) => p.name === base.name) : -1;
  if (idx < 0 && state.viewing) idx = pairs.findIndex((p) => p.name === state.viewing.name);
  if (idx < 0) idx = 0;
  if (idx >= pairs.length - 1) {
    return stopAutoplay(`已播放到最后一对（${pairs[idx].name}），自动播放停止`);
  }
  renderPair(pairs[idx + 1], { flash: false });
  updateNavFromCache();
  // 抽屉开着时只挪高亮，不重排整张列表（播放中列表内容没变，重建会闪）
  if (state.drawerOpen) {
    const nowPos = navBase();
    for (const node of vl.nodes.values()) {
      const active = !!(nowPos && node._pair
        && node._pair.name === nowPos.name);
      if (node.classList.contains("active") !== active) node.classList.toggle("active", active);
    }
  }
  scheduleAutoplay();
}

async function startAutoplay() {
  const secs = parseAutoplaySecs($("autoplay-secs").value);
  if (secs == null) {
    toast(`每张停留秒数请填 ${AUTOPLAY_MIN_SECS}–${AUTOPLAY_MAX_SECS} 之间的数字`, "warn", 3600);
    const el = $("autoplay-secs");
    el.focus();
    el.select();
    return;
  }
  if (!state.viewer.job) return toast("请先选择对比图目录", "warn");
  state.autoplay.secs = secs;
  $("autoplay-secs").value = String(secs);
  saveAutoplaySecs();
  // 先收掉「即时预览」的覆盖：坐标落到画面上这一张，之后按列表顺序往下走
  if (state.overlayName) {
    state.anchor = state.viewing;
    state.overlayName = "";
    updateNavFromCache();
    if (state.drawerOpen) renderPairList(state.pairs || []);
  }
  if (state.delAsk) closeDeleteConfirm();
  if (state.reqAsk) closeRequeueConfirm();

  const pairs = await ensurePairs(false);
  if (!pairs.length) return toast("暂无可播放的对比图", "warn");
  // 已经停在最后一对：从第一对开始，否则一按就停
  const vi = state.viewing ? pairs.findIndex((p) => p.name === state.viewing.name) : -1;
  if (vi >= pairs.length - 1) {
    renderPair(pairs[0], { flash: false });
    updateNavFromCache();
  }

  state.autoplay.on = true;
  document.body.classList.add("autoplay-on");
  updateAutoplayUI();
  updateLiveButton();
  if (state.pairState) updateStageInfo(state.pairState);
  scheduleAutoplay();
  toast(`自动播放中：每 ${secs} 秒切换一张（删除已屏蔽 · Esc 停止）`, "ok", 3600);
}

function stopAutoplay(reason, { quiet = false } = {}) {
  const was = state.autoplay.on;
  state.autoplay.on = false;
  document.body.classList.remove("autoplay-on");
  clearAutoplayTimers();
  updateAutoplayUI();
  updateLiveButton();
  if (state.pairState) updateStageInfo(state.pairState);
  if (was && !quiet) {
    toast(typeof reason === "string" && reason ? reason : "已停止自动播放", "warn", 2800);
  }
}

function toggleAutoplay() {
  if (state.autoplay.on) stopAutoplay("已停止自动播放");
  else startAutoplay();
}

/** 按钮 / 输入框 / 全屏里的悬浮条一起更新 */
function updateAutoplayUI() {
  const on = !!state.autoplay.on;
  const btn = $("btn-autoplay");
  if (btn) {
    btn.classList.toggle("on", on);
    btn.textContent = on ? "⏸ 停止" : "▶ 自动播放";
    btn.title = on
      ? `正在自动播放（每 ${state.autoplay.secs} 秒一张）· 点此停止 · Esc 也可停止`
      : `按设定秒数自动切换下一对（当前 ${state.autoplay.secs} 秒）；播放中即时预览暂停、删除屏蔽`;
  }
  const input = $("autoplay-secs");
  if (input) {
    input.disabled = on;
    input.classList.toggle("playing", on);
  }
  const hud = $("autoplay-hud");
  if (hud) {
    hud.classList.toggle("playing", on);
    hud.textContent = on
      ? `▶ ${state.autoplay.secs}s · 剩余 ${autoplayRemaining()}s · 点此停止`
      : "▶ 自动播放";
  }
}

const AUTOPLAY_DEL_BLOCK = "自动播放中已屏蔽删除，先停止播放再删（避免删错）";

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

/* ---------------- 对比区布局：横竖自适应 / 双击只看一张 ---------------- */

function initCompareLayout() {
  const cmp = $("compare");
  if (cmp && "ResizeObserver" in window) {
    // 窗口缩放、沉浸模式、侧栏变化都会改变可用宽高比，重新判断横竖排布
    new ResizeObserver(() => updateCompareOrientation()).observe(cmp);
  }
  updateCompareOrientation();
}

/** 一组图片在指定展示框内按「适应」比例显示的总面积 */
function compareFitArea(images, boxW, boxH) {
  if (boxW < 2 || boxH < 2) return 0;
  let total = 0;
  for (const img of images) {
    const scale = Math.min(boxW / img.naturalWidth, boxH / img.naturalHeight);
    if (!(scale > 0)) return 0;
    total += (img.naturalWidth * scale) * (img.naturalHeight * scale);
  }
  return total;
}

/** 横竖自适应：分别按「左右并排」和「上下叠放」估算图片实际显示面积，
 *  哪种排布让图更大就用哪种（两张竖图→左右，两张长横图→上下；近似方图按面积取优）。 */
function updateCompareOrientation() {
  const cmp = $("compare");
  if (!cmp) return;
  const loaded = ["img-input", "img-output"].map((id) => $(id)).filter((img) =>
    img && img.getAttribute("src") && img.naturalWidth > 0 && img.naturalHeight > 0);
  let orient = "row";
  const narrow = window.matchMedia("(max-width: 900px)").matches;
  if (narrow) {
    // 窄屏样式本身就是上下叠放
    orient = "stack";
  } else if (loaded.length) {
    const r = cmp.getBoundingClientRect();
    if (r.width >= 4 && r.height >= 4) {
      const W = r.width - 2, H = r.height - 2; // 去掉 1px 边框
      const headH = document.body.classList.contains("immersive") ? 0 : 38;
      const vpad = 16; // .imgwrap 上下各 8px
      // 左右并排：桌面上贴中缝一侧去掉内边距，水平方向共只占 8px
      const rowW = (W - 1) / 2 - 8;
      const rowH = H - headH - vpad;
      // 上下叠放：每张占满宽度，内边距左右各 8px
      const stackW = W - 16;
      const stackH = (H - 1) / 2 - headH - vpad;
      const rowArea = compareFitArea(loaded, rowW, rowH);
      const stackArea = compareFitArea(loaded, stackW, stackH);
      if (stackArea > rowArea + 0.5) orient = "stack";
    }
  }
  if (cmp.dataset.orient !== orient) cmp.dataset.orient = orient;
}

/** 生成图（target）相对上一条记录是否有更新（重生成完成 / 文件被替换） */
function targetUpdated(prev, next) {
  if (!next || !next.has_target) return false;
  if (!prev) return true;
  return prev.target_name !== next.target_name
    || Math.round((prev.target_mtime || 0) * 1000)
       !== Math.round((next.target_mtime || 0) * 1000);
}

/** 新生成图已送达画面时，若正处在「只看原图」（隐藏了生成图一侧），
 *  屏幕上根本看不到新图——自动切到「只看生成图」，让新图立刻可见。
 *  返回是否发生了切换。 */
function revealGeneratedOutput() {
  if (state.compareSolo !== "input") return false;
  setCompareSolo("output", { quiet: true });
  toast("新生成图已更新：已切到「只看生成图」展示新图 · 再次双击或 Esc 恢复双图", "ok", 3200);
  return true;
}

/** 双击对比图：只看这一张（隐藏另一侧），再次双击同一张或 Esc 还原。
 *  上下切图、自动播放、即时预览等照常工作，切到新的一组仍保持单图展示。 */
function setCompareSolo(side, { quiet = false } = {}) {
  const cmp = $("compare");
  if (!cmp) return;
  const next = (side === "input" || side === "output") ? side : "";
  if (state.compareSolo === next) return;
  state.compareSolo = next;
  if (next) cmp.dataset.solo = next;
  else delete cmp.dataset.solo;
  resetImageZooms();
  if (!quiet) {
    if (next) {
      toast(next === "input"
        ? "只看原图（已隐藏生成图）· 再次双击或 Esc 恢复双图"
        : "只看生成图（已隐藏原图）· 再次双击或 Esc 恢复双图", "info", 2600);
    } else {
      toast("已恢复双图对比", "info", 1800);
    }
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
  closeSidebar({ keepScrim: true });
  state.drawerOpen = true;
  $("drawer").classList.add("open");
  setDrawerInert(false);
  updateScrim();
  // 有缓存时先把列表结构/文字画出来，再后台强制刷新；缩略图单独按需加载
  const cached = (state.pairs && state.pairsJob === state.viewer.job)
    ? state.pairs : null;
  if (cached && cached.length) renderPairList(cached);
  else $("pair-list").innerHTML = '<div class="drawer-empty">加载中…</div>';
  const pairs = await ensurePairs(true);
  if (!state.drawerOpen) return; // 加载期间抽屉被关掉
  if (pairListSignature(pairs) !== state.pairListSig) renderPairList(pairs);
  // 列表是"旧→新"，当前查看的一对可能靠近末尾，打开时定位到可见位置。
  // 用 navBase() 而不是 state.viewing：即时预览覆盖时定位回原先的浏览坐标，
  // 不跟着覆盖画面跑到最新一张。
  const pos = navBase();
  const idx = pos
    ? vl.items.findIndex((p) => p.name === pos.name)
    : -1;
  if (idx >= 0) vlScrollToIndex(idx);
  // 桌面上打开就聚焦搜索框，方便直接打字过滤；
  // 触屏设备不自动聚焦——否则一比打开抽屉就弹出输入法，把列表顶掉
  if (hasFinePointer()) {
    setTimeout(() => {
      const search = $("pair-search");
      if (!search || !state.drawerOpen || document.activeElement === search) return;
      try { search.focus({ preventScroll: true }); } catch (e) { search.focus(); }
    }, 240);
  }
}

/** 是否为“鼠标 + 悬停”的桌面环境；触屏（手机/平板）返回 false */
function hasFinePointer() {
  try {
    if (!window.matchMedia) return true;
    return window.matchMedia("(hover: hover) and (pointer: fine)").matches;
  } catch (e) {
    return true;
  }
}

function closeDrawer() {
  state.drawerOpen = false;
  $("drawer").classList.remove("open");
  setDrawerInert(true);
  updateScrim();
}

/* ---------------- 对比组列表：虚拟滚动 ----------------
 * 之前是把 1000 行一次性塞进 DOM（每行两张图），无论怎么优化滚动，
 * 主线程都要为 1000 个节点维护样式与布局，拖拽必然掉帧。
 * 这里改成只保留可视区上下各若干行（约 30 个节点）：
 *   .vl-sizer   按总行数撑出完整滚动高度
 *   .vl-window  绝对定位容器，行用 translate3d 定位到各自索引位置
 * 滚动/拖动时每帧只创建或回收 0~3 个节点，其余只改 transform。
 */
const VL_ROW_H = 82;          // 与 .pair-item 的 height 一致
const VL_GAP = 8;             // 行间距，与 .pair-item 的 margin-bottom 一致
const VL_PITCH = VL_ROW_H + VL_GAP;
const VL_PAD = 12;            // .drawer-list 的 padding
const VL_BUFFER = 8;          // 可视区上下各多渲染几行，快速拖动不露白

const vl = {
  box: null, sizer: null, win: null,
  items: [],
  nodes: new Map(),   // index -> DOM 节点
  start: -1, end: -1,
  rafId: 0,
  bound: false,
  deferred: null,     // 拖拽期间攒下的待重排数据
  loadedThumbs: new Set(), // 已加载过的缩略图 URL，滚回原位时不再闪一下白底
};

function markThumbLoaded(e) {
  const img = e.target;
  const raw = img && img.getAttribute ? img.getAttribute("src") : "";
  if (raw) {
    if (vl.loadedThumbs.size > 5000) vl.loadedThumbs.clear();
    vl.loadedThumbs.add(raw);
  }
  const wrap = img && img.closest ? img.closest(".thumb") : null;
  if (wrap) wrap.classList.remove("loading");
}

function vlEnsure() {
  const box = $("pair-list");
  if (!box) return null;
  if (vl.box === box && vl.sizer && vl.sizer.isConnected) return box;
  box.classList.add("vl");
  box.textContent = "";
  const sizer = document.createElement("div");
  sizer.className = "vl-sizer";
  const win = document.createElement("div");
  win.className = "vl-window";
  sizer.appendChild(win);
  box.appendChild(sizer);
  vl.box = box;
  vl.sizer = sizer;
  vl.win = win;
  vl.nodes.clear();
  vl.start = -1;
  vl.end = -1;
  if (!vl.bound) {
    vl.bound = true;
    box.addEventListener("scroll", () => vlSchedule(), { passive: true });
    if ("ResizeObserver" in window) {
      // 抽屉展开/收起、窗口缩放都会改变可视高度，需要重新算窗口
      new ResizeObserver(() => vlRender(true)).observe(box);
    }
  }
  return box;
}

function vlSchedule() {
  if (vl.rafId) return;
  vl.rafId = requestAnimationFrame(() => {
    vl.rafId = 0;
    vlRender(false);
  });
}

/** 某组在完整列表里的序号（1 起）；列表里找不到时退回当前可见下标 */
function pairOrdinal(p, fallbackIndex) {
  const list = (state.pairs && state.pairsJob === state.viewer.job) ? state.pairs : null;
  if (list && p) {
    const gi = list.findIndex((x) => x.name === p.name);
    if (gi >= 0) return gi + 1;
  }
  return (fallbackIndex >= 0 ? fallbackIndex : 0) + 1;
}

function vlRow(p, index) {
  // 行内要放删除按钮，不能再是 <button>（按钮里嵌套按钮非法且会抢焦点）
  const item = document.createElement("div");
  item.setAttribute("role", "button");
  item.setAttribute("tabindex", "0");
  item.dataset.name = p.name;
  item._pair = p;
  item._no = pairOrdinal(p, index);
  // 高亮跟随浏览坐标（navBase）：即时预览覆盖最新图时仍亮在原位置
  const pos = navBase();
  item.className = "pair-item"
    + (pos && pos.name === p.name ? " active" : "");
  const inThumb = p.has_control
    ? `<span class="thumb in loading"><img data-thumb="${esc(thumbURL(state.viewer.job, "control", p.control_name, p.control_mtime))}" decoding="async" draggable="false" alt=""></span>`
    : '<span class="thumb missing">缺</span>';
  const outThumb = p.has_target
    ? `<span class="thumb out loading"><img data-thumb="${esc(thumbURL(state.viewer.job, "target", p.target_name, p.target_mtime))}" decoding="async" draggable="false" alt=""></span>`
    : '<span class="thumb missing">缺</span>';
  const chipC = p.has_control ? '<span class="chip ok">原✓</span>' : '<span class="chip miss">原缺</span>';
  const chipT = p.has_target
    ? '<span class="chip ok">生✓</span>'
    : '<span class="chip miss">生缺</span>';
  const time = p.has_target ? p.target_mtime : p.max_mtime;
  item.innerHTML = `
    <span class="pair-thumbs"><span class="pair-no" title="在列表中的序号">${item._no}</span>${inThumb}${outThumb}</span>
    <span class="pair-info">
      <span class="pair-name" title="${esc(p.name)}">${esc(p.name)}</span>
      <span class="pair-time">${fmtTime(time, true)}</span>
      <span class="chips">${chipC}${chipT}</span>
    </span>
    <button type="button" class="pair-del" title="删除这一组（同时删除 control 与 target 文件）"
      aria-label="删除对比组 ${esc(p.name)}">✕</button>`;
  // 窗口内最多几十行，直接给 src 即可；URL 带 mtime，回滚时走浏览器缓存
  for (const img of item.querySelectorAll("img[data-thumb]")) {
    const src = img.dataset.thumb;
    delete img.dataset.thumb;
    img.addEventListener("load", markThumbLoaded, { once: true });
    img.addEventListener("error", markThumbLoaded, { once: true });
    // 之前已加载过：直接去掉流光占位，滚回原位不会闪一下
    if (vl.loadedThumbs.has(src)) {
      const wrap = img.closest(".thumb");
      if (wrap) wrap.classList.remove("loading");
    }
    img.src = src;
  }
  const open = () => {
    renderPair(p);
    closeDrawer();
    restartAutoplayIfOn();   // 抽屉里点选后倒计时重新起算
  };
  item.addEventListener("click", (e) => {
    if (e.target.closest(".pair-del")) return;
    open();
  });
  item.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    if (e.target.closest(".pair-del")) return;
    e.preventDefault();
    open();
  });
  const del = item.querySelector(".pair-del");
  del.addEventListener("click", (e) => {
    e.preventDefault();
    e.stopPropagation();
    deletePair(p, item);
  });
  return item;
}

function vlRender(force = false) {
  const box = vl.box || vlEnsure();
  if (!box || !vl.win) return;
  const total = vl.items.length;
  if (!total) return;
  // 抽屉处于收起状态时可视高度为 0，先按一屏的量渲染，展开后 ResizeObserver 会补
  const viewH = box.clientHeight || 480;
  const scrollTop = box.scrollTop;
  let start = Math.floor((scrollTop - VL_PAD) / VL_PITCH) - VL_BUFFER;
  if (start < 0) start = 0;
  let end = Math.ceil((scrollTop + viewH - VL_PAD) / VL_PITCH) + VL_BUFFER;
  if (end > total) end = total;
  if (end <= start) end = Math.min(total, start + 12);
  if (!force && start === vl.start && end === vl.end
      && vl.nodes.size === end - start) {
    return;
  }
  vl.start = start;
  vl.end = end;

  const pos = navBase();
  for (let i = start; i < end; i++) {
    const p = vl.items[i];
    let node = vl.nodes.get(i);
    if (node && node._pair !== p) {
      node.remove();
      vl.nodes.delete(i);
      node = null;
    }
    if (!node) {
      node = vlRow(p, i);
      vl.nodes.set(i, node);
      vl.win.appendChild(node);
    }
    const y = i * VL_PITCH;
    if (node._py !== y) {
      node._py = y;
      node.style.transform = `translate3d(0, ${y}px, 0)`;
    }
    // 列表增删 / 顺序变化后序号会变，复用节点时同步刷新
    const no = pairOrdinal(p, i);
    if (node._no !== no) {
      node._no = no;
      const badge = node.querySelector(".pair-no");
      if (badge) badge.textContent = String(no);
    }
    const active = !!(pos && pos.name === p.name);
    if (node.classList.contains("active") !== active) node.classList.toggle("active", active);
  }
  // 回收窗口外（含顺序变化后索引对不上）的节点
  for (const [i, node] of vl.nodes) {
    if (i < start || i >= end || node._pair !== vl.items[i]) {
      node.remove();
      vl.nodes.delete(i);
    }
  }
}

/** 让第 i 行滚到可视区中间（打开抽屉时定位当前对比组用） */
function vlScrollToIndex(i) {
  const box = vl.box || vlEnsure();
  if (!box || i < 0) return;
  const viewH = box.clientHeight || 480;
  const top = VL_PAD + i * VL_PITCH;
  const max = Math.max(0, box.scrollHeight - viewH);
  box.scrollTop = Math.max(0, Math.min(top - (viewH - VL_ROW_H) / 2, max));
  vlRender(true);
}

function vlReset(items) {
  const box = vlEnsure();
  if (!box) return;
  for (const node of vl.nodes.values()) node.remove();
  vl.nodes.clear();
  vl.items = items;
  vl.start = -1;
  vl.end = -1;
  if (vl.sizer) {
    const h = items.length ? items.length * VL_PITCH - VL_GAP : 0;
    vl.sizer.style.height = h + "px";
  }
}

/** 鼠标按住拖拽滚动对比组列表（触屏仍走原生滚动） */
function initPairListDrag() {
  const box = $("pair-list");
  if (!box) return;
  const DRAG_THRESHOLD = 5;
  let pointerId = null;
  let startX = 0;
  let startY = 0;
  let lastY = 0;
  let dragging = false;
  // 一帧只写一次 scrollTop：pointermove 在高刷屏/高回报率鼠标上会成串到来，
  // 每条同步写一次会让浏览器反复重排，看起来一顿一顿
  let pendingDy = 0;
  let rafId = 0;

  const flushScroll = () => {
    rafId = 0;
    if (!pendingDy) return;
    box.scrollTop -= pendingDy;
    pendingDy = 0;
  };

  const stopFlush = () => {
    if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = 0;
    }
    if (pendingDy) {
      box.scrollTop -= pendingDy;
      pendingDy = 0;
    }
  };

  box.addEventListener("pointerdown", (e) => {
    if (e.pointerType !== "mouse" || e.button !== 0) return;
    // 点在右侧原生滚动条上时交给浏览器处理
    const barWidth = box.offsetWidth - box.clientWidth;
    if (barWidth > 0 && e.clientX >= box.getBoundingClientRect().left + box.clientWidth) {
      return;
    }
    delete box.dataset.suppressClick;
    pointerId = e.pointerId;
    startX = e.clientX;
    startY = e.clientY;
    lastY = e.clientY;
    dragging = false;
    pendingDy = 0;
    if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = 0;
    }
  });

  box.addEventListener("pointermove", (e) => {
    if (e.pointerId !== pointerId) return;
    const dx = e.clientX - startX;
    const dy = e.clientY - startY;
    if (!dragging) {
      if (Math.hypot(dx, dy) < DRAG_THRESHOLD) return;
      dragging = true;
      lastY = startY; // 越过阈值后把整段位移都算上
      try { box.setPointerCapture(e.pointerId); } catch (_) { /* ignore */ }
      box.classList.add("dragging");
    }
    // 按鼠标位移增量滚动：列表位移与鼠标 Y 轴位移保持 1:1，但合并到下一帧生效
    pendingDy += e.clientY - lastY;
    lastY = e.clientY;
    e.preventDefault();
    if (!rafId) rafId = requestAnimationFrame(flushScroll);
  });

  const endDrag = (e) => {
    if (pointerId === null) return;
    if (e && e.pointerId !== undefined && e.pointerId !== pointerId) return;
    const wasDragging = dragging;
    pointerId = null;
    dragging = false;
    stopFlush();
    box.classList.remove("dragging");
    if (e && box.hasPointerCapture && box.hasPointerCapture(e.pointerId)) {
      try { box.releasePointerCapture(e.pointerId); } catch (_) { /* ignore */ }
    }
    if (wasDragging) {
      // 拖拽结束后紧接着的 click 不应切换当前对比组
      box.dataset.suppressClick = "1";
      clearTimeout(box._suppressTimer);
      box._suppressTimer = setTimeout(() => {
        delete box.dataset.suppressClick;
      }, 350);
    }
    // 拖拽期间攒下的列表变更，松手后补一次
    if (vl.deferred) {
      const pending = vl.deferred;
      vl.deferred = null;
      renderPairList(pending);
    }
  };
  box.addEventListener("pointerup", endDrag);
  box.addEventListener("pointercancel", endDrag);
  box.addEventListener("lostpointercapture", endDrag);

  // capture 阶段拦截，早于单个 pair-item 的点击处理
  box.addEventListener("click", (e) => {
    if (box.dataset.suppressClick === "1") {
      delete box.dataset.suppressClick;
      e.preventDefault();
      e.stopPropagation();
    }
  }, true);

  // 防止拖动时触发图片/文字的原生拖拽与选中
  box.addEventListener("dragstart", (e) => e.preventDefault());
}

/** 列表内容/顺序签名：一致时不重复重建 DOM 和缩略图观察器 */
function pairListSignature(pairs) {
  return (pairs || []).map((p) => [
    p.name,
    p.has_target ? 1 : 0,
    p.control_from_input ? 1 : 0,
    p.control_name || "",
    p.target_name || "",
    Math.round((p.control_mtime || 0) * 1000),
    Math.round((p.target_mtime || 0) * 1000),
  ].join("\u0001")).join("\u0002");
}

function renderPairList(pairs) {
  const box = $("pair-list");
  state.pairListSig = pairListSignature(pairs);
  const q = $("pair-search").value.trim().toLowerCase();
  const filtered = (pairs || []).filter((p) => !q || p.name.toLowerCase().includes(q));
  $("drawer-count").textContent = q
    ? `${filtered.length}/${(pairs || []).length}`
    : String((pairs || []).length);
  if (!filtered.length) {
    if (vl.sizer) { vl.sizer.remove(); vl.sizer = null; vl.win = null; }
    for (const node of vl.nodes.values()) node.remove();
    vl.nodes.clear();
    vl.items = [];
    vl.start = -1;
    vl.end = -1;
    box.classList.remove("vl");
    box.innerHTML = `<div class="drawer-empty">${q ? "没有匹配的文件名" : "暂无对比图"}</div>`;
    return;
  }
  // 不重置 scrollTop：生成中新出现的组会让签名变化，列表不能因此跳回顶部
  vlReset(filtered);
  vlRender(true);
}

/* ---------------- 删除对比组 ---------------- */

const deletingPairs = new Set();

/** 确认删除后先等这么久再发请求：刚打开的大图可能还在下载，服务端此时
 *  正读着这个文件，立刻删容易被占用。0 表示不等待 */
const DELETE_SETTLE_MS = 500;

/** 真正删除一组对比图：输出文件夹里的 control 与 target 文件
 *  confirmed=true 表示用户已在居中确认框里点过「确认删除」 */
async function deletePair(pair, node, confirmed = false) {
  const job = state.viewer.job;
  if (!job || !pair || deletingPairs.has(pair.name)) return;
  // 自动播放时屏蔽删除：画面每几秒就换一张，弹窗确认的对象很容易对不上
  if (state.autoplay.on) return toast(AUTOPLAY_DEL_BLOCK, "warn", 3600);
  // 未做二次确认时统一走居中确认框，不再用浏览器原生 confirm
  if (!confirmed) {
    openDeleteConfirm(pair);
    return;
  }

  const oldIdx = state.pairs
    ? state.pairs.findIndex((x) => x.name === pair.name) : -1;
  const wasViewing = !!(state.viewing && state.viewing.name === pair.name);
  // 覆盖预览期间，原浏览坐标（anchor）与画面（viewing）是分开的
  const wasAnchor = !!(state.overlayName && state.anchor
    && state.anchor.name === pair.name);
  // 删的是「即时预览」覆盖着的最新图：画面要退回原坐标，别去列表末尾
  const wasOverlay = state.overlayName === pair.name;
  const backName = wasOverlay && state.anchor ? state.anchor.name : "";
  deletingPairs.add(pair.name);
  if (node) node.classList.add("deleting");
  try {
    // 内置冷却：确认后等半秒再发删除请求，让浏览器把正在收的图片读完，
    // 服务端的读句柄也就释放了，删起来基本不会撞「文件被占用」
    if (DELETE_SETTLE_MS > 0) {
      toast("稍候删除…", "info", 700);
      await new Promise((r) => setTimeout(r, DELETE_SETTLE_MS));
      if (state.viewer.job !== job) return;
    }
    let d = await postJSON("/api/pair/delete",
      { job, name: pair.name }, 15000);
    // 图片正被读取（刚打开的大图还没传完、缩略图还在解码）时后端已经退避
    // 重试过一轮，这里再等一会儿补两次，用户不必自己反复点删除
    let retried = 0;
    while (!d.ok && d.busy && retried < 2 && state.viewer.job === job) {
      retried += 1;
      toast(retried === 1 ? "图片还在读取，稍后自动重试删除…" : "再等一会儿重试删除…",
        "warn", 2400);
      await new Promise((r) => setTimeout(r, 900 + retried * 500));
      if (state.viewer.job !== job) break;
      d = await postJSON("/api/pair/delete", { job, name: pair.name }, 15000);
    }
    const partly = (d.deleted || []).length > 0;
    if (!d.ok) {
      if (partly) {
        // 有的文件已经删掉了（常见是 target 删掉、control 正被读取）：先刷新
        // 让界面反映真实状态，再按一次删除就能清干净
        state.prioritySig = "";
        const fresh = await ensurePairs(true);
        if (state.viewer.job === job) {
          if (state.drawerOpen) renderPairList(fresh);
          syncLatestKey(fresh);   // 删了就是删了，别当成新图出现
          updateNavFromCache();
          updateRequeueButton();
        }
      }
      toast(d.error || "删除失败", partly ? "warn" : "err", 7000);
      return;
    }
    toast(`已删除「${pair.name}」`, "ok", 5000);
    // 待执行项可能被一并清理，让下一次轮询重画
    state.prioritySig = "";
    const pairs = await ensurePairs(true);
    if (state.viewer.job !== job) return;
    // 覆盖预览期间删掉的是「原浏览坐标」那张：坐标顺延到相邻一张，
    // 覆盖画面保持不动，别让下一轮找不到基准而落到最新
    if (wasAnchor && !wasOverlay && pairs.length) {
      const i = Math.max(0, Math.min(
        oldIdx < 0 ? pairs.length - 1 : oldIdx, pairs.length - 1));
      state.anchor = pairs[i];
      if (state.viewing && state.viewing.name === state.anchor.name) {
        state.overlayName = "";
      }
    }
    if (state.drawerOpen) renderPairList(pairs);
    // 删除不是「新的一组出现」：把最新快照同步掉，否则下一轮轮询会触发
    // 即时预览，把画面覆盖成最新一张（删完图无端跳到最新就是这个）
    syncLatestKey(pairs);
    if (!wasViewing) {
      updateNavFromCache();
      return;
    }
    if (wasOverlay) state.overlayName = "";
    if (pairs.length) {
      // 覆盖显示被删：优先回到原来的导航坐标
      const backIdx = backName
        ? pairs.findIndex((p) => p.name === backName) : -1;
      const i = backIdx >= 0 ? backIdx : Math.max(0, Math.min(
        oldIdx < 0 ? pairs.length - 1 : oldIdx, pairs.length - 1));
      renderPair(pairs[i], { flash: false });
      updateNavFromCache();
    } else {
      renderEmpty("这一组已删除，目录里没有其他对比图");
      updateNavButtons([], -1);
      updateRequeueButton();
    }
    pollStatusNow();
  } catch (e) {
    toast("删除失败（连接中断）", "err", 6000);
  } finally {
    deletingPairs.delete(pair.name);
    if (node) node.classList.remove("deleting");
  }
}

/* ---------------- 键盘删除（居中强制确认） ---------------- */

/** 弹窗缩略图：加载完再去掉棋盘占位，失败就隐藏，避免出现破图图标 */
function setDelThumb(img, src) {
  img.classList.remove("broken");
  img.onload = () => img.classList.remove("broken");
  img.onerror = () => img.classList.add("broken");
  if (src) img.src = src;
  else img.removeAttribute("src");
}

/** 打开居中的删除确认框。不自动关闭：只有点按钮或方向键切图才会消失 */
function openDeleteConfirm(pair) {
  if (!pair || !state.viewer.job) return;
  if (state.autoplay.on) return toast(AUTOPLAY_DEL_BLOCK, "warn", 3600);
  if (state.delAsk && state.delAsk.name === pair.name) return;
  if (state.reqAsk) closeRequeueConfirm();   // 两个确认框互斥
  state.delAsk = pair;
  state.delFocus = document.activeElement;
  $("del-name").textContent = pair.name;
  // 缩略图与控制台列表同源，确认时能直接看清是哪两张图
  setDelThumb($("del-img-control"), pair.control_name
    ? thumbURL(state.viewer.job, "control", pair.control_name, pair.control_mtime, 360)
    : "");
  setDelThumb($("del-img-target"), pair.target_name
    ? thumbURL(state.viewer.job, "target", pair.target_name, pair.target_mtime, 360)
    : "");
  const rows = [];
  if (pair.control_name) rows.push(["control", pair.control_name]);
  if (pair.target_name) rows.push(["target", pair.target_name]);
  $("del-files").innerHTML = rows.map(([side, name]) =>
    `<li><b>${side}</b><span title="${esc(name)}">${esc(name)}</span></li>`
  ).join("");
  $("del-modal").classList.remove("hidden");
  updateScrim();
  // 焦点落在「取消」上：进页面就回车不会误删
  requestAnimationFrame(() => {
    if (state.delAsk) $("btn-del-cancel").focus();
  });
}

function closeDeleteConfirm() {
  if (!state.delAsk) return;
  state.delAsk = null;
  $("del-modal").classList.add("hidden");
  updateScrim();
  const back = state.delFocus;
  state.delFocus = null;
  if (back && back.isConnected && typeof back.focus === "function") {
    try { back.focus({ preventScroll: true }); } catch (e) { /* ignore */ }
  }
}

function confirmDeletePrompt() {
  const pair = state.delAsk;
  if (!pair) return;
  closeDeleteConfirm();
  const node = [...document.querySelectorAll("#pair-list .pair-item")]
    .find((r) => r.dataset.name === pair.name) || null;
  deletePair(pair, node, true);
}

/** Backspace：第一次弹居中确认框，弹窗期间再按一次才真删 */
function armDeleteCurrent() {
  if (state.autoplay.on) return toast(AUTOPLAY_DEL_BLOCK, "warn", 3600);
  if (state.delAsk) {
    confirmDeletePrompt();
    return;
  }
  const pair = state.viewing;
  if (!state.viewer.job) return toast("请先选择对比图目录", "warn");
  if (!pair) return toast("当前没有可删除的对比组", "warn");
  if (deletingPairs.has(pair.name)) return toast("这一对正在删除", "warn");
  openDeleteConfirm(pair);
}

/* ---------------- 浏览目录 / 任务文件夹 ---------------- */

function normPath(p) {
  return String(p || "").trim().replace(/[\\/]+$/, "").toLowerCase();
}

/** 规范化目录写法：Windows 路径统一反斜杠、去掉结尾斜杠，避免
 *  手输与拖拽混出 C:/a\b 这种看着别扭的路径 */
function normalizeFolderPath(p) {
  let s = String(p || "").trim().replace(/^"|"$/g, "");
  if (!s) return "";
  if (/^[A-Za-z]:[\\/]|^\\\\/.test(s)) s = s.replace(/\//g, "\\");
  return s.replace(/[\\/]+$/, "");
}

/** 浏览模式：output = 跟着输出文件夹，custom = 用户指定/拖入的文件夹。
 *  两种模式共用同一套 pairs 接口，切图、删除、重生成都落在当前目标目录。 */
function browseMode() {
  return state.viewer.mode === "custom" ? "custom" : "output";
}

/** 当前浏览目标：自定义模式用输入框里的路径，输出模式用输出文件夹 */
function currentBrowsePath() {
  const p = browseMode() === "custom"
    ? state.viewer.custom
    : $("out-folder").value;
  return normalizeFolderPath(p);
}

function updateBrowseUI() {
  const custom = browseMode() === "custom";
  const path = state.viewer.job || "";
  $("browse-root").textContent = path || "—";
  $("browse-root").title = path || "";
  const tag = $("browse-mode");
  tag.textContent = custom ? "自定义文件夹" : "输出文件夹";
  tag.classList.toggle("manual", custom);
  const btn = $("btn-browse-mode");
  btn.textContent = custom ? "回到输出" : "预览自定义文件夹";
  btn.title = custom
    ? "回到输出文件夹（对比图重新跟随输出目录）"
    : "切换到自定义文件夹：在输入框里填路径，或把文件夹拖进来";
  $("browse-custom-row").classList.toggle("hidden", !custom);
  const input = $("browse-path");
  if (document.activeElement !== input && input.value !== (state.viewer.custom || "")) {
    input.value = state.viewer.custom || "";
  }
  $("browse-hint").textContent = custom
    ? "拖入文件夹、输入路径或 Ctrl+V 粘贴；切图 / 删除 / 重生成都作用于这个目录"
    : "跟随输出文件夹；要看别的目录点右上角切换，或把文件夹拖进来";
}

async function persistViewer() {
  try {
    await postJSON("/api/save", {
      mode: browseMode(),
      custom: state.viewer.custom || "",
    }, 8000);
  } catch (e) { /* 浏览状态不是关键数据 */ }
}

/** 切到「自定义文件夹」/「回到输出」。两种形态来回切换，浏览目标跟着变。 */
async function toggleBrowseMode() {
  const next = browseMode() === "custom" ? "output" : "custom";
  state.viewer.mode = next;
  if (next === "custom" && !String(state.viewer.custom || "").trim()) {
    // 首次进自定义模式：先用当前目录做起点，方便直接改
    state.viewer.custom = state.viewer.job || $("out-folder").value.trim() || "";
  }
  updateBrowseUI();
  await applyBrowseTarget();
  if (next === "custom") {
    const el = $("browse-path");
    el.focus();
    el.select();
    toast("输入或拖入文件夹路径，回车即可预览", "info", 3000);
  } else {
    toast("已回到输出文件夹", "ok", 2200);
  }
}

/** 应用当前浏览目标：清空旧位置，按新目录重新扫描对比组 */
async function applyBrowseTarget({ persist = true, reload = true } = {}) {
  const path = currentBrowsePath();
  const changed = normPath(path) !== normPath(state.viewer.job);
  // 换目录后列表全变了，自动播放继续跑会一路后退到别的目录的图上
  if (changed && state.autoplay.on) stopAutoplay("已切换浏览目录，自动播放停止", { quiet: true });
  state.viewer.root = path;
  state.viewer.job = path;
  updateBrowseUI();
  if (persist) persistViewer();
  if (!reload) return;
  if (!changed && state.pairs && state.pairsJob === state.viewer.job) {
    updateNavFromCache();
    return;
  }

  state.pairs = null;
  state.pairsJob = null;
  state.viewing = null;
  state.anchor = null;
  state.overlayName = "";
  state.livePins = [];
  state.lastPairKey = "";
  state.pairListSig = "";

  if (!path) {
    updateStageInfo(null);
    renderEmpty(browseMode() === "custom"
      ? "在上面的输入框里填入包含 control/ 与 target/ 的文件夹路径，回车即可"
      : "选择输出文件夹后，这里会自动显示对比图");
    if (state.drawerOpen) renderPairList([]);
    return;
  }
  await refreshPairState(true);
  await ensurePairs(true);
  updateNavFromCache();
  if (state.drawerOpen) renderPairList(state.pairs || []);
}

/** 输入框回车/失焦提交：校验目录后切换浏览目标 */
async function commitBrowsePath({ quiet = false } = {}) {
  const raw = $("browse-path").value.trim();
  if (!raw) return;
  const path = normalizeFolderPath(raw);
  $("browse-path").value = path;
  state.viewer.custom = path;
  if (browseMode() !== "custom") {
    state.viewer.mode = "custom";
    updateBrowseUI();
  }
  let problem = "";
  try {
    const d = await getJSON("/api/jobs?root=" + encodeURIComponent(path), 20000);
    if (!d || !d.ok) problem = "这个文件夹不存在或无法访问";
    else if (!d.is_job) problem = "该文件夹下没有 control/ 或 target/ 子目录";
  } catch (e) { /* 校验失败不挡着扫描 */ }
  if (problem && !quiet) toast(problem, "warn", 5200);
  await applyBrowseTarget();
  // 提示留在面板上（toast 几秒后消失），路径写错时能立刻看出原因
  if (problem) $("browse-hint").textContent = `${problem}：${path}`;
}

/* ---------------- 拖拽文件夹进输入框 ---------------- */

function hasDroppedFiles(dt) {
  if (!dt) return false;
  try {
    return Array.from(dt.types || []).includes("Files");
  } catch (e) {
    return false;
  }
}

/** 从拖拽数据里尽力取出完整路径：uri-list / text/plain / 旧版 File.path */
function pathFromDropText(text) {
  let t = String(text || "").trim().split(/\r?\n/)[0] || "";
  t = t.replace(/^"|"$/g, "").trim();
  if (!t) return "";
  if (/^file:\/\//i.test(t)) {
    t = t.replace(/^file:\/\//i, "");
    try { t = decodeURIComponent(t); } catch (e) { /* 保留原样 */ }
    if (/^\/[A-Za-z]:/.test(t)) t = t.slice(1);
  } else if (!/^[A-Za-z]:[\\/]|^\\\\|^\//.test(t)) {
    return "";
  }
  return normalizeFolderPath(t);
}

/** 把路径填进对应输入框并触发它该做的事 */
async function applyDroppedPath(input, path) {
  const id = input.id;
  path = normalizeFolderPath(path);
  if (!path) return;
  input.value = path;
  if (id === "queue-in-folder" || id === "queue-out-folder") {
    toast("已填入文件夹路径", "ok", 2200);
    if (id === "queue-in-folder" && !$("queue-out-folder").value.trim()) {
      $("queue-out-folder").focus();
    }
    return;
  }
  if (id === "browse-path") {
    state.viewer.custom = path;
    if (browseMode() !== "custom") state.viewer.mode = "custom";
    return commitBrowsePath();
  }
  if (id === "in-folder") {
    refreshInputCount();
    saveSoon();
    toast("已填入输入文件夹", "ok", 2200);
    return;
  }
  if (id === "out-folder") {
    onOutputCommitted();
    toast("已填入输出文件夹", "ok", 2200);
    return;
  }
  saveSoon();
  toast("已填入文件夹路径", "ok", 2200);
}

/** 拖入的是文件夹时，尽量读出里面的子项名，用来在多个同名目录里认出它 */
function dropChildNames(dt, max = 20, ms = 900) {
  return new Promise((resolve) => {
    let done = false;
    const finish = (list) => { if (!done) { done = true; resolve(list || []); } };
    setTimeout(() => finish([]), ms);
    try {
      const items = dt.items;
      const entry = items && items[0] && items[0].webkitGetAsEntry
        ? items[0].webkitGetAsEntry() : null;
      if (!entry || !entry.isDirectory || !entry.createReader) return finish([]);
      entry.createReader().readEntries(
        (entries) => finish((entries || []).map((e) => e && e.name)
          .filter(Boolean).slice(0, max)),
        () => finish([]));
    } catch (e) { finish([]); }
  });
}

/** 浏览器拿不到绝对路径时：先让本机服务端按名字找，再试剪贴板 */
async function resolveDroppedName(name, input, children = []) {
  const hint = currentBrowsePath() || $("in-folder").value.trim()
    || $("out-folder").value.trim() || "";
  const q = (s) => encodeURIComponent(s || "");
  const childArg = children && children.length
    ? "&children=" + q(children.join("|")) : "";
  try {
    const d = await getJSON(
      `/api/resolve-folder?name=${q(name)}&hint=${q(hint)}${childArg}`, 28000);
    if (d && d.ok && d.path) {
      if (d.multiple) {
        toast(`找到 ${d.matches} 个同名文件夹，已填入最近改动的那个（不对请粘贴完整路径）`,
          "warn", 6000);
      }
      return applyDroppedPath(input, d.path);
    }
  } catch (e) { /* 老服务端没这个接口，继续试剪贴板 */ }

  // 兜底：用户可能刚在资源管理器里复制过这个文件夹
  try {
    const c = await getJSON("/api/clipboard-folder?name=" + q(name), 8000);
    if (c && c.ok && c.path) {
      toast("已用剪贴板里的路径填入", "ok", 2600);
      return applyDroppedPath(input, c.path);
    }
  } catch (e) { /* 读不到就算了 */ }

  const tip = "拖拽只拿到文件夹名，本机没找到完整路径："
    + "在资源管理器里 Ctrl+C 复制该文件夹，回到页面按 Ctrl+V；或直接粘贴完整路径";
  toast(`没找到「${name}」的完整路径`, "warn", 8000);
  if (input.id === "browse-path") {
    if (browseMode() !== "custom") {
      state.viewer.mode = "custom";
      updateBrowseUI();
    }
    $("browse-hint").textContent = tip;
  }
}

/** Ctrl+V：剪贴板里是文件夹（资源管理器复制的）时，直接取本机路径填进来 */
async function pasteClipboardFolder(input) {
  try {
    const d = await getJSON("/api/clipboard-folder", 8000);
    if (d && d.ok && d.path) {
      if (input.id === "browse-path" && browseMode() !== "custom") {
        state.viewer.mode = "custom";
        updateBrowseUI();
      }
      toast("已从剪贴板填入文件夹路径", "ok", 2400);
      return applyDroppedPath(input, d.path);
    }
    toast("剪贴板里没有文件夹：先在资源管理器里 Ctrl+C 复制文件夹，再回来粘贴",
      "warn", 6500);
  } catch (e) {
    toast("读取剪贴板失败（要在运行服务的这台电脑上操作）", "err", 6000);
  }
}

/** 这次拖拽该落到哪个路径框：路径框 > 浏览面板 > 画面 */
function dropTargetFor(el) {
  if (!el || !el.closest) return null;
  const input = el.closest("[data-drop-folder]");
  if (input) return { input, zone: input };
  if (el.closest("#group-body-browse")) {
    return { input: $("browse-path"), zone: $("group-body-browse") };
  }
  if (el.closest("#stage")) return { input: $("browse-path"), zone: $("stage") };
  return null;
}

/** 拖拽落到目标框：先试文本身份的完整路径，再按文件夹名让服务端定位 */
async function handleFolderDrop(input, dt) {
  if (!input) return;
  const direct = pathFromDropText(dt.getData("text/uri-list"))
    || pathFromDropText(dt.getData("text/plain"))
    || pathFromDropText((dt.files && dt.files[0] && dt.files[0].path) || "");
  if (direct) return applyDroppedPath(input, direct);

  const name = ((dt.files && dt.files[0] && dt.files[0].name) || "").trim();
  if (!name) {
    toast("没识别到文件夹：拖一个文件夹进来，或手动粘贴路径", "warn", 5200);
    return;
  }
  if (input.id === "browse-path" && browseMode() !== "custom") {
    state.viewer.mode = "custom";
    updateBrowseUI();
  }
  const children = await dropChildNames(dt);
  toast(`正在定位「${name}」…`, "info", 2000);
  await resolveDroppedName(name, input, children);
}

/** 全局接住拖拽：路径框、浏览面板、画面都能落；其它地方只挡住浏览器默认打开 */
function setupFolderDrop() {
  let hotEl = null;
  let hotTimer = 0;
  const setHot = (el) => {
    clearTimeout(hotTimer);
    if (hotEl !== el) {
      if (hotEl) hotEl.classList.remove("drop-hot");
      hotEl = el;
      if (hotEl) hotEl.classList.add("drop-hot");
    }
    // 一直悬停时 dragover 会持续刷新，这里也续期，免得高亮自己灭掉
    if (hotEl) hotTimer = setTimeout(() => setHot(null), 1200);
  };

  document.addEventListener("dragenter", (e) => {
    if (!hasDroppedFiles(e.dataTransfer)) return;
    const t = dropTargetFor(e.target);
    if (t) { e.preventDefault(); setHot(t.zone); }
  });
  document.addEventListener("dragover", (e) => {
    if (!hasDroppedFiles(e.dataTransfer)) return;
    e.preventDefault();   // 任何位置都挡掉「浏览器直接打开被拖进来的文件」
    try { e.dataTransfer.dropEffect = "copy"; } catch (err) { /* ignore */ }
    const t = dropTargetFor(e.target);
    setHot(t ? t.zone : null);
  });
  document.addEventListener("dragleave", (e) => {
    if (!e.relatedTarget) setHot(null);   // 拖出窗口
  });
  document.addEventListener("drop", async (e) => {
    if (!hasDroppedFiles(e.dataTransfer)) return;
    e.preventDefault();
    e.stopPropagation();
    const t = dropTargetFor(e.target);
    setHot(null);
    if (!t) {
      toast("把文件夹拖到左边的路径框、「浏览对比图」面板或画面上", "warn", 4600);
      return;
    }
    await handleFolderDrop(t.input, e.dataTransfer);
  });
  window.addEventListener("blur", () => setHot(null));
}

/* ---------------- 目录选择弹窗 ---------------- */

function openDirModal(target) {
  state.dirTarget = target;
  state.dirOpen = true;
  const titles = {
    input: "选择输入文件夹",
    output: "选择输出文件夹",
    "queue-input": "选择队列输入文件夹",
    "queue-output": "选择队列输出文件夹",
    "comfy-input": "选择 ComfyUI input 文件夹",
    "control-pool": "选择统一原图库",
  };
  $("dir-modal-title").textContent = titles[target] || "选择文件夹";
  const current = target === "input" ? $("in-folder").value.trim()
    : target === "output" ? $("out-folder").value.trim()
      : target === "queue-input" ? $("queue-in-folder").value.trim()
        : target === "queue-output" ? $("queue-out-folder").value.trim()
          : target === "comfy-input" ? $("comfy-input-folder").value.trim()
            : target === "control-pool" ? $("control-pool-folder").value.trim()
              : "";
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
  } else if (target === "queue-input") {
    $("queue-in-folder").value = path;
    if (!$("queue-out-folder").value.trim()) $("queue-out-folder").focus();
    toast("已填入队列输入文件夹", "info", 2000);
  } else if (target === "queue-output") {
    $("queue-out-folder").value = path;
    toast("已填入队列输出文件夹", "info", 2000);
  } else if (target === "comfy-input") {
    $("comfy-input-folder").value = path;
    saveSoon();
  } else if (target === "control-pool") {
    $("control-pool-folder").value = path;
    saveSoon();
  }
}

function onOutputCommitted() {
  saveSoon();
  updateFolderHints();
  updateBrowseUI();
  if (browseMode() === "custom") return;  // 自定义模式下不抢浏览目标
  if (!$("out-folder").value.trim()) return;
  applyBrowseTarget();
}

/* ---------------- 提示词预设 ---------------- */

/**
 * 把预设词语追加到提示词末尾：预设是「闭眼」「异色瞳」这类短词，
 * 不覆盖原提示词；已有同一词时不重复追加。
 */
function appendPromptTerm(current, term) {
  const base = String(current || "").trim();
  const word = String(term || "").trim();
  if (!word) return base;
  if (!base) return word;
  const tokens = base.split(/[,，、;；]+/).map((s) => s.trim()).filter(Boolean);
  if (tokens.includes(word)) return base;
  const sep = /[,，、;；]\s*$/.test(base) ? ""
    : (/[\u4e00-\u9fff]/.test(base) || /[\u4e00-\u9fff]/.test(word) ? "，" : ", ");
  return base + sep + word;
}

function presetList(target) {
  if (!state.config) return [];
  return target === "req"
    ? (state.config.keyword_presets || [])
    : (state.config.presets || []);
}

function renderPresets(target) {
  const box = $(target === "req" ? "req-presets" : "presets");
  if (!box) return;
  const presets = presetList(target);
  box.innerHTML = "";
  if (!presets.length) {
    box.innerHTML = target === "req"
      ? '<span class="empty">暂无词语预设，在上方输入词语后点「添加预设」</span>'
      : '<span class="empty">暂无预设，输入提示词后点「存为预设」</span>';
    return;
  }
  for (const p of presets) {
    const chip = document.createElement("span");
    chip.className = "preset";
    chip.title = target === "req"
      ? `追加「${p}」到本次提示词后面`
      : `使用预设「${p}」（替换当前提示词）`;
    const label = document.createElement("button");
    label.type = "button";
    label.className = "preset-label";
    label.textContent = p;
    label.addEventListener("click", () => {
      if (target === "req") {
        // 重生成弹窗：词语预设追加到本次提示词末尾
        const field = $("req-prompt");
        if (!field) return;
        const before = String(field.value || "");
        const next = appendPromptTerm(before, p);
        if (next === before.trim()) {
          toast(`提示词里已有「${p}」`, "warn", 1800);
          return;
        }
        field.value = next;
        field.focus();
      } else {
        // 主页：整段替换提示词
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
      deletePreset(target, p);
    });
    chip.append(label, del);
    box.appendChild(chip);
  }
}

async function addPreset(source) {
  // 重生成弹窗新增「追加词语」预设（从独立词语输入框读取，独立保存）；
  // 主面板沿用整段提示词预设（prompt_presets.json）。
  const isKeyword = source === "req";
  const text = (isKeyword ? ($("req-preset-new") && $("req-preset-new").value || "")
    : $("prompt").value).trim();
  if (!text) return toast("预设内容为空，无法保存", "warn");
  if (presetList(source).includes(text)) {
    return toast("这条预设已存在", "warn");
  }
  const payload = { action: "add", text };
  if (isKeyword) payload.kind = "keyword";
  try {
    const d = await postJSON("/api/presets", payload);
    if (!d.ok) return toast(d.error || "保存预设失败", "err");
    if (isKeyword) {
      state.config.keyword_presets = d.keyword_presets;
      if ($("req-preset-new")) $("req-preset-new").value = "";
      if (state.reqAsk) renderPresets("req");
    } else {
      state.config.presets = d.presets;
      renderPresets("main");
    }
    toast(isKeyword ? "已添加词语预设" : "已保存为预设", "ok", 2200);
  } catch (e) {
    toast("保存预设失败", "err");
  }
}

async function deletePreset(target, text) {
  const isKeyword = target === "req";
  if (!window.confirm(`删除${isKeyword ? "词语" : ""}预设「${text}」？`)) return;
  const payload = { action: "delete", text };
  if (isKeyword) payload.kind = "keyword";
  try {
    const d = await postJSON("/api/presets", payload);
    if (!d.ok) return toast(d.error || "删除失败", "err");
    if (isKeyword) {
      state.config.keyword_presets = d.keyword_presets;
      if (state.reqAsk) renderPresets("req");
    } else {
      state.config.presets = d.presets;
      renderPresets("main");
    }
  } catch (e) {
    toast("删除预设失败", "err");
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
  document.body.classList.toggle("modal-open", any || state.dirOpen || !!state.delAsk || !!state.reqAsk);
}

function toggleImmersive(force) {
  const next = force == null ? !state.immersive : !!force;
  state.immersive = next;
  document.body.classList.toggle("immersive", next);
  $("btn-immersive-exit").classList.toggle("hidden", !next);
  updateCompareOrientation();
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

  // 主对比图双击：只看这一张（隐藏隔壁那张），再双击还原
  for (const [id, side] of [["img-input", "input"], ["img-output", "output"]]) {
    const img = $(id);
    if (!img) continue;
    img.addEventListener("dblclick", (e) => {
      if (!img.getAttribute("src") || img.classList.contains("hidden")) return;
      e.preventDefault();
      setCompareSolo(state.compareSolo === side ? "" : side);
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
    const box = $("pair-list");
    if (box) box.scrollTop = 0;
    renderPairList(state.pairs || []);
  });
  initPairListDrag();
  // 对比组缩略图保持懒加载：只对已出现在列表里的失败图片自动重试
  $("pair-list").addEventListener("error", (e) => {
    const img = e.target;
    if (!(img instanceof HTMLImageElement)) return;
    const tries = Number(img.dataset.retryTries || 0);
    if (tries >= 4) return;
    img.dataset.retryTries = String(tries + 1);
    const delay = Math.min(1500 * Math.pow(2, tries), 12000);
    // 重试时逐级缩小：链路很慢时 6KB 也可能传不完，96px 一般就够了
    const THUMB_RETRY_WIDTHS = [192, 160, 128, 96];
    setTimeout(() => {
      try {
        const u = new URL(img.getAttribute("src") || img.src, location.href);
        u.searchParams.set("retry", img.dataset.retryTries);
        u.searchParams.set("w", String(THUMB_RETRY_WIDTHS[Math.min(tries, 3)]));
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
  $("btn-queue-add").addEventListener("click", addFolderQueue);
  $("folder-queue-list").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-queue-index]");
    if (!btn) return;
    removeFolderQueue(Number(btn.dataset.queueIndex));
  });
  for (const id of ["queue-in-folder", "queue-out-folder"]) {
    $(id).addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); addFolderQueue(); }
    });
  }
  $("in-folder").addEventListener("input", () => {
    clearTimeout(state.folderTimer);
    state.folderTimer = setTimeout(refreshInputCount, 400);
    updateFolderHints();
    saveSoon();
  });
  $("in-folder").addEventListener("change", () => {
    clearTimeout(state.folderTimer);
    refreshInputCount();
    updateFolderHints();
    saveSoon();
  });
  $("out-folder").addEventListener("input", () => {
    saveSoon();
    updateFolderHints();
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
    const d = state.lastStatus || {};
    // 仅插队重生成期间底部按钮是「开始」：点击把批量任务排队
    if (d.running && d.priority_only && !d.queued_batch && !d.stopping) {
      startRun();
      return;
    }
    if (d.queued_batch) return;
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
  // 按钮与空格走同一个入口：先弹居中的两次确认框，再执行
  $("btn-requeue").addEventListener("click", () => openRequeueConfirm(state.viewing));
  $("priority-items").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-priority-remove]");
    if (!btn) return;
    removePriorityItem(btn.dataset.priorityRemove);
  });
  $("btn-priority-clear").addEventListener("click", clearPriority);
  // 刷新按钮：刷新数据 + 主动跳到最新一张（这是唯一会跳到最新的入口）
  $("btn-pairs-refresh").addEventListener("click", async () => {
    if (!state.viewer.job) return toast("请先选择对比图目录", "err");
    const before = state.viewing ? state.viewing.name : "";
    await refreshPairState(true);  // 只刷新数据，不动浏览位置
    const latest = await jumpToLatest();
    if (!latest) return toast("目录里还没有对比图", "warn", 2400);
    const atLatest = latest.name === before;
    toast(atLatest ? "已是最新一张" : `已跳到最新：${latest.name}`,
      atLatest ? "warn" : "ok", 2200);
  });
  $("chk-live")?.addEventListener("change", () => {
    setLivePreview($("chk-live").checked);
  });
  // 自动播放：填秒数 → 启动；再点一次停止（元素缺失时不能拖垮后面的绑定）
  $("btn-autoplay")?.addEventListener("click", toggleAutoplay);
  $("autoplay-hud")?.addEventListener("click", () => stopAutoplay("已停止自动播放"));
  $("autoplay-secs")?.addEventListener("change", () => {
    const secs = parseAutoplaySecs($("autoplay-secs").value);
    if (secs == null) {
      $("autoplay-secs").value = String(state.autoplay.secs);
      return toast(`每张停留秒数请填 ${AUTOPLAY_MIN_SECS}–${AUTOPLAY_MAX_SECS} 之间的数字`, "warn", 3200);
    }
    state.autoplay.secs = secs;
    $("autoplay-secs").value = String(secs);
    saveAutoplaySecs();
    updateAutoplayUI();
    if (state.pairState) updateStageInfo(state.pairState);
  });
  $("autoplay-secs")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); $("autoplay-secs").blur(); toggleAutoplay(); }
  });
  // 浏览对比图：输出 / 自定义文件夹两种形态来回切
  $("btn-browse-mode").addEventListener("click", toggleBrowseMode);
  $("browse-path").addEventListener("keydown", (e) => {
    // 中文输入法里回车是「确认候选词」，不能当成提交路径
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === "Enter") {
      e.preventDefault();
      commitBrowsePath();
    } else if (e.key === "Escape") {
      e.preventDefault();
      $("browse-path").value = state.viewer.custom || "";
      $("browse-path").blur();
    }
  });
  // 填了路径却忘了回车：点到别处也算提交（值没变就不重复扫描）。
  // 点「回到输出」按钮时跳过——那一下要切形态，不该顺带把目录改掉。
  $("browse-path").addEventListener("blur", () => {
    setTimeout(() => {
      if (document.activeElement && document.activeElement.id === "btn-browse-mode") return;
      if (!$("browse-path").value.trim()) return;
      if (normalizeFolderPath($("browse-path").value) === state.viewer.custom) return;
      if (browseMode() !== "custom") return;
      commitBrowsePath();
    }, 120);
  });
  // 拖文件夹：路径框、浏览面板、画面都能接住（浏览器只给名字，服务端定位）
  setupFolderDrop();
  // 资源管理器里 Ctrl+C 复制文件夹后，回来 Ctrl+V 直接取本机路径
  $("browse-path").addEventListener("paste", (e) => {
    const text = (e.clipboardData && e.clipboardData.getData("text/plain") || "").trim();
    if (text) return;              // 有文本就走浏览器默认粘贴，回车/失焦时提交
    e.preventDefault();
    pasteClipboardFolder($("browse-path"));
  });
  $("browse-path").addEventListener("keydown", (e) => {
    if (!(e.ctrlKey || e.metaKey) || String(e.key || "").toLowerCase() !== "v") return;
    setTimeout(() => {
      if ($("browse-path").value.trim()) return;   // 浏览器已经把文本粘进来了
      pasteClipboardFolder($("browse-path"));
    }, 90);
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

  // 删除确认框
  $("btn-del-ok").addEventListener("click", () => confirmDeletePrompt());
  $("btn-del-cancel").addEventListener("click", () => {
    closeDeleteConfirm();
    toast("已取消删除", "warn", 2600);
  });

  // 重生成确认框
  $("btn-req-ok").addEventListener("click", () => confirmRequeuePrompt());
  $("btn-req-cancel").addEventListener("click", () => {
    closeRequeueConfirm();
    toast("已取消重生成", "warn", 2400);
  });
  $("btn-req-preset-add").addEventListener("click", () => addPreset("req"));

  // 键盘
  document.addEventListener("keydown", (e) => {
    if (e.isComposing || e.defaultPrevented) return;

    // 只处理当前前台页面收到的按键：
    // 切到别的标签页/窗口时浏览器不会把 keydown 派发到这里，
    // 这里再兜一道（后台标签页、失焦窗口），避免在别处按删除键误删图
    if (!document.hasFocus() || document.visibilityState === "hidden") return;

    // 删除确认框打开时独占键盘：只有 确定 / 取消 / ↑↓ 切图 能让它消失，
    // 其它按键一律吞掉，不会透传到下面的切图、沉浸、抽屉等快捷键
    if (state.delAsk) {
      if (e.key === "Escape") {
        e.preventDefault();
        closeDeleteConfirm();
        toast("已取消删除", "warn", 2600);
        return;
      }
      if (e.key === "Enter" || e.key === "Backspace") {
        e.preventDefault();
        if (!e.repeat) confirmDeletePrompt();
        return;
      }
      if (e.key === "ArrowUp" || e.key === "ArrowDown") {
        e.preventDefault();
        closeDeleteConfirm();
        const now = Date.now();
        if (now - state.navLast < 140) return;
        state.navLast = now;
        navigate(e.key === "ArrowUp" ? -1 : 1);
        return;
      }
      // Tab 只在「取消 / 确认删除」之间循环，焦点不会跑到弹窗背后的界面
      if (e.key === "Tab" && !e.ctrlKey && !e.metaKey) {
        e.preventDefault();
        const cur = document.activeElement && document.activeElement.id;
        $(cur === "btn-del-cancel" ? "btn-del-ok" : "btn-del-cancel").focus();
        return;
      }
      e.preventDefault();
      return;
    }

    // 重生成确认框：同样独占键盘，只有 确定 / 取消 / ↑↓ 切图 能让它消失
    if (state.reqAsk) {
      const tgt = e.target;
      const typing = !!(tgt && (tgt.tagName === "TEXTAREA" || tgt.tagName === "INPUT"));
      const modalBtn = tgt && tgt.closest ? tgt.closest("#req-modal button") : null;
      // 弹窗里除 确认/取消 以外的按钮（预设项、添加预设、删除预设）
      const actionBtn = !!(modalBtn && modalBtn.id !== "btn-req-ok"
        && modalBtn.id !== "btn-req-cancel");
      if (e.key === "Escape") {
        e.preventDefault();
        closeRequeueConfirm();
        toast("已取消重生成", "warn", 2400);
        return;
      }
      // Tab 在弹窗内部的输入框 / 预设 / 按钮之间循环，焦点不跑到背后界面
      if (e.key === "Tab" && !e.ctrlKey && !e.metaKey) {
        e.preventDefault();
        const list = Array.from(document.querySelectorAll(
          "#req-modal textarea, #req-modal input, #req-modal button"))
          .filter((el) => !el.disabled && el.offsetParent !== null);
        if (!list.length) return;
        const cur = list.indexOf(document.activeElement);
        const dir = e.shiftKey ? -1 : 1;
        const next = list[cur < 0
          ? (dir > 0 ? 0 : list.length - 1)
          : (cur + dir + list.length) % list.length];
        next.focus();
        return;
      }
      // 在输入框内：正常打字 / 换行 / 方向键，不触发确认或切图
      if (typing) {
        if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
          e.preventDefault();
          if (!e.repeat) confirmRequeuePrompt();
        } else if (tgt.id === "req-preset-new" && e.key === "Enter"
                   && !e.ctrlKey && !e.metaKey) {
          e.preventDefault();
          if (!e.repeat) addPreset("req");
        }
        return;
      }
      // 焦点在预设等辅助按钮上：空格 / 回车按原生方式触发该按钮
      if (actionBtn && (e.key === " " || e.code === "Space" || e.key === "Enter")) {
        return;
      }
      if (e.key === " " || e.code === "Space" || e.key === "Enter") {
        e.preventDefault();
        if (!e.repeat) confirmRequeuePrompt();
        return;
      }
      if (e.key === "ArrowUp" || e.key === "ArrowDown") {
        e.preventDefault();
        closeRequeueConfirm();
        const now = Date.now();
        if (now - state.navLast < 140) return;
        state.navLast = now;
        navigate(e.key === "ArrowUp" ? -1 : 1);
        return;
      }
      e.preventDefault();
      return;
    }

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
      // 自动播放优先停：全屏里工具条是隐藏的，Esc 是最顺手的停止方式
      if (state.autoplay.on) { stopAutoplay("已停止自动播放"); return; }
      // 单图查看（双击隐藏了另一侧）：Esc 恢复双图
      if (state.compareSolo) { setCompareSolo(""); return; }
      if (state.immersive) { toggleImmersive(false); return; }
    }

    // Tab 切换沉浸模式，并联动进入/退出浏览器全屏
    // （输入框、弹窗、抽屉内保持原生 Tab 焦点导航）
    if (e.key === "Tab"
        && !e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey
        && !isEditable(e.target)
        && !state.dirOpen
        && !state.drawerOpen && !state.sidebarOpen) {
      e.preventDefault();
      toggleImmersive();
      return;
    }

    // 空格：弹出重生成确认框（第一次按弹窗，弹窗里再按一次空格才执行），
    // 兼作「重生成」按钮的快捷键；输入框/抽屉/弹窗里不接管
    if ((e.key === " " || e.code === "Space")
        && !e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey
        && !isEditable(e.target)
        && !state.dirOpen && !state.drawerOpen) {
      // 阻止页面滚动，也阻止「空格点击聚焦中的按钮」造成双触发
      e.preventDefault();
      if (e.repeat) return;   // 长按连发不算确认，防误触
      const blocked = requeueBlockedReason();
      if (blocked) return toast(blocked, "warn");
      openRequeueConfirm(state.viewing);
      return;
    }

    // ↑ / ↓ 切换上一对 / 下一对
    if ((e.key === "ArrowUp" || e.key === "ArrowDown")
        && !e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey
        && !isEditable(e.target)
        && !state.dirOpen && !state.drawerOpen) {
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

    // Backspace 删除当前对比组：弹出居中确认框，确认后才真删
    // （输入框/弹窗/抽屉内不接管，避免删字或误删别的行；
    //   长按连发的 repeat 事件不算确认，防止按住不放直接删掉）
    if (e.key === "Backspace"
        && !e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey
        && !isEditable(e.target)
        && !state.dirOpen && !state.drawerOpen) {
      e.preventDefault();
      if (!e.repeat) armDeleteCurrent();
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
    updateCompareOrientation();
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
