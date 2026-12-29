// language: JavaScript, file: public/js/app.js
// runtime: browser (no build), classic deferred script
// target: Link Vault visitor flow — config load, screenshot pick/compress, verify, unlock, render links

(() => {
  'use strict';

  document.documentElement.classList.add('js');

  const $ = (id) => document.getElementById(id);

  const els = {
    scrollBar: $('scrollBar'),
    brandName: $('brandName'),
    subscribeBtn: $('subscribeBtn'),
    chName: $('chName'),
    chHandle: $('chHandle'),
    chLink: $('chLink'),
    shortNotice: $('shortNotice'),
    taskPanel: $('taskPanel'),
    taskThumb: $('taskThumb'),
    taskTitle: $('taskTitle'),
    taskAuthor: $('taskAuthor'),
    taskOpen: $('taskOpen'),
    serverWarn: $('serverWarn'),
    verifyForm: $('verifyForm'),
    dropzone: $('dropzone'),
    fileInput: $('fileInput'),
    dzEmpty: $('dzEmpty'),
    dzPreview: $('dzPreview'),
    previewImg: $('previewImg'),
    fileMeta: $('fileMeta'),
    clearFile: $('clearFile'),
    verifyBtn: $('verifyBtn'),
    verifyStatus: $('verifyStatus'),
    vaultTitle: $('vaultTitle'),
    lockBtn: $('lockBtn'),
    vaultLocked: $('vaultLocked'),
    vaultGrid: $('vaultGrid'),
    vaultEmpty: $('vaultEmpty'),
    year: $('year'),
  };

  const state = {
    config: null,
    file: null,
    previewUrl: null,
    verified: false,
    links: [],
    busy: false,
    // /?s=<slug> — a shared short link sent the visitor here; after verify we go back to /s/<slug>
    pendingShort: (new URLSearchParams(window.location.search).get('s') || '').replace(/[^a-z0-9]/gi, '').toLowerCase(),
    gate: null,
    redirecting: false,
    gateMissing: false,
  };

  const finePointer = window.matchMedia('(hover: hover) and (pointer: fine)').matches;
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  // ------------------------------------------------------------------ helpers

  async function api(path, options) {
    const res = await fetch(path, {
      credentials: 'same-origin',
      ...options,
    });
    let body = null;
    try {
      body = await res.json();
    } catch {
      /* non-JSON response (proxy error page etc.) */
    }
    return { res, body };
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function safeHost(url) {
    try {
      return new URL(url).hostname.replace(/^www\./, '');
    } catch {
      return 'link';
    }
  }

  function prettyBytes(n) {
    if (!Number.isFinite(n)) return '';
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
    return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  }

  // ------------------------------------------------------------------ config

  async function loadConfig() {
    const { res, body } = await api('/api/config');
    if (!res.ok || !body) {
      showServerWarn('Could not load server configuration. Reload the page or try again shortly.');
      return;
    }
    state.config = body;

    if (body.site_name) {
      els.brandName.textContent = body.site_name;
      document.title = `${body.site_name} — unlock links with your subscription`;
      const footerBrand = document.querySelector('.footer-brand');
      if (footerBrand) footerBrand.textContent = body.site_name;
    }

    const channel = body.channel || {};
    const name = channel.name || 'YouTube Channel';
    els.chName.textContent = name;
    els.chHandle.textContent = channel.handle ? channel.handle : '';

    const link = channel.url || 'https://www.youtube.com';
    els.subscribeBtn.href = link;
    els.chLink.href = link;

    if (!body.ai_configured) {
      showServerWarn('The AI verifier is not switched on yet: set GEMINI_API_KEY in the server environment (Google AI Studio key).');
    } else if (!body.secret_configured) {
      showServerWarn('SECRET_KEY is not set on the server — unlock tokens cannot be signed safely yet.');
    }
  }

  function showServerWarn(text) {
    els.serverWarn.textContent = text;
    els.serverWarn.hidden = false;
  }

  // ------------------------------------------------------------------ short-link gate task

  async function loadGate() {
    if (!state.pendingShort) return;
    let res;
    let body = null;
    try {
      ({ res, body } = await api(`/api/gate/${encodeURIComponent(state.pendingShort)}`));
    } catch {
      showShortNotice('Could not reach the server to load this link’s task. Reload the page.');
      return;
    }
    if (res.status === 404 || !body) {
      state.gateMissing = true;
      els.verifyBtn.disabled = true;
      showShortNotice('This link is no longer available — the code may be mistyped or the link was deleted.');
      return;
    }
    if (!res.ok) {
      showShortNotice(body.message || 'Could not load this link’s task right now. Reload the page.');
      return;
    }
    state.gate = body;
    if (body.already_verified) {
      state.redirecting = true;
      window.location.replace(`/s/${encodeURIComponent(state.pendingShort)}`);
      return;
    }
    if (body.video) renderTask(body.video, body.link_title);
    else showShortNotice('🔗 A shared link is waiting — verify your subscription below and it opens automatically.');
  }

  function showShortNotice(text) {
    els.shortNotice.textContent = text;
    els.shortNotice.hidden = false;
  }

  function renderTask(video, linkTitle) {
    els.taskThumb.src = video.thumbnail || '';
    els.taskThumb.alt = video.title ? `Thumbnail of ${video.title}` : 'Video thumbnail';
    els.taskTitle.textContent = video.title || 'Setup video';
    els.taskAuthor.textContent = video.author || (linkTitle ? `Link: ${linkTitle}` : '');
    els.taskOpen.href = video.url || '#';
    els.taskPanel.hidden = false;
    els.shortNotice.hidden = true;
    document.body.classList.add('task-mode');
    els.verifyBtn.innerHTML = 'Verify like + comment &amp; unlock <span aria-hidden="true">→</span>';
    const heading = document.querySelector('#verify .section-title');
    if (heading) heading.textContent = 'Like it. Comment on it. Screenshot it.';
  }

  // ------------------------------------------------------------------ picking a screenshot

  function onPick(file) {
    if (!file) return;
    if (!file.type || !file.type.startsWith('image/')) {
      showStatus('error', 'That file is not an image.', 'Pick a PNG, JPEG or WebP screenshot of your subscription.');
      return;
    }
    if (file.size > 25 * 1024 * 1024) {
      showStatus('error', 'Image too large.', 'Use a screenshot under 25 MB — most phone screenshots are fine.');
      return;
    }

    if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
    state.file = file;
    state.previewUrl = URL.createObjectURL(file);

    els.previewImg.src = state.previewUrl;
    els.fileMeta.textContent = `${file.name || 'screenshot'} · ${prettyBytes(file.size)}`;
    els.dzEmpty.hidden = true;
    els.dzPreview.hidden = false;
    els.dropzone.classList.add('has-file');

    if (els.verifyStatus.dataset.kind === 'error') {
      els.verifyStatus.hidden = true;
    }
  }

  function clearFile() {
    if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
    state.file = null;
    state.previewUrl = null;
    els.fileInput.value = '';
    els.previewImg.removeAttribute('src');
    els.dzEmpty.hidden = false;
    els.dzPreview.hidden = true;
    els.dropzone.classList.remove('has-file');
  }

  // Downscale + re-encode so a 10 MB phone screenshot lands well under Vercel's 4.5 MB body cap
  // while keeping UI text legible for the vision model.
  async function compressForUpload(file) {
    const MAX_DIM = 1400;
    let bitmap;
    try {
      bitmap = await createImageBitmap(file);
    } catch {
      return file; // browser could not decode (rare formats) — let the server sniff the raw bytes
    }
    try {
      const scale = Math.min(1, MAX_DIM / Math.max(bitmap.width, bitmap.height));
      const w = Math.max(1, Math.round(bitmap.width * scale));
      const h = Math.max(1, Math.round(bitmap.height * scale));
      const canvas = document.createElement('canvas');
      canvas.width = w;
      canvas.height = h;
      const ctx = canvas.getContext('2d');
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = 'high';
      ctx.fillStyle = '#ffffff';
      ctx.fillRect(0, 0, w, h);
      ctx.drawImage(bitmap, 0, 0, w, h);
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.9));
      if (!blob) return file;
      return blob.size < file.size ? blob : file;
    } finally {
      if (typeof bitmap.close === 'function') bitmap.close();
    }
  }

  // ------------------------------------------------------------------ verdict UI

  function showStatus(kind, title, text, body) {
    const box = els.verifyStatus;
    box.hidden = false;
    box.dataset.kind = kind;
    box.className = `status ${kind === 'success' ? 'ok' : kind === 'loading' ? 'load' : 'bad'}`;
    box.replaceChildren();

    box.append(el('p', 'status-title', title));
    if (text) box.append(el('p', 'status-text', text));

    if (body && body.checks) {
      box.append(buildChecks(body));
      if (body.evidence) box.append(el('p', 'evidence', `Evidence: ${body.evidence}`));
      if (body.visible_channel) box.append(el('p', 'evidence', `Channel seen in screenshot: ${body.visible_channel}`));
    }
  }

  function buildChecks(body) {
    const c = body.checks || {};
    const list = el('ul', 'checks');
    const rows = [];

    rows.push({ state: c.youtube_ui ? 'yes' : 'no', label: 'Screenshot is from YouTube' });

    if (c.mode === 'task') {
      rows.push({ state: c.video_matched ? 'yes' : 'no', label: `Screenshot shows the video: ${body.video_title || 'target video'}` });
      rows.push({ state: c.liked ? 'yes' : 'no', label: 'Like button is pressed (liked)' });
      rows.push({ state: c.commented ? 'yes' : 'no', label: 'Your comment is posted under the video' });
      if (c.channel_subscribe_state === 'subscribed') {
        rows.push({ state: 'yes', label: 'Channel shows Subscribed' });
      } else if (c.channel_subscribe_state === 'not_subscribed') {
        rows.push({ state: 'no', label: 'Channel is not subscribed — press Subscribe first' });
      } else {
        rows.push({ state: 'skip', label: 'Subscribe button not visible in the screenshot' });
      }
    } else {
      rows.push({ state: c.subscribed ? 'yes' : 'no', label: 'Subscribed state is clearly visible' });
      if (c.require_channel_match) {
        const channelName = state.config?.channel?.name || 'the channel';
        rows.push({ state: c.channel_matched ? 'yes' : 'no', label: `Channel matches ${channelName}` });
      } else {
        rows.push({ state: 'skip', label: 'Channel match check is switched off on the server' });
      }
    }

    const conf = Number(c.confidence ?? body.confidence ?? 0);
    const min = Number(c.min_confidence ?? body.min_confidence ?? 0);
    rows.push({ state: conf >= min ? 'yes' : 'no', label: `AI confidence ${conf}% (needs ${min}% or more)` });

    for (const row of rows) {
      const li = el('li', row.state);
      li.append(el('span', 'ico', row.state === 'yes' ? '✓' : row.state === 'no' ? '✕' : '–'));
      li.append(el('span', '', row.label));
      list.append(li);
    }
    return list;
  }

  // ------------------------------------------------------------------ verify submit

  async function onVerifySubmit(event) {
    event.preventDefault();
    if (state.busy) return;

    if (!state.file) {
      showStatus('error', 'No screenshot selected.', 'Choose the screenshot that shows your subscription first.');
      return;
    }

    state.busy = true;
    els.verifyBtn.disabled = true;
    const originalBtn = els.verifyBtn.innerHTML;
    els.verifyBtn.textContent = 'Inspecting screenshot…';
    showStatus('loading', 'Inspecting your screenshot…', 'Gemini is reading the image — this usually takes a few seconds.');

    try {
      const blob = await compressForUpload(state.file);
      if (blob.size > 4 * 1024 * 1024) {
        showStatus('error', 'Screenshot is still too heavy.', 'Crop the screenshot to the subscription area and try again.');
        return;
      }

      const form = new FormData();
      form.append('screenshot', blob, 'subscription-proof.jpg');
      if (state.pendingShort) form.append('slug', state.pendingShort);

      const { res, body } = await api('/api/verify', { method: 'POST', body: form });

      if (!body) {
        showStatus('error', 'Server error.', `The server answered with status ${res.status}. Try again in a moment.`);
        return;
      }

      if (!res.ok) {
        showStatus('error', errorTitle(body.error), body.message || 'The verification request failed. Try again.');
        return;
      }

      if (body.verified) {
        if (state.pendingShort) {
          showStatus('success', 'Verified — opening your link…', body.reason || 'Subscription confirmed.', body);
          const dest = `/s/${encodeURIComponent(state.pendingShort)}`;
          window.setTimeout(() => window.location.assign(dest), 900);
          return;
        }
        showStatus('success', 'Verified — welcome in.', body.reason || 'Subscription confirmed. Your links are unlocked.', body);
        await unlock(false);
      } else {
        showStatus(
          'error',
          'Not verified yet.',
          body.reason || body.message || 'The AI could not confirm the subscription from this screenshot.',
          body
        );
      }
    } catch {
      showStatus('error', 'Network error.', 'Could not reach the server. Check your connection and try again.');
    } finally {
      state.busy = false;
      els.verifyBtn.disabled = false;
      els.verifyBtn.innerHTML = originalBtn;
    }
  }

  function errorTitle(code) {
    switch (code) {
      case 'rate_limited':
        return 'Slow down a little.';
      case 'ai_not_configured':
      case 'server_not_configured':
      case 'admin_not_configured':
        return 'Server is not fully configured.';
      case 'bad_type':
        return 'Unsupported image type.';
      case 'too_large':
        return 'Screenshot too large.';
      case 'ai_unavailable':
        return 'AI inspector is busy.';
      default:
        return 'Verification failed.';
    }
  }

  // ------------------------------------------------------------------ vault

  function setVaultState(unlocked, linkCount) {
    if (!unlocked) {
      els.vaultLocked.hidden = false;
      els.vaultEmpty.hidden = true;
      els.vaultGrid.hidden = true;
      els.vaultGrid.replaceChildren();
      els.vaultTitle.textContent = 'Locked until verified.';
      els.lockBtn.hidden = true;
      return;
    }
    els.vaultLocked.hidden = true;
    els.lockBtn.hidden = false;
    if (linkCount === 0) {
      els.vaultEmpty.hidden = false;
      els.vaultGrid.hidden = true;
      els.vaultTitle.textContent = 'Unlocked — the vault is empty.';
    } else {
      els.vaultEmpty.hidden = true;
      els.vaultGrid.hidden = false;
      els.vaultTitle.textContent = 'Unlocked — pick your link.';
    }
  }

  async function unlock(silent) {
    const { res, body } = await api('/api/links');
    if (res.status === 401 || !body) {
      if (res.status === 401) setVaultState(false);
      else if (!silent) showStatus('error', 'Could not load links.', 'The vault is temporarily unavailable. Try again shortly.');
      return;
    }
    if (!res.ok || !Array.isArray(body.links)) {
      if (!silent) showStatus('error', 'Could not load links.', body.message || 'The vault is temporarily unavailable. Try again shortly.');
      return;
    }

    state.verified = true;
    state.links = body.links;
    renderLinks(body.links);
    setVaultState(true, body.links.length);
    document.body.classList.add('unlocked');
    window.dispatchEvent(new CustomEvent('vault:unlocked'));

    if (!silent) {
      const vault = $('vault');
      if (vault) vault.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'start' });
    }
  }

  function lockUI() {
    state.verified = false;
    state.links = [];
    document.body.classList.remove('unlocked');
    setVaultState(false);
    window.dispatchEvent(new CustomEvent('vault:locked'));
  }

  function renderLinks(links) {
    els.vaultGrid.replaceChildren();
    links.forEach((link, index) => {
      const card = el('article', 'link-card tilt');
      card.style.animationDelay = `${Math.min(index * 55, 440)}ms`;

      const top = el('div', 'link-card-top');
      top.append(el('span', 'chip', link.tag || 'link'));
      top.append(el('span', 'link-host', link.video_id ? 'task: like + comment' : 'task: subscribed'));

      const title = el('h3', '', link.title || 'Untitled link');
      card.append(top, title);

      if (link.description) card.append(el('p', 'link-desc', link.description));
      if (link.video_title) card.append(el('p', 'link-desc', `Video task: ${link.video_title}`));

      // The destination URL is never sent to visitors before the task passes —
      // this opens the short link, which runs the like + comment gate first.
      const open = el('a', 'link-open', 'Open link');
      open.href = link.short_path || link.short_url || '#';
      card.append(open);

      attachTilt(card);
      els.vaultGrid.append(card);
    });
  }

  async function onLockAgain() {
    try {
      await api('/api/session/clear', { method: 'POST' });
    } catch {
      /* cookie clears server-side only; UI still locks locally */
    }
    lockUI();
    els.verifyStatus.hidden = true;
    window.dispatchEvent(new CustomEvent('vault:locked'));
    const verify = $('verify');
    if (verify) verify.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'start' });
  }

  // ------------------------------------------------------------------ 3D pointer tilt on cards

  function attachTilt(node) {
    if (!finePointer || reduceMotion) return;
    const MAX_DEG = 9;

    node.addEventListener('pointermove', (event) => {
      const rect = node.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const px = (event.clientX - rect.left) / rect.width;
      const py = (event.clientY - rect.top) / rect.height;
      const rx = (0.5 - py) * MAX_DEG;
      const ry = (px - 0.5) * MAX_DEG;
      node.style.transform = `perspective(900px) rotateX(${rx.toFixed(2)}deg) rotateY(${ry.toFixed(2)}deg) translateZ(4px)`;
      node.style.setProperty('--gx', `${(px * 100).toFixed(1)}%`);
      node.style.setProperty('--gy', `${(py * 100).toFixed(1)}%`);
    });

    const reset = () => {
      node.style.transform = '';
    };
    node.addEventListener('pointerleave', reset);
    node.addEventListener('pointercancel', reset);
  }

  // ------------------------------------------------------------------ reveal on scroll + progress bar

  function initReveal() {
    const targets = document.querySelectorAll('.reveal');
    if (!('IntersectionObserver' in window)) {
      targets.forEach((node) => node.classList.add('in'));
      return;
    }
    const io = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            entry.target.classList.add('in');
            io.unobserve(entry.target);
          }
        }
      },
      { threshold: 0.12, rootMargin: '0px 0px -40px 0px' }
    );
    targets.forEach((node) => io.observe(node));
  }

  function initScrollBar() {
    const update = () => {
      const doc = document.documentElement;
      const max = doc.scrollHeight - window.innerHeight;
      const p = max > 0 ? Math.min(1, Math.max(0, window.scrollY / max)) : 0;
      els.scrollBar.style.transform = `scaleX(${p.toFixed(4)})`;
    };
    window.addEventListener('scroll', update, { passive: true });
    window.addEventListener('resize', update);
    update();
  }

  // ------------------------------------------------------------------ wiring

  function bindEvents() {
    els.verifyForm.addEventListener('submit', onVerifySubmit);

    els.fileInput.addEventListener('change', () => {
      const file = els.fileInput.files && els.fileInput.files[0];
      els.fileInput.value = '';
      onPick(file);
    });

    els.clearFile.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      clearFile();
    });

    els.dropzone.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        els.fileInput.click();
      }
    });

    ['dragenter', 'dragover'].forEach((name) => {
      els.dropzone.addEventListener(name, (event) => {
        event.preventDefault();
        els.dropzone.classList.add('dragover');
      });
    });
    ['dragleave', 'drop'].forEach((name) => {
      els.dropzone.addEventListener(name, (event) => {
        event.preventDefault();
        els.dropzone.classList.remove('dragover');
      });
    });
    els.dropzone.addEventListener('drop', (event) => {
      const file = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0];
      if (file) onPick(file);
    });

    // Stop the browser from navigating to a file dropped outside the dropzone.
    ['dragover', 'drop'].forEach((name) => {
      window.addEventListener(name, (event) => event.preventDefault());
    });

    els.lockBtn.addEventListener('click', onLockAgain);

    document.querySelectorAll('.tilt').forEach(attachTilt);
  }

  async function init() {
    if (els.year) els.year.textContent = String(new Date().getFullYear());

    bindEvents();
    initReveal();
    initScrollBar();

    await loadConfig();

    if (state.pendingShort) await loadGate();
    if (state.redirecting) return;

    // Returning visitor with a valid unlock cookie: open the vault quietly.
    try {
      const { res, body } = await api('/api/session');
      if (res.ok && body && body.verified && !state.redirecting) {
        await unlock(true);
      }
    } catch {
      /* offline or first paint — vault stays locked */
    }

    if (state.pendingShort && !state.verified && !state.gateMissing) {
      const verify = $('verify');
      if (verify) verify.scrollIntoView({ behavior: 'auto', block: 'start' });
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }
})();
