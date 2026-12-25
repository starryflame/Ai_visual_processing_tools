/* ============================================================
   图片打标器 · Tagging Desk — 前端交互
   原生 JS，无构建步骤；所有状态集中在 state，渲染函数按区域更新。
   ============================================================ */
(() => {
  'use strict';

  // ------------------------------------------------------------------ //
  // 基础工具
  // ------------------------------------------------------------------ //
  const byId = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const pad4 = (n) => String(n).padStart(4, '0');
  const debounce = (fn, ms) => { let t = null; return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); }; };

  const LS = {
    get(key, fallback) {
      try { const raw = localStorage.getItem('it.' + key); return raw === null ? fallback : JSON.parse(raw); }
      catch (_) { return fallback; }
    },
    set(key, value) {
      try { localStorage.setItem('it.' + key, JSON.stringify(value)); } catch (_) { /* 忽略隐私模式写入失败 */ }
    },
  };

  const TAG_SPLIT_RE = /[,，\n\r]+/g;
  const TAG_TRIM = '"\'“”‘’「」 \t\u3000';
  function splitTags(text) {
    const out = [];
    for (const part of String(text ?? '').split(TAG_SPLIT_RE)) {
      const tag = part.trim().replace(/^["'“”‘’「」\s]+|["'“”‘’「」\s]+$/g, '');
      if (tag && !out.includes(tag)) out.push(tag);
    }
    return out;
  }
  function normalizeTagList(list) {
    const out = [];
    for (const item of list || []) {
      for (const tag of splitTags(item)) if (!out.includes(tag)) out.push(tag);
    }
    return out;
  }

  async function api(path, { method = 'GET', body } = {}) {
    const opts = { method, headers: {} };
    if (body !== undefined) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    let res;
    try { res = await fetch(path, opts); }
    catch (_) { throw new Error('无法连接到打标服务，请确认启动窗口仍在运行'); }
    let data = null;
    try { data = await res.json(); } catch (_) { /* 非 JSON 响应 */ }
    if (!res.ok || (data && data.ok === false)) {
      throw new Error((data && data.error) || `请求失败（HTTP ${res.status}）`);
    }
    return data || {};
  }

  // ------------------------------------------------------------------ //
  // 状态
  // ------------------------------------------------------------------ //
  const state = {
    images: [],
    byIdMap: new Map(),
    folders: [],
    primaryFolder: null,
    recents: [],
    summary: { total: 0, tagged: 0, untagged: 0 },
    currentId: null,
    selected: new Set(),
    visible: [],
    filter: 'all',
    search: '',
    statsAll: false,
    statsSearch: '',
    statsLimit: 200,
    presets: [],
    presetsLimit: 200,
    config: null,
    insertPos: LS.get('insertPos', 'end') === 'front' ? 'front' : 'end',
    theme: LS.get('theme', 'light') === 'dark' ? 'dark' : 'light',
    compact: !!LS.get('compact', false),
    editingTag: null,
    pendingChipFocus: false,
    chipsKey: null,
    dragChip: null,
    suggest: { items: [], idx: -1 },
    cardEls: new Map(),
    saveChain: Promise.resolve(),
    pendingSaves: 0,
    aiJob: null,
    aiPoll: null,
    aiPolling: false,
    aiSeenUpdated: 0,
    aiPromptDraft: null,
    fetchedModels: [],
    lightbox: { scale: 1, tx: 0, ty: 0, dragging: false, startX: 0, startY: 0, baseTx: 0, baseTy: 0 },
  };

  const el = {};
  const ids = [
    'stage', 'landing', 'landing-open', 'landing-append', 'landing-recents', 'landing-recents-list',
    'viewer', 'stage-filename', 'stage-folder', 'stage-badge', 'btn-expand', 'stage-canvas', 'stage-img',
    'stage-loading', 'stage-error', 'stage-error-text', 'btn-retry-image', 'btn-prev', 'btn-next', 'stage-pos',
    'btn-folder', 'folder-name', 'folder-path', 'tagged-count', 'total-count', 'progress-fill',
    'btn-refresh', 'btn-more', 'menu-more', 'btn-settings', 'btn-theme', 'theme-icon', 'btn-quit',
    'shutdown-screen',
    'library', 'lib-count', 'btn-density', 'search-input', 'search-clear', 'filter-seg',
    'f-all', 'f-untagged', 'f-tagged', 'thumbs-scroll', 'thumbs-grid', 'lib-empty', 'lib-empty-title',
    'lib-empty-text', 'lib-visible-count',
    'dock', 'tag-count', 'dock-sub', 'btn-copy-tags', 'btn-clear-tags', 'btn-ai', 'btn-ai-label',
    'ai-pop', 'ai-pop-model', 'ai-target-text', 'ai-prompt', 'ai-restore-prompt', 'ai-start', 'ai-pop-cancel',
    'chips-area', 'tag-chips', 'chips-empty', 'tag-input', 'btn-add-tag', 'suggest',
    'ai-progress', 'ai-progress-text', 'ai-progress-log', 'ai-progress-cancel', 'ai-progress-fill',
    'stats-scope-label', 'stats-all-toggle', 'stats-search', 'stats-list', 'stats-empty', 'stats-empty-text',
    'panel-stats', 'panel-presets', 'preset-badge', 'preset-target-label', 'pos-toggle', 'preset-list',
    'preset-empty', 'preset-input', 'btn-preset-add',
    'selbar', 'sel-count', 'batch-tag-input', 'btn-batch-add', 'btn-batch-presets', 'menu-batch-presets',
    'btn-batch-delete', 'btn-clear-sel', 'btn-sel-ai', 'btn-sel-ai-label',
    'modal-confirm', 'confirm-title', 'confirm-message', 'confirm-cancel', 'confirm-ok',
    'modal-prompt', 'prompt-title', 'prompt-label', 'prompt-input', 'prompt-hint', 'prompt-ok', 'prompt-cancel',
    'modal-folder', 'folder-modal-title', 'folder-modal-sub', 'folder-up', 'folder-path-input', 'folder-go',
    'folder-new', 'folder-quick', 'folder-drives', 'folder-recents', 'folder-list', 'folder-empty',
    'folder-current', 'folder-current-meta', 'folder-cancel', 'folder-append', 'folder-open', 'folder-pick',
    'modal-export', 'exp-scope-sel-card', 'exp-all-count', 'exp-sel-count', 'exp-scope', 'exp-prefix',
    'exp-start', 'exp-preview', 'exp-shuffle', 'exp-only-tagged', 'exp-target', 'btn-exp-browse',
    'exp-summary', 'btn-exp-cancel', 'btn-exp-start',
    'modal-settings', 'settings-path', 'service-chips', 'set-base-url', 'set-api-key', 'btn-toggle-key',
    'set-model', 'models-datalist', 'btn-fetch-models', 'btn-test-conn', 'conn-status', 'model-chips',
    'set-prompt', 'btn-reset-prompt', 'set-max-tokens', 'set-temperature', 'set-top-p', 'set-max-length',
    'set-filter-words', 'named-list', 'named-name', 'btn-named-save', 'btn-settings-cancel',
    'btn-settings-save', 'settings-note',
    'modal-shortcuts', 'modal-log', 'log-title', 'log-content', 'log-close',
    'lightbox', 'lightbox-caption', 'lightbox-zoom-reset', 'lightbox-close', 'lightbox-stage', 'lightbox-img',
    'drop-overlay', 'toasts',
  ];
  ids.forEach((id) => { el[id] = byId(id); });
  el.folderMask = byId('modal-folder');

  // ------------------------------------------------------------------ //
  // Toast
  // ------------------------------------------------------------------ //
  function toast(type, text, { actionText = null, onAction = null, duration = 0 } = {}) {
    const node = document.createElement('div');
    node.className = 'toast ' + type;
    const icon = type === 'success' ? 'i-check' : type === 'error' ? 'i-warning' : 'i-info';
    node.innerHTML = `<svg class="ic"><use href="#${icon}"/></svg><div class="toast-text"></div>`;
    node.querySelector('.toast-text').textContent = text;
    let timer = null;
    const remove = () => {
      if (!node.isConnected) return;
      clearTimeout(timer);
      node.classList.add('leaving');
      setTimeout(() => node.remove(), 200);
    };
    if (actionText) {
      const btn = document.createElement('button');
      btn.type = 'button'; btn.className = 'toast-action'; btn.textContent = actionText;
      btn.addEventListener('click', () => { remove(); if (onAction) onAction(); });
      node.appendChild(btn);
    }
    el.toasts.appendChild(node);
    timer = setTimeout(remove, duration || (type === 'error' ? 5600 : 3200));
    while (el.toasts.children.length > 3) el.toasts.firstElementChild.remove();
  }

  // ------------------------------------------------------------------ //
  // 模态框管理
  // ------------------------------------------------------------------ //
  const modalStack = [];
  let confirmResolve = null;
  let promptResolve = null;

  function openModal(id) {
    const mask = byId(id);
    if (!mask || !mask.hidden) return;
    mask.hidden = false;
    modalStack.push(id);
  }
  function closeModal(id) {
    const mask = byId(id);
    if (!mask || mask.hidden) return;
    mask.hidden = true;
    const idx = modalStack.lastIndexOf(id);
    if (idx >= 0) modalStack.splice(idx, 1);
  }
  function dismissModal(id) {
    if (id === 'modal-confirm') { finishConfirm(false); return; }
    if (id === 'modal-prompt') { finishPrompt(null); return; }
    closeModal(id);
  }
  function confirmDialog({ title = '确认', messageHtml = '', items = null, tip = '', confirmText = '确定', cancelText = '取消', danger = false }) {
    return new Promise((resolve) => {
      confirmResolve = resolve;
      el['confirm-title'].textContent = title;
      let html = `<div>${messageHtml}</div>`;
      if (items && items.length) {
        html += `<ul class="confirm-list">${items.map((t) => `<li title="${esc(t)}">${esc(t)}</li>`).join('')}</ul>`;
      }
      if (tip) html += `<p class="confirm-tip">${tip}</p>`;
      el['confirm-message'].innerHTML = html;
      el['confirm-ok'].textContent = confirmText;
      el['confirm-ok'].className = 'btn ' + (danger ? 'danger' : 'primary');
      el['confirm-cancel'].hidden = !cancelText;
      if (cancelText) el['confirm-cancel'].textContent = cancelText;
      openModal('modal-confirm');
      requestAnimationFrame(() => el['confirm-ok'].focus());
    });
  }
  function finishConfirm(value) {
    closeModal('modal-confirm');
    const fn = confirmResolve; confirmResolve = null;
    if (fn) fn(value);
  }
  function promptDialog({ title = '输入', label = '', value = '', hint = '', placeholder = '', confirmText = '确定' }) {
    return new Promise((resolve) => {
      promptResolve = resolve;
      el['prompt-title'].textContent = title;
      el['prompt-label'].textContent = label;
      el['prompt-label'].hidden = !label;
      el['prompt-input'].value = value;
      el['prompt-input'].placeholder = placeholder;
      el['prompt-hint'].textContent = hint;
      el['prompt-hint'].hidden = !hint;
      el['prompt-ok'].textContent = confirmText;
      openModal('modal-prompt');
      requestAnimationFrame(() => { el['prompt-input'].focus(); el['prompt-input'].select(); });
    });
  }
  function finishPrompt(value) {
    closeModal('modal-prompt');
    const fn = promptResolve; promptResolve = null;
    if (fn) fn(value);
  }

  // ------------------------------------------------------------------ //
  // 基础数据访问 / 快照
  // ------------------------------------------------------------------ //
  function currentImage() { return state.currentId == null ? null : (state.byIdMap.get(state.currentId) || null); }
  function targetIds() {
    if (state.selected.size > 1) return [...state.selected];
    return state.currentId == null ? [] : [state.currentId];
  }
  function imagesForTarget() {
    const out = [];
    for (const id of targetIds()) { const im = state.byIdMap.get(id); if (im) out.push(im); }
    return out;
  }
  function recomputeSummary() {
    let tagged = 0;
    for (const im of state.images) if (im.tags && im.tags.length) tagged += 1;
    state.summary = { total: state.images.length, tagged, untagged: state.images.length - tagged };
  }

  function applySnapshot(snap) {
    const prevSelected = state.selected instanceof Set ? [...state.selected] : [];
    state.images = snap.images || [];
    state.byIdMap = new Map(state.images.map((im) => [im.id, im]));
    state.folders = snap.folders || [];
    state.primaryFolder = snap.primaryFolder !== undefined ? snap.primaryFolder : (state.folders[0] ? state.folders[0].path : null);
    state.recents = snap.recents || [];
    if (Array.isArray(snap.presets)) state.presets = snap.presets;
    if (snap.summary) state.summary = snap.summary; else recomputeSummary();

    const ids = new Set(state.images.map((im) => im.id));
    let current = ids.has(state.currentId) ? state.currentId : null;
    let selected = new Set(prevSelected.filter((id) => ids.has(id)));
    if (current == null) {
      const vis = state.images.filter((im) => matchesView(im));
      current = (vis[0] || state.images[0] || {}).id ?? null;
    }
    if (current != null && !selected.has(current) && selected.size === 0) selected.add(current);
    if (current != null && !selected.has(current)) selected.add(current);
    state.currentId = current;
    state.selected = selected.size ? selected : (current != null ? new Set([current]) : new Set());
    if (state.currentId != null && !state.byIdMap.has(state.currentId)) state.currentId = null;
  }

  function mergeImages(updated) {
    if (!updated || !updated.length) return;
    const map = new Map(updated.map((u) => [u.id, u]));
    state.images = state.images.map((im) => map.get(im.id) || im);
    map.forEach((u, id) => { if (state.byIdMap.has(id)) state.byIdMap.set(id, u); });
    recomputeSummary();
  }

  function matchesView(im) {
    if (state.filter === 'tagged' && !(im.tags && im.tags.length)) return false;
    if (state.filter === 'untagged' && (im.tags && im.tags.length)) return false;
    const q = state.search.trim().toLowerCase();
    if (!q) return true;
    if (im.filename.toLowerCase().includes(q) || im.name.toLowerCase().includes(q)) return true;
    return (im.tags || []).some((t) => t.toLowerCase().includes(q));
  }

  // ------------------------------------------------------------------ //
  // 渲染：顶栏
  // ------------------------------------------------------------------ //
  function renderTopbar() {
    const fold = state.folders.find((f) => f.path === state.primaryFolder) || state.folders[0];
    if (!fold) {
      el['folder-name'].textContent = '未打开文件夹';
      el['folder-path'].textContent = '选择图片目录开始打标';
      el['btn-folder'].title = '打开图片文件夹';
    } else if (state.folders.length > 1) {
      el['folder-name'].textContent = `${fold.name} +${state.folders.length - 1}`;
      el['folder-path'].textContent = state.folders.map((f) => `${f.name}(${f.count})`).join(' · ');
      el['btn-folder'].title = state.folders.map((f) => `${f.path}（${f.count} 张）`).join('\n');
    } else {
      el['folder-name'].textContent = fold.name;
      el['folder-path'].textContent = fold.path;
      el['btn-folder'].title = `${fold.path}（${fold.count} 张）\n点击切换 / 追加文件夹`;
    }
    const { total, tagged } = state.summary;
    el['tagged-count'].textContent = String(tagged);
    el['total-count'].textContent = String(total);
    el['progress-fill'].style.width = (total ? Math.round((tagged / total) * 100) : 0) + '%';
  }

  // ------------------------------------------------------------------ //
  // 渲染：图库
  // ------------------------------------------------------------------ //
  function buildCard() {
    const card = document.createElement('article');
    card.className = 'thumb-card';
    card.innerHTML = `
      <div class="thumb-frame">
        <span class="thumb-fallback"><svg class="ic"><use href="#i-image"/></svg></span>
        <img loading="lazy" decoding="async" alt="">
        <div class="thumb-shade"></div>
        <button class="thumb-check" type="button" title="多选这张" aria-label="多选"><svg class="ic"><use href="#i-check"/></svg></button>
        <span class="thumb-flag" hidden>未打标</span>
        <span class="thumb-count" hidden></span>
      </div>
      <span class="thumb-name"></span>`;
    const img = card.querySelector('img');
    img.addEventListener('load', () => img.classList.add('loaded'));
    img.addEventListener('error', () => { img.style.display = 'none'; });
    return card;
  }

  function updateCard(card, im) {
    card.dataset.id = String(im.id);
    const img = card.querySelector('img');
    const src = `/api/thumb/${im.id}?s=360&v=${encodeURIComponent(im.version || '')}`;
    if (img.dataset.src !== src) {
      img.dataset.src = src;
      img.classList.remove('loaded');
      img.style.display = '';
      img.alt = im.name;
      img.src = src;
    }
    card.classList.toggle('is-current', im.id === state.currentId);
    card.classList.toggle('is-selected', state.selected.has(im.id));
    card.classList.toggle('is-untagged', !(im.tags && im.tags.length));
    const flag = card.querySelector('.thumb-flag');
    const count = card.querySelector('.thumb-count');
    const n = im.tags ? im.tags.length : 0;
    flag.hidden = n > 0;
    count.hidden = n === 0;
    count.textContent = n > 0 ? String(n) : '';
    const name = card.querySelector('.thumb-name');
    name.textContent = im.name;
    card.title = n ? `${im.filename}\n${im.tags.slice(0, 8).join('，')}${n > 8 ? ' …' : ''}` : im.filename;
  }

  function renderLibrary() {
    const all = state.images;
    const tagged = all.filter((im) => im.tags && im.tags.length).length;
    el['lib-count'].textContent = String(all.length);
    el['f-all'].textContent = String(all.length);
    el['f-untagged'].textContent = String(all.length - tagged);
    el['f-tagged'].textContent = String(tagged);

    const visible = all.filter(matchesView);
    state.visible = visible;
    const grid = el['thumbs-grid'];
    const seen = new Set();
    const frag = document.createDocumentFragment();
    for (const im of visible) {
      let card = state.cardEls.get(im.id);
      if (!card) { card = buildCard(); state.cardEls.set(im.id, card); }
      updateCard(card, im);
      frag.appendChild(card);
      seen.add(im.id);
    }
    for (const [id, card] of [...state.cardEls]) {
      if (!seen.has(id)) { card.remove(); state.cardEls.delete(id); }
    }
    grid.replaceChildren(frag);

    if (!all.length) {
      el['lib-empty'].hidden = false;
      el['lib-empty-title'].textContent = '还没有图片';
      el['lib-empty-text'].textContent = '点击「打开文件夹」或拖入文件夹开始';
    } else if (!visible.length) {
      el['lib-empty'].hidden = false;
      el['lib-empty-title'].textContent = '没有匹配的图片';
      el['lib-empty-text'].textContent = '换个关键词，或调整上方筛选条件';
    } else {
      el['lib-empty'].hidden = true;
    }
    el['lib-visible-count'].textContent = all.length ? `${visible.length} / ${all.length} 张` : '';
    el['search-clear'].hidden = !state.search;
    el['filter-seg'].querySelectorAll('button').forEach((b) => b.classList.toggle('active', b.dataset.filter === state.filter));
  }

  function scrollCardIntoView(id) {
    const card = state.cardEls.get(id);
    if (card) card.scrollIntoView({ block: 'nearest' });
  }

  // ------------------------------------------------------------------ //
  // 渲染：舞台
  // ------------------------------------------------------------------ //
  function loadStageImage(im, force = false) {
    const want = `/api/image/${im.id}?v=${encodeURIComponent(im.version || '')}`;
    const canvas = el['stage-canvas'];
    if (!force && el['stage-img'].dataset.src === want) return;
    el['stage-img'].dataset.src = want;
    canvas.classList.remove('is-ready', 'is-error');
    canvas.classList.add('is-loading');
    el['stage-error'].hidden = true;
    el['stage-img'].onload = () => {
      if (el['stage-img'].dataset.src !== want) return;
      canvas.classList.remove('is-loading');
      canvas.classList.add('is-ready');
    };
    el['stage-img'].onerror = () => {
      if (el['stage-img'].dataset.src !== want) return;
      canvas.classList.remove('is-loading', 'is-ready');
      canvas.classList.add('is-error');
      el['stage-error'].hidden = false;
      el['stage-error-text'].textContent = `无法加载「${im.filename}」，文件可能已被移动或删除。`;
    };
    el['stage-img'].alt = im.filename;
    el['stage-img'].src = want;
  }

  function renderStage() {
    const im = currentImage();
    if (!im) {
      el['landing'].hidden = false;
      el['viewer'].hidden = true;
      renderLandingRecents();
      return;
    }
    el['landing'].hidden = true;
    el['viewer'].hidden = false;
    el['stage-filename'].textContent = im.filename;
    el['stage-folder'].textContent = im.folderName || im.folder;
    el['stage-filename'].title = `${im.folder}\n${im.filename}`;
    const n = im.tags ? im.tags.length : 0;
    el['stage-badge'].textContent = n ? '已打标' : '未打标';
    el['stage-badge'].className = 'status-pill ' + (n ? 'is-tagged' : 'is-untagged');

    const vis = state.visible;
    const idx = vis.findIndex((x) => x.id === im.id);
    el['stage-pos'].textContent = idx >= 0 ? `${idx + 1} / ${vis.length}` : `— / ${vis.length}`;
    el['btn-prev'].disabled = vis.length === 0 || idx <= 0;
    el['btn-next'].disabled = vis.length === 0 || idx === vis.length - 1;
    el['dock-sub'].textContent = (idx < 0 && vis.length) ? '当前图片不在筛选结果中' : (state.folders.length > 1 ? (im.folderName || '') : '');
    loadStageImage(im);
  }

  function renderLandingRecents() {
    const list = state.recents.slice(0, 6);
    el['landing-recents'].hidden = !list.length;
    el['landing-recents-list'].replaceChildren();
    for (const p of list) {
      const btn = document.createElement('button');
      btn.type = 'button'; btn.className = 'recent-chip'; btn.title = p;
      const name = p.split(/[\\/]/).filter(Boolean).pop() || p;
      btn.innerHTML = `<svg class="ic"><use href="#i-clock"/></svg><span></span>`;
      btn.querySelector('span').textContent = name;
      btn.addEventListener('click', () => quickOpenFolder(p));
      el['landing-recents-list'].appendChild(btn);
    }
  }

  // ------------------------------------------------------------------ //
  // 渲染：标签 dock
  // ------------------------------------------------------------------ //
  function chipsSignature(im) {
    return `${im.id}|${state.editingTag}|${(im.tags || []).join('\u0001')}`;
  }

  function renderChips(im) {
    const frag = document.createDocumentFragment();
    im.tags.forEach((tag, idx) => {
      if (state.editingTag === idx) {
        const input = document.createElement('input');
        input.className = 'chip-edit';
        input.value = tag;
        input.spellcheck = false;
        let finished = false;
        const finish = (commit) => {
          if (finished) return;
          finished = true;
          const val = input.value;
          state.editingTag = null;
          if (!commit) { renderDock(); return; }
          const parsed = splitTags(val);
          const next = im.tags.slice();
          if (parsed.length === 0) next.splice(idx, 1);
          else next.splice(idx, 1, ...parsed);
          const same = next.length === im.tags.length && next.every((t, i) => t === im.tags[i]);
          if (same) renderDock(); else setCurrentTags(next);
        };
        input.addEventListener('keydown', (e) => {
          if (e.key === 'Enter') { e.preventDefault(); finish(true); }
          else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); finish(false); }
        });
        input.addEventListener('blur', () => finish(true));
        frag.appendChild(input);
        return;
      }
      const chip = document.createElement('span');
      chip.className = 'chip';
      chip.dataset.index = String(idx);
      chip.draggable = true;
      chip.innerHTML = `<span class="chip-handle" title="拖动调整顺序">⠿</span><span class="chip-text" title="点击编辑标签"></span><button class="chip-x" type="button" title="移除标签" aria-label="移除标签"><svg class="ic"><use href="#i-x"/></svg></button>`;
      chip.querySelector('.chip-text').textContent = tag;
      chip.querySelector('.chip-text').addEventListener('click', () => {
        state.editingTag = idx;
        state.pendingChipFocus = true;
        renderChips(im);
      });
      chip.querySelector('.chip-x').addEventListener('click', () => {
        state.editingTag = null;
        setCurrentTags(im.tags.filter((_, i) => i !== idx));
      });
      chip.addEventListener('dragstart', (e) => {
        if (state.editingTag !== null) { e.preventDefault(); return; }
        state.dragChip = idx;
        chip.classList.add('is-dragging');
        try { e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', String(idx)); } catch (_) { /* ignore */ }
      });
      chip.addEventListener('dragend', () => {
        state.dragChip = null;
        el['tag-chips'].querySelectorAll('.chip').forEach((c) => c.classList.remove('is-dragging', 'drop-before', 'drop-after'));
        el['chips-area'].classList.remove('is-drop-active');
      });
      chip.addEventListener('dragover', (e) => {
        if (state.dragChip === null || state.dragChip === idx) return;
        e.preventDefault();
        const rect = chip.getBoundingClientRect();
        let before;
        if (e.clientY < rect.top + rect.height * 0.3) before = true;
        else if (e.clientY > rect.bottom - rect.height * 0.3) before = false;
        else before = e.clientX < rect.left + rect.width / 2;
        el['tag-chips'].querySelectorAll('.chip').forEach((c) => c.classList.remove('drop-before', 'drop-after'));
        chip.classList.add(before ? 'drop-before' : 'drop-after');
        chip.dataset.drop = before ? 'before' : 'after';
      });
      chip.addEventListener('drop', (e) => {
        if (state.dragChip === null) return;
        e.preventDefault();
        const before = chip.dataset.drop !== 'after';
        dropChipOn(idx, before);
      });
      frag.appendChild(chip);
    });
    el['tag-chips'].replaceChildren(frag);
    state.chipsKey = chipsSignature(im);
    if (state.pendingChipFocus) {
      state.pendingChipFocus = false;
      const edit = el['tag-chips'].querySelector('.chip-edit');
      if (edit) requestAnimationFrame(() => { edit.focus(); edit.select(); });
    }
  }

  function dropChipOn(targetIdx, before) {
    const im = currentImage();
    const from = state.dragChip;
    state.dragChip = null;
    if (!im || from === null || from === targetIdx) return;
    const tags = im.tags.slice();
    const [moved] = tags.splice(from, 1);
    const targetTag = im.tags[targetIdx];
    let insertAt = tags.indexOf(targetTag);
    if (insertAt < 0) insertAt = tags.length;
    if (!before) insertAt += 1;
    tags.splice(insertAt, 0, moved);
    if (tags.every((t, i) => t === im.tags[i])) { renderDock(); return; }
    setCurrentTags(tags);
  }

  function renderDock() {
    const im = currentImage();
    const has = !!im;
    el['tag-input'].disabled = !has;
    el['btn-add-tag'].disabled = !has;
    if (!has) {
      el['tag-count'].textContent = '0';
      el['tag-chips'].replaceChildren();
      state.chipsKey = null;
      el['chips-empty'].hidden = false;
      el['chips-empty'].textContent = '打开文件夹并选择一张图片后，在这里编辑它的标签。';
      el['btn-copy-tags'].disabled = true;
      el['btn-clear-tags'].disabled = true;
      el['btn-ai'].disabled = true;
      return;
    }
    const tags = im.tags || [];
    el['tag-count'].textContent = String(tags.length);
    el['btn-copy-tags'].disabled = tags.length === 0;
    el['btn-clear-tags'].disabled = tags.length === 0;
    el['btn-ai'].disabled = false;
    if (state.editingTag !== null && state.editingTag >= tags.length) state.editingTag = null;
    // 标签与编辑状态未变化时不重建标签 DOM：避免 AI 轮询刷新时吞掉点击/打断正在输入的标签
    if (state.chipsKey !== chipsSignature(im) || state.pendingChipFocus) renderChips(im);
    const isEmpty = tags.length === 0;
    el['chips-empty'].hidden = !isEmpty;
    el['chips-empty'].textContent = '这张图片还没有标签。在下方输入，或让 AI 反推提示词。';
    el['btn-ai-label'].textContent = state.aiJob && state.aiJob.running ? 'AI 生成中…' : 'AI 生成提示词';
    el['btn-ai'].classList.toggle('is-running', !!(state.aiJob && state.aiJob.running));
    if (isEmpty && document.activeElement !== el['tag-input']) { /* 保持输入框空闲 */ }
  }

  function setCurrentTags(tags) {
    const im = currentImage();
    if (!im) return;
    const next = normalizeTagList(tags);
    im.tags = next;
    im.tagged = next.length > 0;
    recomputeSummary();
    renderMainViews();
    const id = im.id;
    state.pendingSaves += 1;
    state.saveChain = state.saveChain.then(async () => {
      try {
        await api(`/api/images/${id}/tags`, { method: 'PUT', body: { tags: next } });
      } catch (err) {
        toast('error', '标签保存失败：' + err.message);
        await syncFromServer(true);
      } finally {
        state.pendingSaves -= 1;
      }
    });
  }

  // ------------------------------------------------------------------ //
  // 渲染：提交组合
  // ------------------------------------------------------------------ //
  function renderMainViews() {
    renderTopbar();
    renderLibrary();
    renderStage();
    renderDock();
    renderStats();
    renderPresets();
    renderSelbar();
  }
  function renderEverything() {
    renderMainViews();
  }

  // ------------------------------------------------------------------ //
  // 选中 / 切换 / 过滤
  // ------------------------------------------------------------------ //
  function setCurrent(id) {
    if (id == null || !state.byIdMap.has(id)) return;
    state.currentId = id;
    state.selected = new Set([id]);
    state.editingTag = null;
    hideSuggest();
    renderMainViews();
    scrollCardIntoView(id);
    requestAnimationFrame(() => loadStageImage(currentImage(), false));
  }

  function toggleSelected(id) {
    if (!state.byIdMap.has(id)) return;
    if (state.selected.has(id)) {
      if (state.selected.size <= 1) return;
      state.selected.delete(id);
      if (state.currentId === id) state.currentId = [...state.selected][0];
    } else {
      state.selected.add(id);
    }
    state.editingTag = null;
    renderMainViews();
    scrollCardIntoView(state.currentId);
  }

  function handleCardClick(id, e) {
    if (!state.byIdMap.has(id)) return;
    if (e.shiftKey && state.currentId != null) {
      const curIdx = state.visible.findIndex((im) => im.id === id);
      const anchor = state.visible.findIndex((im) => im.id === state.currentId);
      if (curIdx >= 0 && anchor >= 0) {
        const [a, b] = anchor < curIdx ? [anchor, curIdx] : [curIdx, anchor];
        state.selected = new Set(state.visible.slice(a, b + 1).map((im) => im.id));
        state.currentId = id;
        state.selected.add(id);
        state.editingTag = null;
        renderMainViews();
        scrollCardIntoView(id);
        return;
      }
    }
    if (e.ctrlKey || e.metaKey) {
      if (state.selected.has(id)) {
        if (state.selected.size > 1) {
          state.selected.delete(id);
          if (state.currentId === id) state.currentId = [...state.selected][0];
        }
      } else {
        state.selected.add(id);
        state.currentId = id;
      }
      state.editingTag = null;
      renderMainViews();
      scrollCardIntoView(state.currentId);
      return;
    }
    setCurrent(id);
  }

  function navigate(delta) {
    const vis = state.visible.length ? state.visible : state.images;
    if (!vis.length) return;
    let idx = vis.findIndex((im) => im.id === state.currentId);
    let next;
    if (idx < 0) next = delta > 0 ? 0 : vis.length - 1;
    else next = Math.max(0, Math.min(vis.length - 1, idx + delta));
    if (idx >= 0 && next === idx) return;
    setCurrent(vis[next].id);
  }

  function selectAllVisible() {
    if (!state.visible.length) return;
    const allSelected = state.visible.every((im) => state.selected.has(im.id)) && state.selected.size === state.visible.length;
    if (allSelected) {
      state.selected = new Set(state.currentId != null ? [state.currentId] : []);
    } else {
      state.selected = new Set(state.visible.map((im) => im.id));
      if (state.currentId != null) state.selected.add(state.currentId);
    }
    renderMainViews();
  }

  function renderSelbar() {
    const multi = state.selected.size > 1;
    el['selbar'].hidden = !multi;
    el['dock'].hidden = multi;
    el['sel-count'].textContent = String(state.selected.size);
  }

  // ------------------------------------------------------------------ //
  // 标签输入 / 建议
  // ------------------------------------------------------------------ //
  function tagFrequency() {
    const freq = new Map();
    for (const im of state.images) for (const t of (im.tags || [])) freq.set(t, (freq.get(t) || 0) + 1);
    return freq;
  }

  function hideSuggest() {
    el['suggest'].hidden = true;
    state.suggest = { items: [], idx: -1 };
  }

  function renderSuggestList() {
    const { items, idx } = state.suggest;
    if (!items.length) { hideSuggest(); return; }
    const frag = document.createDocumentFragment();
    const head = document.createElement('div');
    head.className = 'suggest-head';
    head.textContent = '图库中已有的标签 · 点击或回车添加';
    frag.appendChild(head);
    items.forEach(([tag, count], i) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'suggest-item' + (i === idx ? ' active' : '');
      btn.innerHTML = `<span></span><span class="sg-count"></span>`;
      btn.firstElementChild.textContent = tag;
      btn.lastElementChild.textContent = `${count} 张`;
      btn.addEventListener('mousedown', (e) => { e.preventDefault(); applySuggestion(tag); });
      frag.appendChild(btn);
    });
    el['suggest'].replaceChildren(frag);
    el['suggest'].hidden = false;
  }

  function renderSuggest() {
    const im = currentImage();
    const raw = el['tag-input'].value;
    const q = raw.trim().toLowerCase();
    if (!im || !q || /[,，]/.test(raw)) { hideSuggest(); return; }
    const have = new Set(im.tags || []);
    const freq = tagFrequency();
    const items = [...freq.entries()]
      .filter(([t]) => t.toLowerCase().includes(q) && !have.has(t))
      .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], 'zh'))
      .slice(0, 8);
    if (!items.length) { hideSuggest(); return; }
    state.suggest = { items, idx: -1 };
    renderSuggestList();
  }

  function applySuggestion(tag) {
    const im = currentImage();
    if (!im) return;
    hideSuggest();
    el['tag-input'].value = '';
    addTagsToCurrent([tag]);
  }

  function addTagsToCurrent(tags) {
    const im = currentImage();
    if (!im) return 0;
    const incoming = normalizeTagList(tags);
    if (!incoming.length) return 0;
    const existing = im.tags || [];
    const fresh = incoming.filter((t) => !existing.includes(t));
    if (!fresh.length) { toast('info', '这些标签已经存在'); return 0; }
    const next = state.insertPos === 'front' ? [...fresh, ...existing] : [...existing, ...fresh];
    setCurrentTags(next);
    requestAnimationFrame(() => {
      el['chips-area'].scrollTop = state.insertPos === 'front' ? 0 : el['chips-area'].scrollHeight;
    });
    return fresh.length;
  }

  function commitTagInput() {
    const raw = el['tag-input'].value;
    const tags = splitTags(raw);
    if (!tags.length) return;
    el['tag-input'].value = '';
    hideSuggest();
    addTagsToCurrent(tags);
    el['tag-input'].focus();
  }

  // ------------------------------------------------------------------ //
  // 批量标签
  // ------------------------------------------------------------------ //
  async function afterBulkChange(updated) {
    if (updated && updated.length) mergeImages(updated);
    else recomputeSummary();
    renderMainViews();
  }

  async function batchAddTags(tags, position = state.insertPos, ids = null) {
    const clean = normalizeTagList(tags);
    const targets = ids && ids.length ? ids : targetIds();
    if (!clean.length) { toast('info', '请输入要添加的标签'); return 0; }
    if (!targets.length) { toast('info', '请先选择图片'); return 0; }
    const res = await api('/api/tags/batch/add', { method: 'POST', body: { ids: targets, tags: clean, position } });
    await afterBulkChange(res.images);
    return res.changed;
  }

  async function batchAction(endpoint, payload, okText, zeroText) {
    const ids = targetIds();
    if (!ids.length) { toast('info', '请先选择图片'); return; }
    try {
      const res = await api(endpoint, { method: 'POST', body: { ids, ...payload } });
      await afterBulkChange(res.images);
      const n = res.changed || 0;
      if (n > 0) toast('success', typeof okText === 'function' ? okText(n) : okText);
      else if (zeroText) toast('info', zeroText);
    } catch (err) {
      toast('error', err.message);
    }
  }

  // ------------------------------------------------------------------ //
  // 标签统计
  // ------------------------------------------------------------------ //
  function renderStats() {
    const isAll = state.statsAll;
    const im = currentImage();
    const multi = state.selected.size > 1;
    el['stats-scope-label'].textContent = isAll
      ? `全库 · ${state.images.length} 张`
      : (multi ? `已选 ${state.selected.size} 张` : (im ? '当前图片' : '—'));
    el['stats-all-toggle'].checked = isAll;

    const source = isAll ? state.images : imagesForTarget();
    const freq = new Map();
    for (const image of source) for (const t of (image.tags || [])) freq.set(t, (freq.get(t) || 0) + 1);
    const total = source.length;
    let rows = [...freq.entries()].map(([tag, count]) => ({ tag, count, pct: total ? count / total : 0 }))
      .sort((a, b) => b.count - a.count || a.tag.localeCompare(b.tag, 'zh'));
    const q = state.statsSearch.trim().toLowerCase();
    if (q) rows = rows.filter((r) => r.tag.toLowerCase().includes(q));

    if (!rows.length) {
      el['stats-list'].replaceChildren();
      el['stats-empty'].hidden = false;
      el['stats-empty-text'].textContent = q ? '没有匹配的标签'
        : (isAll ? '整个图库还没有任何标签' : (multi ? '已选图片还没有标签' : (im ? '这张图片还没有标签' : '请选择图片')));
      return;
    }
    el['stats-empty'].hidden = true;
    const limit = state.statsLimit;
    const shown = rows.slice(0, limit);
    const maxCount = rows[0].count || 1;
    const frag = document.createDocumentFragment();
    for (const r of shown) {
      const row = document.createElement('div');
      row.className = 'stat-row' + (isAll ? ' is-readonly' : '');
      row.dataset.tag = r.tag;
      row.innerHTML = `
        <div class="stat-body">
          <div class="stat-line"><span class="stat-tag"></span><span class="stat-meta"><b>${r.count}</b> 次 · ${Math.round(r.pct * 100)}%</span></div>
          <div class="stat-bar"><div class="stat-fill" style="width:${Math.max(4, Math.round((r.count / maxCount) * 100))}%"></div></div>
        </div>
        <div class="stat-actions">
          <button class="stat-act" type="button" data-act="add" title="补充到${multi ? '已选' : '当前'}图片（已有则跳过）"><svg class="ic"><use href="#i-plus"/></svg></button>
          <button class="stat-act" type="button" data-act="front" title="移到${multi ? '已选' : '当前'}图片的标签开头"><svg class="ic"><use href="#i-arrow-up"/></svg></button>
          <button class="stat-act" type="button" data-act="rename" title="重命名${multi ? '已选' : '当前'}图片中的该标签"><svg class="ic"><use href="#i-edit"/></svg></button>
          <button class="stat-act danger" type="button" data-act="delete" title="从${multi ? '已选' : '当前'}图片中删除该标签"><svg class="ic"><use href="#i-trash"/></svg></button>
        </div>`;
      row.querySelector('.stat-tag').textContent = r.tag;
      row.querySelector('.stat-tag').title = r.tag;
      frag.appendChild(row);
    }
    if (rows.length > shown.length) {
      const more = document.createElement('button');
      more.type = 'button';
      more.className = 'link-btn stat-more';
      more.textContent = `显示更多（还有 ${rows.length - shown.length} 个标签）`;
      more.addEventListener('click', () => { state.statsLimit += 300; renderStats(); });
      frag.appendChild(more);
    }
    el['stats-list'].replaceChildren(frag);
  }

  async function handleStatAction(act, tag) {
    if (state.statsAll) return;
    const ids = targetIds();
    const label = state.selected.size > 1 ? `已选 ${state.selected.size} 张图片` : '当前图片';
    if (act === 'add') {
      await batchAction('/api/tags/batch/add', { tags: [tag], position: 'end' },
        (n) => `已为 ${n} 张图片补充标签「${tag}」`, `${label}已包含该标签`);
    } else if (act === 'front') {
      await batchAction('/api/tags/batch/move_front', { tag },
        (n) => `已将「${tag}」移到 ${n} 张图片的开头`, '该标签已经在最前面');
    } else if (act === 'rename') {
      const newTag = await promptDialog({
        title: '重命名标签',
        label: `将「${tag}」重命名为：`,
        value: tag,
        hint: `作用于${label}中包含该标签的图片，只修改同名 .txt 文件。`,
        confirmText: '重命名',
      });
      if (newTag == null) return;
      const clean = newTag.trim();
      if (!clean) { toast('info', '新标签不能为空'); return; }
      if (clean === tag) return;
      await batchAction('/api/tags/batch/replace', { old: tag, new: clean },
        (n) => `已在 ${n} 张图片中将「${tag}」改为「${clean}」`, `${label}中没有该标签`);
    } else if (act === 'delete') {
      const ok = await confirmDialog({
        title: '删除标签',
        messageHtml: `将从 <b>${label}</b> 中删除标签「<b>${esc(tag)}</b>」。`,
        tip: '只修改同名 .txt 文件，不会删除任何图片。',
        confirmText: '删除标签',
        danger: true,
      });
      if (!ok) return;
      await batchAction('/api/tags/batch/remove', { tag },
        (n) => `已从 ${n} 张图片中移除标签「${tag}」`, `${label}中没有该标签`);
    }
    void ids;
  }

  // ------------------------------------------------------------------ //
  // 预设标签
  // ------------------------------------------------------------------ //
  function renderPresets() {
    el['preset-badge'].textContent = String(state.presets.length);
    const multi = state.selected.size > 1;
    el['preset-target-label'].textContent = multi ? `已选 ${state.selected.size} 张图片` : '当前图片';
    el['pos-toggle'].querySelectorAll('button').forEach((b) => b.classList.toggle('active', b.dataset.pos === state.insertPos));

    const list = el['preset-list'];
    el['preset-empty'].hidden = state.presets.length > 0;
    if (!state.presets.length) { list.replaceChildren(); return; }
    const frag = document.createDocumentFragment();
    state.presets.slice(0, state.presetsLimit).forEach((group, i) => {
      const card = document.createElement('div');
      card.className = 'preset-card';
      card.setAttribute('role', 'button');
      card.tabIndex = 0;
      card.dataset.idx = String(i);
      card.title = `点击应用到${multi ? `已选 ${state.selected.size} 张图片` : '当前图片'}`;
      const chips = document.createElement('div');
      chips.className = 'preset-chips';
      group.forEach((tag) => {
        const c = document.createElement('span');
        c.className = 'preset-chip';
        c.textContent = tag;
        chips.appendChild(c);
      });
      const meta = document.createElement('div');
      meta.className = 'preset-meta';
      meta.textContent = `${group.length} 个标签 · 点击应用`;
      const del = document.createElement('button');
      del.type = 'button'; del.className = 'preset-del'; del.title = '删除这个预设组';
      del.innerHTML = '<svg class="ic"><use href="#i-x"/></svg>';
      del.addEventListener('click', (e) => { e.stopPropagation(); deletePreset(i); });
      card.append(chips, meta, del);
      card.addEventListener('click', () => applyPreset(i));
      card.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); applyPreset(i); }
      });
      frag.appendChild(card);
    });
    list.replaceChildren(frag);
  }

  async function savePresets(groups, okMessage) {
    try {
      const res = await api('/api/presets', { method: 'PUT', body: { groups } });
      state.presets = res.presets;
      renderPresets();
      if (okMessage) toast('success', okMessage);
      return true;
    } catch (err) { toast('error', err.message); return false; }
  }

  async function addPresetFromInput() {
    const raw = el['preset-input'].value;
    const group = splitTags(raw);
    if (!group.length) { toast('info', '请输入至少一个标签，用逗号分隔'); el['preset-input'].focus(); return; }
    const exists = state.presets.some((g) => g.length === group.length && g.every((t, i) => t === group[i]));
    if (exists) { toast('info', '这个预设组已经存在'); return; }
    const ok = await savePresets([...state.presets, group], `预设组已保存（${group.length} 个标签）`);
    if (ok) { el['preset-input'].value = ''; }
  }

  async function deletePreset(index) {
    const group = state.presets[index];
    if (!group) return;
    const next = state.presets.filter((_, i) => i !== index);
    await savePresets(next, '已删除预设组');
  }

  async function applyPreset(index, ids = null) {
    const group = state.presets[index];
    if (!group) return;
    const targets = ids && ids.length ? ids : targetIds();
    if (!targets.length) { toast('info', '请先选择图片'); return; }
    try {
      const res = await api('/api/tags/batch/add', { method: 'POST', body: { ids: targets, tags: group, position: state.insertPos } });
      await afterBulkChange(res.images);
      const n = res.changed || 0;
      if (n > 0) toast('success', `已把预设组应用到 ${n} 张图片（已存在的标签自动跳过）`);
      else toast('info', '目标图片已包含该预设组的全部标签');
    } catch (err) { toast('error', err.message); }
  }

  function openBatchPresetMenu() {
    const menu = el['menu-batch-presets'];
    menu.replaceChildren();
    const label = document.createElement('div');
    label.className = 'menu-label';
    label.textContent = `应用到已选 ${state.selected.size} 张 · 位置：${state.insertPos === 'front' ? '开头' : '末尾'}`;
    menu.appendChild(label);
    if (!state.presets.length) {
      const empty = document.createElement('div');
      empty.className = 'menu-item is-empty';
      empty.textContent = '还没有预设组，去右侧「预设标签」添加';
      menu.appendChild(empty);
    } else {
      state.presets.slice(0, 14).forEach((group, i) => {
        const btn = document.createElement('button');
        btn.type = 'button'; btn.className = 'menu-item';
        btn.title = group.join('，');
        btn.textContent = group.slice(0, 4).join('，') + (group.length > 4 ? ` … +${group.length - 4}` : '');
        btn.addEventListener('click', () => { closeAllMenus(); const ids = [...state.selected]; applyPreset(i, ids); });
        menu.appendChild(btn);
      });
    }
  }

  // ------------------------------------------------------------------ //
  // 删除 / 导出 / 打乱 / 刷新
  // ------------------------------------------------------------------ //
  async function requestDelete(ids = null) {
    const targets = ids && ids.length ? ids : targetIds();
    if (!targets.length) return;
    const names = targets.map((id) => { const im = state.byIdMap.get(id); return im ? im.filename : null; }).filter(Boolean);
    if (!names.length) return;
    const ok = await confirmDialog({
      title: '删除图片',
      messageHtml: `将永久删除 <b>${names.length} 张图片</b> 及其同名的 <b>.txt</b> 标签文件：`,
      items: names.slice(0, 8).concat(names.length > 8 ? [`… 以及另外 ${names.length - 8} 个文件`] : []),
      tip: '文件直接从磁盘删除，不进入回收站，操作无法撤销。',
      confirmText: `永久删除 ${names.length} 张`,
      danger: true,
    });
    if (!ok) return;
    const oldVisible = state.visible.map((im) => im.id);
    const oldCurrentIdx = Math.max(0, oldVisible.indexOf(state.currentId));
    try {
      const res = await api('/api/files/delete', { method: 'POST', body: { ids: targets } });
      const deleted = new Set(res.deleted_ids || []);
      state.images = state.images.filter((im) => !deleted.has(im.id));
      for (const id of deleted) state.byIdMap.delete(id);
      state.selected = new Set([...state.selected].filter((id) => !deleted.has(id)));
      if (!state.byIdMap.has(state.currentId)) {
        const remainVisible = oldVisible.filter((id) => state.byIdMap.has(id));
        const pick = remainVisible[Math.min(oldCurrentIdx, remainVisible.length - 1)] || (state.images[0] && state.images[0].id) || null;
        state.currentId = pick;
      }
      if (state.currentId != null) state.selected.add(state.currentId);
      if (state.selected.size === 0 && state.currentId != null) state.selected.add(state.currentId);
      state.editingTag = null;
      recomputeSummary();
      renderEverything();
      const n = deleted.size;
      if (n > 0) toast('success', `已删除 ${n} 张图片及其标签文件`);
      if (res.errors && res.errors.length) toast('error', `有 ${res.errors.length} 个文件删除失败：${res.errors[0]}`);
    } catch (err) { toast('error', '删除失败：' + err.message); }
  }

  async function confirmShuffle() {
    if (state.images.length < 2) { toast('info', '当前至少需要 2 张图片才能打乱'); return; }
    const folders = new Set(state.images.map((im) => im.folder));
    if (folders.size > 1) { toast('error', '图片分布在多个文件夹中，打乱功能要求它们位于同一文件夹'); return; }
    const ok = await confirmDialog({
      title: '打乱文件名',
      messageHtml: `把当前文件夹里的 <b>${state.images.length} 张图片</b> 与其同名 <b>.txt</b> 成对重命名为 <code>shuffle_0001…</code> 随机顺序。`,
      tip: '会直接修改磁盘上的文件名（图片与标签的对应关系保持不变），建议先备份重要数据。',
      confirmText: '打乱文件名',
      danger: true,
    });
    if (!ok) return;
    try {
      const res = await api('/api/files/shuffle', { method: 'POST', body: {} });
      applySnapshot(res);
      state.editingTag = null;
      renderEverything();
      toast('success', `已打乱 ${state.images.length} 个文件对，图片与标签仍成对对应`);
    } catch (err) { toast('error', err.message); }
  }

  async function refreshFolder(manual = true) {
    if (manual) el['btn-refresh'].classList.add('is-spinning');
    try {
      const res = await api('/api/sync', { method: 'POST', body: {} });
      const changed = snapshotDiffers(res);
      if (changed || manual) {
        const before = state.images.length;
        applySnapshot(res);
        if (changed) { renderEverything(); }
        else if (manual) { renderMainViews(); }
        if (manual) {
          if (res.images.length > before) toast('success', `已刷新：新增 ${res.images.length - before} 张图片`);
          else if (res.images.length < before) toast('info', `已刷新：有 ${before - res.images.length} 张图片已不在磁盘上`);
          else toast('info', '已刷新，没有发现变化');
        }
      }
    } catch (err) {
      if (manual) toast('error', '刷新失败：' + err.message);
    } finally {
      if (manual) setTimeout(() => el['btn-refresh'].classList.remove('is-spinning'), 350);
    }
  }

  function snapshotDiffers(res) {
    if (!res || !res.images) return false;
    if (res.images.length !== state.images.length) return true;
    if ((res.folders || []).length !== state.folders.length) return true;
    for (const im of res.images) {
      const old = state.byIdMap.get(im.id);
      if (!old) return true;
      if (old.mtime !== im.mtime || old.folder !== im.folder || old.filename !== im.filename) return true;
      if ((old.tags || []).join('\u0001') !== (im.tags || []).join('\u0001')) return true;
    }
    return false;
  }

  async function syncFromServer(silent = false) {
    try {
      const res = await api('/api/sync', { method: 'POST', body: {} });
      const changed = snapshotDiffers(res);
      if (changed) { applySnapshot(res); renderEverything(); }
      else if (state.images.length === 0 && res.images.length) { applySnapshot(res); renderEverything(); }
    } catch (err) {
      if (!silent) toast('error', err.message);
    }
  }

  let lastAutoSync = 0;
  async function autoSync() {
    if (document.hidden || state.pendingSaves > 0 || modalStack.length || !state.folders.length) return;
    if (Date.now() - lastAutoSync < 4000) return;
    lastAutoSync = Date.now();
    await syncFromServer(true);
  }

  // ------------------------------------------------------------------ //
  // 导出重命名
  // ------------------------------------------------------------------ //
  function exportTargets() {
    const scope = document.querySelector('input[name="expScope"]:checked').value;
    const multi = state.selected.size > 1;
    let list = scope === 'selected' && multi ? imagesForTarget() : state.images.slice();
    if (el['exp-only-tagged'].checked) list = list.filter((im) => im.tags && im.tags.length);
    return list;
  }

  function updateExportPreview() {
    const multi = state.selected.size > 1;
    el['exp-all-count'].textContent = `${state.images.length} 张`;
    el['exp-sel-count'].textContent = `${state.selected.size} 张`;
    el['exp-scope-sel-card'].classList.toggle('is-disabled', !multi);
    const selectedRadio = document.querySelector('input[name="expScope"]:checked');
    if (!multi && selectedRadio && selectedRadio.value === 'selected') {
      const allRadio = document.querySelector('input[name="expScope"][value="all"]');
      if (allRadio) allRadio.checked = true;
    }
    const prefix = (el['exp-prefix'].value || 'image').replace(/[\\/:*?"<>|\r\n]+/g, '_');
    let start = parseInt(el['exp-start'].value, 10);
    if (!Number.isFinite(start) || start < 0) start = 0;
    const list = exportTargets();
    const ext = list.length ? (list[0].ext || '.png') : '.png';
    el['exp-preview'].textContent = `${prefix}_${pad4(start)}${ext} · ${prefix}_${pad4(start + 1)}${ext} · ${prefix}_${pad4(start + 2)}${ext} · …`;
    const taggedCount = state.images.filter((im) => im.tags && im.tags.length).length;
    el['exp-summary'].textContent = list.length
      ? `将导出 ${list.length} 张图片${el['exp-only-tagged'].checked ? `（图库已打标 ${taggedCount} 张）` : ''}及同名标签`
      : (el['exp-only-tagged'].checked ? '没有已打标的图片可导出' : '没有图片可导出');
    el['btn-exp-start'].disabled = !list.length;
  }

  function openExportModal() {
    if (!state.images.length) { toast('info', '当前没有图片可以导出'); return; }
    closeAllMenus();
    const multi = state.selected.size > 1;
    const radios = document.querySelectorAll('input[name="expScope"]');
    radios.forEach((r) => { r.checked = r.value === (multi ? 'selected' : 'all'); });
    el['exp-prefix'].value = LS.get('expPrefix', 'image') || 'image';
    el['exp-start'].value = String(LS.get('expStart', 1) || 1);
    el['exp-shuffle'].checked = false;
    el['exp-only-tagged'].checked = false;
    el['exp-target'].value = LS.get('expTarget', '') || '';
    updateExportPreview();
    openModal('modal-export');
    requestAnimationFrame(() => el['exp-target'].focus());
  }

  function parseExportStart() {
    let start = parseInt(el['exp-start'].value, 10);
    if (!Number.isFinite(start) || start < 0) start = 0;
    return start;
  }

  async function startExport() {
    const target = el['exp-target'].value.trim();
    if (!target) { toast('info', '请填写或选择导出目标目录'); el['exp-target'].focus(); return; }
    const scope = document.querySelector('input[name="expScope"]:checked').value;
    const ids = scope === 'selected' && state.selected.size > 1 ? [...state.selected] : null;
    const prefix = el['exp-prefix'].value.trim() || 'image';
    const start = parseExportStart();
    const btn = el['btn-exp-start'];
    btn.disabled = true;
    const oldHtml = btn.innerHTML;
    btn.textContent = '正在导出…';
    try {
      const res = await api('/api/files/export', {
        method: 'POST',
        body: {
          ids,
          targetDir: target,
          prefix,
          start,
          shuffle: el['exp-shuffle'].checked,
          onlyTagged: el['exp-only-tagged'].checked,
        },
      });
      LS.set('expPrefix', prefix);
      LS.set('expStart', start);
      LS.set('expTarget', target);
      closeModal('modal-export');
      toast('success', `已导出 ${res.count} 张图片到 ${res.folder}`, { duration: 5200 });
      if (res.errors && res.errors.length) {
        toast('error', `有 ${res.errors.length} 个文件未能导出`, {
          actionText: '查看日志',
          onAction: () => openLogModal('导出日志', res.errors.join('\n')),
        });
      }
    } catch (err) {
      toast('error', '导出失败：' + err.message);
    } finally {
      btn.disabled = false;
      btn.innerHTML = oldHtml;
      updateExportPreview();
    }
  }

  // ------------------------------------------------------------------ //
  // 文件夹选择弹窗
  // ------------------------------------------------------------------ //
  const folderCtx = { mode: 'open', path: '', parent: null, onPick: null };

  async function openFolderModal({ mode = 'open', startPath = null, onPick = null, title = null } = {}) {
    closeAllMenus();
    folderCtx.mode = mode;
    folderCtx.onPick = onPick;
    folderCtx.path = startPath || state.primaryFolder || state.recents[0] || '';
    const pick = mode === 'pick';
    el['folder-modal-title'].textContent = title || (pick ? '选择目录' : '打开图片文件夹');
    el['folder-modal-sub'].textContent = pick
      ? '选择导出目标目录，可在当前目录直接新建文件夹。'
      : '在本机目录中定位图片文件夹；标签写在图片同目录的同名 .txt 中。';
    el['folder-pick'].hidden = !pick;
    el['folder-open'].hidden = pick;
    el['folder-append'].hidden = pick || state.images.length === 0;
    el.folderMask.classList.toggle('is-top', pick);
    el['folder-path-input'].value = folderCtx.path;
    el['folder-current'].textContent = folderCtx.path || '—';
    openModal('modal-folder');
    await loadFolderDir(folderCtx.path || '', true);
  }

  async function loadFolderDir(path, fallbackHome = false) {
    el['folder-list'].innerHTML = '<div class="folder-loading">读取目录…</div>';
    el['folder-empty'].hidden = true;
    try {
      let res;
      try { res = await api('/api/fs/list?path=' + encodeURIComponent(path || '')); }
      catch (err) {
        if (fallbackHome && path) { res = await api('/api/fs/list?path='); }
        else throw err;
      }
      folderCtx.path = res.path;
      folderCtx.parent = res.parent;
      renderFolderDir(res);
    } catch (err) {
      el['folder-list'].innerHTML = `<div class="folder-empty">${esc(err.message)}</div>`;
      toast('error', err.message);
    }
  }

  function renderFolderDir(res) {
    el['folder-path-input'].value = res.path;
    el['folder-current'].textContent = res.path;
    el['folder-current-meta'].textContent = `${res.dirCount} 个子文件夹${folderCtx.mode === 'pick' ? ' · 可选择当前目录' : ''}`;
    el['folder-up'].disabled = !res.parent;

    const same = (a, b) => String(a).toLowerCase() === String(b).toLowerCase();
    const buildSide = (container, items, iconFor) => {
      container.replaceChildren();
      for (const item of items) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'side-item' + (same(item.path, res.path) ? ' is-current' : '');
        btn.title = item.path;
        btn.dataset.path = item.path;
        btn.innerHTML = `<svg class="ic"><use href="#${iconFor(item)}"/></svg><span></span>`;
        btn.querySelector('span').textContent = item.name;
        container.appendChild(btn);
      }
    };
    buildSide(el['folder-quick'], res.quick || [], () => 'i-folder');
    buildSide(el['folder-drives'], (res.drives || []).map((d) => ({ name: `${d.replace(/[\\/]/g, '')} 盘`, path: d })), () => 'i-drive');
    const recents = state.recents.slice(0, 6).map((p) => ({ name: p.split(/[\\/]/).filter(Boolean).pop() || p, path: p }));
    buildSide(el['folder-recents'], recents, () => 'i-clock');
    if (!recents.length) {
      const hint = document.createElement('div');
      hint.className = 'side-hint';
      hint.textContent = '暂无记录';
      el['folder-recents'].appendChild(hint);
    }

    const list = el['folder-list'];
    list.replaceChildren();
    el['folder-empty'].hidden = (res.dirs || []).length > 0;
    if (!res.dirs || !res.dirs.length) return;
    const frag = document.createDocumentFragment();
    for (const d of res.dirs) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'folder-item';
      btn.dataset.path = d.path;
      btn.title = d.path;
      const countClass = d.imageCount > 0 ? 'folder-item-count has' : 'folder-item-count';
      const countText = d.imageCount > 0 ? `${d.imageCount} 张图片` : (d.imageCount === 0 ? '无图片' : '');
      btn.innerHTML = `<svg class="ic"><use href="#i-folder"/></svg><span class="folder-item-name"></span><span class="${countClass}"></span>`;
      btn.querySelector('.folder-item-name').textContent = d.name;
      btn.querySelector('.folder-item-count').textContent = countText;
      frag.appendChild(btn);
    }
    list.appendChild(frag);
  }

  async function doFolderOpen(append) {
    const path = folderCtx.path;
    if (!path) return;
    try {
      const res = await api('/api/folder/open', { method: 'POST', body: { path, append } });
      closeModal('modal-folder');
      if (!append) {
        state.currentId = null;
        state.selected = new Set();
        state.editingTag = null;
        state.search = '';
        state.filter = 'all';
        state.statsSearch = '';
        el['search-input'].value = '';
        el['stats-search'].value = '';
        state.statsAll = false;
      }
      applySnapshot(res);
      renderEverything();
      if (!append) {
        const load = res.images.length;
        if (load) toast('success', `已打开「${res.folders[0].name}」，共 ${load} 张图片（已打标 ${res.summary.tagged} 张）`);
        else toast('info', '这个文件夹里没有支持的图片（png / jpg / jpeg / bmp / gif / webp）');
      } else {
        const added = res.added || 0;
        if (added) toast('success', `已追加 ${added} 张图片到当前列表`);
        else toast('info', '没有新增图片（文件夹为空或与已打开的重复）');
      }
    } catch (err) { toast('error', err.message); }
  }

  async function quickOpenFolder(path) {
    try {
      const res = await api('/api/folder/open', { method: 'POST', body: { path, append: false } });
      state.currentId = null;
      state.selected = new Set();
      state.editingTag = null;
      state.search = '';
      state.filter = 'all';
      el['search-input'].value = '';
      applySnapshot(res);
      renderEverything();
      const load = res.images.length;
      if (load) toast('success', `已打开「${res.folders[0].name}」，共 ${load} 张图片`);
      else toast('info', '这个文件夹里没有支持的图片');
    } catch (err) { toast('error', err.message); }
  }

  async function createFolderInside() {
    const parent = folderCtx.path;
    if (!parent) return;
    const name = await promptDialog({
      title: '新建文件夹',
      label: `在「${parent}」下新建：`,
      placeholder: '文件夹名称',
      confirmText: '创建',
    });
    if (name == null) return;
    const clean = name.trim();
    if (!clean) { toast('info', '文件夹名称不能为空'); return; }
    try {
      const res = await api('/api/fs/mkdir', { method: 'POST', body: { parent, name: clean } });
      toast('success', `已创建文件夹「${clean}」`);
      await loadFolderDir(res.path);
    } catch (err) { toast('error', err.message); }
  }

  /** 拖入文件夹时尽量读出里面的直接子项名，交给服务端在多个同名目录里认出真正那一个 */
  function readEntryChildNames(entry, max = 40, ms = 900) {
    return new Promise((resolve) => {
      let done = false;
      const finish = (list) => { if (!done) { done = true; resolve(list || []); } };
      setTimeout(() => finish([]), ms);
      try {
        if (!entry || !entry.isDirectory || !entry.createReader) return finish([]);
        entry.createReader().readEntries(
          (entries) => finish((entries || []).map((en) => en && en.name).filter(Boolean).slice(0, max)),
          () => finish([]),
        );
      } catch (_) { finish([]); }
    });
  }

  async function resolveDroppedFolder(name, children = []) {
    // 浏览器安全限制：拖拽只给文件夹名，不给绝对路径；用内容指纹 + 服务端反查真实目录
    const hint = (!el['modal-folder'].hidden && folderCtx.path) || state.primaryFolder || '';
    const childArg = children && children.length ? '&children=' + encodeURIComponent(children.join('|')) : '';
    try {
      const res = await api(`/api/fs/resolve?name=${encodeURIComponent(name)}&hint=${encodeURIComponent(hint)}${childArg}`);
      if (res.path) {
        if (res.multiple) {
          toast('info', `找到 ${res.matches} 个同名文件夹，已按内容匹配定位到：${res.path}`, { duration: 5600 });
        }
        openFolderModal({ mode: 'open', startPath: res.path });
        return;
      }
    } catch (_) { /* 未定位到，继续尝试剪贴板 */ }

    // 兜底：用户可能刚在资源管理器里 Ctrl+C 复制过这个文件夹
    try {
      const c = await api('/api/fs/clipboard-folder?name=' + encodeURIComponent(name));
      if (c.path) {
        toast('success', '已从剪贴板定位到拖入的文件夹');
        openFolderModal({ mode: 'open', startPath: c.path });
        return;
      }
    } catch (_) { /* 剪贴板里也没有 */ }

    toast('info', `没能自动定位「${name}」（浏览器拖拽只提供文件夹名）。请在资源管理器里 Ctrl+C 复制该文件夹，回到本页面按 Ctrl+V，或直接粘贴完整路径。`, { duration: 9000 });
    openFolderModal({ mode: 'open', startPath: state.primaryFolder || '' });
  }

  // ------------------------------------------------------------------ //
  // 设置：模型与生成
  // ------------------------------------------------------------------ //
  function renderServiceChips() {
    const box = el['service-chips'];
    box.replaceChildren();
    const services = (state.config && state.config.services) || [];
    services.forEach((svc) => {
      const chip = document.createElement('button');
      chip.type = 'button'; chip.className = 'service-chip';
      chip.textContent = svc.name;
      chip.title = `${svc.base_url}（点击填入 Base URL 与 API Key）`;
      chip.addEventListener('click', () => {
        el['set-base-url'].value = svc.base_url;
        el['set-api-key'].value = svc.api_key || '';
        setConnStatus('info', `已填入「${svc.name}」预设，可按需修改模型名称后测试连接`);
      });
      box.appendChild(chip);
    });
    // 没有“自定义”服务 chip 时追加一个清空按钮
    const clear = document.createElement('button');
    clear.type = 'button'; clear.className = 'service-chip'; clear.textContent = '清空填入';
    clear.addEventListener('click', () => { el['set-base-url'].value = ''; el['set-api-key'].value = ''; setConnStatus('', ''); });
    box.appendChild(clear);
  }

  function setConnStatus(kind, text) {
    el['conn-status'].className = 'conn-status' + (kind ? ' ' + kind : '');
    el['conn-status'].textContent = text || '';
    if (kind === 'loading') el['conn-status'].classList.add('loading');
  }

  function renderModelOptions(models, current) {
    const list = models || (state.fetchedModels.length ? state.fetchedModels : ((state.config && state.config.preset_models) || []));
    const dl = el['models-datalist'];
    dl.replaceChildren();
    for (const m of list) {
      const opt = document.createElement('option');
      opt.value = m;
      dl.appendChild(opt);
    }
    const box = el['model-chips'];
    box.replaceChildren();
    if (!state.fetchedModels.length) return;
    state.fetchedModels.slice(0, 18).forEach((m) => {
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'model-chip' + (m === (current ?? el['set-model'].value.trim()) ? ' is-current' : '');
      chip.textContent = m;
      chip.title = '点击使用这个模型';
      chip.addEventListener('click', () => { el['set-model'].value = m; renderModelOptions(null, m); });
      box.appendChild(chip);
    });
  }

  function renderNamedConfigs() {
    const box = el['named-list'];
    box.replaceChildren();
    const items = (state.config && state.config.named_configs) || [];
    if (!items.length) {
      const empty = document.createElement('div');
      empty.className = 'named-empty';
      empty.textContent = '还没有命名配置。填写好 API 与模型后，可在下方起个名字保存。';
      box.appendChild(empty);
      return;
    }
    items.forEach((cfg) => {
      const row = document.createElement('div');
      row.className = 'named-row';
      row.innerHTML = `
        <div class="named-info"><span class="named-name"></span><span class="named-meta"></span></div>
        <button class="btn quiet compact" type="button" data-act="load">加载</button>
        <button class="icon-btn tiny" type="button" data-act="del" title="删除配置"><svg class="ic"><use href="#i-trash"/></svg></button>`;
      row.querySelector('.named-name').textContent = cfg.name;
      const meta = `${cfg.model_name || '未填模型'} · ${cfg.api_base_url || '未填地址'}`;
      row.querySelector('.named-meta').textContent = meta;
      row.querySelector('.named-meta').title = meta;
      row.querySelector('[data-act="load"]').addEventListener('click', () => {
        el['set-base-url'].value = cfg.api_base_url || '';
        el['set-api-key'].value = cfg.api_key || '';
        el['set-model'].value = cfg.model_name || '';
        el['set-max-tokens'].value = cfg.max_tokens;
        el['set-temperature'].value = cfg.temperature;
        el['set-top-p'].value = cfg.top_p;
        renderModelOptions(null, cfg.model_name);
        setConnStatus('ok', `已加载命名配置「${cfg.name}」，记得点击「保存配置」生效`);
      });
      row.querySelector('[data-act="del"]').addEventListener('click', async () => {
        const ok = await confirmDialog({
          title: '删除命名配置',
          messageHtml: `删除命名配置「<b>${esc(cfg.name)}</b>」？`,
          confirmText: '删除', danger: true,
        });
        if (!ok) return;
        try {
          const res = await api('/api/config/named/' + encodeURIComponent(cfg.name), { method: 'DELETE' });
          state.config.named_configs = res.named_configs;
          renderNamedConfigs();
          toast('success', `已删除配置「${cfg.name}」`);
        } catch (err) { toast('error', err.message); }
      });
      box.appendChild(row);
    });
  }

  function collectSettingsForm() {
    const num = (v, fb) => { const n = Number(v); return Number.isFinite(n) ? n : fb; };
    return {
      api_base_url: el['set-base-url'].value.trim(),
      api_key: el['set-api-key'].value.trim(),
      model_name: el['set-model'].value.trim(),
      max_tokens: Math.round(num(el['set-max-tokens'].value, 16384)),
      temperature: num(el['set-temperature'].value, 0.3),
      top_p: num(el['set-top-p'].value, 0.9),
      max_caption_length: Math.round(num(el['set-max-length'].value, 2000)),
      filter_words: el['set-filter-words'].value,
      prompt: el['set-prompt'].value,
    };
  }

  function fillSettingsForm(cfg) {
    el['set-base-url'].value = cfg.api_base_url || '';
    el['set-api-key'].value = cfg.api_key || '';
    el['set-api-key'].type = 'password';
    el['btn-toggle-key'].innerHTML = '<svg class="ic"><use href="#i-eye"/></svg>';
    el['set-model'].value = cfg.model_name || '';
    el['set-max-tokens'].value = cfg.max_tokens;
    el['set-temperature'].value = cfg.temperature;
    el['set-top-p'].value = cfg.top_p;
    el['set-max-length'].value = cfg.max_caption_length;
    el['set-filter-words'].value = (cfg.filter_words || []).join(', ');
    el['set-prompt'].value = cfg.prompt || '';
    el['settings-path'].textContent = cfg.config_path || 'code/config.ini';
    el['named-name'].value = '';
    el['settings-note'].textContent = '';
  }

  async function openSettings() {
    closeAllMenus();
    try {
      const res = await api('/api/config');
      state.config = res.config;
    } catch (err) { toast('error', err.message); return; }
    state.fetchedModels = [];
    fillSettingsForm(state.config);
    renderServiceChips();
    renderModelOptions();
    renderNamedConfigs();
    setConnStatus('', '');
    openModal('modal-settings');
    requestAnimationFrame(() => el['set-base-url'].focus());
  }

  async function runConnection(mode) {
    const payload = {
      api_base_url: el['set-base-url'].value.trim(),
      api_key: el['set-api-key'].value.trim(),
      model_name: el['set-model'].value.trim(),
    };
    if (!payload.api_base_url) { setConnStatus('err', '请先填写 API Base URL'); return; }
    const btn = mode === 'fetch' ? el['btn-fetch-models'] : el['btn-test-conn'];
    const original = btn.innerHTML;
    btn.disabled = true;
    setConnStatus('loading', mode === 'fetch' ? '正在拉取模型列表…' : '正在测试连接…');
    try {
      const res = await api(mode === 'fetch' ? '/api/models/list' : '/api/config/test', { method: 'POST', body: payload });
      if (res.models && res.models.length) {
        state.fetchedModels = res.models;
        renderModelOptions(res.models, payload.model_name);
      }
      setConnStatus('ok', `${res.message}${res.latencyMs != null ? `（${(res.latencyMs / 1000).toFixed(2)}s）` : ''}`);
    } catch (err) {
      setConnStatus('err', err.message);
      el['model-chips'].replaceChildren();
    } finally {
      btn.disabled = false;
      btn.innerHTML = original;
    }
  }

  async function saveSettings() {
    const data = collectSettingsForm();
    if (!data.api_base_url) { toast('info', '请填写 API Base URL'); el['set-base-url'].focus(); return; }
    if (!data.model_name) { toast('info', '请填写模型名称'); el['set-model'].focus(); return; }
    const btn = el['btn-settings-save'];
    btn.disabled = true;
    try {
      const res = await api('/api/config', { method: 'PUT', body: data });
      state.config = res.config;
      state.aiPromptDraft = state.config.prompt;
      closeModal('modal-settings');
      toast('success', '配置已保存到 code/config.ini');
    } catch (err) { toast('error', '保存失败：' + err.message); }
    finally { btn.disabled = false; }
  }

  async function saveNamedFromForm() {
    const name = el['named-name'].value.trim();
    if (!name) { toast('info', '请先输入配置名称'); el['named-name'].focus(); return; }
    const payload = { ...collectSettingsForm(), name };
    try {
      const res = await api('/api/config/named', { method: 'POST', body: payload });
      state.config.named_configs = res.named_configs;
      renderNamedConfigs();
      el['named-name'].value = '';
      toast('success', `已保存命名配置「${name}」`);
    } catch (err) { toast('error', err.message); }
  }

  // ------------------------------------------------------------------ //
  // AI 生成
  // ------------------------------------------------------------------ //
  function positionAiPop(anchor) {
    const pop = el['ai-pop'];
    if (!anchor) return;
    const r = anchor.getBoundingClientRect();
    const vw = window.innerWidth, vh = window.innerHeight;
    const w = pop.offsetWidth || 430;
    const h = pop.offsetHeight || 300;
    const left = Math.max(12, Math.min(r.right - w, vw - w - 12));
    let top = r.top - h - 10;
    if (top < 12) top = Math.min(vh - h - 12, r.bottom + 10);
    pop.style.left = Math.round(left) + 'px';
    pop.style.top = Math.round(Math.max(12, top)) + 'px';
  }

  function openAiPop(anchor) {
    if (state.aiJob && state.aiJob.running) { toast('info', '已有 AI 生成任务在进行中'); return; }
    const cfg = state.config;
    if (!cfg || !cfg.api_base_url || !cfg.model_name) {
      toast('info', '请先在「模型与生成」里配置 API 与模型');
      openSettings();
      return;
    }
    const ids = targetIds();
    if (!ids.length) { toast('info', '请先选择图片'); return; }
    el['ai-pop-model'].textContent = `模型 · ${cfg.model_name}`;
    el['ai-target-text'].textContent = ids.length > 1 ? `已选 ${ids.length} 张图片` : '当前图片';
    el['ai-prompt'].value = state.aiPromptDraft != null ? state.aiPromptDraft : cfg.prompt;
    el['ai-pop'].style.left = '-9999px';
    el['ai-pop'].style.top = '0px';
    el['ai-pop'].hidden = false;
    positionAiPop(anchor || el['btn-ai']);
    requestAnimationFrame(() => { el['ai-prompt'].focus(); });
  }
  function closeAiPop() { el['ai-pop'].hidden = true; }

  async function startAiJob() {
    const prompt = el['ai-prompt'].value.trim();
    if (!prompt) { toast('info', '提示词不能为空'); el['ai-prompt'].focus(); return; }
    const ids = targetIds();
    if (!ids.length) { toast('info', '请先选择图片'); return; }
    state.aiPromptDraft = prompt;
    closeAiPop();
    try {
      const res = await api('/api/ai/caption/start', { method: 'POST', body: { ids, prompt } });
      state.aiJob = res.job;
      state.aiSeenUpdated = 0;
      startAiPolling();
      updateAiProgressUi();
      toast('info', `已开始 AI 生成：${ids.length} 张图片`);
    } catch (err) { toast('error', err.message); }
  }

  function startAiPolling() {
    if (state.aiPoll) clearInterval(state.aiPoll);
    state.aiPoll = setInterval(pollAi, 700);
    pollAi();
  }
  function stopAiPolling() {
    if (state.aiPoll) clearInterval(state.aiPoll);
    state.aiPoll = null;
  }

  async function pollAi() {
    if (state.aiPolling) return;
    state.aiPolling = true;
    try {
      const res = await api('/api/ai/status');
      const job = res.job;
      if (!job) { stopAiPolling(); return; }
      state.aiJob = job;
      const updated = job.updated || [];
      if (updated.length > state.aiSeenUpdated) {
        // 只合并本轮新完成的图片：job.updated 是全量累计数组，
        // 若整份重新覆盖，之前已完成图片上的用户手动修改（如删除标签）会被旧快照还原。
        const fresh = updated.slice(state.aiSeenUpdated);
        state.aiSeenUpdated = updated.length;
        mergeImages(fresh);
        renderMainViews();
      }
      updateAiProgressUi();
      if (!job.running) {
        stopAiPolling();
        finishAiJob(job);
      }
    } catch (err) {
      console.error('AI 状态轮询失败', err && err.stack ? err.stack : err);
    } finally {
      state.aiPolling = false;
    }
  }

  function updateAiProgressUi() {
    const job = state.aiJob;
    const running = !!(job && job.running);
    el['ai-progress'].hidden = !running;
    el['btn-ai'].classList.toggle('is-running', running);
    el['btn-ai-label'].textContent = running ? 'AI 生成中…' : 'AI 生成提示词';
    el['btn-sel-ai'].classList.toggle('is-running', running);
    el['btn-sel-ai-label'].textContent = running ? '生成中…' : 'AI 生成';
    if (running) {
      const total = job.total || 0;
      const done = Math.min(job.done || 0, total);
      el['ai-progress-text'].textContent = `AI 生成中 · 已完成 ${done} / ${total}${job.currentName ? ` · 正在处理 ${job.currentName}` : ' · 准备中…'}`;
      el['ai-progress-fill'].style.width = (total ? Math.max(3, (job.percent || 0)) : 0) + '%';
      el['ai-progress-log'].hidden = !(job.logs && job.logs.length);
    }
  }

  function finishAiJob(job) {
    updateAiProgressUi();
    const ok = job.ok || 0;
    const failed = job.failed || 0;
    if (job.cancelled) {
      toast('info', `AI 生成已停止：成功 ${ok} 张，失败 ${failed} 张`, {
        actionText: '日志', onAction: () => openLogModal('AI 生成日志', job.logs || []),
      });
    } else if (failed > 0) {
      toast('error', `AI 生成结束：成功 ${ok} 张，失败 ${failed} 张`, {
        duration: 6500, actionText: '查看日志', onAction: () => openLogModal('AI 生成日志', job.logs || []),
      });
    } else {
      toast('success', `AI 生成完成：已为 ${ok} 张图片写入标签`, {
        duration: 4200, actionText: '日志', onAction: () => openLogModal('AI 生成日志', job.logs || []),
      });
    }
  }

  async function cancelAiJob() {
    try {
      const res = await api('/api/ai/caption/cancel', { method: 'POST', body: {} });
      if (res.job) { state.aiJob = res.job; updateAiProgressUi(); }
      toast('info', '已请求停止：当前这张返回后终止');
    } catch (err) { toast('error', err.message); }
  }

  function openLogModal(title, logs) {
    el['log-title'].textContent = title || '日志';
    el['log-content'].textContent = Array.isArray(logs) ? (logs.length ? logs.join('\n') : '暂无日志') : String(logs || '暂无日志');
    openModal('modal-log');
    requestAnimationFrame(() => { const box = el['log-content']; box.scrollTop = box.scrollHeight; });
  }

  // ------------------------------------------------------------------ //
  // 灯箱
  // ------------------------------------------------------------------ //
  function resetLightboxZoom() {
    state.lightbox.scale = 1;
    state.lightbox.tx = 0;
    state.lightbox.ty = 0;
    applyLightboxTransform();
  }
  function applyLightboxTransform() {
    const lb = state.lightbox;
    el['lightbox-img'].style.transform = `translate(${lb.tx}px, ${lb.ty}px) scale(${lb.scale})`;
    el['lightbox-stage'].classList.toggle('is-zoomed', lb.scale > 1.01);
  }
  function openLightbox() {
    const im = currentImage();
    if (!im) return;
    el['lightbox-caption'].textContent = `${im.filename} · ${im.folderName || ''}`;
    el['lightbox-img'].src = `/api/image/${im.id}?v=${encodeURIComponent(im.version || '')}`;
    el['lightbox-img'].alt = im.filename;
    el['lightbox'].hidden = false;
    resetLightboxZoom();
  }
  function closeLightbox() {
    el['lightbox'].hidden = true;
    state.lightbox.dragging = false;
    el['lightbox-stage'].classList.remove('is-dragging');
  }
  function zoomLightbox(nextScale, clientX = null, clientY = null) {
    const lb = state.lightbox;
    const prev = lb.scale;
    const scale = Math.max(1, Math.min(8, nextScale));
    if (scale === 1) { lb.tx = 0; lb.ty = 0; }
    else if (clientX != null && prev > 1) {
      const ratio = scale / prev;
      const ox = clientX - window.innerWidth / 2;
      const oy = clientY - window.innerHeight / 2;
      lb.tx = ox - (ox - lb.tx) * ratio;
      lb.ty = oy - (oy - lb.ty) * ratio;
    }
    lb.scale = scale;
    applyLightboxTransform();
  }

  // ------------------------------------------------------------------ //
  // 菜单 / 主题 / 杂项
  // ------------------------------------------------------------------ //
  function closeAllMenus() {
    el['menu-more'].hidden = true;
    el['menu-batch-presets'].hidden = true;
    if (!el['ai-pop'].hidden) closeAiPop();
  }
  function anyMenuOpen() {
    return !el['menu-more'].hidden || !el['menu-batch-presets'].hidden || !el['ai-pop'].hidden;
  }

  function applyTheme(theme) {
    state.theme = theme;
    document.documentElement.dataset.theme = theme;
    const use = el['theme-icon'];
    if (use) use.setAttribute('href', theme === 'dark' ? '#i-sun' : '#i-moon');
    el['btn-theme'].title = theme === 'dark' ? '切换到浅色主题' : '切换到深色主题';
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', theme === 'dark' ? '#1A1916' : '#F2EFE8');
    LS.set('theme', theme);
  }

  async function copyCurrentTags() {
    const im = currentImage();
    if (!im || !im.tags.length) return;
    const text = im.tags.join(', ');
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) await navigator.clipboard.writeText(text);
      else {
        const ta = document.createElement('textarea');
        ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
        document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove();
      }
      toast('success', `已复制 ${im.tags.length} 个标签到剪贴板`);
    } catch (_) { toast('error', '复制失败，请手动选择文本复制'); }
  }

  async function clearCurrentTags() {
    const im = currentImage();
    if (!im || !im.tags.length) return;
    const ok = await confirmDialog({
      title: '清空标签',
      messageHtml: `清空「<b>${esc(im.name)}</b>」的全部 <b>${im.tags.length} 个标签</b>？`,
      tip: '同名 .txt 标签文件会被删除，图片本身不受影响。',
      confirmText: '清空标签', danger: true,
    });
    if (!ok) return;
    state.editingTag = null;
    setCurrentTags([]);
    toast('success', '已清空当前图片的标签');
  }

  function showConfigPaths() {
    const cfg = state.config || {};
    const html = `
      <div style="line-height:1.9">
        <div><b>配置文件</b><br><code>${esc(cfg.config_path || '')}</code></div>
        <div style="margin-top:8px"><b>预设标签</b><br><code>code/presets.json</code></div>
        <div style="margin-top:8px"><b>上次打开的文件夹</b><br><code>code/workspace_state.json</code></div>
        <div style="margin-top:8px"><b>缩略图缓存</b><br><code>.cache/image_tagger/thumbs/</code></div>
        <div style="margin-top:10px;color:var(--ink-3)">标签文件始终写在图片同目录下的同名 <code>.txt</code> 中。</div>
      </div>`;
    confirmDialog({ title: '配置与数据位置', messageHtml: html, confirmText: '知道了', cancelText: null });
  }

  // 退出程序：确认 → 等保存队列清空 → 通知本地服务退出
  async function requestQuitApp() {
    const job = state.aiJob;
    const running = !!(job && job.running);
    const sel = state.selected.size > 1 ? state.selected.size : 0;
    const notes = [];
    if (running) notes.push('正在进行的 AI 生成任务会被中止');
    if (sel) notes.push(`已选的 ${sel} 张图片会取消选中`);
    const ok = await confirmDialog({
      title: '退出图片打标器',
      messageHtml: '<div>停止本地服务并关闭本程序？</div><div style="margin-top:4px;color:var(--ink-2)">退出后此页面会失效，需要重新启动才能继续打标。</div>',
      tip: notes.length ? `注意：${notes.join('；')}。已修改的标签会先保存。` : '标签在修改时已即时保存，退出不会丢失。',
      confirmText: '退出程序', danger: true,
    });
    if (!ok) return;
    try { await state.saveChain; } catch (_) { /* 保存失败也允许退出，toast 已提示过 */ }
    stopAiPolling();
    try { await api('/api/shutdown', { method: 'POST', body: {} }); } catch (_) { /* 服务可能已先断开 */ }
    closeAllMenus();
    el['shutdown-screen'].hidden = false;
    try { window.close(); } catch (_) { /* 非脚本打开的标签页通常不允许关闭，保留提示页 */ }
  }

  // ------------------------------------------------------------------ //
  // 事件绑定
  // ------------------------------------------------------------------ //
  function bindEvents() {
    // 顶栏
    el['btn-folder'].addEventListener('click', () => openFolderModal({ mode: 'open' }));
    el['btn-refresh'].addEventListener('click', () => refreshFolder(true));
    el['btn-settings'].addEventListener('click', openSettings);
    el['btn-theme'].addEventListener('click', () => applyTheme(state.theme === 'dark' ? 'light' : 'dark'));
    el['btn-quit'].addEventListener('click', requestQuitApp);
    el['btn-more'].addEventListener('click', (e) => {
      e.stopPropagation();
      const menu = el['menu-more'];
      const willOpen = menu.hidden;
      closeAllMenus();
      menu.hidden = !willOpen;
    });
    el['menu-more'].addEventListener('click', async (e) => {
      const item = e.target.closest('.menu-item');
      if (!item) return;
      const action = item.dataset.action;
      closeAllMenus();
      if (action === 'export') openExportModal();
      else if (action === 'shuffle') confirmShuffle();
      else if (action === 'shortcuts') openModal('modal-shortcuts');
      else if (action === 'config-path') showConfigPaths();
    });

    // 图库
    el['btn-density'].addEventListener('click', () => {
      state.compact = !state.compact;
      el['library'].classList.toggle('compact', state.compact);
      LS.set('compact', state.compact);
    });
    el['search-input'].addEventListener('input', debounce(() => {
      state.search = el['search-input'].value;
      renderLibrary();
      renderStage();
      if (!state.byIdMap.has(state.currentId)) return;
      // 保持当前图片，仅更新序号/空态
    }, 80));
    el['search-clear'].addEventListener('click', () => {
      el['search-input'].value = '';
      state.search = '';
      renderLibrary();
      renderStage();
      el['search-input'].focus();
    });
    el['filter-seg'].addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-filter]');
      if (!btn) return;
      state.filter = btn.dataset.filter;
      renderLibrary();
      renderStage();
    });
    el['thumbs-grid'].addEventListener('click', (e) => {
      const card = e.target.closest('.thumb-card');
      if (!card) return;
      const id = Number(card.dataset.id);
      if (e.target.closest('.thumb-check')) { e.stopPropagation(); toggleSelected(id); return; }
      handleCardClick(id, e);
    });

    // 舞台
    el['btn-prev'].addEventListener('click', () => navigate(-1));
    el['btn-next'].addEventListener('click', () => navigate(1));
    el['btn-expand'].addEventListener('click', openLightbox);
    el['stage-canvas'].addEventListener('click', (e) => { if (e.target === el['stage-img']) openLightbox(); });
    el['btn-retry-image'].addEventListener('click', () => {
      const im = currentImage(); if (im) loadStageImage(im, true);
    });
    el['landing-open'].addEventListener('click', () => openFolderModal({ mode: 'open', startPath: state.recents[0] || '' }));
    el['landing-append'].addEventListener('click', () => openFolderModal({ mode: 'open', startPath: state.recents[0] || '' }));

    // dock
    el['btn-copy-tags'].addEventListener('click', copyCurrentTags);
    el['btn-clear-tags'].addEventListener('click', clearCurrentTags);
    el['btn-add-tag'].addEventListener('click', commitTagInput);
    el['tag-input'].addEventListener('input', renderSuggest);
    el['tag-input'].addEventListener('keydown', (e) => {
      if (e.isComposing) return;
      const sug = state.suggest;
      if (e.key === 'ArrowDown') {
        if (el['suggest'].hidden) { renderSuggest(); }
        if (state.suggest.items.length) {
          e.preventDefault();
          state.suggest.idx = (state.suggest.idx + 1) % state.suggest.items.length;
          renderSuggestList();
        }
      } else if (e.key === 'ArrowUp') {
        if (state.suggest.items.length) {
          e.preventDefault();
          state.suggest.idx = (state.suggest.idx - 1 + state.suggest.items.length) % state.suggest.items.length;
          renderSuggestList();
        }
      } else if (e.key === 'Enter') {
        e.preventDefault();
        if (!el['suggest'].hidden && state.suggest.idx >= 0 && state.suggest.items[state.suggest.idx]) {
          applySuggestion(state.suggest.items[state.suggest.idx][0]);
        } else {
          commitTagInput();
        }
      } else if (e.key === 'Escape') {
        e.stopPropagation();
        if (!el['suggest'].hidden) { hideSuggest(); } else { el['tag-input'].blur(); }
      } else if (e.key === 'Tab' && !el['suggest'].hidden && state.suggest.items[state.suggest.idx]) {
        e.preventDefault();
        el['tag-input'].value = state.suggest.items[state.suggest.idx][0];
        renderSuggest();
      }
      void sug;
    });
    el['tag-input'].addEventListener('blur', () => { setTimeout(() => { if (document.activeElement !== el['tag-input']) hideSuggest(); }, 120); });
    el['chips-area'].addEventListener('dragover', (e) => {
      if (state.dragChip === null) return;
      e.preventDefault();
      el['chips-area'].classList.add('is-drop-active');
    });
    el['chips-area'].addEventListener('dragleave', (e) => {
      if (!el['chips-area'].contains(e.relatedTarget)) el['chips-area'].classList.remove('is-drop-active');
    });
    el['chips-area'].addEventListener('drop', (e) => {
      if (state.dragChip === null) return;
      const onChip = e.target.closest && e.target.closest('.chip');
      if (onChip) return; // 交给 chip 自己的 drop 处理
      e.preventDefault();
      const im = currentImage();
      if (!im) return;
      const from = state.dragChip;
      state.dragChip = null;
      el['chips-area'].classList.remove('is-drop-active');
      const tags = im.tags.slice();
      const [moved] = tags.splice(from, 1);
      tags.push(moved);
      if (!tags.every((t, i) => t === im.tags[i])) setCurrentTags(tags);
      else renderDock();
    });

    // AI 弹层
    const toggleAiPop = (anchor) => {
      if (!el['ai-pop'].hidden) { closeAiPop(); return; }
      closeAllMenus();
      openAiPop(anchor);
    };
    el['btn-ai'].addEventListener('click', (e) => { e.stopPropagation(); toggleAiPop(el['btn-ai']); });
    el['btn-sel-ai'].addEventListener('click', (e) => { e.stopPropagation(); toggleAiPop(el['btn-sel-ai']); });
    el['ai-pop'].addEventListener('click', (e) => e.stopPropagation());
    el['ai-restore-prompt'].addEventListener('click', () => {
      el['ai-prompt'].value = (state.config && state.config.prompt) || '';
      el['ai-prompt'].focus();
    });
    el['ai-pop-cancel'].addEventListener('click', closeAiPop);
    el['ai-start'].addEventListener('click', startAiJob);
    el['ai-progress-cancel'].addEventListener('click', cancelAiJob);
    if (el['ai-progress-log']) el['ai-progress-log'].addEventListener('click', () => {
      openLogModal('AI 生成日志', (state.aiJob && state.aiJob.logs) || []);
    });

    // 右侧面板
    document.querySelectorAll('.insp-tab').forEach((tab) => {
      tab.addEventListener('click', () => {
        const name = tab.dataset.tab;
        document.querySelectorAll('.insp-tab').forEach((t) => t.classList.toggle('active', t === tab));
        el['panel-stats'].hidden = name !== 'stats';
        el['panel-presets'].hidden = name !== 'presets';
        state.rightTab = name;
        if (name === 'stats') renderStats(); else renderPresets();
      });
    });
    el['stats-all-toggle'].addEventListener('change', () => {
      state.statsAll = el['stats-all-toggle'].checked;
      renderStats();
    });
    el['stats-search'].addEventListener('input', debounce(() => {
      state.statsSearch = el['stats-search'].value;
      state.statsLimit = 200;
      renderStats();
    }, 80));
    el['stats-list'].addEventListener('click', (e) => {
      const btn = e.target.closest('.stat-act');
      if (!btn) return;
      const row = btn.closest('.stat-row');
      if (!row) return;
      handleStatAction(btn.dataset.act, row.dataset.tag);
    });
    el['pos-toggle'].addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-pos]');
      if (!btn) return;
      state.insertPos = btn.dataset.pos === 'front' ? 'front' : 'end';
      LS.set('insertPos', state.insertPos);
      renderPresets();
    });
    el['btn-preset-add'].addEventListener('click', addPresetFromInput);
    el['preset-input'].addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); addPresetFromInput(); }
    });

    // 多选浮动条
    el['btn-batch-add'].addEventListener('click', async () => {
      const input = el['batch-tag-input'];
      const tags = splitTags(input.value);
      if (!tags.length) { toast('info', '请输入要添加的标签'); input.focus(); return; }
      try {
        const n = await batchAddTags(tags, state.insertPos, [...state.selected]);
        if (n > 0) toast('success', `已为 ${n} 张图片添加标签（${tags.length} 个）`);
        else toast('info', '选中的图片已全部包含这些标签');
        input.value = '';
        input.focus();
      } catch (err) { toast('error', err.message); }
    });
    el['batch-tag-input'].addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); el['btn-batch-add'].click(); }
      else if (e.key === 'Escape') { e.stopPropagation(); el['batch-tag-input'].blur(); }
    });
    el['btn-batch-presets'].addEventListener('click', (e) => {
      e.stopPropagation();
      const menu = el['menu-batch-presets'];
      const willOpen = menu.hidden;
      closeAllMenus();
      if (willOpen) { openBatchPresetMenu(); menu.hidden = false; }
    });
    el['btn-batch-delete'].addEventListener('click', () => requestDelete([...state.selected]));
    el['btn-clear-sel'].addEventListener('click', () => {
      state.selected = new Set(state.currentId != null ? [state.currentId] : []);
      renderMainViews();
    });

    // 模态框：遮罩点击、关闭按钮
    document.querySelectorAll('.modal-mask').forEach((mask) => {
      mask.addEventListener('mousedown', (e) => { if (e.target === mask) dismissModal(mask.id); });
    });
    document.querySelectorAll('[data-close]').forEach((btn) => {
      btn.addEventListener('click', () => dismissModal(btn.dataset.close));
    });
    el['confirm-ok'].addEventListener('click', () => finishConfirm(true));
    el['confirm-cancel'].addEventListener('click', () => finishConfirm(false));
    el['prompt-ok'].addEventListener('click', () => finishPrompt(el['prompt-input'].value));
    el['prompt-cancel'].addEventListener('click', () => finishPrompt(null));
    el['prompt-input'].addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); finishPrompt(el['prompt-input'].value); }
    });

    // 文件夹弹窗
    el['folder-up'].addEventListener('click', () => { if (folderCtx.parent) loadFolderDir(folderCtx.parent); });
    el['folder-go'].addEventListener('click', () => loadFolderDir(el['folder-path-input'].value.trim()));
    el['folder-path-input'].addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); loadFolderDir(el['folder-path-input'].value.trim()); }
    });
    // 在资源管理器 Ctrl+C 复制的文件夹没有文本，浏览器粘贴事件拿不到路径，转由本机服务读剪贴板
    el['folder-path-input'].addEventListener('paste', async (e) => {
      const text = ((e.clipboardData && e.clipboardData.getData('text/plain')) || '').trim();
      if (/^([a-zA-Z]:[\\/]|\\\\|\/|~)/.test(text)) return; // 普通文本路径：走默认粘贴
      e.preventDefault();
      try {
        const res = await api('/api/fs/clipboard-folder');
        if (res.path) {
          el['folder-path-input'].value = res.path;
          toast('success', `已从剪贴板定位：${res.path}`);
          await loadFolderDir(res.path);
        }
      } catch (_) {
        toast('info', '剪贴板里没有文件夹路径：请先在资源管理器里复制文件夹（Ctrl+C）再回来粘贴');
      }
    });
    el['folder-new'].addEventListener('click', createFolderInside);
    const sideClick = (e) => {
      const btn = e.target.closest('.side-item');
      if (btn && btn.dataset.path) loadFolderDir(btn.dataset.path);
    };
    el['folder-quick'].addEventListener('click', sideClick);
    el['folder-drives'].addEventListener('click', sideClick);
    el['folder-recents'].addEventListener('click', sideClick);
    el['folder-list'].addEventListener('click', (e) => {
      const btn = e.target.closest('.folder-item');
      if (btn && btn.dataset.path) loadFolderDir(btn.dataset.path);
    });
    el['folder-open'].addEventListener('click', () => doFolderOpen(false));
    el['folder-append'].addEventListener('click', () => doFolderOpen(true));
    el['folder-cancel'].addEventListener('click', () => dismissModal('modal-folder'));
    el['folder-pick'].addEventListener('click', () => {
      const p = folderCtx.path;
      const cb = folderCtx.onPick;
      closeModal('modal-folder');
      if (cb && p) cb(p);
    });

    // 导出弹窗
    el['exp-scope'].addEventListener('change', updateExportPreview);
    el['exp-prefix'].addEventListener('input', updateExportPreview);
    el['exp-start'].addEventListener('input', updateExportPreview);
    el['exp-only-tagged'].addEventListener('change', updateExportPreview);
    el['btn-exp-browse'].addEventListener('click', () => {
      openFolderModal({
        mode: 'pick',
        title: '选择导出目录',
        startPath: el['exp-target'].value.trim() || state.primaryFolder || state.recents[0] || '',
        onPick: (path) => { el['exp-target'].value = path; updateExportPreview(); },
      });
    });
    el['btn-exp-cancel'].addEventListener('click', () => closeModal('modal-export'));
    el['btn-exp-start'].addEventListener('click', startExport);

    // 设置弹窗
    el['btn-toggle-key'].addEventListener('click', () => {
      const input = el['set-api-key'];
      const show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      el['btn-toggle-key'].innerHTML = `<svg class="ic"><use href="#${show ? 'i-eye-off' : 'i-eye'}"/></svg>`;
    });
    el['btn-fetch-models'].addEventListener('click', () => runConnection('fetch'));
    el['btn-test-conn'].addEventListener('click', () => runConnection('test'));
    el['btn-reset-prompt'].addEventListener('click', () => {
      el['set-prompt'].value = (state.config && state.config.default_prompt) || '';
      el['set-prompt'].focus();
    });
    el['set-model'].addEventListener('input', () => renderModelOptions(null, el['set-model'].value.trim()));
    el['btn-named-save'].addEventListener('click', saveNamedFromForm);
    el['named-name'].addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); saveNamedFromForm(); }
    });
    el['btn-settings-save'].addEventListener('click', saveSettings);
    el['btn-settings-cancel'].addEventListener('click', () => closeModal('modal-settings'));

    el['log-close'].addEventListener('click', () => closeModal('modal-log'));

    // 灯箱
    el['lightbox-close'].addEventListener('click', closeLightbox);
    el['lightbox-zoom-reset'].addEventListener('click', resetLightboxZoom);
    el['lightbox-stage'].addEventListener('wheel', (e) => {
      e.preventDefault();
      const lb = state.lightbox;
      const factor = e.deltaY < 0 ? 1.16 : 1 / 1.16;
      zoomLightbox(lb.scale * factor, e.clientX, e.clientY);
    }, { passive: false });
    el['lightbox-stage'].addEventListener('dblclick', (e) => {
      const lb = state.lightbox;
      if (lb.scale > 1.01) { resetLightboxZoom(); }
      else { zoomLightbox(2, e.clientX, e.clientY); lb.tx = 0; lb.ty = 0; applyLightboxTransform(); }
    });
    const lbStage = el['lightbox-stage'];
    lbStage.addEventListener('pointerdown', (e) => {
      const lb = state.lightbox;
      if (lb.scale <= 1.01 || e.button !== 0) return;
      lb.dragging = true; lb.startX = e.clientX; lb.startY = e.clientY; lb.baseTx = lb.tx; lb.baseTy = lb.ty;
      lbStage.classList.add('is-dragging');
      try { lbStage.setPointerCapture(e.pointerId); } catch (_) { /* ignore */ }
    });
    lbStage.addEventListener('pointermove', (e) => {
      const lb = state.lightbox;
      if (!lb.dragging) return;
      lb.tx = lb.baseTx + (e.clientX - lb.startX);
      lb.ty = lb.baseTy + (e.clientY - lb.startY);
      applyLightboxTransform();
    });
    const endDrag = (e) => {
      const lb = state.lightbox;
      if (!lb.dragging) return;
      lb.dragging = false;
      lbStage.classList.remove('is-dragging');
      try { lbStage.releasePointerCapture(e.pointerId); } catch (_) { /* ignore */ }
    };
    lbStage.addEventListener('pointerup', endDrag);
    lbStage.addEventListener('pointercancel', endDrag);

    // 全局：点击空白关闭菜单 / 弹层
    document.addEventListener('click', (e) => {
      if (!e.target.closest('.menu-wrap') && !e.target.closest('.ai-pop')) {
        el['menu-more'].hidden = true;
        el['menu-batch-presets'].hidden = true;
      }
      if (!el['ai-pop'].hidden && !e.target.closest('.ai-pop') && !e.target.closest('#btn-ai') && !e.target.closest('#btn-sel-ai')) closeAiPop();
      if (!el['suggest'].hidden && !e.target.closest('.tag-input-wrap')) hideSuggest();
    });

    // 拖入文件夹
    let dragDepth = 0;
    window.addEventListener('dragenter', (e) => {
      if (!e.dataTransfer || ![...e.dataTransfer.types].includes('Files')) return;
      dragDepth += 1;
      if (!modalStack.length && el['lightbox'].hidden) el['drop-overlay'].hidden = false;
    });
    window.addEventListener('dragover', (e) => {
      if (e.dataTransfer && [...e.dataTransfer.types].includes('Files')) e.preventDefault();
    });
    window.addEventListener('dragleave', (e) => {
      if (!e.dataTransfer || ![...e.dataTransfer.types].includes('Files')) return;
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) el['drop-overlay'].hidden = true;
    });
    window.addEventListener('drop', (e) => {
      if (!e.dataTransfer || ![...e.dataTransfer.types].includes('Files')) return;
      e.preventDefault();
      dragDepth = 0;
      el['drop-overlay'].hidden = true;
      const items = [...(e.dataTransfer.items || [])];
      const entries = items.map((it) => (it.webkitGetAsEntry ? it.webkitGetAsEntry() : null)).filter(Boolean);
      const dirEntry = entries.find((en) => en.isDirectory);
      if (dirEntry) {
        readEntryChildNames(dirEntry).then((children) => resolveDroppedFolder(dirEntry.name, children));
        return;
      }
      const files = [...(e.dataTransfer.files || [])];
      const dirFile = files.find((f) => !f.type && !/\.[a-z0-9]{2,5}$/i.test(f.name));
      if (dirFile) { resolveDroppedFolder(dirFile.name); return; }
      toast('info', '请拖入一个文件夹，而不是单个文件');
    });

    // 快捷键
    document.addEventListener('keydown', onGlobalKeydown);

    // 窗口重新聚焦时静默同步外部改动
    window.addEventListener('focus', autoSync);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) autoSync(); });
    window.addEventListener('resize', () => { if (!el['ai-pop'].hidden) closeAiPop(); });

    // 离开页面前尽量把未完成的保存发完（同源请求通常已发出）
    window.addEventListener('beforeunload', (e) => {
      if (state.pendingSaves > 0) { e.preventDefault(); e.returnValue = ''; }
    });
  }

  function onGlobalKeydown(e) {
    const activeModal = modalStack.length ? modalStack[modalStack.length - 1] : null;
    const lbOpen = !el['lightbox'].hidden;

    if (e.key === 'Escape') {
      if (lbOpen) { e.preventDefault(); closeLightbox(); return; }
      if (activeModal) { e.preventDefault(); dismissModal(activeModal); return; }
      if (anyMenuOpen()) { closeAllMenus(); return; }
      if (e.target && e.target.closest && e.target.closest('.chip-edit')) return;
      if (state.selected.size > 1) { e.preventDefault(); state.selected = new Set([state.currentId]); renderMainViews(); return; }
      if (document.activeElement && ['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName)) { document.activeElement.blur(); }
      return;
    }

    if (e.key === 'F5') { e.preventDefault(); refreshFolder(true); return; }

    if (lbOpen) {
      if (e.key === 'ArrowLeft') { e.preventDefault(); navigate(-1); openLightbox(); }
      else if (e.key === 'ArrowRight') { e.preventDefault(); navigate(1); openLightbox(); }
      else if (e.key === '+' || e.key === '=') { e.preventDefault(); zoomLightbox(state.lightbox.scale * 1.25); }
      else if (e.key === '-') { e.preventDefault(); zoomLightbox(state.lightbox.scale / 1.25); }
      else if (e.key === '0') { e.preventDefault(); resetLightboxZoom(); }
      return;
    }
    if (activeModal) return;

    const target = document.activeElement;
    const typing = target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable);
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a') {
      if (typing) return;
      e.preventDefault();
      selectAllVisible();
      return;
    }
    if (typing) return;

    if (e.key === 'ArrowLeft') { e.preventDefault(); navigate(-1); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); navigate(1); }
    else if (e.key === '/') { e.preventDefault(); el['search-input'].focus(); el['search-input'].select(); }
    else if (e.key === '?') { e.preventDefault(); openModal('modal-shortcuts'); }
    else if (e.key.toLowerCase() === 't') { e.preventDefault(); if (!el['tag-input'].disabled) el['tag-input'].focus(); }
    else if (e.key === 'Delete') { e.preventDefault(); requestDelete(); }
  }

  // ------------------------------------------------------------------ //
  // 启动
  // ------------------------------------------------------------------ //
  async function init() {
    applyTheme(state.theme);
    el['library'].classList.toggle('compact', state.compact);
    bindEvents();
    try {
      const [stateRes, cfgRes] = await Promise.all([api('/api/state'), api('/api/config')]);
      state.config = cfgRes.config;
      state.aiPromptDraft = state.config.prompt;
      applySnapshot(stateRes);
      renderEverything();
      try {
        const st = await api('/api/ai/status');
        if (st.job && st.job.running) {
          state.aiJob = st.job;
          state.aiSeenUpdated = (st.job.updated || []).length;
          startAiPolling();
          updateAiProgressUi();
        }
      } catch (_) { /* ignore */ }
    } catch (err) {
      toast('error', '初始化失败：' + err.message, { duration: 7000 });
      renderEverything();
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
