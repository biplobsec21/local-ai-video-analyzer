/* Bulk drafts: a panel from the right for choosing many narrations at once (from Download Any Content's lists or a
   folder on this Mac) and making a draft reel of each. A draft is transcribed, then matched with library footage,
   in the background; it opens in the editor like any reel. */
import { $, $$, API, api, clock, esc, send, toast } from './common.js';
import { EMPTY, countLater, focusEvent, focusHtml, isSet, loadOptions, summary } from './focus.js';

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
  bucket: svg('<path d="M4 8h16l-1.5 11.2a2 2 0 01-2 1.8H7.5a2 2 0 01-2-1.8z"/><path d="M8.5 8V6.5a3.5 3.5 0 017 0V8"/>'),
  eye: svg('<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>'),
};
const PLATFORM = { facebook: 'Facebook', instagram: 'Instagram', tiktok: 'TikTok', youtube: 'YouTube', pinterest: 'Pinterest' };
const nf = new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 });
const size = (n) => (n == null ? '' : n < 1e6 ? `${Math.max(1, Math.round(n / 1e3))} KB` : `${(n / 1e6).toFixed(1)} MB`);
const base = (p) => p.split('/').pop();
const stem = (p) => base(p).replace(/\.[^.]+$/, '');

/* ---------- the look of the drafts: a preset, then a few quick changes ---------- */
// Each preset changes these over "your default" (the settings new reels get, set in the editor).
const LOOKS = [
  { id: 'default', name: 'Your default', note: 'As set in the editor', s: {} },
  { id: 'centered', name: 'Centered on dark', note: 'Big text, dark footage',
    s: { dim: 55, subtitles: { position: 'middle', size: 12, words: 3, outline: 2, backdrop: 0, box_opacity: 0 } } },
  { id: 'boxed', name: 'Boxed words', note: 'Bold text in a box',
    s: { dim: 15, subtitles: { position: 'middle', size: 11, words: 2, outline: 0, box: 'black', box_opacity: 75, backdrop: 0 } } },
  { id: 'classic', name: 'Classic bottom', note: 'Clean footage',
    s: { dim: 0, subtitles: { position: 'bottom', size: 8, words: 3, outline: 5, backdrop: 0, box_opacity: 0 } } },
];
const SIZES = { 8: 'M', 11: 'L', 14: 'XL' };
const POS = { top: 'Top', middle: 'Middle', bottom: 'Bottom' };
const COLOR = { white: '#FFFFFF', yellow: '#FFFF00', green: '#00FF00', cyan: '#00FFFF', orange: '#FFA500', pink: '#FF69B4', red: '#FF0000', black: '#000000' };
const merge = (a, b) => ({ ...a, ...b, subtitles: { ...(a.subtitles || {}), ...(b.subtitles || {}) } });

function loadFootage() {
  try { return { ...EMPTY, ...JSON.parse(localStorage.getItem('rgBulkFootage')) }; } catch { return { ...EMPTY }; }
}

function loadLook() {
  try { return JSON.parse(localStorage.getItem('rgBulkLook')) || null; } catch { return null; }
}

const st = {
  lists: null, // Download Any Content lists
  view: null, // { kind: 'list', id } | { kind: 'folder', path } | { kind: 'bucket' }
  bucket: null, // the bucket: videos set aside (in Footage Analyzer → Downloads) to make reels of later
  clearBucket: true, // take videos that became drafts out of the bucket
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
  seo: localStorage.getItem('rgBulkSeo') === '1', // write each draft's YouTube SEO once it is ready (remembered)
  original: localStorage.getItem('rgBulkOriginal') === '1', // keep each video's own picture, no footage (remembered)
  tags: [], // groups to put the drafts in
  allTags: [], // groups that exist, to choose from
  serverOld: false, // the app's server is older than this page: it would ignore the new options
  busy: false,
  onDone: null,
  defaults: null, // the settings new reels get (from /catalog)
  look: loadLook() || { preset: 'centered', edits: {} }, // edits: dim, position, size, words over the preset
  footage: loadFootage(), // footage focus: categories and topics the suggestions favour (or only use)
  focusCount: null,
};

// The settings the drafts are made with: default, then the preset, then the quick changes.
function lookSettings() {
  const preset = LOOKS.find((l) => l.id === st.look.preset) || LOOKS[0];
  const e = st.look.edits || {};
  const sub = {};
  if (e.position) sub.position = e.position;
  if (e.size) sub.size = e.size;
  if (e.words) sub.words = e.words;
  if (e.show === false) sub.show = false; // the transcript is not written on the video (still used for SEO)
  return merge(merge(st.defaults || { subtitles: {} }, preset.s), { ...(e.dim != null ? { dim: e.dim } : {}), subtitles: sub });
}

/* The channel name is kept in "your default" (as the editor's "Use these settings for new reels" does), so every
   new reel gets it, made here or one at a time. */
async function saveWatermark() {
  try {
    const r = await send('/defaults', 'PUT', { settings: st.defaults });
    if (r?.watermark) st.defaults.watermark = r.watermark;
    const text = (st.defaults.watermark?.text || '').trim();
    toast(text ? `New reels get the watermark ${text}` : 'New reels get no watermark');
  } catch (err) {
    toast(err.message, { bad: true });
  }
}

function saveLook() { localStorage.setItem('rgBulkLook', JSON.stringify(st.look)); }

/* ---------- open / close ---------- */
export function openBulk({ onDone, view } = {}) {
  st.onDone = onDone;
  const d = $('#bulk');
  if (view === 'bucket') st.view = { kind: 'bucket' };
  render();
  d.showModal();
  document.documentElement.classList.add('drawer-open');
  loadBucket(view === 'bucket');
  loadOptions().then(() => { renderFocus(); recount(); });
  api('/tags').then((r) => { st.allTags = r.tags || []; renderTray(); }).catch(() => {});
  api('/status').then((s) => { st.serverOld = Boolean(s.restart_needed) || !(s.features || []).includes('original'); renderTray(); })
    .catch(() => {});
  if (!st.lists) loadLists();
  if (!st.defaults) {
    api('/catalog').then((c) => { st.defaults = c.default_settings; renderTray(); }).catch(() => {});
  }
}

function close() { $('#bulk').close(); }

/* ---------- loading ---------- */
async function loadBucket(show = false) {
  try {
    const { items } = await api('/bucket');
    st.bucket = items.map((b) => ({
      key: b.path, path: b.path, title: b.title || stem(b.path), cover: b.cover_file_id, video: true, size: b.size_bytes,
      duration: b.duration, found: b.found, reel_id: b.reel_id, download_file_id: b.download_file_id, by: b.username,
      source: { kind: 'bucket', ref: null, name: 'Bucket' },
    }));
  } catch {
    st.bucket = [];
  }
  renderNav();
  if (show || st.view?.kind === 'bucket') openBucket();
}

function openBucket() {
  st.view = { kind: 'bucket' };
  st.query = '';
  st.items = st.bucket;
  renderNav();
  renderMain();
}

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
  const bucketN = st.bucket ? st.bucket.length : null;
  const bucketPicked = [...st.picked.values()].filter((x) => x.source.kind === 'bucket').length;
  el.innerHTML = `
    <button type="button" class="bk-src bk-src-bucket ${v.kind === 'bucket' ? 'on' : ''}" data-bucket>
      <span class="bk-src-pic">${I.bucket}</span>
      <span class="bk-src-text"><b>Bucket</b><small>${bucketN === null ? '…' : bucketN ? `${bucketN} video${bucketN === 1 ? '' : 's'} set aside` : 'Empty'}</small></span>
      ${bucketPicked ? `<span class="bk-count">${bucketPicked}</span>` : ''}
    </button>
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
  const head = v.kind === 'bucket'
    ? `<div class="bk-title"><h3>${I.bucket} Bucket</h3>
        <small class="muted">${all.length ? `${all.length} video${all.length === 1 ? '' : 's'} you set aside${made ? ` · ${made} already made into reels` : ''}`
          : ''}</small></div>`
    : v.kind === 'list'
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
          : v.kind === 'bucket' ? 'The bucket is empty. In Footage Analyzer → Downloads, open a list and click the bucket on any video to set it aside here.'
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
    <div class="bk-mode">
      ${st.serverOld ? '<p class="bk-warn"><b>Restart the app first.</b> It was updated while running, so it would ignore <b>Keep each video as it is</b> and groups and match footage anyway.</p>' : ''}
      <label class="bk-check"><input type="checkbox" id="bk-original" ${st.original ? 'checked' : ''}>
        <span>Keep each video as it is <small class="muted">No library footage is matched: the reel uses the video's own
          picture and sound, transcribed for subtitles. You edit it in the editor (subtitles, text, your watermark, cuts).
          Files with only sound still get footage.</small></span></label>
    </div>
    ${lookHtml(items)}
    <div class="bk-look bk-focus ${st.original ? 'off' : ''}">
      <div class="bk-look-head"><h4>Footage</h4><small class="muted">${st.original ? 'Not used: each reel keeps its own video' : esc(summary(st.footage))}</small></div>
      <p class="muted small bk-focus-intro">Footage is matched to what is said. Choose your favourites, categories or topics to favour them.</p>
      <div id="bk-focus">${focusHtml(st.footage, st.focusCount)}</div>
    </div>
    <div class="bk-opts">
      <div class="field"><span>Groups <small class="muted">put these reels in groups to find them again on the list</small></span>
        <div class="bk-tags">${st.tags.map((t) => `<span class="tagchip">${esc(t)}<button type="button" data-untag="${esc(t)}" aria-label="Remove the group ${esc(t)}">×</button></span>`).join('')}
          <input id="bk-tag" type="text" list="bk-tag-list" maxlength="40" placeholder="${st.tags.length ? 'Add another…' : 'Type a group name, press Return'}" autocomplete="off" aria-label="Add a group"></div>
        <datalist id="bk-tag-list">${st.allTags.filter((t) => !st.tags.some((x) => x.toLowerCase() === t.name.toLowerCase())).map((t) => `<option value="${esc(t.name)}">${t.count} reel${t.count === 1 ? '' : 's'}</option>`).join('')}</datalist>
        ${st.allTags.length ? `<div class="bk-tag-pick">${st.allTags.filter((t) => !st.tags.some((x) => x.toLowerCase() === t.name.toLowerCase())).slice(0, 8).map((t) => `<button type="button" class="tagchip add" data-addtag="${esc(t.name)}" title="${t.count} reel${t.count === 1 ? '' : 's'} in it">+ ${esc(t.name)}</button>`).join('')}</div>` : ''}
      </div>
      <label class="field"><span>Batch name</span>
        <input id="bk-name" type="text" maxlength="120" value="${esc(st.name)}" placeholder="Shown above your reels" autocomplete="off"></label>
      <label class="bk-check"><input type="checkbox" id="bk-skip" ${st.skipMade ? 'checked' : ''}>
        <span>Skip videos that are already reels</span></label>
      ${items.some((x) => x.source.kind === 'bucket' || (st.bucket || []).some((b) => b.path === x.path)) ? `<label class="bk-check"><input type="checkbox" id="bk-clear-bucket" ${st.clearBucket ? 'checked' : ''}>
        <span>Take them out of the bucket once drafted</span></label>` : ''}
      <label class="bk-check"><input type="checkbox" id="bk-seo" ${st.seo ? 'checked' : ''}>
        <span>Write the YouTube SEO of each one too <small class="muted">title, description and tags, once it's transcribed (about 15 s each)</small></span></label>
    </div>
    <div class="bk-go">
      <p class="muted small">${n ? `About ${Math.max(1, Math.round((secs * 0.6 + n * ((st.seo ? 15 : 0) + (st.original ? 2 : 20))) / 60))} min on this Mac. You can keep working; drafts appear in your list as they're ready.` : 'Nothing selected yet.'}</p>
      <button type="button" class="btn primary big" data-bk="go" ${n && !st.busy ? '' : 'disabled'}>
        ${st.busy ? '<span class="spin"></span> Adding…' : `${I.spark} Generate ${n || ''} draft${n === 1 ? '' : 's'}`}</button>
    </div>`;
}

/* a 9:16 thumbnail drawn like the reel: the footage, the dark overlay, the subtitle at its place and size */
function miniReel(s, pic, big = false) {
  const sub = s.subtitles || {};
  const top = sub.position === 'top' ? `${sub.margin ?? 22}%` : sub.position === 'middle' ? '50%' : `${100 - (sub.margin ?? 22)}%`;
  const box = sub.box_opacity ? `background:${COLOR[sub.box] || '#000'}${Math.round(sub.box_opacity * 2.55).toString(16).padStart(2, '0')};` : '';
  const stroke = sub.outline ? `-webkit-text-stroke:${Math.min(sub.outline, 6) * (big ? 0.18 : 0.08)}px #000;paint-order:stroke fill;` : '';
  const words = ['Your', 'words', 'here'].slice(0, Math.max(1, Math.min(3, sub.words || 3)));
  return `<span class="mr${big ? ' big' : ''}" style="--fs:${sub.size || 8}">
      ${pic ? `<img src="${pic}" alt="" loading="lazy">` : '<i class="mr-bg"></i>'}
      <i class="mr-dim" style="opacity:${(s.dim || 0) / 100}"></i>
      <span class="mr-text" ${sub.show === false ? 'hidden' : ''} style="top:${top};${box}${stroke}">${words.map((w, i) => `<b style="color:${i === 1 ? COLOR[sub.highlight] || '#FF0' : COLOR[sub.color] || '#fff'}">${w}</b>`).join(' ')}</span>
      ${big ? `<span class="mr-wm" style="--wfs:${s.watermark?.size || 3};opacity:${(s.watermark?.opacity || 15) / 100}">${esc(s.watermark?.text || '')}</span>` : ''}
    </span>`;
}

function lookHtml(items) {
  if (!st.defaults) return '<div class="bk-look"><div class="bk-look-head"><h4>Look</h4></div><span class="spin"></span></div>';
  const first = items.find((x) => x.cover);
  const pic = first ? cover(first.cover) : '';
  const s = lookSettings();
  const sub = s.subtitles;
  const e = st.look.edits || {};
  const edited = Object.keys(e).length > 0;
  const sizeKey = Object.keys(SIZES).map(Number).reduce((a, b) => (Math.abs(b - sub.size) < Math.abs(a - sub.size) ? b : a));
  return `<div class="bk-look">
      <div class="bk-look-head"><h4>Look</h4>${edited ? '<button type="button" class="link" data-look-reset>Reset changes</button>' : ''}</div>
      <div class="bk-presets" role="radiogroup" aria-label="Look of the drafts">
        ${LOOKS.map((l) => {
          const on = st.look.preset === l.id;
          return `<button type="button" class="bk-preset${on ? ' on' : ''}" role="radio" aria-checked="${on}" data-look="${l.id}">
            ${miniReel(merge(st.defaults, l.s), pic)}
            <span class="bk-preset-text"><b>${esc(l.name)}</b><small>${on && edited ? 'Changed below' : esc(l.note)}</small></span></button>`;
        }).join('')}
      </div>
      <div class="bk-tune">
        ${miniReel(s, pic, true)}
        <div class="bk-tune-ctl">
          <label class="bk-range"><span>Dark overlay <b>${s.dim ? `${s.dim}%` : 'off'}</b></span>
            <input type="range" min="0" max="90" step="5" value="${s.dim || 0}" data-tune="dim"></label>
          <label class="bk-check"><input type="checkbox" id="bk-subs" ${sub.show !== false ? 'checked' : ''}>
            <span>Show the transcript on the video <small class="muted">as subtitles; off: no subtitles</small></span></label>
          <div class="bk-subopts ${sub.show === false ? 'off' : ''}">
          <div class="bk-field"><span>Subtitle position</span>
            <div class="bk-seg">${Object.entries(POS).map(([k, v]) => `<button type="button" class="${sub.position === k ? 'on' : ''}" data-tune="position" data-v="${k}">${v}</button>`).join('')}</div></div>
          <div class="bk-field"><span>Text size</span>
            <div class="bk-seg">${Object.entries(SIZES).map(([k, v]) => `<button type="button" class="${Number(k) === sizeKey ? 'on' : ''}" data-tune="size" data-v="${k}">${v}</button>`).join('')}</div></div>
          <div class="bk-field"><span>Words at once</span>
            <div class="bk-seg">${[1, 2, 3, 4].map((k) => `<button type="button" class="${sub.words === k ? 'on' : ''}" data-tune="words" data-v="${k}">${k}</button>`).join('')}</div></div>
          </div>
          <label class="bk-field"><span>Channel name <small class="muted">a faint watermark at the right middle</small></span>
            <input id="bk-wm" type="text" maxlength="40" value="${esc(s.watermark?.text || '')}" placeholder="@yourchannel" autocomplete="off" spellcheck="false"></label>
        </div>
      </div>
      <p class="bk-look-note muted">Every draft gets this look. You can still change any reel in the editor.</p>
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
      settings: { ...(st.defaults ? lookSettings() : {}), footage: { ...st.footage, original: st.original } },
      original: st.original,
      tags: [...st.tags, ...((($('#bk-tag')?.value) || '').trim() ? [$('#bk-tag').value.trim()] : [])],
      clear_bucket: st.clearBucket,
      seo: st.seo,
      seo_research: localStorage.getItem('rgSeoResearch') !== '0',
      items: items.map((x) => ({ path: x.path, title: x.title, download_file_id: x.download_file_id || null })),
    });
    const made = r.created.length;
    const skipped = r.skipped.length;
    if (made) {
      st.picked.clear();
      st.nameTouched = false;
      close();
      if ((st.original || st.tags.length) && !('matched' in r)) { // an older server: it ignored both
        toast('The app is running an older version, so these reels were matched with footage and not put in groups. '
          + 'Restart the app; then in each reel press “Use the original video”.', { bad: true });
      }
      const sound = r.matched?.length ? ` ${r.matched.length} ha${r.matched.length === 1 ? 's' : 've'} only sound, so footage is matched for ${r.matched.length === 1 ? 'it' : 'them'}.` : '';
      toast(`Generating ${made} draft${made === 1 ? '' : 's'}${skipped ? ` (${skipped} skipped: ${[...new Set(r.skipped.map((s) => s.reason.toLowerCase()))].join(', ')})` : ''}. They fill in below as they're ready.${sound}`);
      st.tags = [];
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
    loadBucket();
    if (st.view?.kind === 'list') openList(st.view.id); else if (st.view?.kind === 'folder') openFolder(st.view.path);
  }
}

/* ---------- footage focus ---------- */
function renderFocus() {
  const el = $('#bk-focus');
  if (!el) return;
  el.innerHTML = focusHtml(st.footage, st.focusCount);
  const head = el.parentElement.querySelector('.bk-look-head small');
  if (head) head.textContent = summary(st.footage);
}

function recount() { countLater(st.footage, (n) => { st.focusCount = n; renderFocus(); }); }

function onFocus(e) {
  if (!e.target.closest('#bk-focus')) return false;
  const next = focusEvent(e, st.footage);
  if (!next) return false;
  st.footage = next;
  localStorage.setItem('rgBulkFootage', JSON.stringify(next));
  st.focusCount = isSet(next) ? st.focusCount : null;
  renderFocus();
  recount();
  if (e.type === 'keydown') $('#bk-focus [data-fadd]')?.focus();
  return true;
}

/* ---------- events ---------- */
const dlg = $('#bulk');
dlg.addEventListener('click', (e) => {
  if (e.target === dlg) { close(); return; }
  if (onFocus(e)) return;
  const t = e.target.closest('button, input[type=checkbox]');
  if (!t) return;
  if (t.dataset.bucket !== undefined) { openBucket(); return; }
  if (t.dataset.list) { openList(Number(t.dataset.list)); return; }
  if (t.dataset.folder !== undefined) { openFolder(t.dataset.folder); return; }
  if (t.dataset.dir !== undefined) { openFolder(t.dataset.dir); return; }
  if (t.dataset.key !== undefined) { toggle(t.dataset.key, e.shiftKey); return; }
  if (t.dataset.unpick !== undefined) { st.picked.delete(t.dataset.unpick); refreshCards(); return; }
  if (t.dataset.look) { st.look = { preset: t.dataset.look, edits: {} }; saveLook(); renderTray(); return; }
  if (t.dataset.lookReset !== undefined) { st.look.edits = {}; saveLook(); renderTray(); return; }
  if (t.dataset.tune && t.dataset.v) {
    const v = t.dataset.tune === 'position' ? t.dataset.v : Number(t.dataset.v);
    st.look.edits = { ...st.look.edits, [t.dataset.tune]: v };
    saveLook();
    renderTray();
    return;
  }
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
  if (e.target.id === 'bk-wm' && st.defaults) { // the watermark of the drafts, shown in the preview as you type
    st.defaults.watermark = { opacity: 15, size: 3, ...(st.defaults.watermark || {}), text: e.target.value };
    const wm = $('.bk-tune .mr-wm');
    if (wm) wm.textContent = e.target.value;
  }
  if (e.target.dataset.tune === 'dim') { // live while dragging: only the preview and the label change
    const dim = Number(e.target.value);
    st.look.edits = { ...st.look.edits, dim };
    $('.bk-tune .mr-dim').style.opacity = dim / 100;
    e.target.previousElementSibling.querySelector('b').textContent = dim ? `${dim}%` : 'off';
  }
});
dlg.addEventListener('change', (e) => {
  if (e.target.id === 'bk-tag' && e.target.value.trim() && st.allTags.some((t) => t.name === e.target.value.trim())) { addTags(e.target.value); return; } // picked from the list
  if (onFocus(e)) return;
  if (e.target.id === 'bk-skip') st.skipMade = e.target.checked;
  if (e.target.id === 'bk-clear-bucket') st.clearBucket = e.target.checked;
  if (e.target.id === 'bk-seo') { st.seo = e.target.checked; localStorage.setItem('rgBulkSeo', st.seo ? '1' : '0'); renderTray(); }
  if (e.target.id === 'bk-original') { st.original = e.target.checked; localStorage.setItem('rgBulkOriginal', st.original ? '1' : '0'); renderTray(); }
  if (e.target.dataset.tune === 'dim') { saveLook(); renderTray(); } // the preset card notes "Changed below"
  if (e.target.id === 'bk-subs') {
    const edits = { ...st.look.edits };
    if (e.target.checked) delete edits.show; else edits.show = false; // on is every preset's own setting
    st.look.edits = edits;
    saveLook();
    renderTray();
  }
  if (e.target.id === 'bk-wm' && st.defaults) saveWatermark();
});
/* Groups: Return or a comma adds what is typed; Backspace in an empty box takes the last one off. */
function addTags(text) {
  const names = String(text || '').split(',').map((x) => x.replace(/#/g, ' ').split(/\s+/).filter(Boolean).join(' ').slice(0, 40)).filter(Boolean);
  for (const n of names) if (!st.tags.some((t) => t.toLowerCase() === n.toLowerCase()) && st.tags.length < 12) st.tags.push(n);
  renderTray();
  $('#bk-tag')?.focus();
}
dlg.addEventListener('click', (e) => {
  const un = e.target.closest('[data-untag]');
  const add = e.target.closest('[data-addtag]');
  if (un) { st.tags = st.tags.filter((t) => t !== un.dataset.untag); renderTray(); $('#bk-tag')?.focus(); }
  if (add) addTags(add.dataset.addtag);
});
dlg.addEventListener('keydown', (e) => {
  if (e.target.id === 'bk-tag') {
    if ((e.key === 'Enter' || e.key === ',') && e.target.value.trim()) { e.preventDefault(); e.stopPropagation(); addTags(e.target.value); return; }
    if (e.key === 'Backspace' && !e.target.value && st.tags.length) { st.tags.pop(); renderTray(); $('#bk-tag')?.focus(); return; }
  }
  if (onFocus(e)) return;
  if (e.target.id === 'bk-path' && e.key === 'Enter') { e.preventDefault(); openFolder(e.target.value.trim()); }
  if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); generate(); }
  if ((e.metaKey || e.ctrlKey) && e.key === 'a' && !['INPUT', 'TEXTAREA'].includes(e.target.tagName)) {
    e.preventDefault();
    visible().filter((x) => x.found !== false).forEach((x) => st.picked.set(x.key, x));
    refreshCards();
  }
});
dlg.addEventListener('close', () => document.documentElement.classList.remove('drawer-open'));
