/* Download Any Content: import an extension file or paste links, pick where it goes, watch it download. */
import { esc } from '../../shared/html.js';

const $ = (sel, root = document) => root.querySelector(sel);
const API = '/api/download';

const state = {
  mode: localStorage.getItem('dlMode') === 'links' ? 'links' : 'file', // reels file or pasted links
  batch: null, // the imported batch being set up
  locations: [],
  pickedPath: '', // a folder chosen with "Choose folder…" that isn't saved yet
  batches: [],
  open: new Set(), // batch ids whose videos are shown
  items: {}, // batch id -> videos
  status: null,
};

async function api(path, opts = {}) {
  const res = await fetch(API + path, opts);
  let data = null;
  try { data = await res.json(); } catch { /* empty body */ }
  if (!res.ok) throw new Error((data && typeof data.detail === 'string' && data.detail) || `${res.status} ${res.statusText}`);
  return data;
}
const send = (path, method, body) => api(path, {
  method, headers: { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body),
});

function toast(text) {
  const t = $('#toast');
  t.textContent = text;
  t.classList.add('show');
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.remove('show'), 3500);
}

function confirmBox(title, text, yes) {
  return new Promise((resolve) => {
    const dlg = $('#ask');
    $('#ask-title').textContent = title;
    $('#ask-text').textContent = text;
    $('#ask-yes').textContent = yes;
    const done = (v) => { dlg.onclose = null; if (dlg.open) dlg.close(); resolve(v); };
    $('#ask-yes').onclick = () => done(true);
    $('#ask-no').onclick = () => done(false);
    dlg.onclose = () => done(false);
    dlg.showModal();
  });
}

const num = (n) => Number(n || 0).toLocaleString();
const plural = (n, w) => `${num(n)} ${w}${n === 1 ? '' : 's'}`;
const mb = (b) => (b == null ? '' : b >= 1e9 ? `${(b / 1e9).toFixed(2)} GB` : `${(b / 1e6).toFixed(1)} MB`);
const when = (t) => (t ? new Date(t * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '');
const baseName = (p) => (p || '').split('/').filter(Boolean).pop() || p;
const SITES = {
  facebook: { name: 'Facebook', unit: 'reel', who: 'Page' },
  instagram: { name: 'Instagram', unit: 'reel', who: '@' },
  tiktok: { name: 'TikTok', unit: 'video', who: '@' },
  youtube: { name: 'YouTube', unit: 'video', who: '' },
  pinterest: { name: 'Pinterest', unit: 'pin', who: '' },
};
const site = (b) => SITES[b.platform] || { name: b.platform || '', unit: 'video', who: '' };
const vids = (b, n) => plural(n, site(b).unit);

/* ---------- import ---------- */
async function importFile(file) {
  if (!file) return;
  if (!/\.json$/i.test(file.name)) { toast('Choose the .json file from the Facebook, Instagram, TikTok or Pinterest Chrome extension'); return; }
  const fd = new FormData();
  fd.append('file', file);
  try {
    const b = await api('/import', { method: 'POST', body: fd });
    await openSetup(b);
    loadHistory();
  } catch (err) {
    toast(err.message);
  }
}

function setMode(mode) {
  state.mode = mode;
  localStorage.setItem('dlMode', mode);
  document.querySelectorAll('#modes .mode').forEach((b) => {
    const on = b.dataset.mode === mode;
    b.classList.toggle('on', on);
    b.setAttribute('aria-selected', String(on));
  });
  if (state.batch) return; // the setup form stays until it's done or cancelled
  $('#drop').hidden = mode !== 'file';
  $('#cookie-hint').hidden = mode !== 'file';
  $('#links').hidden = mode !== 'links';
  if (mode === 'links') $('#links-text').focus();
}

async function importLinks(e) {
  e.preventDefault();
  const urls = $('#links-text').value.split(/\s+/).map((u) => u.trim()).filter(Boolean);
  if (!urls.length) { toast('Paste a Facebook, Instagram, TikTok, YouTube or Pinterest link first'); return; }
  const btn = $('#links-go');
  btn.disabled = true;
  btn.textContent = urls.some((u) => !/\/(reel|videos|video|v)\/\d|[?&]v=\d|instagram\.com\/(?:[\w.]+\/)?(reels?|p|tv)\/[\w-]|youtube\.com\/(watch|shorts)|youtu\.be\/|\/pin\/[^/]*\d/.test(u) || /\/share\//.test(u)) ? 'Opening links…' : 'Continue';
  try {
    const b = await send('/links', 'POST', { urls });
    if (b.rejected && b.rejected.length) {
      toast(`${plural(b.rejected.length, 'link')} left out: ${b.rejected[0].why}`);
    }
    $('#links-text').value = '';
    await openSetup(b);
    loadHistory();
  } catch (err) {
    toast(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = 'Continue';
  }
}

async function openSetup(b) {
  state.batch = b;
  state.pickedPath = '';
  await loadLocations();
  const name = b.source_name || b.slug;
  const s = site(b);
  $('#src-avatar').textContent = (name || '?').trim().charAt(0).toUpperCase();
  $('#src-avatar').dataset.site = b.platform || '';
  $('#src-name').textContent = name;
  $('#src-meta').textContent = b.slug === 'links'
    ? [s.name, b.file_name].join(' · ')
    : [s.name, b.followers, s.who === '@' ? `@${b.slug}` : `${s.who} ${b.slug}`, b.file_name].filter(Boolean).join(' · ');
  const c = b.counts;
  const saved = b.already_saved || 0;
  const fresh = c.total - saved;
  $('#src-counts').innerHTML = `<span class="count">${vids(b, c.total)}</span>`
    + (saved ? `<span class="count ok">${num(saved)} already saved</span>` : '')
    + `<span class="count new">${num(fresh)} to download</span>`;
  $('#folder-name').value = b.folder_alias || b.slug;
  // last location used for this page, else the most recent one that is connected
  const recent = state.locations.find((l) => l.available) || state.locations[0];
  const remembered = b.source_location || (recent && recent.path) || '';
  fillLocations(remembered);
  $('#setup-start').textContent = fresh ? `Download ${vids(b, fresh)}` : 'Mark as saved';
  setMsg('');
  $('#setup').hidden = false;
  $('#drop').hidden = true;
  $('#links').hidden = true;
  $('#modes').hidden = true;
  $('#cookie-hint').hidden = true;
  updateDest();
  $('#folder-name').focus();
}

function closeSetup() {
  state.batch = null;
  $('#setup').hidden = true;
  $('#modes').hidden = false;
  setMode(state.mode);
}

function setMsg(text) {
  const m = $('#setup-msg');
  m.textContent = text;
  m.hidden = !text;
}

function fillLocations(selected) {
  const sel = $('#loc-select');
  const opts = state.locations.map((l) => ({ path: l.path, text: `${l.label ? `${l.label} — ` : ''}${l.path}${l.available ? '' : ' (not connected)'}` }));
  if (state.pickedPath && !opts.some((o) => o.path === state.pickedPath)) opts.unshift({ path: state.pickedPath, text: state.pickedPath });
  if (selected && !opts.some((o) => o.path === selected)) opts.unshift({ path: selected, text: selected });
  sel.innerHTML = opts.length
    ? opts.map((o) => `<option value="${esc(o.path)}">${esc(o.text)}</option>`).join('')
    : '<option value="">No location yet: choose a folder</option>';
  if (selected) sel.value = selected;
  syncLabel();
}

function syncLabel() {
  const loc = state.locations.find((l) => l.path === $('#loc-select').value);
  $('#loc-label').value = loc ? loc.label || '' : '';
}

function updateDest() {
  const loc = $('#loc-select').value;
  const name = $('#folder-name').value.trim();
  $('#dest-path').textContent = loc && name ? `${loc.replace(/\/$/, '')}/${name}` : '—';
}

async function startBatch(e) {
  e.preventDefault();
  const location = $('#loc-select').value;
  const folderName = $('#folder-name').value.trim();
  if (!location) { setMsg('Choose a folder to save into first.'); return; }
  if (!folderName) { setMsg('Give the folder a name.'); return; }
  const btn = $('#setup-start');
  btn.disabled = true;
  try {
    const r = await send(`/batches/${state.batch.id}/start`, 'POST', {
      location, folder_name: folderName, location_label: $('#loc-label').value.trim(),
    });
    toast(r.queued ? `${vids(state.batch, r.queued)} added to the queue${r.skipped ? ` · ${num(r.skipped)} already saved` : ''}`
      : `Nothing new to download · ${num(r.skipped)} already saved`);
    state.open.add(state.batch.id);
    closeSetup();
    await Promise.all([loadHistory(), loadLocations(), poll()]);
  } catch (err) {
    setMsg(err.message);
  } finally {
    btn.disabled = false;
  }
}

/* ---------- folder picker ---------- */
const picker = { path: '' };

async function browse(path) {
  try {
    const d = await api(`/browse?path=${encodeURIComponent(path || '')}`);
    picker.path = d.path;
    picker.parent = d.parent;
    $('#pk-path').value = d.path;
    $('#pk-up').disabled = !d.path;
    $('#pk-choose').disabled = !d.path;
    $('#pk-list').innerHTML = d.dirs.length
      ? d.dirs.map((x) => `<button type="button" class="pk-item ${x.kind}" data-path="${esc(x.path)}">
          <span class="pk-ic" aria-hidden="true">${x.kind === 'drive' ? '⛁' : x.kind === 'home' ? '⌂' : '▸'}</span>${esc(x.name)}</button>`).join('')
      : '<p class="muted pk-empty">No folders in here. Choose this folder, and the download folder will be made inside it.</p>';
  } catch (err) {
    toast(err.message);
  }
}

function openPicker() {
  const start = $('#loc-select').value;
  $('#picker').showModal();
  browse(start || '');
}

/* ---------- now downloading ---------- */
async function poll() {
  try {
    state.status = await api('/status');
  } catch {
    return;
  }
  const s = state.status;
  const box = $('#now');
  const busy = s.queued + s.downloading > 0;
  box.hidden = !busy && !s.paused;
  if (box.hidden) return;
  const cur = s.current;
  $('#now-spin').hidden = s.paused || !cur;
  if (s.paused) {
    $('#now-title').textContent = 'Paused';
    $('#now-sub').textContent = s.pause_reason || `${plural(s.queued, 'video')} waiting`;
  } else if (cur) {
    $('#now-title').textContent = `${cur.stage}: [${cur.media_id}]`;
    const size = cur.total ? `${mb(cur.bytes)} of ${mb(cur.total)}` : cur.bytes ? mb(cur.bytes) : '';
    $('#now-sub').textContent = [size, s.queued ? `${num(s.queued)} more waiting` : 'Last one'].filter(Boolean).join(' · ');
  } else {
    $('#now-title').textContent = 'Starting the next video…';
    $('#now-sub').textContent = `${plural(s.queued, 'video')} waiting`;
  }
  const pct = cur && cur.total ? Math.round((cur.bytes / cur.total) * 100) : 0;
  $('#now-bar').style.width = `${pct}%`;
  $('#now-bar').parentElement.hidden = s.paused || !cur;
  const t = $('#now-toggle');
  t.textContent = s.paused ? 'Resume' : 'Pause';
  t.dataset.act = s.paused ? 'resume' : 'pause';
}

/* ---------- history ---------- */
const STATUS_LABEL = {
  new: 'Not started', queued: 'Waiting', downloading: 'Downloading', done: 'Saved', skipped: 'Already saved',
  failed: 'Failed', cancelled: 'Stopped',
};

function batchState(b) {
  const c = b.counts;
  if (!b.started_at) return { text: 'Not started', cls: 'idle' };
  if (c.queued || c.downloading) return { text: 'Downloading', cls: 'busy' };
  if (c.failed) return { text: `${num(c.failed)} failed`, cls: 'bad' };
  if (c.cancelled) return { text: 'Stopped', cls: 'idle' };
  return { text: 'Finished', cls: 'ok' };
}

function batchHTML(b) {
  const c = b.counts;
  const st = batchState(b);
  const finished = c.done + c.skipped;
  const pct = c.total ? Math.round((finished / c.total) * 100) : 0;
  const title = b.folder_alias || b.source_name || b.slug;
  const open = state.open.has(b.id);
  const chips = [
    c.done && `<span class="count ok">${num(c.done)} saved</span>`,
    c.skipped && `<span class="count">${num(c.skipped)} already saved</span>`,
    (c.queued + c.downloading) && `<span class="count new">${num(c.queued + c.downloading)} waiting</span>`,
    c.failed && `<span class="count bad">${num(c.failed)} failed</span>`,
    c.cancelled && `<span class="count">${num(c.cancelled)} stopped</span>`,
  ].filter(Boolean).join('');
  const acts = [
    !b.started_at && `<button class="btn small primary" data-act="setup">Choose folder & start</button>`,
    b.folder && `<button class="btn small" data-act="reveal">Show in Finder</button>`,
    c.failed && `<button class="btn small" data-act="retry">Retry failed</button>`,
    c.queued && `<button class="btn small" data-act="cancel">Stop</button>`,
    `<button class="btn small ghost" data-act="delete" title="Remove from this list (files stay)">Remove</button>`,
  ].filter(Boolean).join('');
  return `<article class="batch${open ? ' open' : ''}" data-id="${b.id}">
    <div class="batch-main">
      <button class="batch-toggle" data-act="toggle" aria-expanded="${open}" aria-label="Show what's in this list">▸</button>
      <div class="batch-info">
        <div class="batch-title"><b>${esc(title)}</b><span class="state ${st.cls}">${esc(st.text)}</span></div>
        <small class="muted">${esc([site(b).name, b.source_name].filter(Boolean).join(' · '))} · ${vids(b, c.total)} · ${esc(when(b.created_at))}</small>
        ${b.folder ? `<code class="batch-path" title="${esc(b.folder)}">${esc(b.folder)}</code>` : ''}
      </div>
      <div class="batch-acts">${acts}</div>
    </div>
    ${b.started_at ? `<div class="bar small"><span style="width:${pct}%"></span></div>` : ''}
    <div class="chips">${chips}</div>
    ${open ? `<div class="items">${itemsHTML(b.id)}</div>` : ''}
  </article>`;
}

function itemsHTML(batchId) {
  const items = state.items[batchId];
  if (!items) return '<p class="muted">Loading…</p>';
  const b = state.batches.find((x) => x.id === batchId) || {};
  const unit = site(b).unit;
  return `<table><thead><tr><th>${unit[0].toUpperCase()}${unit.slice(1)}</th><th>Views</th><th>Status</th><th>Size</th><th></th></tr></thead><tbody>
    ${items.map((it) => `<tr class="${it.status}">
      <td><a href="${esc(it.page_url)}" target="_blank" rel="noopener noreferrer">${esc(it.media_id)}</a></td>
      <td>${esc(it.views || '')}</td>
      <td><span class="st ${it.status}">${esc(STATUS_LABEL[it.status] || it.status)}</span>${it.quality ? ` <small class="muted">${esc(it.quality)}</small>` : ''}</td>
      <td>${esc(mb(it.file_size))}</td>
      <td class="why">${esc(it.error || (it.note && it.status === 'skipped' ? `${it.note}: ${baseName(it.file_path)}` : '') || '')}</td>
    </tr>`).join('')}</tbody></table>`;
}

async function loadHistory() {
  try {
    const { batches } = await api('/batches');
    state.batches = batches;
    await Promise.all([...state.open].map(async (id) => {
      if (!batches.some((b) => b.id === id)) { state.open.delete(id); return; }
      state.items[id] = (await api(`/batches/${id}`)).items;
    }));
  } catch (err) {
    toast(err.message);
    return;
  }
  const box = $('#history');
  $('#hist-sub').textContent = state.batches.length ? plural(state.batches.length, 'list') : '';
  box.innerHTML = state.batches.length
    ? state.batches.map(batchHTML).join('')
    : '<p class="muted empty">Nothing downloaded yet. Drop an extension file or paste links above to start.</p>';
}

async function onBatchAction(btn) {
  const el = btn.closest('[data-id]');
  const id = Number(el.dataset.id);
  const b = state.batches.find((x) => x.id === id);
  try {
    switch (btn.dataset.act) {
      case 'toggle':
        if (state.open.has(id)) state.open.delete(id); else state.open.add(id);
        await loadHistory();
        break;
      case 'setup':
        await openSetup(await api(`/batches/${id}`));
        window.scrollTo({ top: 0, behavior: 'smooth' });
        break;
      case 'reveal': await send(`/batches/${id}/reveal`, 'POST'); break;
      case 'retry': toast(`Retrying ${plural((await send(`/batches/${id}/retry`, 'POST')).queued, 'video')}`); break;
      case 'cancel': toast(`${plural((await send(`/batches/${id}/cancel`, 'POST')).cancelled, 'video')} stopped`); break;
      case 'delete':
        if (!(await confirmBox('Remove from the list?', `“${b.folder_alias || b.source_name || b.slug}” leaves this list and its records are forgotten. Downloaded files stay in their folder.`, 'Remove'))) return;
        await send(`/batches/${id}`, 'DELETE');
        state.open.delete(id);
        if (state.batch && state.batch.id === id) closeSetup();
        break;
      default: return;
    }
  } catch (err) {
    toast(err.message);
  }
  await Promise.all([loadHistory(), poll()]);
}

/* ---------- saved locations ---------- */
async function loadLocations() {
  try {
    state.locations = (await api('/locations')).locations;
  } catch {
    return;
  }
  $('#locs-sub').textContent = state.locations.length ? plural(state.locations.length, 'location') : '';
  $('#locs').innerHTML = state.locations.length
    ? state.locations.map((l) => `<div class="loc" data-loc="${l.id}">
        <input type="text" value="${esc(l.label || '')}" placeholder="Name this location" maxlength="80" aria-label="Location name">
        <code title="${esc(l.path)}">${esc(l.path)}</code>
        ${l.available ? '' : '<span class="count bad">Not connected</span>'}
        <button class="btn small ghost" data-act="forget">Forget</button>
      </div>`).join('')
    : '<p class="muted empty">Folders you download into show up here, so you can pick them again quickly.</p>';
}

/* ---------- wire up ---------- */
function init() {
  const drop = $('#drop');
  const input = $('#file');
  drop.addEventListener('click', (e) => { if (e.target === input) return; e.preventDefault(); input.click(); });
  drop.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); input.click(); } });
  input.addEventListener('change', () => { importFile(input.files[0]); input.value = ''; });
  ['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add('over'); }));
  ['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove('over'); }));
  drop.addEventListener('drop', (e) => importFile(e.dataTransfer.files[0]));
  window.addEventListener('dragover', (e) => e.preventDefault());
  window.addEventListener('drop', (e) => e.preventDefault()); // don't open a dropped file outside the box

  $('#modes').addEventListener('click', (e) => { const b = e.target.closest('[data-mode]'); if (b) setMode(b.dataset.mode); });
  $('#links').addEventListener('submit', importLinks);
  $('#links-text').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); $('#links').requestSubmit(); }
  });
  $('#setup').addEventListener('submit', startBatch);
  $('#setup-cancel').addEventListener('click', closeSetup);
  $('#loc-select').addEventListener('change', () => { syncLabel(); updateDest(); });
  $('#folder-name').addEventListener('input', updateDest);
  $('#loc-browse').addEventListener('click', openPicker);

  $('#pk-list').addEventListener('click', (e) => { const b = e.target.closest('[data-path]'); if (b) browse(b.dataset.path); });
  $('#pk-up').addEventListener('click', () => browse(picker.parent || ''));
  $('#pk-places').addEventListener('click', () => browse(''));
  $('#pk-path').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); browse(e.target.value.trim()); } });
  $('#pk-cancel').addEventListener('click', () => $('#picker').close());
  $('#pk-choose').addEventListener('click', () => {
    state.pickedPath = picker.path;
    $('#picker').close();
    fillLocations(picker.path);
    updateDest();
  });

  $('#now-toggle').addEventListener('click', async (e) => {
    await send(`/${e.currentTarget.dataset.act}`, 'POST');
    poll();
  });
  $('#history').addEventListener('click', (e) => { const b = e.target.closest('[data-act]'); if (b) onBatchAction(b); });

  $('#locs').addEventListener('change', async (e) => {
    const row = e.target.closest('[data-loc]');
    if (!row || e.target.tagName !== 'INPUT') return;
    try {
      await send(`/locations/${row.dataset.loc}`, 'PATCH', { label: e.target.value.trim() });
      toast('Location name saved');
      await loadLocations();
      if (state.batch) fillLocations($('#loc-select').value);
    } catch (err) { toast(err.message); }
  });
  $('#locs').addEventListener('click', async (e) => {
    const b = e.target.closest('[data-act="forget"]');
    if (!b) return;
    try {
      await send(`/locations/${b.closest('[data-loc]').dataset.loc}`, 'DELETE');
      await loadLocations();
      if (state.batch) fillLocations($('#loc-select').value);
    } catch (err) { toast(err.message); }
  });

  setMode(state.mode);
  loadLocations();
  tick();
}

// Refresh often while something downloads, rarely when idle
async function tick() {
  await Promise.all([poll(), loadHistory()]);
  const s = state.status;
  setTimeout(tick, s && s.queued + s.downloading > 0 ? 1500 : 6000);
}

init();
