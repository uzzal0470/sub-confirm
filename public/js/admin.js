// language: JavaScript, file: public/js/admin.js
// runtime: browser (no build), classic deferred script
// target: Link Vault owner panel — token login, list/add/edit/delete links via /api/admin/links

(() => {
  'use strict';

  document.documentElement.classList.add('js');

  const $ = (id) => document.getElementById(id);

  const els = {
    loginCard: $('loginCard'),
    loginForm: $('loginForm'),
    tokenInput: $('tokenInput'),
    loginBtn: $('loginBtn'),
    loginNote: $('loginNote'),
    panel: $('panel'),
    backendPill: $('backendPill'),
    persistPill: $('persistPill'),
    countLabel: $('countLabel'),
    logoutBtn: $('logoutBtn'),
    formTitle: $('formTitle'),
    linkForm: $('linkForm'),
    titleInput: $('titleInput'),
    tagInput: $('tagInput'),
    urlInput: $('urlInput'),
    videoUrlInput: $('videoUrlInput'),
    descInput: $('descInput'),
    saveBtn: $('saveBtn'),
    cancelEditBtn: $('cancelEditBtn'),
    formNote: $('formNote'),
    linkList: $('linkList'),
    emptyNote: $('emptyNote'),
  };

  const TOKEN_KEY = 'linkvault_admin_token';
  const state = {
    token: sessionStorage.getItem(TOKEN_KEY) || '',
    links: [],
    editingId: null,
    busy: false,
    config: null,
  };

  // ------------------------------------------------------------------ helpers

  function setNote(node, text, kind) {
    node.textContent = text || '';
    node.className = `note${kind ? ` ${kind}` : ''}`;
  }

  async function api(path, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (state.token) headers['X-Admin-Token'] = state.token;
    if (options.body) headers['Content-Type'] = 'application/json';

    const res = await fetch(path, {
      credentials: 'same-origin',
      ...options,
      headers,
    });
    let body = null;
    try {
      body = await res.json();
    } catch {
      /* non-JSON */
    }
    return { res, body };
  }

  function normalizeUrl(value) {
    let url = (value || '').trim();
    if (url && !/^[a-z][a-z0-9+.-]*:\/\//i.test(url)) url = `https://${url}`;
    return url;
  }

  function formatDate(iso) {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch {
      /* permission denied — try the legacy path */
    }
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.append(ta);
      ta.select();
      const ok = document.execCommand('copy');
      ta.remove();
      return ok;
    } catch {
      return false;
    }
  }

  // ------------------------------------------------------------------ login / session

  async function connect(showErrors) {
    if (!state.token) {
      if (showErrors) setNote(els.loginNote, 'Enter the ADMIN_TOKEN from your server environment.', 'bad');
      return false;
    }
    try {
      const { res, body } = await api('/api/admin/links');
      if (res.ok && body && Array.isArray(body.links)) {
        sessionStorage.setItem(TOKEN_KEY, state.token);
        state.links = body.links;
        showPanel(true);
        renderList();
        updateBackendPill(body.backend);
        setNote(els.loginNote, '');
        return true;
      }
      if (res.status === 401) {
        if (showErrors) setNote(els.loginNote, 'Wrong admin token. Check ADMIN_TOKEN in your environment variables.', 'bad');
        sessionStorage.removeItem(TOKEN_KEY);
        return false;
      }
      if (res.status === 503) {
        if (showErrors) setNote(els.loginNote, body?.message || 'Admin is not configured on the server (ADMIN_TOKEN missing).', 'bad');
        return false;
      }
      if (res.status === 429) {
        if (showErrors) setNote(els.loginNote, body?.message || 'Too many attempts. Wait a few minutes.', 'bad');
        return false;
      }
      if (showErrors) setNote(els.loginNote, body?.message || `Server answered with ${res.status}.`, 'bad');
      return false;
    } catch {
      if (showErrors) setNote(els.loginNote, 'Network error — could not reach the server.', 'bad');
      return false;
    }
  }

  function showPanel(on) {
    els.panel.hidden = !on;
    els.loginCard.hidden = on;
  }

  function updateBackendPill(backend) {
    const storage = backend || state.config?.storage || '—';
    els.backendPill.textContent = `storage: ${storage}`;
    if (!state.config) {
      els.persistPill.hidden = true;
      return;
    }
    els.persistPill.hidden = false;
    if (state.config.storage_persistent) {
      els.persistPill.textContent = 'persistent storage';
      els.persistPill.className = 'pill';
    } else {
      els.persistPill.textContent = 'ephemeral — connect Upstash Redis on Vercel';
      els.persistPill.className = 'pill warn';
    }
  }

  async function loadPublicConfig() {
    try {
      const res = await fetch('/api/config', { credentials: 'same-origin' });
      if (res.ok) state.config = await res.json();
    } catch {
      /* cosmetic only */
    }
  }

  // ------------------------------------------------------------------ list rendering

  function renderList() {
    els.linkList.replaceChildren();
    els.countLabel.textContent = `${state.links.length} link${state.links.length === 1 ? '' : 's'}`;
    els.emptyNote.hidden = state.links.length > 0;

    for (const link of state.links) {
      const item = el('li', 'admin-item');
      const main = el('div', 'admin-item-main');

      main.append(el('h3', '', link.title || 'Untitled link'));

      const anchor = el('a', 'url', link.url);
      anchor.href = link.url;
      anchor.target = '_blank';
      anchor.rel = 'noopener noreferrer';
      main.append(anchor);

      // shareable short link — opens the subscription gate, then redirects to the URL
      const shortUrl = link.short_url || `${window.location.origin}${link.short_path || `/s/${link.slug || link.id}`}`;
      const shortRow = el('p', 'short-row');
      shortRow.append(el('span', 'short-label', 'short link'));
      shortRow.append(el('code', 'short-link', shortUrl));
      const copyBtn = el('button', 'copy-btn', 'Copy');
      copyBtn.type = 'button';
      copyBtn.dataset.action = 'copy';
      copyBtn.dataset.url = shortUrl;
      shortRow.append(copyBtn);
      main.append(shortRow);

      // like + comment task video (visitors must complete this before the short link redirects)
      if (link.video_id) {
        const taskRow = el('p', 'meta');
        taskRow.append(document.createTextNode('task: like + comment on '));
        const vlink = el('a', 'url', link.video_title || link.video_url);
        vlink.href = link.video_url;
        vlink.target = '_blank';
        vlink.rel = 'noopener noreferrer';
        taskRow.append(vlink);
        main.append(taskRow);
      } else {
        main.append(el('p', 'meta', 'task: channel subscription only — no setup video set'));
      }

      const metaBits = [];
      if (link.tag) metaBits.push(`#${link.tag}`);
      if (link.added_at) metaBits.push(`added ${formatDate(link.added_at)}`);
      if (metaBits.length) main.append(el('p', 'meta', metaBits.join(' · ')));

      if (link.description) main.append(el('p', 'desc', link.description));

      const actions = el('div', 'admin-item-actions');
      const editBtn = el('button', 'icon-btn', 'Edit');
      editBtn.type = 'button';
      editBtn.dataset.action = 'edit';
      editBtn.dataset.id = link.id;

      const delBtn = el('button', 'icon-btn danger', 'Delete');
      delBtn.type = 'button';
      delBtn.dataset.action = 'delete';
      delBtn.dataset.id = link.id;

      actions.append(editBtn, delBtn);
      item.append(main, actions);
      els.linkList.append(item);
    }
  }

  // ------------------------------------------------------------------ form: add / edit

  function resetForm() {
    state.editingId = null;
    els.linkForm.reset();
    els.formTitle.textContent = 'Add a link';
    els.saveBtn.textContent = 'Save link';
    els.cancelEditBtn.hidden = true;
  }

  function startEdit(id) {
    const link = state.links.find((l) => l.id === id);
    if (!link) return;
    state.editingId = id;
    els.titleInput.value = link.title || '';
    els.tagInput.value = link.tag || '';
    els.urlInput.value = link.url || '';
    els.videoUrlInput.value = link.video_url || '';
    els.descInput.value = link.description || '';
    els.formTitle.textContent = 'Edit link';
    els.saveBtn.textContent = 'Update link';
    els.cancelEditBtn.hidden = false;
    setNote(els.formNote, '');
    els.linkForm.scrollIntoView({ behavior: 'smooth', block: 'center' });
    els.titleInput.focus({ preventScroll: true });
  }

  async function refresh() {
    const { res, body } = await api('/api/admin/links');
    if (res.ok && body && Array.isArray(body.links)) {
      state.links = body.links;
      renderList();
      updateBackendPill(body.backend);
      return true;
    }
    if (res.status === 401) {
      sessionStorage.removeItem(TOKEN_KEY);
      showPanel(false);
      setNote(els.loginNote, 'Session token was rejected. Connect again.', 'bad');
    }
    return false;
  }

  async function onFormSubmit(event) {
    event.preventDefault();
    if (state.busy) return;

    const payload = {
      title: els.titleInput.value.trim(),
      url: normalizeUrl(els.urlInput.value),
      video_url: normalizeUrl(els.videoUrlInput.value),
      description: els.descInput.value.trim(),
      tag: els.tagInput.value.trim(),
    };

    if (!payload.title) {
      setNote(els.formNote, 'Title is required.', 'bad');
      els.titleInput.focus();
      return;
    }
    if (!/^https?:\/\/[^\s]+$/i.test(payload.url)) {
      setNote(els.formNote, 'URL must look like https://example.com/…', 'bad');
      els.urlInput.focus();
      return;
    }
    if (!payload.video_url) {
      setNote(els.formNote, 'Setup video URL is required — visitors must like and comment on it.', 'bad');
      els.videoUrlInput.focus();
      return;
    }
    if (!/(youtube\.com\/(watch|shorts|live|embed)|youtu\.be\/)/i.test(payload.video_url)) {
      setNote(els.formNote, 'Setup video URL must be a YouTube video link (youtube.com/watch?v=…, youtu.be/…, shorts).', 'bad');
      els.videoUrlInput.focus();
      return;
    }

    state.busy = true;
    els.saveBtn.disabled = true;
    const editing = state.editingId;
    els.saveBtn.textContent = editing ? 'Updating…' : 'Saving…';

    try {
      const { res, body } = editing
        ? await api(`/api/admin/links/${encodeURIComponent(editing)}`, { method: 'PUT', body: JSON.stringify(payload) })
        : await api('/api/admin/links', { method: 'POST', body: JSON.stringify(payload) });

      if (!res.ok) {
        setNote(els.formNote, body?.message || `Request failed (${res.status}).`, 'bad');
        return;
      }
      const shortUrl = !editing && body?.link?.short_url ? body.link.short_url : '';
      setNote(
        els.formNote,
        editing
          ? 'Link updated.'
          : shortUrl
            ? `Link added — short link: ${shortUrl}`
            : 'Link added — visitors will see it after verification.',
        'ok'
      );
      resetForm();
      await refresh();
    } catch {
      setNote(els.formNote, 'Network error — could not save.', 'bad');
    } finally {
      state.busy = false;
      els.saveBtn.disabled = false;
      // resetForm() clears editingId on success; a failed update stays in edit mode.
      els.saveBtn.textContent = state.editingId ? 'Update link' : 'Save link';
    }
  }

  async function onListClick(event) {
    const button = event.target.closest('button[data-action]');
    if (!button) return;
    const id = button.dataset.id;

    if (button.dataset.action === 'copy') {
      const url = button.dataset.url || '';
      const ok = await copyText(url);
      const old = button.textContent;
      button.textContent = ok ? 'Copied ✓' : 'Copy failed';
      if (!ok) setNote(els.formNote, `Copy blocked — select the short link manually: ${url}`, 'bad');
      window.setTimeout(() => {
        button.textContent = old;
      }, 1400);
      return;
    }

    if (button.dataset.action === 'edit') {
      startEdit(id);
      return;
    }

    if (button.dataset.action === 'delete') {
      const link = state.links.find((l) => l.id === id);
      const label = link ? `"${link.title}"` : 'this link';
      if (!window.confirm(`Delete ${label}? This cannot be undone.`)) return;
      button.disabled = true;
      try {
        const { res, body } = await api(`/api/admin/links/${encodeURIComponent(id)}`, { method: 'DELETE' });
        if (!res.ok) {
          setNote(els.formNote, body?.message || `Delete failed (${res.status}).`, 'bad');
          return;
        }
        if (state.editingId === id) resetForm();
        setNote(els.formNote, 'Link deleted.', 'ok');
        await refresh();
      } catch {
        setNote(els.formNote, 'Network error — could not delete.', 'bad');
      } finally {
        button.disabled = false;
      }
    }
  }

  // ------------------------------------------------------------------ wiring

  function bind() {
    els.loginForm.addEventListener('submit', async (event) => {
      event.preventDefault();
      els.loginBtn.disabled = true;
      els.loginBtn.textContent = 'Checking…';
      state.token = els.tokenInput.value.trim();
      try {
        await connect(true);
      } finally {
        els.loginBtn.disabled = false;
        els.loginBtn.textContent = 'Connect';
      }
    });

    els.logoutBtn.addEventListener('click', () => {
      state.token = '';
      state.links = [];
      sessionStorage.removeItem(TOKEN_KEY);
      els.tokenInput.value = '';
      resetForm();
      showPanel(false);
      setNote(els.loginNote, 'Disconnected.', '');
    });

    els.linkForm.addEventListener('submit', onFormSubmit);
    els.cancelEditBtn.addEventListener('click', () => {
      resetForm();
      setNote(els.formNote, '');
    });
    els.linkList.addEventListener('click', onListClick);
  }

  async function init() {
    bind();
    await loadPublicConfig();
    if (state.token) {
      const ok = await connect(false);
      if (!ok) {
        showPanel(false);
        setNote(els.loginNote, 'Saved token did not work — enter it again.', 'bad');
      }
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }
})();
