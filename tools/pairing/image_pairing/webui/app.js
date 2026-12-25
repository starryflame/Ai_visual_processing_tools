/* ============================================================
   图片配对工具 · Pairing Desk — 前端交互
   无构建、原生 JS；所有状态以服务端 /api/state 快照为准
   ============================================================ */
(function () {
  'use strict';

  // ------------------------------------------------------------------ //
  // 基础工具
  // ------------------------------------------------------------------ //
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  const LS = {
    get(key, fallback) {
      try { const raw = localStorage.getItem('ip.' + key); return raw === null ? fallback : JSON.parse(raw); }
      catch (_) { return fallback; }
    },
    set(key, value) { try { localStorage.setItem('ip.' + key, JSON.stringify(value)); } catch (_) { /* 忽略隐私模式 */ } },
  };

  function hashStr(s) {
    let h = 5381;
    for (let i = 0; i < s.length; i++) h = ((h << 5) + h + s.charCodeAt(i)) | 0;
    return (h >>> 0).toString(36);
  }
  function baseName(p) {
    const s = String(p || '').replace(/[\\/]+$/, '');
    const i = Math.max(s.lastIndexOf('\\'), s.lastIndexOf('/'));
    return s.slice(i + 1) || s;
  }
  function fmtBytes(n) {
    if (n == null) return '';
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return Math.round(n / 1024) + ' KB';
    return (n / 1024 / 1024).toFixed(1) + ' MB';
  }
  function debounce(fn, ms) {
    let t = null;
    return function () { const args = arguments; clearTimeout(t); t = setTimeout(() => fn.apply(null, args), ms); };
  }

  // ------------------------------------------------------------------ //
  // 应用状态
  // ------------------------------------------------------------------ //
  let prefs = Object.assign({ pairFormat: false, askExport: false, preview: false }, LS.get('prefs', {}));
  function savePrefs() { LS.set('prefs', prefs); }

  let S = null; // 服务端状态快照

  const UI = {
    theme: LS.get('theme', 'light') === 'dark' ? 'dark' : 'light',
    fullscreen: false,
    single: { on: false },
    compare: { on: false, frac: 0.5, px: 0, dispW: 0, dispH: 0, key: '' },
    panels: {
      left: { zoom: 1, tx: 0, ty: 0, imgKey: '', nameKey: '', failedUrl: '', box: { w: 0, h: 0 }, drag: null },
      right: { zoom: 1, tx: 0, ty: 0, imgKey: '', nameKey: '', failedUrl: '', box: { w: 0, h: 0 }, drag: null },
    },
    nonce: { left: 1, right: 1 },
    sideSig: { left: null, right: null },
    exportDirty: false,
    lastShown: { left: '', right: '' },
    exporting: false,
    job: null,
    jobTimer: null,
    prefetch: new Set(),
    exportDlg: null,
  };

  const MODAL_IDS = ['modal-confirm', 'modal-export', 'modal-crop', 'modal-progress', 'modal-result', 'modal-path', 'modal-shortcuts'];

  // ------------------------------------------------------------------ //
  // API
  // ------------------------------------------------------------------ //
  async function api(path, body, method) {
    const opts = { method: method || (body === undefined ? 'GET' : 'POST'), headers: {} };
    if (body !== undefined) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body || {});
    }
    let res;
    try {
      res = await fetch(path, opts);
    } catch (_) {
      throw new Error('无法连接本地服务，请确认程序窗口仍在运行');
    }
    let data = null;
    try { data = await res.json(); } catch (_) { /* 非 JSON */ }
    if (!res.ok || !data || data.ok === false) {
      throw new Error((data && data.error) || `请求失败（HTTP ${res.status}）`);
    }
    return data;
  }

  // ------------------------------------------------------------------ //
  // 状态提示 / Toast / 弹窗
  // ------------------------------------------------------------------ //
  function setStatus(text, kind) {
    const t = text || '就绪';
    const el = $('#status-text');
    el.textContent = t;
    el.title = t;
    let k = kind;
    if (!k) {
      if (/^✓/.test(t)) k = 'ok';
      else if (/(失败|错误|无效|不存在|无法)/.test(t)) k = 'err';
    }
    $('#status-dot').className = 'status-dot' + (k ? ' ' + k : '');
  }

  const TOAST_ICON = { success: '#i-check-circle', error: '#i-warning', warn: '#i-warning', info: '#i-info' };
  function toast(type, text, duration) {
    const box = $('#toasts');
    const el = document.createElement('div');
    el.className = 'toast ' + (type || 'info');
    const ic = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    ic.setAttribute('class', 'ic');
    const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', TOAST_ICON[type] || '#i-info');
    ic.appendChild(use);
    const span = document.createElement('span');
    span.textContent = String(text == null ? '' : text);
    el.appendChild(ic); el.appendChild(span);
    let closed = false;
    const close = () => {
      if (closed) return;
      closed = true;
      el.classList.add('is-leaving');
      setTimeout(() => el.remove(), 220);
    };
    el.addEventListener('click', close);
    box.appendChild(el);
    // 最多同时保留 2 条，避免校验提示层层堆叠遮挡界面
    while (box.children.length > 2) box.firstElementChild.remove();
    const fallback = type === 'error' ? 5000 : type === 'warn' ? 4000 : 3200;
    setTimeout(close, duration || fallback);
  }

  function openModal(id, blocking) {
    const el = $('#' + id);
    el.hidden = false;
    el.dataset.blocking = blocking ? '1' : '';
  }
  function closeModal(id) {
    const el = $('#' + id);
    if (!el) return;
    el.hidden = true;
    el.dataset.blocking = '';
  }
  function topModal() {
    const open = MODAL_IDS.filter((id) => !$('#' + id).hidden);
    return open.length ? open[open.length - 1] : null;
  }
  function anyModalOpen() { return MODAL_IDS.some((id) => !$('#' + id).hidden); }

  // 确认框
  let confirmResolver = null;
  function showConfirm(opts) {
    return new Promise((resolve) => {
      confirmResolver = resolve;
      $('#confirm-title').textContent = opts.title || '确认';
      $('#confirm-msg').textContent = opts.message || '';
      const ok = $('#confirm-ok'), cancel = $('#confirm-cancel');
      ok.textContent = opts.okText || '确定';
      cancel.textContent = opts.cancelText || '取消';
      ok.className = 'btn ' + (opts.danger === false ? 'primary' : 'danger');
      $('#modal-confirm').dataset.backspace = opts.backspaceOk ? '1' : '';
      openModal('modal-confirm');
      setTimeout(() => ok.focus(), 30);
    });
  }
  function settleConfirm(result) {
    const el = $('#modal-confirm');
    if (el.hidden) return;
    closeModal('modal-confirm');
    const r = confirmResolver;
    confirmResolver = null;
    if (r) r(result);
  }

  // 手动输入路径（opts.browse：在对话框左下角显示「浏览…」按钮，值为 'export' / 'left' / 'right' / 'auto'）
  let pathResolver = null;
  let pathBrowse = null;
  function promptPath(opts) {
    return new Promise((resolve) => {
      pathResolver = resolve;
      pathBrowse = opts.browse || null;
      $('#path-title').textContent = opts.title || '输入文件夹路径';
      $('#path-hint').textContent = opts.hint || '';
      $('#btn-path-browse').hidden = !pathBrowse;
      const input = $('#path-input');
      input.value = opts.value || '';
      input.placeholder = opts.placeholder || '例如 D:\\dataset\\control';
      openModal('modal-path');
      setTimeout(() => { input.focus(); input.select(); }, 30);
    });
  }
  function settlePath(value) {
    const el = $('#modal-path');
    if (el.hidden) return;
    pathBrowse = null;
    $('#btn-path-browse').hidden = true;
    closeModal('modal-path');
    const r = pathResolver;
    pathResolver = null;
    if (r) r(value);
  }

  async function onPathBrowseClick() {
    const target = pathBrowse;
    if (!target) return;
    const btn = $('#btn-path-browse');
    if (btn.disabled) return;
    btn.disabled = true;
    try {
      const title = target === 'export' ? '选择导出文件夹'
        : target === 'left' ? '选择左侧面板文件夹'
        : target === 'right' ? '选择右侧面板文件夹' : '选择文件夹';
      const res = await api('/api/dialog/pick', { mode: 'dir', title: title });
      if (res.cancelled || !res.path) return;
      settlePath(res.path);
    } catch (err) { toast('error', err.message); }
    finally { btn.disabled = false; }
  }

  function requestCloseModal(id) {
    if (id === 'modal-progress') return;
    if (id === 'modal-confirm') { settleConfirm(false); return; }
    if (id === 'modal-path') { settlePath(null); return; }
    if (id === 'modal-crop') { closeCropEditor(); return; }
    if (id === 'modal-export') { UI.exportDlg = null; closeModal('modal-export'); return; }
    closeModal(id);
  }

  // ------------------------------------------------------------------ //
  // 主题
  // ------------------------------------------------------------------ //
  function applyTheme(theme) {
    UI.theme = theme === 'dark' ? 'dark' : 'light';
    document.documentElement.dataset.theme = UI.theme;
    const use = $('#theme-icon');
    if (use) use.setAttribute('href', UI.theme === 'dark' ? '#i-sun' : '#i-moon');
    const btn = $('#btn-theme');
    if (btn) btn.title = UI.theme === 'dark' ? '切换到浅色主题' : '切换到深色主题';
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', UI.theme === 'dark' ? '#1A1916' : '#EFECE6');
    LS.set('theme', UI.theme);
  }

  // ------------------------------------------------------------------ //
  // 状态应用与整体渲染
  // ------------------------------------------------------------------ //
  function applyState(next, opts) {
    if (!next) return;
    S = next;
    for (const side of ['left', 'right']) {
      const p = S[side];
      const sig = (p.folderKey || '') + '|' + hashStr((p.files || []).join('\n'));
      if (UI.sideSig[side] !== null && UI.sideSig[side] !== sig) UI.nonce[side]++;
      UI.sideSig[side] = sig;
    }
    const curKey = (side) => (S[side].current ? (S[side].folderKey || '') + '|' + S[side].current.name : '');
    if (UI.exportDirty && (curKey('left') !== UI.lastShown.left || curKey('right') !== UI.lastShown.right)) {
      UI.exportDirty = false;
    }
    renderAll();
    if (opts && opts.message) setStatus(opts.message);
  }

  async function refreshState() {
    try {
      const data = await api('/api/state');
      applyState(data.state);
    } catch (err) { toast('error', err.message); }
  }

  function renderAll() {
    if (!S) return;
    applyLayoutMode();
    renderTopbar();
    renderToggles();
    renderLists();
    renderPanel('left');
    if (!UI.single.on) renderPanel('right');
    renderCompare();
    renderExportButtons();
  }

  // 单图模式：居中只显示一个面板（左侧列表的图片），屏蔽所有配对相关入口
  function applyLayoutMode() {
    const single = UI.single.on;
    document.body.classList.toggle('is-single', single);
    $('#previews').classList.toggle('is-single', single);
    const btn = $('#btn-single');
    if (btn) {
      btn.classList.toggle('is-active', single);
      btn.title = single ? '退出单图模式（回到左右双图预览）' : '单图模式：仅居中展示左侧列表的图片，屏蔽配对操作';
      const label = btn.querySelector('span');
      if (label) label.textContent = single ? '退出单图' : '单图模式';
    }
    const pill = $('#panel-left .side-pill');
    if (pill) pill.textContent = single ? '单图 · 左侧列表' : '左侧 · control';
    const railPrev = $('#btn-sync-prev'), railNext = $('#btn-sync-next'), railDel = $('#btn-sync-delete');
    if (railPrev) railPrev.title = single ? '上一张 (↑)' : '同步上一张 (↑)';
    if (railNext) railNext.title = single ? '下一张 (↓)' : '同步下一张 (↓)';
    if (railDel) railDel.title = single ? '删除当前图片 (Backspace)' : '同步删除当前左右图片 (Backspace)';
  }

  function renderTopbar() {
    const f = S.exportFolder || '';
    const pill = $('#btn-export-folder');
    pill.classList.toggle('is-empty', !f);
    if (f) {
      $('#export-folder-name').textContent = baseName(f) || f;
      $('#export-folder-path').textContent = f;
      pill.title = '导出文件夹：' + f + '\n点击更换（弹出系统目录选择）';
    } else {
      $('#export-folder-name').textContent = '未设置导出文件夹';
      $('#export-folder-path').textContent = '点击选择导出目录';
      pill.title = '点击选择导出文件夹';
    }
  }

  function renderToggles() {
    [['opt-pair-format', 'pairFormat'], ['opt-ask-export', 'askExport'], ['opt-preview', 'preview']].forEach(([id, key]) => {
      const cb = $('#' + id);
      cb.checked = !!prefs[key];
      cb.closest('.chip').classList.toggle('is-on', !!prefs[key]);
    });
    const sh = $('#opt-shuffle-read');
    sh.checked = !!S.shuffleRead;
    $('#shuffle-chip').classList.toggle('is-on', !!S.shuffleRead);
  }

  function renderExportButtons() {
    const busy = UI.exporting;
    const ed = $('#btn-export');
    ed.disabled = busy || UI.exportDirty;
    ed.querySelector('span').textContent = busy ? '导出中…' : '导出配对';
    ed.title = UI.exportDirty ? '已导出当前配对，切换图片后可再次导出' : '导出当前左右配对';
    $('#btn-auto-pair').disabled = busy;
  }

  // ------------------------------------------------------------------ //
  // 配对列表
  // ------------------------------------------------------------------ //
  const listCache = { left: '', right: '' };
  const lastIndex = { left: -1, right: -1 };

  function renderLists() {
    for (const side of ['left', 'right']) {
      const p = S[side];
      const el = $('#' + side + '-list');
      $('#' + side + '-count').textContent = p.total;
      const markedSet = new Set(p.marked || []);
      const pairedSet = new Set(p.paired || []);
      const sig = [p.folderKey || '', p.listMode || '', (p.files || []).join('\u0001'), (p.marked || []).join(','), (p.paired || []).join(',')].join('|');
      let rebuilt = false;
      if (listCache[side] !== sig) {
        listCache[side] = sig;
        rebuilt = true;
        lastIndex[side] = -1;
        if (!p.files.length) {
          el.innerHTML = p.folder
            ? '<div class="list-empty">该文件夹没有图片' + (p.listMode !== 'folder' ? '（当前仅显示 ' + (p.listMode === 'start' ? 'N_start' : 'N_end') + ' 命名文件）' : '') + '<br><span class="hint">支持 jpg / jpeg / png / webp / bmp</span></div>'
            : '<div class="list-empty">尚未选择文件夹<br><span class="hint">点击上方文件夹按钮，或把文件夹路径拖到预览区</span></div>';
        } else {
          const frag = document.createDocumentFragment();
          p.files.forEach((name, i) => {
            const row = document.createElement('div');
            let cls = 'list-row';
            if (markedSet.has(name)) cls += ' is-marked';
            else if (pairedSet.has(name)) cls += ' is-paired';
            if (i === p.index) cls += ' is-current';
            row.className = cls;
            row.dataset.index = String(i);
            row.setAttribute('role', 'option');
            row.setAttribute('aria-selected', i === p.index ? 'true' : 'false');
            row.title = name;
            const idx = document.createElement('span');
            idx.className = 'idx';
            idx.textContent = (i + 1) + '.';
            const fn = document.createElement('span');
            fn.className = 'fname';
            fn.textContent = name;
            row.appendChild(idx);
            row.appendChild(fn);
            frag.appendChild(row);
          });
          el.replaceChildren(frag);
        }
      } else {
        const curRow = el.querySelector('.list-row.is-current');
        const curIdx = curRow ? parseInt(curRow.dataset.index, 10) : -1;
        if (curIdx !== p.index) {
          $$('.list-row', el).forEach((r) => {
            const on = parseInt(r.dataset.index, 10) === p.index;
            r.classList.toggle('is-current', on);
            r.setAttribute('aria-selected', on ? 'true' : 'false');
          });
        }
      }
      if (lastIndex[side] !== p.index) {
        lastIndex[side] = p.index;
        const row = el.querySelector('.list-row.is-current');
        if (row && row.scrollIntoView) row.scrollIntoView({ block: 'nearest' });
      }
    }
  }

  // ------------------------------------------------------------------ //
  // 预览面板：图片地址 / 缩放拖拽
  // ------------------------------------------------------------------ //
  function previewUrl(side, index, box, nonce) {
    const p = S[side];
    return `/api/image/${side}?i=${index}&w=${box.w}&h=${box.h}&f=${hashStr((p && p.folderKey) || '')}&n=${nonce}`;
  }
  function previewUrlWithBox(side, index, w, h, nonce) {
    return previewUrl(side, index, { w: w, h: h }, nonce);
  }

  function ensureBox(side) {
    const st = UI.panels[side];
    const stage = $('#' + side + '-stage');
    const w = stage.clientWidth, h = stage.clientHeight;
    if (w > 0 && h > 0) {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const bw = Math.max(64, Math.min(2400, Math.round(w * dpr)));
      const bh = Math.max(64, Math.min(2400, Math.round(h * dpr)));
      if (!st.box.w || Math.abs(bw - st.box.w) >= 8 || Math.abs(bh - st.box.h) >= 8) {
        st.box.w = bw; st.box.h = bh;
      }
    }
    if (!st.box.w) { st.box.w = 1200; st.box.h = 900; }
    return st.box;
  }

  function applyTransform(side) {
    const st = UI.panels[side];
    const img = $('#' + side + '-img');
    const chip = $('#' + side + '-zoom');
    img.style.transform = `translate(${st.tx.toFixed(2)}px, ${st.ty.toFixed(2)}px) scale(${st.zoom.toFixed(4)})`;
    if (Math.abs(st.zoom - 1) > 0.001) {
      chip.hidden = false;
      chip.textContent = Math.round(st.zoom * 100) + '%';
    } else {
      chip.hidden = true;
    }
  }

  function resetTransform(side, render) {
    const st = UI.panels[side];
    st.zoom = 1; st.tx = 0; st.ty = 0;
    if (render !== false) applyTransform(side);
    else $('#' + side + '-zoom').hidden = true;
  }

  function emptyHintHtml(side) {
    const p = S[side];
    if (!p.folder) {
      return '点击上方文件夹按钮选择目录<br><span>自动识别 start/end 文件夹与 control / target 结构；也可把文件夹路径文字拖到这里</span>';
    }
    if (!p.total) return '该文件夹里没有图片<br><span>支持 jpg / jpeg / png / webp / bmp</span>';
    return '暂无图片';
  }

  function renderPanel(side) {
    if (!S) return;
    const p = S[side];
    const st = UI.panels[side];
    const cur = p.current;

    const statusEl = $('#' + side + '-status');
    if (cur) {
      const head = UI.single.on && side === 'left' ? cur.name + '  |  ' : '当前：';
      statusEl.textContent = `${head}${p.index + 1}/${p.total}  |  ${cur.width}×${cur.height}  |  ${fmtBytes(cur.bytes)}`;
      statusEl.classList.remove('is-empty');
    } else {
      statusEl.textContent = p.folder ? (p.total ? '无图片' : '该文件夹没有图片') : '未选择文件夹';
      statusEl.classList.add('is-empty');
    }

    const ftext = $('#' + side + '-folder-text');
    if (p.folder) {
      ftext.textContent = baseName(p.folder);
      ftext.title = p.folder;
      ftext.classList.remove('is-empty');
    } else {
      ftext.textContent = '未选择文件夹';
      ftext.title = '点击选择文件夹';
      ftext.classList.add('is-empty');
    }

    const img = $('#' + side + '-img');
    const hint = $('#' + side + '-hint');
    const stage = $('#' + side + '-stage');
    const loading = $('#' + side + '-loading');

    if (!cur) {
      if (st.imgKey) { img.removeAttribute('src'); }
      img.hidden = true;
      st.imgKey = ''; st.nameKey = ''; st.failedUrl = '';
      stage.classList.remove('has-image');
      hint.hidden = false;
      hint.innerHTML = emptyHintHtml(side);
      loading.hidden = true;
      resetTransform(side, false);
      return;
    }

    const box = ensureBox(side);
    const nameKey = (p.folderKey || '') + '|' + cur.name;
    if (st.nameKey !== nameKey) {
      st.nameKey = nameKey;
      resetTransform(side, false);
    }
    const url = previewUrl(side, p.index, box, UI.nonce[side]);
    if (st.imgKey !== url) {
      st.imgKey = url;
      st.failedUrl = '';
      loading.hidden = false;
      hint.hidden = true;
      img.hidden = false;
      img.src = url;
    }
    if (st.failedUrl && st.failedUrl === url) {
      img.hidden = true;
      hint.hidden = false;
      hint.textContent = '加载失败：无法读取图片';
      loading.hidden = true;
    } else {
      stage.classList.add('has-image');
      hint.hidden = true;
    }
    applyTransform(side);
    prefetchNeighbors(side);
  }

  function prefetchNeighbors(side) {
    if (!S) return;
    const p = S[side];
    const box = UI.panels[side].box;
    if (!p.files.length || !box.w || UI.compare.on) return;
    const targets = [];
    for (let d = 1; d <= 2; d++) { const i = p.index + d; if (i < p.total) targets.push(i); }
    const back = p.index - 1; if (back >= 0) targets.push(back);
    targets.forEach((i) => {
      const url = previewUrl(side, i, box, UI.nonce[side]);
      if (UI.prefetch.has(url)) return;
      UI.prefetch.add(url);
      const im = new Image();
      im.src = url;
    });
    if (UI.prefetch.size > 600) UI.prefetch.clear();
  }

  // 预览缩放 / 拖拽
  function onStageWheel(side, e) {
    const p = S && S[side];
    if (!p || !p.current) return;
    e.preventDefault();
    const delta = e.deltaY || e.deltaX;
    if (!delta) return;
    const factor = delta < 0 ? 1.1 : 0.9;
    const st = UI.panels[side];
    const z0 = st.zoom;
    const z1 = z0 * factor;
    if (z1 < 0.1 || z1 > 5.0) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const cx = e.clientX - rect.left - rect.width / 2;
    const cy = e.clientY - rect.top - rect.height / 2;
    st.tx = cx - (cx - st.tx) * (z1 / z0);
    st.ty = cy - (cy - st.ty) * (z1 / z0);
    st.zoom = z1;
    applyTransform(side);
  }
  function onStagePointerDown(side, e) {
    if (e.button !== 0) return;
    const p = S && S[side];
    if (!p || !p.current) return;
    const st = UI.panels[side];
    st.drag = { x: e.clientX, y: e.clientY, tx: st.tx, ty: st.ty };
    e.currentTarget.setPointerCapture(e.pointerId);
    e.currentTarget.classList.add('is-dragging');
  }
  function onStagePointerMove(side, e) {
    const st = UI.panels[side];
    if (!st.drag) return;
    st.tx = st.drag.tx + (e.clientX - st.drag.x);
    st.ty = st.drag.ty + (e.clientY - st.drag.y);
    applyTransform(side);
  }
  function onStagePointerUp(side, e) {
    const st = UI.panels[side];
    st.drag = null;
    e.currentTarget.classList.remove('is-dragging');
  }

  // ------------------------------------------------------------------ //
  // 对比模式
  // ------------------------------------------------------------------ //
  let csDragging = false;
  let csLastPairKey = '';

  function setSingle(on) {
    if (on && UI.compare.on) {
      // 对比模式与单图模式互斥：进入单图前先静默退出对比
      UI.compare.on = false;
      csDragging = false;
      $('#btn-compare').classList.remove('is-active');
      $('#compare-box').hidden = true;
    }
    UI.single.on = !!on;
    if (UI.single.on) {
      setStatus('单图模式 (↑↓ 切换 · Backspace 删除 · Esc 退出)');
    } else {
      setStatus('已退出单图模式');
    }
    renderAll();
    requestAnimationFrame(() => {
      renderPanel('left');
      if (!UI.single.on) renderPanel('right');
    });
  }

  function setCompare(on) {
    if (on && UI.single.on) {
      // 对比模式与单图模式互斥：进入对比前先退出单图
      UI.single.on = false;
      applyLayoutMode();
    }
    if (on && UI.fullscreen) setFullscreen(false);
    UI.compare.on = !!on;
    $('#btn-compare').classList.toggle('is-active', UI.compare.on);
    if (UI.compare.on) {
      UI.compare.key = '';
      csLastPairKey = '';
      setStatus('对比模式 (中线跟随鼠标，Shift+← → 微调；← 标记 / → 取消)');
      renderCompare();
    } else {
      csDragging = false;
      $('#compare-box').hidden = true;
      setStatus('已退出对比模式');
      renderCompare();
      renderPanel('left');
      renderPanel('right');
    }
  }

  function renderCompare() {
    const cs = UI.compare;
    const stage = $('#compare-stage');
    $('#previews').hidden = cs.on;
    stage.hidden = !cs.on;
    if (!cs.on || !S) return;
    const L = S.left.current, R = S.right.current;
    const boxEl = $('#compare-box');
    const hint = $('#compare-hint');
    $('#cmp-left-name').textContent = L ? L.name : '左侧无图片';
    $('#cmp-right-name').textContent = R ? R.name : '右侧无图片';
    if (!L || !R) {
      boxEl.hidden = true;
      hint.hidden = false;
      hint.textContent = (!L && !R) ? '两侧都没有图片' : (!L ? '左侧面板没有图片' : '右侧面板没有图片');
      cs.dispW = 0; cs.dispH = 0;
      return;
    }
    const canvas = $('#compare-canvas');
    const cw = Math.max(50, canvas.clientWidth);
    const ch = Math.max(50, canvas.clientHeight);
    const maxW = Math.max(L.width, R.width);
    const maxH = Math.max(L.height, R.height);
    const scale = Math.min(cw / maxW, ch / maxH, 1.0);
    const dispW = Math.max(1, Math.round(maxW * scale));
    const dispH = Math.max(1, Math.round(maxH * scale));
    cs.dispW = dispW; cs.dispH = dispH;
    boxEl.style.width = dispW + 'px';
    boxEl.style.height = dispH + 'px';
    hint.hidden = true;
    boxEl.hidden = false;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const bw = Math.max(64, Math.min(2400, Math.round(dispW * dpr)));
    const bh = Math.max(64, Math.min(2400, Math.round(dispH * dpr)));

    const pairKey = [S.left.folderKey || '', L.name, L.version, S.right.folderKey || '', R.name, R.version].join('|');
    if (csLastPairKey !== pairKey) {
      csLastPairKey = pairKey;
      cs.frac = 0.5;
    }
    const il = $('#cmp-img-left'), ir = $('#cmp-img-right');
    const urlL = previewUrlWithBox('left', S.left.index, bw, bh, UI.nonce.left);
    const urlR = previewUrlWithBox('right', S.right.index, bw, bh, UI.nonce.right);
    if (il.getAttribute('src') !== urlL) il.src = urlL;
    if (ir.getAttribute('src') !== urlR) ir.src = urlR;
    renderCompareDivider();
  }

  function renderCompareDivider() {
    const cs = UI.compare;
    if (!cs.dispW) return;
    const px = Math.max(10, Math.min(cs.dispW - 10, cs.frac * cs.dispW));
    cs.px = px;
    $('#compare-box').style.setProperty('--x', px + 'px');
  }

  function adjustCompareDivider(deltaFrac) {
    const cs = UI.compare;
    if (!cs.on || !cs.dispW) return;
    const base = cs.px || cs.frac * cs.dispW;
    const px = Math.max(10, Math.min(cs.dispW - 10, base + cs.dispW * deltaFrac));
    cs.frac = px / cs.dispW;
    renderCompareDivider();
  }

  function setCompareDividerFromEvent(e) {
    const cs = UI.compare;
    if (!cs.on || !cs.dispW) return;
    const rect = $('#compare-box').getBoundingClientRect();
    const px = Math.max(10, Math.min(cs.dispW - 10, e.clientX - rect.left));
    if (Math.abs(px - cs.px) < 0.5) return;
    cs.frac = px / cs.dispW;
    renderCompareDivider();
  }

  // ------------------------------------------------------------------ //
  // 全屏（Tab）
  // ------------------------------------------------------------------ //
  function setFullscreen(on) {
    if (on && UI.compare.on) return; // 对比模式下禁用全屏
    UI.fullscreen = !!on;
    document.body.classList.toggle('is-fullscreen', UI.fullscreen);
    $('#fullscreen-hint').hidden = !UI.fullscreen;
    setStatus(UI.fullscreen ? '全屏模式 (按Tab退出)' : '退出全屏模式');
    requestAnimationFrame(() => {
      renderPanel('left');
      if (!UI.single.on) renderPanel('right');
    });
  }

  // ------------------------------------------------------------------ //
  // 面板 / 文件夹 / 导航 / 删除 / 覆盖 / 标记
  // ------------------------------------------------------------------ //
  function bumpNonce(side) { UI.nonce[side]++; }

  async function openFolder(side, folder, smart) {
    try {
      const data = await api('/api/folder/open', { folder: folder, side: side, smart: smart !== false });
      applyState(data.state, { message: data.message });
    } catch (err) { toast('error', err.message); }
  }

  async function pickFolderForExport() {
    try {
      const res = await api('/api/dialog/pick', { mode: 'dir', title: '选择导出文件夹' });
      if (res.cancelled || !res.path) return;
      const data = await api('/api/settings', { exportFolder: res.path });
      applyState(data.state);
      toast('success', '导出文件夹：' + res.path);
    } catch (err) { toast('error', err.message); }
  }

  async function editExportFolder() {
    const val = await promptPath({
      title: '导出文件夹路径',
      hint: '可留空清除；导出时会自动创建不存在的目录',
      value: (S && S.exportFolder) || '',
      placeholder: '例如 D:\\dataset\\pairs',
      browse: 'export',
    });
    if (val === null) return;
    const trimmed = val.trim();
    try {
      const data = await api('/api/settings', { exportFolder: trimmed });
      applyState(data.state);
      if (trimmed) toast('success', '导出文件夹：' + trimmed);
    } catch (err) { toast('error', err.message); }
  }

  async function pickFolderForSide(side) {
    const title = side === 'left' ? '选择左侧面板文件夹' : '选择右侧面板文件夹';
    try {
      const res = await api('/api/dialog/pick', { mode: 'dir', title: title });
      if (res.cancelled || !res.path) return;
      await openFolder(side, res.path, true);
    } catch (err) { toast('error', err.message); }
  }

  async function editFolderForSide(side) {
    const cur = S ? (S[side].folder || '') : '';
    const val = await promptPath({
      title: (side === 'left' ? '左侧' : '右侧') + '面板文件夹路径',
      hint: '会自动识别 start/end 文件夹，以及含 control / target 子目录的文件夹',
      value: cur,
      placeholder: '例如 D:\\dataset\\control',
      browse: side,
    });
    if (val === null) return;
    const trimmed = val.trim();
    if (!trimmed) return;
    await openFolder(side, trimmed, true);
  }

  async function refreshFolder(side) {
    try {
      bumpNonce(side);
      const data = await api('/api/folder/refresh', { side: side });
      applyState(data.state);
      setStatus(data.message || (side === 'left' ? '已刷新左侧面板' : '已刷新右侧面板'));
    } catch (err) { toast('error', err.message); }
  }

  async function navigateSingle(side, action) {
    try {
      const data = await api('/api/navigate', { side: side, action: action });
      applyState(data.state);
    } catch (err) { toast('error', err.message); }
  }

  async function selectIndex(side, index) {
    try {
      const data = await api('/api/select', { side: side, index: index });
      applyState(data.state);
    } catch (err) { toast('error', err.message); }
  }

  async function syncStep(direction) {
    if (UI.single.on) { navigateSingle('left', direction); return; }
    try {
      const data = await api('/api/sync/step', { direction: direction });
      applyState(data.state);
      setStatus(data.message);
      if (data.noop) toast('info', data.message, data.message === '左右都匹配不到' ? 2400 : 3200);
    } catch (err) { toast('error', err.message); }
  }

  async function markPair(action) {
    if (UI.single.on) return;
    try {
      const data = await api('/api/mark', { action: action });
      applyState(data.state, { message: data.message });
    } catch (err) { toast('error', err.message); }
  }

  async function deleteSingle(side) {
    const p = S && S[side];
    if (!p) return;
    if (!p.current) { toast('warn', '没有可删除的图片'); return; }
    const ok = await showConfirm({
      title: '确认删除',
      message: `确定要删除 ${p.current.name} 吗？\n\n对应的标注 TXT 也会一并清理。`,
      okText: '删除',
      danger: true,
    });
    if (!ok) return;
    try {
      bumpNonce(side);
      const data = await api('/api/delete', { scope: side });
      applyState(data.state, { message: data.message });
    } catch (err) { toast('error', err.message); setStatus(err.message, 'err'); }
  }

  async function deleteBoth() {
    if (!S || UI.exporting) return;
    if (UI.single.on) { deleteSingle('left'); return; }
    const lp = S.left.current, rp = S.right.current;
    if (!lp && !rp) { setStatus('两侧都没有可删除的图片'); toast('info', '两侧都没有可删除的图片'); return; }
    const lname = lp ? lp.name : '无';
    const rname = rp ? rp.name : '无';
    const ok = await showConfirm({
      title: '确认删除',
      message: `确定要删除以下图片吗？\n\n左侧：${lname}\n右侧：${rname}\n\n对应的标注 TXT 也会一并清理。`,
      okText: '是',
      cancelText: '否',
      danger: true,
      backspaceOk: true,
    });
    if (!ok) return;
    try {
      bumpNonce('left'); bumpNonce('right');
      const data = await api('/api/delete', { scope: 'both' });
      applyState(data.state, { message: data.message });
    } catch (err) { toast('error', err.message); setStatus(err.message, 'err'); }
  }

  async function copyLeftToRight() {
    if (!S || UI.exporting || UI.single.on) return;
    if (!S.left.current) { toast('warn', '左侧面板没有选中的图片'); return; }
    if (!S.right.current) { toast('warn', '右侧面板没有选中的图片，无法覆盖'); return; }
    const ln = S.left.current.name, rn = S.right.current.name;
    const ok = await showConfirm({
      title: '确认覆盖',
      message: `确定要用左图覆盖右图吗？\n\n源文件：${ln}\n目标文件：${rn}\n\n注意：右侧原文件将被永久替换！`,
      okText: '覆盖',
      danger: true,
    });
    if (!ok) return;
    try {
      bumpNonce('right');
      const data = await api('/api/copy-left-to-right', {});
      applyState(data.state, { message: data.message });
    } catch (err) { toast('error', err.message); setStatus('覆盖失败', 'err'); }
  }

  async function toggleShuffle(checked) {
    try {
      const data = await api('/api/settings', { shuffleRead: checked });
      applyState(data.state);
      setStatus(checked ? '已开启乱序读取（与转写实一致，按文件名哈希固定顺序）' : '已关闭乱序读取');
    } catch (err) {
      $('#opt-shuffle-read').checked = !checked;
      renderToggles();
      toast('error', err.message);
    }
  }

  // ------------------------------------------------------------------ //
  // 导出：当前配对
  // ------------------------------------------------------------------ //
  function markExportDone() {
    UI.exportDirty = true;
    const key = (side) => (S[side].current ? (S[side].folderKey || '') + '|' + S[side].current.name : '');
    UI.lastShown = { left: key('left'), right: key('right') };
  }

  async function onExportClick() {
    if (UI.exporting || !S || UI.single.on) return;
    if (!S.exportFolder) { toast('error', '请选择导出文件夹'); return; }
    if (!S.left.current) { toast('error', '左侧面板没有选中的图片'); return; }
    if (!S.right.current) { toast('error', '右侧面板没有选中的图片'); return; }
    if (!prefs.askExport) {
      await doExportCurrent(true, null);
      return;
    }
    openExportDialog('single', null);
  }

  async function doExportCurrent(direct, options) {
    if (UI.exporting) return;
    UI.exporting = true;
    renderExportButtons();
    try {
      const data = await api('/api/export/current', {
        direct: !!direct,
        preview: !!prefs.preview,
        pairFormat: !!prefs.pairFormat,
        options: direct ? null : options,
      });
      markExportDone();
      applyState(data.state);
      const msg = data.message || '导出完成';
      setStatus(msg, 'ok');
      toast('success', msg.replace(/^✓\s*/, ''), 5600);
    } catch (err) {
      toast('error', err.message);
      if (/^导出失败/.test(err.message)) setStatus('导出失败', 'err');
    } finally {
      UI.exporting = false;
      renderExportButtons();
    }
  }

  // ------------------------------------------------------------------ //
  // 导出：一键自动配对（plan → 配置对话框 → 后台任务轮询）
  // ------------------------------------------------------------------ //
  async function onAutoPairClick() {
    if (UI.exporting || UI.single.on) return;
    try {
      const data = await api('/api/auto-pair/plan', {});
      openExportDialog('auto', data.plan);
    } catch (err) { toast('error', err.message); }
  }

  function getRadio(name) {
    const el = document.querySelector(`input[name="${name}"]:checked`);
    return el ? el.value : '';
  }
  function setRadio(name, value) {
    const el = document.querySelector(`input[name="${name}"][value="${value}"]`);
    if (el) el.checked = true;
  }

  function openExportDialog(mode, plan) {
    UI.exportDlg = { mode: mode, plan: plan };
    const isAuto = mode === 'auto';
    if (isAuto) {
      const kindText = plan.kind === 'startEnd' ? 'start/end 数字配对（N_start ↔ N_end）' : '同名主文件名配对';
      const sample = (plan.preview || []).slice(0, 3).map((p) => `${p.left} ↔ ${p.right}`).join('；');
      $('#export-sub').textContent = `自动配对 · ${kindText} · 共 ${plan.total} 对` + (sample ? ` · 示例：${sample}${plan.more ? ' …' : ''}` : '');
    } else {
      const l = S.left.current ? S.left.current.name : '—';
      const r = S.right.current ? S.right.current.name : '—';
      $('#export-sub').textContent = `当前配对：${l} ↔ ${r}`;
    }

    // 每次打开都回到默认值（与旧版对话框一致）
    setRadio('sizeMode', '1');
    setRadio('renameMode', '1');
    $('#sel-portrait').value = 'top';
    $('#sel-landscape').value = 'center';
    $('#in-custom-w').value = '';
    $('#in-custom-h').value = '';
    $('#in-shuffle').checked = false;
    $('#in-rotate').checked = false;
    $('#in-text-content').value = '';
    $('#in-use-crop').checked = !!S.cropEnabled;

    $('#naming-startend').hidden = !prefs.pairFormat;
    $('#naming-ct').hidden = !!prefs.pairFormat;

    const fgMarked = $('#fgroup-marked');
    fgMarked.hidden = !isAuto;
    if (isAuto) {
      const marked = plan.marked || 0;
      const cb = $('#in-only-marked');
      $('#only-marked-label').textContent = `仅导出已手动标记的配对（当前已标记 ${marked} 对，← 标记 / → 取消）`;
      cb.disabled = marked === 0;
      cb.checked = !!(plan.onlyMarked && marked > 0);
      $('#only-marked-hint').hidden = marked !== 0;
      cb.closest('.check').classList.toggle('is-disabled', marked === 0);
    }
    syncExportDialog();
    openModal('modal-export');
    setTimeout(() => {
      const checked = $('input[name="sizeMode"]:checked');
      if (checked) checked.focus();
    }, 30);
  }

  function syncExportDialog() {
    const dlg = UI.exportDlg;
    if (!dlg) return;
    const sizeMode = getRadio('sizeMode');
    $('#crop-dir-row').hidden = sizeMode !== '1';

    const isAuto = dlg.mode === 'auto';
    const renameMode = getRadio('renameMode');
    const nameRuleOk = prefs.pairFormat || renameMode === '1';
    const canShuffle = isAuto && nameRuleOk;
    const sh = $('#in-shuffle');
    sh.disabled = !canShuffle;
    if (!canShuffle) sh.checked = false;
    $('#shuffle-row').classList.toggle('is-disabled', !canShuffle);
    if (isAuto) {
      $('#shuffle-hint').textContent = nameRuleOk
        ? '（彻底打乱：已存在的 pair_NNN 文件与 TXT 一起重新分配序号）'
        : '（仅「按序号重命名」或 start/end 格式时有效）';
    } else {
      $('#shuffle-hint').textContent = '（仅「一键自动配对」批量导出时生效）';
    }

    let count = 1;
    if (isAuto) {
      const onlyMarked = $('#in-only-marked').checked && !$('#in-only-marked').disabled;
      count = onlyMarked ? (dlg.plan.marked || 0) : (dlg.plan.total || 0);
    }
    $('#export-count').textContent = `将导出 ${count} 对图片`;

    const cs = $('#crop-status');
    if (S.cropRegion) {
      const r = S.cropRegion;
      const pct = (v) => Math.round(v * 100) + '%';
      cs.textContent = `当前区域：(${pct(r[0])}, ${pct(r[1])}) → (${pct(r[2])}, ${pct(r[3])})`
        + (S.cropRatio ? ` · 比例 ${S.cropRatio[0]}:${S.cropRatio[1]}` : ' · 自由比例');
    } else {
      cs.textContent = '未设置裁剪区域（点击「设置区域」在左侧当前图片上框选）';
    }
  }

  function collectExportOptions() {
    const dlg = UI.exportDlg;
    if (!dlg) return null;
    const wStr = $('#in-custom-w').value.trim();
    const hStr = $('#in-custom-h').value.trim();
    const okInt = (s) => /^\d+$/.test(s) && parseInt(s, 10) > 0;
    if (wStr || hStr) {
      if (!okInt(wStr) || !okInt(hStr)) {
        toast('warn', '请输入有效的正整数分辨率，或留空使用原始尺寸');
        (okInt(wStr) ? $('#in-custom-h') : $('#in-custom-w')).focus();
        return null;
      }
    }
    const isAuto = dlg.mode === 'auto';
    const onlyMarked = isAuto ? ($('#in-only-marked').checked && !$('#in-only-marked').disabled) : false;
    return {
      sizeMode: parseInt(getRadio('sizeMode'), 10),
      portraitCrop: $('#sel-portrait').value,
      landscapeCrop: $('#sel-landscape').value,
      customSize: (wStr || hStr) ? [parseInt(wStr, 10), parseInt(hStr, 10)] : [null, null],
      renameMode: parseInt(getRadio('renameMode'), 10),
      shuffle: $('#in-shuffle').checked,
      rotate: $('#in-rotate').checked,
      textContent: $('#in-text-content').value,
      cropRegion: $('#in-use-crop').checked ? S.cropRegion : null,
      cropRatio: $('#in-use-crop').checked ? S.cropRatio : null,
      onlyMarked: onlyMarked,
    };
  }

  async function onExportDialogOk() {
    const dlg = UI.exportDlg;
    if (!dlg) return;
    const opts = collectExportOptions();
    if (!opts) return;
    if (dlg.mode === 'single') {
      closeModal('modal-export');
      UI.exportDlg = null;
      await doExportCurrent(false, opts);
      return;
    }
    await startAutoExport(opts);
  }

  async function startAutoExport(opts) {
    const okBtn = $('#btn-export-ok');
    if (okBtn.disabled) return;
    const oldText = okBtn.textContent;
    okBtn.disabled = true;
    okBtn.textContent = '正在准备…';
    try {
      const data = await api('/api/export/auto', {
        preview: !!prefs.preview,
        pairFormat: !!prefs.pairFormat,
        options: opts,
      });
      closeModal('modal-export');
      UI.exportDlg = null;
      UI.job = data.job;
      beginJobUI(data.job);
      startJobPolling(data.job.id);
    } catch (err) {
      stopJobPolling();
      UI.exporting = false;
      closeModal('modal-progress');
      $('#progress-row').hidden = true;
      renderExportButtons();
      toast('error', err.message);
    } finally {
      okBtn.disabled = false;
      okBtn.textContent = oldText;
    }
  }

  function setJobProgress(job) {
    const pct = Math.max(0, Math.min(100, Math.round((job.progress || 0) * 1000) / 10));
    $('#progress-fill').style.width = pct + '%';
    $('#progress-text').textContent = job.message || '';
    $('#modal-progress-fill').style.width = pct + '%';
    $('#modal-progress-text').textContent = job.message || '';
  }

  function beginJobUI(job) {
    UI.exporting = true;
    UI.exportDirty = false;
    renderExportButtons();
    $('#progress-row').hidden = false;
    setJobProgress(job);
    $('#modal-progress').dataset.blocking = '1';
    openModal('modal-progress', true);
    setStatus(job.message || '正在导出...');
  }

  function stopJobPolling() {
    if (UI.jobTimer) { clearInterval(UI.jobTimer); UI.jobTimer = null; }
  }

  function startJobPolling(jobId) {
    stopJobPolling();
    UI.jobTimer = setInterval(async () => {
      try {
        const data = await api('/api/export/auto/status?jobId=' + encodeURIComponent(jobId));
        const job = data.job;
        UI.job = job;
        if (job.status === 'running') {
          setJobProgress(job);
          setStatus(job.message || '正在导出...');
          return;
        }
        stopJobPolling();
        finishJob(job, data.state);
      } catch (err) {
        stopJobPolling();
        UI.exporting = false;
        closeModal('modal-progress');
        $('#progress-row').hidden = true;
        renderExportButtons();
        toast('error', err.message);
        setStatus('导出状态获取失败', 'err');
      }
    }, 320);
  }

  function finishJob(job, state) {
    UI.exporting = false;
    UI.exportDirty = false;
    closeModal('modal-progress');
    if (state) applyState(state);
    else refreshState();
    if (job.status === 'done' && job.result) {
      setJobProgress(job);
      const okAll = job.result.ok;
      setStatus(job.result.statusText || job.message, okAll ? 'ok' : 'warn');
      showResult(job.result.title || (okAll ? '完成' : '部分完成'), job.result.summary || '', okAll);
    } else {
      $('#progress-row').hidden = true;
      toast('error', job.error || job.message || '导出失败');
      setStatus(job.error || '导出失败', 'err');
    }
    renderExportButtons();
  }

  function showResult(title, summary, ok) {
    $('#result-title').textContent = title;
    $('#result-text').textContent = summary;
    $('#result-icon').classList.toggle('warn', !ok);
    $('#result-icon-use').setAttribute('href', ok ? '#i-check-circle' : '#i-warning');
    openModal('modal-result');
    setTimeout(() => $('#btn-result-ok').focus(), 30);
  }

  // ------------------------------------------------------------------ //
  // 裁剪区域编辑器
  // ------------------------------------------------------------------ //
  const CROP = {
    open: false,
    sel: [0.2, 0.2, 0.8, 0.8],
    ratio: null,
    dw: 0, dh: 0, iw: 0, ih: 0,
    drag: null,
  };

  function openCropEditor() {
    if (!S || !S.left.current) { toast('warn', '请先在左侧面板选中一张图片'); return; }
    const cur = S.left.current;
    CROP.sel = S.cropRegion ? S.cropRegion.slice() : [0.2, 0.2, 0.8, 0.8];
    CROP.ratio = null;
    CROP.iw = cur.width || 1;
    CROP.ih = cur.height || 1;
    CROP.drag = null;
    $('#crop-ratio-input').value = '1:1';
    $('#crop-info').textContent = '';
    updateCropRatioUI();
    const frame = $('#crop-frame');
    const img = $('#crop-img');
    const hint = $('#crop-hint');
    frame.hidden = true;
    hint.hidden = false;
    hint.textContent = '正在加载图片…';
    img.onload = () => { if (CROP.open) onCropImageReady(); };
    img.onerror = () => { if (CROP.open) hint.textContent = '无法加载图片，无法设置裁剪区域'; };
    img.src = previewUrlWithBox('left', S.left.index, 2200, 1600, UI.nonce.left);
    CROP.open = true;
    openModal('modal-crop');
    if (img.complete && img.naturalWidth) onCropImageReady();
  }

  function onCropImageReady() {
    if (!CROP.open) return;
    $('#crop-hint').hidden = true;
    $('#crop-frame').hidden = false;
    requestAnimationFrame(() => layoutCropEditor());
  }

  function layoutCropEditor() {
    const stage = $('#crop-stage');
    const frame = $('#crop-frame');
    const availW = stage.clientWidth - 28;
    const availH = stage.clientHeight - 28;
    if (availW <= 0 || availH <= 0) return;
    const iw = CROP.iw || 1, ih = CROP.ih || 1;
    const scale = Math.min(availW / iw, availH / ih, 1.0);
    CROP.dw = Math.max(1, Math.round(iw * scale));
    CROP.dh = Math.max(1, Math.round(ih * scale));
    frame.style.width = CROP.dw + 'px';
    frame.style.height = CROP.dh + 'px';
    renderCropBox();
  }

  function renderCropBox() {
    if (!CROP.dw || !CROP.dh) return;
    const sel = CROP.sel;
    const box = $('#crop-box');
    box.style.left = (sel[0] * CROP.dw) + 'px';
    box.style.top = (sel[1] * CROP.dh) + 'px';
    box.style.width = ((sel[2] - sel[0]) * CROP.dw) + 'px';
    box.style.height = ((sel[3] - sel[1]) * CROP.dh) + 'px';
    const iw = CROP.iw, ih = CROP.ih;
    const px0 = Math.round(sel[0] * iw), py0 = Math.round(sel[1] * ih);
    const px1 = Math.round(sel[2] * iw), py1 = Math.round(sel[3] * ih);
    $('#crop-info').textContent = `原图裁剪框：(${px0}, ${py0}) → (${px1}, ${py1})，${Math.max(0, px1 - px0)}×${Math.max(0, py1 - py0)} px`;
  }

  function setCropPx(x0, y0, x1, y1) {
    const dw = CROP.dw || 1, dh = CROP.dh || 1;
    const cl = (v) => Math.max(0, Math.min(1, v));
    CROP.sel = [cl(x0 / dw), cl(y0 / dh), cl(x1 / dw), cl(y1 / dh)];
    renderCropBox();
  }

  function onCropDrag(x, y) {
    const drag = CROP.drag;
    if (!drag) return;
    const dw = CROP.dw, dh = CROP.dh;
    const sel = CROP.sel;
    const x0 = sel[0] * dw, y0 = sel[1] * dh, x1 = sel[2] * dw, y1 = sel[3] * dh;

    if (drag.mode === 'move') {
      const dx = x - drag.sx, dy = y - drag.sy;
      const w = x1 - x0, h = y1 - y0;
      const nx0 = Math.max(0, Math.min(dw - w, x0 + dx));
      const ny0 = Math.max(0, Math.min(dh - h, y0 + dy));
      drag.sx = x; drag.sy = y;
      setCropPx(nx0, ny0, nx0 + w, ny0 + h);
      return;
    }

    const nx = Math.max(0, Math.min(dw, x));
    const ny = Math.max(0, Math.min(dh, y));
    const i = drag.corner;
    let nx0 = x0, ny0 = y0, nx1 = x1, ny1 = y1;
    if (i === 0) { nx0 = nx; ny0 = ny; }
    else if (i === 1) { nx1 = nx; ny0 = ny; }
    else if (i === 2) { nx1 = nx; ny1 = ny; }
    else { nx0 = nx; ny1 = ny; }

    const r = CROP.ratio;
    if (r) {
      // 保持比例：向对角锚点方向调整（与旧版编辑器一致）
      const anchors = [[nx1, ny1], [nx0, ny1], [nx0, ny0], [nx1, ny0]];
      const ax = anchors[i][0], ay = anchors[i][1];
      let w = Math.abs(ax - nx), h = Math.abs(ay - ny);
      if (w / Math.max(h, 1e-6) > r[0] / r[1]) h = w * r[1] / r[0];
      else w = h * r[0] / r[1];
      const dxs = ax >= nx ? 1 : -1;
      const dys = ay >= ny ? 1 : -1;
      const maxW = dxs === 1 ? (dw - nx) : nx;
      const maxH = dys === 1 ? (dh - ny) : ny;
      w = Math.min(w, maxW);
      h = w * r[1] / r[0];
      if (h > maxH) { h = maxH; w = h * r[0] / r[1]; }
      nx0 = Math.min(nx, nx + dxs * w); nx1 = Math.max(nx, nx + dxs * w);
      ny0 = Math.min(ny, ny + dys * h); ny1 = Math.max(ny, ny + dys * h);
    }
    setCropPx(Math.min(nx0, nx1), Math.min(ny0, ny1), Math.max(nx0, nx1), Math.max(ny0, ny1));
  }

  function updateCropRatioUI() {
    const cur = CROP.ratio ? `${CROP.ratio[0]}:${CROP.ratio[1]}` : '';
    $$('.crop-preset').forEach((b) => b.classList.toggle('is-active', (b.dataset.ratio || '') === cur));
    $('#crop-ratio-cur').textContent = CROP.ratio ? `当前比例：${CROP.ratio[0]}:${CROP.ratio[1]}` : '当前比例：自由';
  }

  function parseRatioText(s) {
    const m = String(s || '').trim().match(/^(\d+)\s*[:：]\s*(\d+)$/);
    if (!m) return null;
    const w = parseInt(m[1], 10), h = parseInt(m[2], 10);
    if (w <= 0 || h <= 0) return null;
    return [w, h];
  }

  function applyCropRatio(r) {
    CROP.ratio = r;
    updateCropRatioUI();
    if (!r || !CROP.dw) { renderCropBox(); return; }
    const dw = CROP.dw, dh = CROP.dh;
    const sel = CROP.sel;
    const x0 = sel[0] * dw, y0 = sel[1] * dh, x1 = sel[2] * dw, y1 = sel[3] * dh;
    const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
    const curW = x1 - x0, curH = y1 - y0;
    let newW, newH;
    if (curW / Math.max(curH, 1e-6) > r[0] / r[1]) {
      newH = Math.min(curH, dh);
      newW = newH * r[0] / r[1];
    } else {
      newW = Math.min(curW, dw);
      newH = newW * r[1] / r[0];
    }
    if (newW > dw) { newW = dw; newH = newW * r[1] / r[0]; }
    if (newH > dh) { newH = dh; newW = newH * r[0] / r[1]; }
    const nx0 = Math.max(0, Math.min(dw - newW, cx - newW / 2));
    const ny0 = Math.max(0, Math.min(dh - newH, cy - newH / 2));
    setCropPx(nx0, ny0, nx0 + newW, ny0 + newH);
  }

  function closeCropEditor() {
    CROP.open = false;
    CROP.drag = null;
    $('#crop-frame').hidden = true;
    closeModal('modal-crop');
  }

  async function cropEditorConfirm() {
    const sel = CROP.sel;
    const w = (sel[2] - sel[0]) * CROP.dw;
    const h = (sel[3] - sel[1]) * CROP.dh;
    if (w < 10 || h < 10) { toast('warn', '裁剪区域太小'); return; }
    try {
      const data = await api('/api/crop', {
        region: sel.map((v) => Math.round(v * 1e6) / 1e6),
        ratio: CROP.ratio,
        enabled: true,
      });
      applyState(data.state);
      closeCropEditor();
      if (UI.exportDlg) { $('#in-use-crop').checked = true; syncExportDialog(); }
      toast('success', '已设置裁剪区域并勾选「使用手动裁剪区域」');
    } catch (err) { toast('error', err.message); }
  }

  async function cropEditorClear() {
    try {
      const data = await api('/api/crop', { region: null, ratio: null, enabled: false });
      applyState(data.state);
      closeCropEditor();
      if (UI.exportDlg) { $('#in-use-crop').checked = false; syncExportDialog(); }
      toast('info', '已清除裁剪区域');
    } catch (err) { toast('error', err.message); }
  }

  function setupCropEvents() {
    const boxEl = $('#crop-box');
    const frame = $('#crop-frame');
    boxEl.addEventListener('pointerdown', (e) => {
      if (e.button !== 0 || !CROP.open) return;
      e.preventDefault();
      e.stopPropagation();
      const handle = e.target.closest('.crop-handle');
      const fr = frame.getBoundingClientRect();
      const x = e.clientX - fr.left, y = e.clientY - fr.top;
      if (handle) {
        CROP.drag = { mode: 'corner', corner: parseInt(handle.dataset.corner, 10), sx: x, sy: y };
      } else {
        const sel = CROP.sel;
        if (x >= sel[0] * CROP.dw && x <= sel[2] * CROP.dw && y >= sel[1] * CROP.dh && y <= sel[3] * CROP.dh) {
          CROP.drag = { mode: 'move', sx: x, sy: y };
        } else return;
      }
      try { boxEl.setPointerCapture(e.pointerId); } catch (_) {}
    });
    boxEl.addEventListener('pointermove', (e) => {
      if (!CROP.drag) return;
      const fr = frame.getBoundingClientRect();
      onCropDrag(e.clientX - fr.left, e.clientY - fr.top);
    });
    const end = () => { CROP.drag = null; };
    boxEl.addEventListener('pointerup', end);
    boxEl.addEventListener('pointercancel', end);

    $$('.crop-preset').forEach((btn) => {
      btn.addEventListener('click', () => {
        const raw = btn.dataset.ratio || '';
        if (!raw) { applyCropRatio(null); return; }
        const r = parseRatioText(raw);
        if (r) { $('#crop-ratio-input').value = `${r[0]}:${r[1]}`; applyCropRatio(r); }
      });
    });
    $('#btn-crop-apply-ratio').addEventListener('click', () => {
      const r = parseRatioText($('#crop-ratio-input').value);
      if (!r) { toast('warn', '比例格式应为 宽:高，如 4:3'); return; }
      $('#crop-ratio-input').value = `${r[0]}:${r[1]}`;
      applyCropRatio(r);
    });
    $('#crop-ratio-input').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); $('#btn-crop-apply-ratio').click(); }
    });
    $('#btn-crop-ok').addEventListener('click', cropEditorConfirm);
    $('#btn-crop-clear').addEventListener('click', cropEditorClear);
  }

  // ------------------------------------------------------------------ //
  // 退出
  // ------------------------------------------------------------------ //
  async function quitApp() {
    if (UI.exporting) { toast('warn', '正在导出，请等待完成后再退出'); return; }
    const ok = await showConfirm({
      title: '退出程序',
      message: '退出后本地服务将停止。\n未导出到磁盘的标记、手动裁剪区域与列表位置会丢失；已导出的文件不受影响。\n\n确定退出吗？',
      okText: '退出',
      danger: true,
    });
    if (!ok) return;
    try { await api('/api/shutdown', {}); } catch (_) { /* 服务先断开会报错，忽略 */ }
    stopJobPolling();
    $('#quit-screen').hidden = false;
  }

  // ------------------------------------------------------------------ //
  // 事件绑定
  // ------------------------------------------------------------------ //
  function bindTopbar() {
    $('#btn-export-folder').addEventListener('click', pickFolderForExport);
    $('#btn-export-folder-edit').addEventListener('click', editExportFolder);
    $('#btn-shortcuts').addEventListener('click', () => openModal('modal-shortcuts'));
    $('#btn-theme').addEventListener('click', () => applyTheme(UI.theme === 'dark' ? 'light' : 'dark'));
    $('#btn-quit').addEventListener('click', quitApp);
  }

  function bindActionbar() {
    $('#btn-compare').addEventListener('click', () => setCompare(!UI.compare.on));
    $('#btn-compare-exit').addEventListener('click', () => setCompare(false));
    $('#btn-single').addEventListener('click', () => setSingle(!UI.single.on));
    $('#btn-cover').addEventListener('click', copyLeftToRight);
    $('#btn-auto-pair').addEventListener('click', onAutoPairClick);
    $('#btn-export').addEventListener('click', onExportClick);

    $('#opt-pair-format').addEventListener('change', (e) => { prefs.pairFormat = e.target.checked; savePrefs(); renderToggles(); });
    $('#opt-ask-export').addEventListener('change', (e) => { prefs.askExport = e.target.checked; savePrefs(); renderToggles(); });
    $('#opt-preview').addEventListener('change', (e) => { prefs.preview = e.target.checked; savePrefs(); renderToggles(); });
    $('#opt-shuffle-read').addEventListener('change', (e) => toggleShuffle(e.target.checked));

    $('#btn-sync-prev').addEventListener('click', () => { if (UI.single.on) navigateSingle('left', 'prev'); else syncStep('prev'); });
    $('#btn-sync-next').addEventListener('click', () => { if (UI.single.on) navigateSingle('left', 'next'); else syncStep('next'); });
    $('#btn-sync-delete').addEventListener('click', () => { if (UI.single.on) deleteSingle('left'); else deleteBoth(); });
  }

  function bindPanels() {
    [['panel-left', 'left'], ['panel-right', 'right']].forEach(([panelId, side]) => {
      const panel = $('#' + panelId);
      panel.addEventListener('click', (e) => {
        const btn = e.target.closest('[data-action]');
        if (!btn) return;
        const action = btn.dataset.action;
        if (action === 'pick-folder') pickFolderForSide(side);
        else if (action === 'edit-folder') editFolderForSide(side);
        else if (action === 'refresh') refreshFolder(side);
        else if (action === 'prev' || action === 'next') navigateSingle(side, action);
        else if (action === 'delete') deleteSingle(side);
      });

      const stage = $('#' + side + '-stage');
      const img = $('#' + side + '-img');
      const st = UI.panels[side];
      img.addEventListener('load', () => {
        st.failedUrl = '';
        $('#' + side + '-loading').hidden = true;
        $('#' + side + '-hint').hidden = true;
        $('#' + side + '-stage').classList.add('has-image');
      });
      img.addEventListener('error', () => {
        if (!img.getAttribute('src')) return;
        st.failedUrl = st.imgKey;
        $('#' + side + '-loading').hidden = true;
        img.hidden = true;
        const hint = $('#' + side + '-hint');
        hint.hidden = false;
        hint.textContent = '加载失败：无法读取图片';
      });

      stage.addEventListener('wheel', (e) => onStageWheel(side, e), { passive: false });
      stage.addEventListener('pointerdown', (e) => onStagePointerDown(side, e));
      stage.addEventListener('pointermove', (e) => onStagePointerMove(side, e));
      stage.addEventListener('pointerup', (e) => onStagePointerUp(side, e));
      stage.addEventListener('pointercancel', (e) => onStagePointerUp(side, e));
      stage.addEventListener('dblclick', () => resetTransform(side));
    });
  }

  // ------------------------------------------------------------------ //
  // 全局拖放：把文件夹 / 文件夹路径文字拖进窗口打开到面板
  // 浏览器安全限制：从资源管理器拖入的文件夹只暴露名称（webkitGetAsEntry），
  // 拿不到磁盘绝对路径，因此这种情况会弹出路径对话框（带「浏览…」原生选择）让用户补全。
  // ------------------------------------------------------------------ //
  const DROP = { side: '' };

  function dropTypesOf(e) {
    const dt = e.dataTransfer;
    if (!dt) return [];
    try { return Array.from(dt.types || []); } catch (_) { return []; }
  }
  function dropKind(types) {
    return {
      files: types.indexOf('Files') !== -1,
      uri: types.indexOf('text/uri-list') !== -1,
      plain: types.indexOf('text/plain') !== -1,
    };
  }
  function isTextInput(el) {
    if (!el || !el.tagName) return false;
    const tag = el.tagName;
    return tag === 'INPUT' || tag === 'TEXTAREA' || el.isContentEditable === true;
  }
  function dropTargetSide(e) {
    if (UI.single.on) return 'left'; // 单图模式只加载左侧列表
    const el = e.target && e.target.closest ? e.target : null;
    if (el && el.closest('#panel-left')) return 'left';
    if (el && el.closest('#panel-right')) return 'right';
    return 'auto';
  }
  function dropSideLabel(side) { return side === 'left' ? '左栏' : side === 'right' ? '右栏' : '自动识别'; }

  function showDropOverlay(side) {
    const ov = $('#drop-overlay');
    if (!ov) return;
    if (!ov.hidden && DROP.side === side) return;
    DROP.side = side;
    const named = side === 'left' || side === 'right';
    const single = UI.single.on;
    $('#drop-title').textContent = single ? '松开以在单图模式打开到左侧列表'
      : named ? '松开以加载到' + dropSideLabel(side) : '松开以打开文件夹';
    $('#drop-sub').textContent = single
      ? '单图模式只展示左侧列表的图片 · 配对相关操作已屏蔽'
      : named
        ? '自动识别 start/end 文件夹与 control / target 结构 · 拖到另一侧预览区可指定加载到另一栏'
        : '拖到左侧预览 → 左栏 · 右侧预览 → 右栏 · 其他位置 → 自动识别 start/end 与 control / target';
    ov.hidden = false;
    $('#panel-left').classList.toggle('is-drop-target', side === 'left');
    $('#panel-right').classList.toggle('is-drop-target', side === 'right');
  }
  function hideDropOverlay() {
    DROP.side = '';
    const ov = $('#drop-overlay');
    if (ov) ov.hidden = true;
    ['panel-left', 'panel-right'].forEach((id) => { const el = $('#' + id); if (el) el.classList.remove('is-drop-target'); });
  }

  // 从拖放文本里解析出本地绝对路径（支持普通路径、带引号路径、file:/// URL、多行）
  function parseDroppedPaths(raw) {
    const out = [];
    String(raw || '').split(/\r?\n/).forEach((line) => {
      let s = line.trim();
      if (!s || s.charAt(0) === '#') return;
      if (s.length > 1 && s.charAt(0) === '"' && s.charAt(s.length - 1) === '"') s = s.slice(1, -1).trim();
      if (!s) return;
      if (/^file:\/\//i.test(s)) {
        try {
          const u = new URL(s);
          let p = decodeURIComponent(u.pathname || '');
          const host = u.hostname && u.hostname !== 'localhost' ? u.hostname : '';
          if (host) s = '\\\\' + host + p.replace(/\//g, '\\');
          else { if (/^\/[A-Za-z]:/.test(p)) p = p.slice(1); s = p.replace(/\//g, '\\'); }
        } catch (_) {
          s = decodeURIComponent(s.replace(/^file:\/\/(localhost)?\/?/i, ''));
          if (/^[A-Za-z]:/.test(s)) s = s.replace(/\//g, '\\');
        }
      }
      if (/^[A-Za-z]:[\\/]/.test(s) || /^\\\\[^\\]+\\[^\\]+/.test(s)) out.push(s);
    });
    return out;
  }

  function handleWindowDrop(e) {
    const dt = e.dataTransfer;
    const side = dropTargetSide(e);
    hideDropOverlay();
    if (!dt) return;
    let raw = '';
    for (const mime of ['text/uri-list', 'text/plain']) {
      try { raw = dt.getData(mime) || ''; } catch (_) { raw = ''; }
      if (raw.trim()) break;
    }
    const paths = parseDroppedPaths(raw);

    // 路径输入框已打开：把拖入的路径直接填进输入框，而不是再弹一个对话框
    const openMask = MODAL_IDS.map((id) => $('#' + id)).find((el) => el && !el.hidden);
    if (openMask && openMask.id === 'modal-path') {
      const input = $('#path-input');
      if (paths.length) {
        input.value = paths[0];
        input.focus(); input.select();
        setStatus('已填入拖入的路径：' + paths[0]);
      } else {
        toast('warn', '浏览器拿不到拖入文件夹的完整路径，请点「浏览…」选择或手动粘贴路径');
        input.focus();
      }
      return;
    }
    if (openMask) { toast('info', '请先关闭当前对话框，再拖入文件夹'); return; }

    if (paths.length) {
      if (paths.length > 1) toast('info', '一次拖入了 ' + paths.length + ' 个路径，只打开第一个：' + baseName(paths[0]));
      setStatus('正在打开：' + paths[0]);
      openFolder(side, paths[0], true);
      return;
    }
    // 从资源管理器拖入的文件 / 文件夹：只能拿到名字
    let entries = [];
    try {
      for (const it of Array.from(dt.items || [])) {
        if (it.kind !== 'file') continue;
        const en = it.webkitGetAsEntry ? it.webkitGetAsEntry() : null;
        if (en) entries.push({ name: en.name, isDir: !!en.isDirectory });
      }
    } catch (_) { entries = []; }
    let names = entries.map((x) => x.name);
    if (!names.length) {
      try { names = Array.from(dt.files || []).map((f) => f.name); } catch (_) { names = []; }
    }
    if (names.length) {
      const kind = entries.length ? (entries[0].isDir ? 'dir' : 'file') : 'file';
      if (names.length > 1) toast('info', '一次拖入了 ' + names.length + ' 项，只打开第一个「' + names[0] + '」');
      resolveAndOpenByName(side, names[0], kind);
      return;
    }
    if (raw.trim()) toast('warn', '没有识别到有效的文件夹路径：请把文件夹的路径文字（如 D:\\dataset\\se）拖进来，或点面板上的文件夹按钮选择');
  }

  // 资源管理器拖入的文件 / 文件夹：浏览器只给名字（拿不到磁盘路径），交给本地服务按名称自动定位——
  // 在已用目录附近或有界磁盘扫描里找到就直接打开；找不到就直接弹 Windows 原生目录选择框（点一下即可，不用输入）
  async function resolveAndOpenByName(side, name, kind) {
    const kindText = kind === 'dir' ? '文件夹' : '文件';
    setStatus('正在定位拖入的' + kindText + '「' + name + '」…');
    let res;
    try {
      res = await api('/api/folder/resolve', { name: name, kind: kind });
    } catch (err) {
      toast('error', err.message);
      setStatus('定位失败', 'err');
      return;
    }
    if (res.resolved) {
      toast('success', '已自动定位' + kindText + '「' + name + '」：' + res.resolved);
      setStatus('正在打开：' + res.resolved);
      openFolder(side, res.resolved, true);
      return;
    }
    toast('warn', '未能自动找到' + kindText + '「' + name + '」，已打开系统选择窗口：直接选中它即可（无需输入路径）', 5200);
    try {
      const pick = await api('/api/dialog/pick', {
        mode: 'dir',
        title: kind === 'dir' ? '选择拖入的文件夹「' + name + '」' : '选择「' + name + '」所在的文件夹',
        initialDir: res.hintDir || '',
      });
      if (pick.cancelled || !pick.path) { setStatus('已取消打开拖入的' + kindText); return; }
      openFolder(side, pick.path, true);
    } catch (err) { toast('error', err.message); }
  }

  function bindDropZone() {
    window.addEventListener('dragenter', (e) => {
      const types = dropTypesOf(e);
      if (!types.length) return;
      const k = dropKind(types);
      if (!k.files && !k.uri && !k.plain) return;
      if (!k.files && !k.uri && isTextInput(e.target)) return; // 输入框内的文字拖放交给浏览器
      e.preventDefault();
      if (k.files || k.uri) showDropOverlay(dropTargetSide(e));
    });
    window.addEventListener('dragover', (e) => {
      const types = dropTypesOf(e);
      if (!types.length) return;
      const k = dropKind(types);
      if (!k.files && !k.uri && !k.plain) return;
      if (!k.files && !k.uri && isTextInput(e.target)) return;
      e.preventDefault();
      try { e.dataTransfer.dropEffect = 'copy'; } catch (_) { /* ignore */ }
      if (k.files || k.uri) showDropOverlay(dropTargetSide(e));
    });
    window.addEventListener('dragleave', (e) => {
      if (!e.relatedTarget) hideDropOverlay();
    });
    window.addEventListener('drop', (e) => {
      const types = dropTypesOf(e);
      const k = dropKind(types);
      hideDropOverlay();
      if (!k.files && !k.uri && !k.plain) return;
      if (!k.files && !k.uri && isTextInput(e.target)) return; // 允许把路径文字拖进输入框
      e.preventDefault();
      handleWindowDrop(e);
    });
    window.addEventListener('dragend', hideDropOverlay);
    window.addEventListener('blur', hideDropOverlay);
  }

  function bindLists() {
    [['left-list', 'left'], ['right-list', 'right']].forEach(([listId, side]) => {
      $('#' + listId).addEventListener('click', (e) => {
        const row = e.target.closest('.list-row');
        if (!row) return;
        const idx = parseInt(row.dataset.index, 10);
        if (Number.isNaN(idx)) return;
        selectIndex(side, idx);
      });
    });
  }

  function bindCompare() {
    const canvas = $('#compare-canvas');
    canvas.addEventListener('pointerdown', (e) => {
      if (e.button !== 0 || !UI.compare.on || !UI.compare.dispW) return;
      csDragging = true;
      try { canvas.setPointerCapture(e.pointerId); } catch (_) {}
      setCompareDividerFromEvent(e);
    });
    canvas.addEventListener('pointermove', (e) => {
      if (!csDragging) return;
      setCompareDividerFromEvent(e);
    });
    const end = () => { csDragging = false; };
    canvas.addEventListener('pointerup', end);
    canvas.addEventListener('pointercancel', end);
  }

  function bindModals() {
    $$('[data-close]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const mask = btn.closest('.modal-mask');
        if (mask) requestCloseModal(mask.id);
      });
    });
    $('#confirm-ok').addEventListener('click', () => settleConfirm(true));
    $('#confirm-cancel').addEventListener('click', () => settleConfirm(false));

    $('#btn-path-ok').addEventListener('click', () => settlePath($('#path-input').value));
    $('#btn-path-browse').addEventListener('click', onPathBrowseClick);
    $('#path-input').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); settlePath($('#path-input').value); }
      else if (e.key === 'Escape') { e.preventDefault(); settlePath(null); }
    });

    // 导出配置对话框
    $$('#modal-export input[name="sizeMode"]').forEach((el) => el.addEventListener('change', syncExportDialog));
    $$('#modal-export input[name="renameMode"]').forEach((el) => el.addEventListener('change', syncExportDialog));
    $('#in-only-marked').addEventListener('change', syncExportDialog);
    $('#in-use-crop').addEventListener('change', async (e) => {
      const enabled = e.target.checked;
      try {
        const data = await api('/api/crop', { enabled: enabled });
        applyState(data.state);
        syncExportDialog();
      } catch (err) { e.target.checked = !enabled; toast('error', err.message); }
    });
    $('#btn-open-crop').addEventListener('click', openCropEditor);
    $('#btn-export-ok').addEventListener('click', onExportDialogOk);

    $('#btn-result-ok').addEventListener('click', () => closeModal('modal-result'));
  }

  function bindResize() {
    window.addEventListener('resize', debounce(() => {
      if (UI.compare.on) renderCompare();
      else { renderPanel('left'); if (!UI.single.on) renderPanel('right'); }
      if (CROP.open && !$('#modal-crop').hidden) layoutCropEditor();
    }, 230));
  }

  function isTextInputEl(el) {
    if (!el) return false;
    const tag = el.tagName;
    return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || el.isContentEditable;
  }

  function bindKeyboard() {
    document.addEventListener('keydown', (e) => {
      if (!$('#quit-screen').hidden) return;
      const top = topModal();

      if (top) {
        if (top === 'modal-confirm') {
          if (e.key === 'Backspace' && $('#modal-confirm').dataset.backspace === '1') {
            e.preventDefault();
            settleConfirm(true);
          } else if (e.key === 'Escape') {
            e.preventDefault();
            settleConfirm(false);
          } else if (e.key === 'Enter') {
            e.preventDefault();
            settleConfirm(true);
          }
          return;
        }
        if (top === 'modal-progress') return; // 导出中，不允许操作
        if (top === 'modal-path') {
          if (e.key === 'Escape') { e.preventDefault(); settlePath(null); }
          return;
        }
        if (e.key === 'Escape') {
          e.preventDefault();
          requestCloseModal(top);
        }
        return;
      }

      if (isTextInputEl(e.target)) {
        if (e.key === 'Escape') e.target.blur();
        return;
      }

      if (e.key === 'Tab') {
        e.preventDefault();
        if (UI.compare.on) return; // 对比模式下禁用全屏
        setFullscreen(!UI.fullscreen);
        return;
      }

      if (UI.exporting) return;

      const active = document.activeElement;
      const listSide = active && (active.id === 'left-list' ? 'left' : (active.id === 'right-list' ? 'right' : null));

      if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
        e.preventDefault();
        const dir = e.key === 'ArrowUp' ? -1 : 1;
        if (UI.single.on) {
          navigateSingle('left', dir < 0 ? 'prev' : 'next');
          return;
        }
        if (listSide && S && S[listSide].files.length) {
          const p = S[listSide];
          const idx = Math.max(0, Math.min(p.total - 1, p.index + dir));
          if (idx !== p.index) selectIndex(listSide, idx);
          return;
        }
        syncStep(dir < 0 ? 'prev' : 'next');
        return;
      }

      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        e.preventDefault();
        if (UI.single.on) return; // 单图模式屏蔽配对标记
        const dir = e.key === 'ArrowLeft' ? -1 : 1;
        if (e.shiftKey) {
          if (UI.compare.on) adjustCompareDivider(dir * 0.03);
          return;
        }
        markPair(dir < 0 ? 'mark' : 'unmark');
        return;
      }

      if (e.key === 'Backspace') {
        e.preventDefault();
        if (UI.single.on) deleteSingle('left');
        else deleteBoth();
        return;
      }

      if (e.key === 'Escape') {
        if (UI.fullscreen) { setFullscreen(false); return; }
        if (UI.single.on) { setSingle(false); return; }
        if (UI.compare.on) { setCompare(false); return; }
      }
    });
  }

  // ------------------------------------------------------------------ //
  // 启动
  // ------------------------------------------------------------------ //
  async function init() {
    applyTheme(UI.theme);
    bindTopbar();
    bindActionbar();
    bindPanels();
    bindDropZone();
    bindLists();
    bindCompare();
    bindModals();
    bindResize();
    setupCropEvents();
    bindKeyboard();

    try {
      const data = await api('/api/state');
      applyState(data.state);
      setStatus('就绪');
    } catch (err) {
      toast('error', err.message, 10000);
      setStatus('无法连接本地服务', 'err');
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();