/* Bulk drafts: a panel from the right for choosing many narrations at once (from Download Any Content's lists or a
   folder on this Mac) and making a draft reel of each. A draft is transcribed, then matched with library footage,
   in the background; it opens in the editor like any reel. */
import { $, $$, API, api, clock, esc, send, toast } from './common.js';

const DL_API = '/api/from-downloads';
const cover = (id) => `/api/download/files/${id}`;
const fileUrl = (path) => `${API}/sources/file?path=${encodeURIComponent(path)}`;
const svg = (d) => `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
const I = {
  x: svg('<path d="M6 6l12 12M18 6L6 18"/>'),
  check: svg('<path d="M5 12.5l4.5 4.5L19 7.5"/>'),
  down: svg('<path d="M12 4v12m0 0l-4-4m4 4l4-4M4 18v1a1 1 0 001 1h14a1 1 0 001-1v-1"/>'),
  folder: svg('<path d="M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2z"/>'),
  up: svg('<path d="M12 19V5m0 0l-6 6m6-6l6 6"/>'),
  music: svg('<path d="M9 18V6l11-2v12"/><circle cx="6" cy="18" r="3"/><circle cx="17" cy="16" r="3"/>'),
  search: svg('<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/>'),
  spark: svg('<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5L18 18M6 18l2.5-2.5M15.5 8.5L18 6"/>'),
  eye: svg('<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>'),
};
const PLATFORM = { facebook: 'Facebook', instagram: 'Instagram', tiktok: 'TikTok', youtube: 'YouTube', pinterest: 'Pinterest' };
const nf = new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 });
const size = (n) => (n == null ? '' : n < 1e6 ? `${Math.max(1, Math.round(n / 1e3))} KB` : `${(n / 1e6).toFixed(1)} MB`);
const base = (p) => p.split('/').pop();
const stem = (p) => base(p).replace(/\.[^.]+$/, '');

const st = {
  lists: null, // Download Any Content lists
  view: null, // { kind: 'list', id } | { kind: 'folder', path }
  items: [], // what the middle shows: { key, path, title, cover, video, audio, size, duration, views, reel_id, download_file_id, found }
  dirs: [],
  folder: null, // { path, parent }
  query: '',
  hideMade: localStorage.getItem('rgBulkHideMade') !== '0',
  picked: new Map(), // path -> item (with the source it came from)
  lastClicked: null,
  name: '',
  nameTouched: false,
  skipMade: true,
  busy: false,
  onDone: null,
};

/* ---------- open / close ---------- */
export function openBulk({ onDone } = {}) {
  st.onDone = onDone;
  const d = $('#bulk');
  render();
  d.showModal();
  document.documentElement.classList.add('drawer-open');
  if (!st.lists) loadLists();
}

function close() { $('#bulk').close(); }

/* ---------- loading ---------- */
async function loadLists() {
  try {
    st.lists = (await api(DL_API)).lists;
  } catch {
    st.lists = [];
  }
  renderNav();
  if (!st.view) {
    if (st.lists.length) openList(st.lists[0].batch_id);
    else openFolder(localStorage.getItem('rgBulkFolder') || '');
  }
}

async function openList(id) {
  st.view = { kind: 'list', id };
  st.items = null;
  st.query = '';
  renderNav();
  renderMain();
  try {
    const d = await api(`${DL_API}/${id}`);
    if (st.view?.kind !== 'list' || st.view.id !== id) return;
    const items = d.posts.map((p) => ({
      key: p.path, path: p.path, title: p.title || stem(p.path), cover: p.cover, video: true, size: p.size_bytes,
      duration: p.duration_ms ? p.duration_ms / 1000 : null, views: p.view_count, found: p.found,
      download_file_id: p.file_id, by: p.username, source: { kind: 'downloads', ref: String(id), name: d.name },
    }));
    const { made } = await send('/sources/made', 'POST', { paths: items.map((x) => x.path) });
    for (const x of items) x.reel_id = made[x.path] || null;
    st.items = items;
    st.listInfo = d;
  } catch (e) {
    st.items = [];
    toast(e.message, { bad: true });
  }
  renderMain();
}

async function openFolder(path) {
  st.view = { kind: 'folder', path };
  st.items = null;
  st.query = '';
  renderNav();
  renderMain();
  try {
    const d = await api(`/sources/folder?path=${encodeURIComponent(path)}`);
    if (st.view?.kind !== 'folder') return;
    st.view.path = d.path;
    st.folder = { path: d.path, parent: d.parent };
    st.dirs = d.dirs;
    if (d.path) localStorage.setItem('rgBulkFolder', d.path);
    const name = d.path ? base(d.path) : 'This Mac';
    st.items = d.files.map((f) => ({
      key: f.path, path: f.path, title: stem(f.path), video: !f.audio_only, audio: f.audio_only, size: f.size,
      found: true, reel_id: f.reel_id, source: { kind: 'folder', ref: d.path, name },
    }));
  } catch (e) {
    st.items = [];
    st.dirs = [];
    toast(e.message, { bad: true });
  }
  renderNav();
  renderMain();
}

/* ---------- drawing ---------- */
function render() {
  $('#bulk-form').innerHTML = `
    <header class="bk-head">
      <div class="grow">
        <h2 id="bulk-title">Create drafts in bulk</h2>
        <p class="muted">Pick downloaded videos or files on this Mac. Each one becomes its own draft reel: its speech is
          transcribed, then matched with footage from your library.</p>
      </div>
      <button class="icon-btn" type="button" data-bk="close" title="Close (Esc)" aria-label="Close">${I.x}</button>
    </header>
    <div class="bk-body">
      <nav class="bk-nav" id="bk-nav" aria-label="Where the videos come from"></nav>
      <section class="bk-main" id="bk-main" aria-live="polite"></section>
      <aside class="bk-tray" id="bk-tray" aria-label="Selected videos"></aside>
    </div>`;
  renderNav();
  renderMain();
  renderTray();
}

function renderNav() {
  const el = $('#bk-nav');
  if (!el) return;
  const v = st.view || {};
  const lists = st.lists;
  el.innerHTML = `
    <p class="bk-label">${I.down} Download Any Content</p>
    ${lists === null ? '<p class="bk-empty-nav"><span class="spin"></span></p>'
      : lists.length ? lists.map((l) => {
        const n = [...st.picked.values()].filter((x) => x.source.kind === 'downloads' && x.source.ref === String(l.batch_id)).length;
        return `<button type="button" class="bk-src ${v.kind === 'list' && v.id === l.batch_id ? 'on' : ''}" data-list="${l.batch_id}">
          <span class="bk-src-pic">${l.covers?.[0] ? `<img src="${cover(l.covers[0])}" alt="" loading="lazy">` : I.down}</span>
          <span class="bk-src-text"><b>${esc(l.name)}</b><small>${esc(PLATFORM[l.platform] || l.platform || '')} · ${l.videos} video${l.videos === 1 ? '' : 's'}</small></span>
          ${n ? `<span class="bk-count">${n}</span>` : ''}
        </button>`;
      }).join('')
        : '<p class="bk-empty-nav muted">Nothing downloaded yet. Lists you save with Download Any Content show up here.</p>'}
    <p class="bk-label">${I.folder} This Mac</p>
    <button type="button" class="bk-src ${v.kind === 'folder' ? 'on' : ''}" data-folder="${esc(st.folder?.path || localStorage.getItem('rgBulkFolder') || '')}">
      <span class="bk-src-pic">${I.folder}</span>
      <span class="bk-src-text"><b>Choose a folder</b><small>${esc(st.folder?.path ? base(st.folder.path) : 'Any folder or drive')}</small></span>
    </button>`;
}

function visible() {
  const q = st.query.trim().toLowerCase();
  return (st.items || []).filter((x) => (!st.hideMade || !x.reel_id) && (!q || `${x.title} ${base(x.path)}`.toLowerCase().includes(q)));
}

function renderMain() {
  const el = $('#bk-main');
  if (!el) return;
  const v = st.view;
  if (!v) { el.innerHTML = '<div class="bk-loading"><span class="spin"></span></div>'; return; }
  const all = st.items || [];
  const shown = visible();
  const made = all.filter((x) => x.reel_id).length;
  const pickable = shown.filter((x) => x.found !== false);
  const allOn = pickable.length && pickable.every((x) => st.picked.has(x.key));
  const head = v.kind === 'list'
    ? `<div class="bk-title"><h3>${esc(st.listInfo?.batch_id === v.id ? st.listInfo.name : (st.lists || []).find((l) => l.batch_id === v.id)?.name || 'Download list')}</h3>
        <small class="muted">${all.length} video${all.length === 1 ? '' : 's'}${made ? ` · ${made} already made into reels` : ''}</small></div>`
    : `<div class="bk-path">
        <button type="button" class="btn small" data-bk="up" ${st.folder?.path ? '' : 'disabled'} title="Up one folder">${I.up}</button>
        <button type="button" class="btn small" data-bk="places">Places</button>
        <input id="bk-path" type="text" spellcheck="false" value="${esc(st.folder?.path || '')}" placeholder="Type or paste a folder path, then Return" aria-label="Folder path">
      </div>`;
  el.innerHTML = `
    ${head}
    ${v.kind === 'folder' && st.dirs.length ? `<div class="bk-dirs">${st.dirs.map((d) => `<button type="button" class="bk-dir" data-dir="${esc(d.path)}">${d.kind === 'drive' ? '⛁' : d.kind === 'home' ? '⌂' : I.folder}<span>${esc(d.name)}</span></button>`).join('')}</div>` : ''}
    ${all.length ? `<div class="bk-tools">
      <label class="bk-all"><input type="checkbox" data-bk="all" ${allOn ? 'checked' : ''} ${pickable.length ? '' : 'disabled'}>
        <span>${allOn ? 'Unselect' : 'Select'} all ${pickable.length}</span></label>
      <label class="bk-search">${I.search}<input id="bk-q" type="search" value="${esc(st.query)}" placeholder="Filter by name" aria-label="Filter by name"></label>
      ${made ? `<label class="bk-toggle"><input type="checkbox" data-bk="hide" ${st.hideMade ? 'checked' : ''}><span>Hide ${made} already made</span></label>` : ''}
    </div>` : ''}
    <div class="bk-grid" id="bk-grid">${st.items === null ? Array.from({ length: 8 }, () => '<div class="bk-card skel"><span class="bk-pic"></span><span class="bk-line"></span></div>').join('')
      : shown.length ? shown.map(cardHtml).join('')
        : `<div class="bk-none">${all.length ? 'Nothing matches. Clear the filter, or show the videos already made into reels.'
          : v.kind === 'folder' ? (st.folder?.path ? 'No audio or video files in this folder. Open a subfolder above.' : 'Pick a place above to start.')
            : 'This list has no saved videos.'}</div>`}</div>`;
  watchPreviews();
}

function cardHtml(x) {
  const on = st.picked.has(x.key);
  const off = x.found === false;
  const pic = x.cover ? `<img src="${cover(x.cover)}" alt="" loading="lazy">`
    : x.video ? `<video data-src="${esc(fileUrl(x.path))}#t=1" preload="none" muted playsinline tabindex="-1"></video>`
      : `<span class="bk-audio">${I.music}</span>`;
  const meta = [x.views ? `${nf.format(x.views)} views` : '', size(x.size)].filter(Boolean).join(' · ');
  return `<button type="button" class="bk-card ${on ? 'on' : ''} ${x.reel_id ? 'made' : ''}" data-key="${esc(x.key)}" aria-pressed="${on}" ${off ? 'disabled title="The file isn’t there any more"' : ''}>
    <span class="bk-pic">${pic}
      <span class="bk-tick" aria-hidden="true">${I.check}</span>
      ${x.duration ? `<i class="bk-dur">${clock(x.duration, false)}</i>` : ''}
      ${x.reel_id ? '<i class="bk-made">Reel made</i>' : ''}
    </span>
    <span class="bk-text"><b>${esc(x.title)}</b><small class="muted">${esc(meta || base(x.path))}</small></span>
  </button>`;
}

/* Load a video's first frame only when its card scrolls into view. */
let seen = null;
function watchPreviews() {
  seen?.disconnect();
  seen = new IntersectionObserver((entries) => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      const v = e.target;
      v.src = v.dataset.src;
      v.preload = 'metadata';
      seen.unobserve(v);
    }
  }, { root: $('#bk-main'), rootMargin: '300px' });
  $$('#bk-grid video[data-src]').forEach((v) => seen.observe(v));
}

function suggestedName() {
  const sources = new Map([...st.picked.values()].map((x) => [`${x.source.kind}:${x.source.ref}`, x.source]));
  if (sources.size === 1) return [...sources.values()][0].name;
  return sources.size ? 'Mixed selection' : '';
}

function renderTray() {
  const el = $('#bk-tray');
  if (!el) return;
  const items = [...st.picked.values()];
  if (!st.nameTouched) st.name = suggestedName();
  const n = items.length;
  const secs = items.reduce((s, x) => s + (x.duration || 30), 0);
  el.innerHTML = `
    <div class="bk-tray-head"><h3>Selected <span class="bk-count big">${n}</span></h3>
      ${n ? '<button type="button" class="btn small ghost" data-bk="clear">Clear</button>' : ''}</div>
    <div class="bk-picked">${n ? items.map((x) => `<div class="bk-row">
        <span class="bk-row-pic">${x.cover ? `<img src="${cover(x.cover)}" alt="" loading="lazy">` : x.video ? I.eye : I.music}</span>
        <span class="bk-row-text"><b>${esc(x.title)}</b><small class="muted">${esc(x.source.name)}</small></span>
        <button type="button" class="icon-btn" data-unpick="${esc(x.key)}" aria-label="Remove ${esc(x.title)}" title="Remove">${I.x}</button>
      </div>`).join('')
      : `<div class="bk-tray-empty">${I.spark}<p>Click videos to select them. Select from several lists and folders; they
          all go in one batch.</p></div>`}</div>
    <div class="bk-opts">
      <label class="field"><span>Batch name</span>
        <input id="bk-name" type="text" maxlength="120" value="${esc(st.name)}" placeholder="Shown above your reels" autocomplete="off"></label>
      <label class="bk-check"><input type="checkbox" id="bk-skip" ${st.skipMade ? 'checked' : ''}>
        <span>Skip videos that are already reels</span></label>
    </div>
    <div class="bk-go">
      <p class="muted small">${n ? `About ${Math.max(1, Math.round((secs * 0.6 + n * 20) / 60))} min on this Mac. You can keep working; drafts appear in your list as they're ready.` : 'Nothing selected yet.'}</p>
      <button type="button" class="btn primary big" data-bk="go" ${n && !st.busy ? '' : 'disabled'}>
        ${st.busy ? '<span class="spin"></span> Adding…' : `${I.spark} Generate ${n || ''} draft${n === 1 ? '' : 's'}`}</button>
    </div>`;
}

function refreshCards() {
  for (const el of $$('#bk-grid .bk-card')) {
    const on = st.picked.has(el.dataset.key);
    el.classList.toggle('on', on);
    el.setAttribute('aria-pressed', String(on));
  }
  const pickable = visible().filter((x) => x.found !== false);
  const allOn = pickable.length && pickable.every((x) => st.picked.has(x.key));
  const all = $('[data-bk="all"]');
  if (all) { all.checked = allOn; all.nextElementSibling.textContent = `${allOn ? 'Unselect' : 'Select'} all ${pickable.length}`; }
  renderTray();
  renderNav();
}

/* ---------- actions ---------- */
function toggle(key, shift) {
  const shown = visible().filter((x) => x.found !== false);
  const i = shown.findIndex((x) => x.key === key);
  const item = shown[i];
  if (!item) return;
  const turnOn = !st.picked.has(key);
  let range = [item];
  if (shift && st.lastClicked) { // shift-click: everything between the last click and this one
    const j = shown.findIndex((x) => x.key === st.lastClicked);
    if (j >= 0) range = shown.slice(Math.min(i, j), Math.max(i, j) + 1);
  }
  for (const x of range) { if (turnOn) st.picked.set(x.key, x); else st.picked.delete(x.key); }
  st.lastClicked = key;
  refreshCards();
}

async function generate() {
  const items = [...st.picked.values()];
  if (!items.length || st.busy) return;
  const sources = new Set(items.map((x) => `${x.source.kind}:${x.source.ref}`));
  const one = sources.size === 1 ? items[0].source : null;
  st.busy = true;
  renderTray();
  try {
    const r = await send('/bulk', 'POST', {
      name: ($('#bk-name')?.value || '').trim(),
      source_kind: one ? one.kind : 'files',
      source_ref: one ? one.ref : null,
      skip_made: st.skipMade,
      items: items.map((x) => ({ path: x.path, title: x.title, download_file_id: x.download_file_id || null })),
    });
    const made = r.created.length;
    const skipped = r.skipped.length;
    if (made) {
      st.picked.clear();
      st.nameTouched = false;
      close();
      toast(`Generating ${made} draft${made === 1 ? '' : 's'}${skipped ? ` (${skipped} skipped: ${[...new Set(r.skipped.map((s) => s.reason.toLowerCase()))].join(', ')})` : ''}. They fill in below as they're ready.`);
      st.onDone?.(r.batch_id);
    } else {
      toast(`Nothing to make: ${r.skipped.map((s) => `${s.file} (${s.reason.toLowerCase()})`).slice(0, 3).join(', ')}${skipped > 3 ? '…' : ''}`, { bad: true });
    }
  } catch (e) {
    toast(e.message, { bad: true });
  } finally {
    st.busy = false;
    renderTray();
    // the lists now know which videos became reels
    if (st.view?.kind === 'list') openList(st.view.id); else if (st.view) openFolder(st.view.path);
  }
}

/* ---------- events ---------- */
const dlg = $('#bulk');
dlg.addEventListener('click', (e) => {
  if (e.target === dlg) { close(); return; }
  const t = e.target.closest('button, input[type=checkbox]');
  if (!t) return;
  if (t.dataset.list) { openList(Number(t.dataset.list)); return; }
  if (t.dataset.folder !== undefined) { openFolder(t.dataset.folder); return; }
  if (t.dataset.dir !== undefined) { openFolder(t.dataset.dir); return; }
  if (t.dataset.key !== undefined) { toggle(t.dataset.key, e.shiftKey); return; }
  if (t.dataset.unpick !== undefined) { st.picked.delete(t.dataset.unpick); refreshCards(); return; }
  switch (t.dataset.bk) {
    case 'close': close(); break;
    case 'up': openFolder(st.folder?.parent || ''); break;
    case 'places': openFolder(''); break;
    case 'clear': st.picked.clear(); refreshCards(); break;
    case 'go': generate(); break;
    case 'all': {
      const shown = visible().filter((x) => x.found !== false);
      if (t.checked) shown.forEach((x) => st.picked.set(x.key, x)); else shown.forEach((x) => st.picked.delete(x.key));
      refreshCards();
      break;
    }
    case 'hide':
      st.hideMade = t.checked;
      localStorage.setItem('rgBulkHideMade', st.hideMade ? '1' : '0');
      renderMain();
      break;
    default: break;
  }
});
dlg.addEventListener('input', (e) => {
  if (e.target.id === 'bk-q') {
    st.query = e.target.value;
    const pos = e.target.selectionStart;
    renderMain();
    const q = $('#bk-q');
    q.focus();
    q.setSelectionRange(pos, pos);
  }
  if (e.target.id === 'bk-name') { st.name = e.target.value; st.nameTouched = true; }
});
dlg.addEventListener('change', (e) => { if (e.target.id === 'bk-skip') st.skipMade = e.target.checked; });
dlg.addEventListener('keydown', (e) => {
  if (e.target.id === 'bk-path' && e.key === 'Enter') { e.preventDefault(); openFolder(e.target.value.trim()); }
  if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); generate(); }
  if ((e.metaKey || e.ctrlKey) && e.key === 'a' && !['INPUT', 'TEXTAREA'].includes(e.target.tagName)) {
    e.preventDefault();
    visible().filter((x) => x.found !== false).forEach((x) => st.picked.set(x.key, x));
    refreshCards();
  }
});
dlg.addEventListener('close', () => document.documentElement.classList.remove('drawer-open'));
