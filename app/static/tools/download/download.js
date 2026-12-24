/* Download Any Content: paste links or drop an extension file, pick where and what to save, watch it download,
   and look through every list and post. */
import { esc } from '../../shared/html.js';

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const API = '/api/download';

const state = {
  batch: null, // the imported list being set up
  locations: [],
  pickedPath: '', // a folder chosen with "Choose…" that isn't saved yet
  batches: [],
  summary: null,
  open: new Set(), // list ids shown open
  items: {}, // list id -> posts
  show: {}, // list id -> status filter ('all', 'done', 'failed', 'waiting')
  view: localStorage.getItem('dlView') === 'list' ? 'list' : 'grid',
  q: '',
  found: null, // videos whose number or file name matches the search: { q, items, error }
  site: 'all',
  status: null,
  rendered: '', // what the lists were last drawn from, to skip drawing the same thing again
};

/* ---------- icons ---------- */
const svg = (d, cls = 'ic') => `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
const GLYPH = {
  facebook: '<path d="M14.5 21v-7.5h2.6l.4-3.2h-3V8.4c0-.9.3-1.5 1.6-1.5h1.6V4.1A21 21 0 0015.4 4c-2.3 0-3.9 1.4-3.9 4v2.3H9v3.2h2.5V21"/>',
  instagram: '<rect x="4" y="4" width="16" height="16" rx="5"/><circle cx="12" cy="12" r="3.6"/><circle cx="16.6" cy="7.4" r=".6"/>',
  tiktok: '<path d="M14 4v10.5a3.5 3.5 0 11-3.5-3.5M14 4c.5 2.5 2.2 4 5 4.2"/>',
  youtube: '<rect x="3" y="6" width="18" height="12" rx="4"/><path d="M10.5 9.5l4 2.5-4 2.5z"/>',
  pinterest: '<circle cx="12" cy="12" r="8.5"/><path d="M11 20l1.6-7.2M10.4 13.6c.6 1 1.4 1.4 2.4 1.4 2 0 3.2-1.9 3.2-4.1 0-2.3-1.8-3.9-4-3.9-2.6 0-4.1 1.8-4.1 3.8 0 .9.4 1.8 1 2.1"/>',
};
const I = {
  video: '<rect x="3" y="5" width="13" height="14" rx="2"/><path d="M16 10l5-3v10l-5-3"/>',
  audio: '<path d="M9 18V6l11-2v12"/><circle cx="6" cy="18" r="3"/><circle cx="17" cy="16" r="3"/>',
  thumbnail: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M21 16l-5-5-9 9"/>',
  image: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M21 16l-5-5-9 9"/>',
  eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
  heart: '<path d="M12 20s-7.5-4.6-7.5-10A4.3 4.3 0 0112 7.4 4.3 4.3 0 0119.5 10c0 5.4-7.5 10-7.5 10z"/>',
  folder: '<path d="M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2z"/>',
  copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 00-2-2H6a2 2 0 00-2 2v8a2 2 0 002 2h2"/>',
  refresh: '<path d="M20 11a8 8 0 00-14.6-4.5L4 8M4 4v4h4M4 13a8 8 0 0014.6 4.5L20 16m0 4v-4h-4"/>',
  fill: '<path d="M12 5v14M5 12h14"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
  trash: '<path d="M4 7h16M9 7V5a1 1 0 011-1h4a1 1 0 011 1v2M6 7l1 12a2 2 0 002 2h6a2 2 0 002-2l1-12"/>',
  more: '<circle cx="5.5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="18.5" cy="12" r="1.2"/>',
  chev: '<path d="M9 6l6 6-6 6"/>',
  grid: '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>',
  list: '<path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01"/>',
  play: '<path d="M8 5.5v13l10-6.5z"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  link: '<path d="M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1"/>',
  download: '<path d="M12 4v12m0 0l-4-4m4 4l4-4M4 18v1a1 1 0 001 1h14a1 1 0 001-1v-1"/>',
  verified: '<path d="M12 3l2.2 1.6 2.7-.1.8 2.6 2.2 1.6-.9 2.6.9 2.6-2.2 1.6-.8 2.6-2.7-.1L12 21l-2.2-1.6-2.7.1-.8-2.6-2.2-1.6.9-2.6-.9-2.6 2.2-1.6.8-2.6 2.7.1z"/><path d="M8.8 12.2l2.2 2.2 4.2-4.4"/>',
};
const icon = (name) => svg(I[name] || '');
const glyph = (site) => svg(GLYPH[site] || I.download);

/* ---------- small helpers ---------- */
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

function toast(text, bad = false) {
  const t = $('#toast');
  t.textContent = text;
  t.classList.toggle('bad', bad);
  t.classList.add('show');
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.remove('show'), bad ? 6000 : 3500);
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
const compact = (n) => (n == null ? '' : Intl.NumberFormat([], { notation: 'compact', maximumFractionDigits: 1 }).format(n));
const bytes = (b) => {
  if (!b) return '';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  const i = Math.min(u.length - 1, Math.floor(Math.log10(b) / 3));
  return `${(b / 1000 ** i).toFixed(i >= 3 ? 2 : i ? 1 : 0)} ${u[i]}`;
};
const when = (t) => (t ? new Date(t * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '');
const day = (t) => (t ? new Date(t * 1000).toLocaleDateString([], { dateStyle: 'medium' }) : '');
const ago = (t) => {
  if (!t) return '';
  const s = Date.now() / 1000 - t;
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  if (s < 86400 * 7) return `${Math.floor(s / 86400)} d ago`;
  return day(t);
};
const secs = (ms) => (ms ? `${Math.floor(ms / 60000)}:${String(Math.round((ms % 60000) / 1000) % 60).padStart(2, '0')}` : '');
const SITES = {
  facebook: { name: 'Facebook', unit: 'reel', who: 'Page', host: /(^|\.)(facebook\.com|fb\.com|fb\.watch)$/i },
  instagram: { name: 'Instagram', unit: 'reel', who: '@', host: /(^|\.)(instagram\.com|instagr\.am)$/i },
  tiktok: { name: 'TikTok', unit: 'video', who: '@', host: /(^|\.)tiktok\.com$/i },
  youtube: { name: 'YouTube', unit: 'video', who: '', host: /(^|\.)(youtube\.com|youtube-nocookie\.com|youtu\.be)$/i },
  pinterest: { name: 'Pinterest', unit: 'pin', who: '', host: /(^|\.)(pinterest\.[a-z]{2,3}(\.[a-z]{2})?|pin\.it)$/i },
};
const site = (b) => SITES[b.platform] || { name: b.platform || '', unit: 'video', who: '' };
const vids = (b, n) => plural(n, site(b).unit);
const avatar = (platform, cls = 'avatar') => `<span class="${cls}" data-site="${esc(platform || '')}" aria-hidden="true">${glyph(platform)}</span>`;
const FILE_LABEL = { video: 'Video', image: 'Image', audio: 'Sound', thumbnail: 'Thumbnail' };
const STATUS_LABEL = {
  new: 'Not started', queued: 'Waiting', downloading: 'Downloading', done: 'Saved', skipped: 'Already saved',
  failed: 'Failed', cancelled: 'Stopped',
};
const fileUrl = (id) => `${API}/files/${id}`;
const copy = async (text, what) => {
  try { await navigator.clipboard.writeText(text); toast(`${what} copied`); } catch { toast('Couldn’t copy', true); }
};

/* ---------- what to save, remembered between lists ---------- */
function wantPrefs() {
  try { return { video: true, audio: false, thumbnail: true, ...JSON.parse(localStorage.getItem('dlWant') || '{}') }; } catch { return { video: true, audio: false, thumbnail: true }; }
}
const readWant = () => ({ video: $('#want-video').checked, audio: $('#want-audio').checked, thumbnail: $('#want-thumbnail').checked });
function savesText(b) {
  const parts = [b.want_video !== 0 && 'video', b.want_audio && 'sound', b.want_thumbnail !== 0 && 'thumbnail'].filter(Boolean);
  return parts.length ? `Saves ${parts.join(', ')}` : 'Details only';
}

/* ---------- paste links: tell the site as you type ---------- */
function readLinks() {
  const words = $('#links-text').value.split(/\s+/).map((u) => u.trim()).filter(Boolean);
  const found = {};
  let unknown = 0;
  for (const w of words) {
    let host = '';
    try { host = new URL(/^https?:\/\//i.test(w) ? w : `https://${w}`).hostname; } catch { /* not a link */ }
    const key = Object.keys(SITES).find((k) => SITES[k].host.test(host));
    if (key) found[key] = (found[key] || 0) + 1; else unknown += 1;
  }
  return { words, found, unknown };
}

function showDetected() {
  const ta = $('#links-text');
  if (!CSS.supports('field-sizing', 'content')) { ta.style.height = 'auto'; ta.style.height = `${Math.min(ta.scrollHeight, 260)}px`; }
  const { found, unknown } = readLinks();
  const keys = Object.keys(found);
  $$('.sites .site-dot').forEach((d) => d.classList.toggle('hit', keys.includes(d.dataset.site)));
  const chips = keys.map((k) => `<span class="chip" data-site="${k}"><span class="dot"></span>${esc(plural(found[k], `${SITES[k].name} link`))}</span>`);
  if (keys.length > 1) chips.push(`<span class="chip warn">One site at a time: only the ${esc(SITES[keys[0]].name)} links go in this list</span>`);
  if (unknown) chips.push(`<span class="chip warn">${esc(plural(unknown, 'line'))} not recognised</span>`);
  $('#detected').innerHTML = chips.join('');
  $('#links-go').disabled = !keys.length;
}

async function importLinks(e) {
  e.preventDefault();
  const { words, found } = readLinks();
  if (!Object.keys(found).length) { toast('Paste a Facebook, Instagram, TikTok, YouTube or Pinterest link first'); return; }
  const btn = $('#links-go');
  btn.disabled = true;
  btn.textContent = 'Reading links…';
  try {
    const b = await send('/links', 'POST', { urls: words });
    if (b.rejected && b.rejected.length) toast(`${plural(b.rejected.length, 'link')} left out: ${b.rejected[0].why}`);
    $('#links-text').value = '';
    showDetected();
    await openSetup(b);
    refresh();
  } catch (err) {
    toast(err.message, true);
  } finally {
    btn.textContent = 'Continue';
    showDetected();
  }
}

/* ---------- extension file ---------- */
async function importFile(file) {
  if (!file) return;
  if (!/\.json$/i.test(file.name)) { toast('Choose the .json file from the Facebook, Instagram, TikTok, YouTube or Pinterest Chrome extension', true); return; }
  const fd = new FormData();
  fd.append('file', file);
  try {
    const b = await api('/import', { method: 'POST', body: fd });
    await openSetup(b);
    refresh();
  } catch (err) {
    toast(err.message, true);
  }
}

/* ---------- setup: where and what ---------- */
async function openSetup(b) {
  state.batch = b;
  state.pickedPath = '';
  await loadLocations();
  const name = b.source_name || b.slug;
  const s = site(b);
  $('#src-avatar').outerHTML = avatar(b.platform).replace('<span class="avatar"', '<span id="src-avatar" class="avatar"');
  $('#src-name').textContent = name;
  $('#src-meta').textContent = b.slug === 'links'
    ? [s.name, b.file_name].join(' · ')
    : [s.name, b.followers, s.who === '@' ? `@${b.slug}` : s.who ? `${s.who} ${b.slug}` : '', b.file_name].filter(Boolean).join(' · ');
  const c = b.counts;
  const saved = b.already_saved || 0;
  $('#src-counts').innerHTML = `<span class="count">${esc(vids(b, c.total))}</span>`
    + (saved ? `<span class="count ok">${num(saved)} saved before</span>` : '');
  $('#folder-name').value = b.folder_alias || b.slug;
  const want = wantPrefs();
  $('#want-video').checked = want.video;
  $('#want-audio').checked = want.audio;
  $('#want-thumbnail').checked = want.thumbnail;
  // last location used for this page, else the most recent one that is connected
  const recent = state.locations.find((l) => l.available) || state.locations[0];
  fillLocations(b.source_location || (recent && recent.path) || '');
  setMsg('');
  $('#add').hidden = true;
  $('#setup').hidden = false;
  updateSetup();
  $('#composer').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  $('#folder-name').focus({ preventScroll: true });
}

function closeSetup() {
  state.batch = null;
  $('#setup').hidden = true;
  $('#add').hidden = false;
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

function updateSetup() {
  const b = state.batch;
  if (!b) return;
  const loc = $('#loc-select').value.replace(/\/$/, '');
  const name = $('#folder-name').value.trim();
  const want = readWant();
  const sub = [want.audio && 'audio/', want.thumbnail && 'thumbnails/'].filter(Boolean);
  $('#dest-path').innerHTML = loc && name
    ? `${esc(loc)}/<b>${esc(name)}</b>${sub.length ? `<br><span class="muted">+ ${esc(sub.join('  '))}</span>` : ''}`
    : '—';
  const fresh = b.counts.total - (b.already_saved || 0);
  const parts = [want.video && 'video', want.audio && 'sound', want.thumbnail && 'thumbnail'].filter(Boolean);
  $('#setup-start').textContent = want.audio || want.thumbnail || !want.video ? `Save ${vids(b, b.counts.total)}`
    : fresh ? `Download ${vids(b, fresh)}` : 'Mark as saved';
  $('#setup-start').disabled = !parts.length;
  $('#setup-sum').textContent = parts.length ? `${parts.join(', ').replace(/^./, (c) => c.toUpperCase())}${name ? ` → ${name}` : ''}` : 'Choose at least one: video, sound or thumbnail';
}

async function startBatch(e) {
  e.preventDefault();
  const location = $('#loc-select').value;
  const folderName = $('#folder-name').value.trim();
  if (!location) { setMsg('Choose a folder to save into first.'); return; }
  if (!folderName) { setMsg('Give the folder a name.'); return; }
  const want = readWant();
  if (!want.video && !want.audio && !want.thumbnail) { setMsg('Choose at least one: video, sound or thumbnail.'); return; }
  localStorage.setItem('dlWant', JSON.stringify(want));
  const btn = $('#setup-start');
  btn.disabled = true;
  try {
    const r = await send(`/batches/${state.batch.id}/start`, 'POST', {
      location, folder_name: folderName, location_label: $('#loc-label').value.trim(),
      want_video: want.video, want_audio: want.audio, want_thumbnail: want.thumbnail,
    });
    toast(r.queued ? `${vids(state.batch, r.queued)} added to the queue` : 'Nothing new to save');
    state.open.add(state.batch.id);
    closeSetup();
    await Promise.all([refresh(), loadLocations(), poll()]);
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
    toast(err.message, true);
  }
}

function openPicker() {
  $('#picker').showModal();
  browse($('#loc-select').value || '');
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
  box.hidden = !(s.queued + s.downloading > 0) && !s.paused;
  if (box.hidden) return;
  const cur = s.current;
  box.classList.toggle('paused', s.paused);
  $('#now-spin').hidden = s.paused || !cur;
  if (s.paused) {
    $('#now-title').textContent = 'Paused';
    $('#now-sub').textContent = s.pause_reason || `${plural(s.queued, 'post')} waiting`;
  } else if (cur) {
    $('#now-title').textContent = `${cur.stage} · ${cur.media_id}`;
    const size = cur.total ? `${bytes(cur.bytes)} of ${bytes(cur.total)}` : cur.bytes ? bytes(cur.bytes) : '';
    $('#now-sub').textContent = [size, s.queued ? `${num(s.queued)} more waiting` : 'Last one'].filter(Boolean).join(' · ');
  } else {
    $('#now-title').textContent = 'Starting the next one…';
    $('#now-sub').textContent = `${plural(s.queued, 'post')} waiting`;
  }
  const bar = $('#now-bar').parentElement;
  bar.classList.toggle('unknown', !!cur && !cur.total && !s.paused);
  $('#now-bar').style.width = cur && cur.total ? `${Math.round((cur.bytes / cur.total) * 100)}%` : '0%';
  const t = $('#now-toggle');
  t.textContent = s.paused ? 'Resume' : 'Pause';
  t.dataset.act = s.paused ? 'resume' : 'pause';
}

/* ---------- totals ---------- */
function renderStats() {
  const s = state.summary;
  if (!s || !s.posts) { $('#stats').innerHTML = ''; return; }
  const f = s.files || {};
  const tiles = [
    ['Posts saved', num(s.posts)],
    ['Videos', num((f.video || {}).count || 0)],
    ['Sounds', num((f.audio || {}).count || 0)],
    ['On disk', bytes(s.bytes)],
  ];
  $('#stats').innerHTML = tiles.map(([k, v]) => `<div class="stat"><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('');
}

/* ---------- lists ---------- */
function batchState(b) {
  const c = b.counts;
  if (!b.started_at) return { text: 'Not started', cls: 'idle' };
  if (c.queued || c.downloading) return { text: 'Downloading', cls: 'busy' };
  if (c.failed) return { text: `${num(c.failed)} failed`, cls: 'bad' };
  if (c.cancelled) return { text: 'Stopped', cls: 'idle' };
  return { text: 'Finished', cls: 'ok' };
}

function segbar(c) {
  const parts = [['s-done', c.done], ['s-skip', c.skipped], ['s-fail', c.failed], ['s-wait', c.queued + c.downloading]]
    .filter(([, n]) => n > 0).map(([cls, n]) => `<i class="${cls}" style="flex-grow:${n}"></i>`);
  const rest = c.total - c.done - c.skipped - c.failed - c.queued - c.downloading;
  if (rest > 0) parts.push(`<i style="flex-grow:${rest}"></i>`);
  return `<div class="segbar">${parts.join('')}</div>`;
}

function batchHTML(b) {
  const c = b.counts;
  const st = batchState(b);
  const open = state.open.has(b.id);
  const title = b.folder_alias || b.source_name || b.slug;
  const finished = c.done + c.skipped;
  const progress = b.started_at
    ? `${num(finished)} of ${num(c.total)} saved${b.bytes ? ` · ${bytes(b.bytes)}` : ''}`
    : `${vids(b, c.total)} ready`;
  const meta = [site(b).name, b.source_name !== title && b.source_name, b.started_at ? savesText(b) : vids(b, c.total), ago(b.created_at)].filter(Boolean).join(' · ');
  const extra = Math.max(0, c.total - (b.previews || []).length);
  const strip = (b.previews || []).slice(0, 4).map((id) => `<img src="${fileUrl(id)}" alt="" loading="lazy">`).join('')
    + ((b.previews || []).length >= 4 && extra ? `<span class="more">+${compact(extra)}</span>` : '');
  let main = '';
  if (!b.started_at) main = '<button class="btn small primary" data-act="setup">Choose folder & start</button>';
  else if (c.queued) main = '<button class="btn small" data-act="cancel">Stop</button>';
  else if (c.failed) main = `<button class="btn small" data-act="retry">${svg(I.refresh)}Retry failed</button>`;
  return `<article class="batch${open ? ' open' : ''}" data-id="${b.id}">
    <div class="batch-main" data-act="toggle" role="button" tabindex="0" aria-expanded="${open}">
      ${avatar(b.platform)}
      <div class="batch-info">
        <div class="batch-title"><b>${esc(title)}</b><span class="state ${st.cls}">${esc(st.text)}</span></div>
        <div class="batch-meta">${esc(meta)}</div>
        <div class="progress">${segbar(c)}<small>${esc(progress)}</small></div>
      </div>
      <div class="strip" aria-hidden="true">${strip}</div>
      <div class="batch-acts">${main}
        <button class="icon-btn" data-act="menu" aria-label="More for ${esc(title)}" aria-haspopup="menu">${icon('more')}</button>
        ${svg(I.chev, 'ic chev')}
      </div>
    </div>
    ${open ? `<div class="batch-body">${bodyHTML(b)}</div>` : ''}
  </article>`;
}

const SHOW = [['all', 'All'], ['done', 'Saved'], ['failed', 'Failed'], ['waiting', 'Waiting']];
const matches = (it, show) => show === 'all'
  || (show === 'done' && (it.status === 'done' || it.status === 'skipped'))
  || (show === 'failed' && it.status === 'failed')
  || (show === 'waiting' && ['queued', 'downloading', 'new', 'cancelled'].includes(it.status));

function bodyHTML(b) {
  const items = state.items[b.id];
  const show = state.show[b.id] || 'all';
  const c = b.counts;
  const n = { all: c.total, done: c.done + c.skipped, failed: c.failed, waiting: c.queued + c.downloading + c.new + c.cancelled };
  const filters = SHOW.filter(([k]) => k === 'all' || n[k]).map(([k, label]) => `<button type="button" class="${show === k ? 'on' : ''}" data-act="show" data-show="${k}" aria-pressed="${show === k}">${esc(label)} <span class="muted">${num(n[k])}</span></button>`).join('');
  const bar = `<div class="body-bar">
    ${b.folder ? `<span class="path-chip" title="${esc(b.folder)}"><span><bdi>${esc(b.folder)}</bdi></span>
      <button class="icon-btn" data-act="copy" aria-label="Copy folder path">${icon('copy')}</button>
      <button class="icon-btn" data-act="reveal" aria-label="Show in Finder">${icon('folder')}</button></span>` : '<span class="muted">Not started yet: choose where it goes.</span>'}
    <span class="spacer"></span>
    ${c.total > 1 ? `<div class="seg" role="group" aria-label="Show">${filters}</div>` : ''}
    <div class="seg" role="group" aria-label="View">
      <button type="button" class="${state.view === 'grid' ? 'on' : ''}" data-act="view" data-view="grid" aria-label="Grid" aria-pressed="${state.view === 'grid'}">${icon('grid')}</button>
      <button type="button" class="${state.view === 'list' ? 'on' : ''}" data-act="view" data-view="list" aria-label="List" aria-pressed="${state.view === 'list'}">${icon('list')}</button>
    </div>
  </div>`;
  if (!items) return `${bar}<div class="posts">${'<div class="skel" style="aspect-ratio:4/6"></div>'.repeat(Math.min(c.total, 5))}</div>`;
  const shown = items.filter((it) => matches(it, show));
  if (!shown.length) return `${bar}<p class="empty-mini">Nothing here.</p>`;
  return bar + (state.view === 'grid' ? gridHTML(shown) : listHTML(b, shown));
}

const picOf = (it) => (it.files.find((f) => f.kind === 'thumbnail') || it.files.find((f) => f.kind === 'image') || {}).id;
const kindsOf = (it) => [...new Set(it.files.map((f) => f.kind))].filter((k) => k !== 'thumbnail' || !it.files.some((f) => f.kind === 'image'));
const whoOf = (it) => (it.author_username ? `@${it.author_username.replace(/^@/, '')}` : it.author_name || '');

function gridHTML(items, about = (it) => [whoOf(it), day(it.published_at)].filter(Boolean).join(' · ')) {
  return `<div class="posts">${items.map((it) => {
    const pic = picOf(it);
    const kinds = kindsOf(it);
    const views = it.view_count != null ? compact(it.view_count) : it.views || '';
    const sub = about(it);
    return `<button type="button" class="pcard" data-act="post" data-ref="${it.media_ref || ''}" ${it.media_ref ? '' : 'disabled'}>
      <div class="pthumb">
        ${pic ? `<img src="${fileUrl(pic)}" alt="" loading="lazy">` : ''}
        <span class="pst ${it.status}">${esc(STATUS_LABEL[it.status] || it.status)}</span>
        ${kinds.length ? `<span class="badge kinds" title="${esc(kinds.map((k) => FILE_LABEL[k]).join(', '))}">${kinds.map((k) => icon(k)).join('')}</span>` : ''}
        ${it.duration_ms ? `<span class="badge dur">${esc(secs(it.duration_ms))}</span>` : ''}
      </div>
      <div class="pbody">
        <b>${esc(it.m_title || it.title || it.media_id)}</b>
        ${sub ? `<small title="${esc(sub)}">${esc(sub)}</small>` : ''}
        ${it.status === 'failed' ? `<span class="err">${esc(it.error || 'Failed')}</span>`
          : (views || it.like_count != null) ? `<span class="nums">${views ? `<span>${icon('eye')}${esc(views)}</span>` : ''}${it.like_count != null ? `<span>${icon('heart')}${esc(compact(it.like_count))}</span>` : ''}</span>` : ''}
      </div>
    </button>`;
  }).join('')}</div>`;
}

function listHTML(b, items) {
  const unit = site(b).unit;
  return `<div style="overflow-x:auto"><table class="rows"><thead><tr><th></th><th>${esc(unit[0].toUpperCase() + unit.slice(1))}</th><th class="num">Views</th><th class="num">Likes</th>
    <th>Status</th><th>Files</th><th>Note</th></tr></thead><tbody>
    ${items.map((it) => {
    const pic = picOf(it);
    const size = it.files.filter((f) => f.kind === 'video' || f.kind === 'image').reduce((n, f) => n + (f.size_bytes || 0), 0);
    const sub = [whoOf(it), day(it.published_at), secs(it.duration_ms)].filter(Boolean).join(' · ');
    return `<tr class="${it.status}" ${it.media_ref ? `data-act="post" data-ref="${it.media_ref}" tabindex="0"` : ''}>
      <td class="th-img">${pic ? `<img src="${fileUrl(pic)}" alt="" loading="lazy">` : '<span></span>'}</td>
      <td class="ttl"><b>${esc(it.m_title || it.title || it.media_id)}</b><small>${esc(it.media_id)}${sub ? ` · ${esc(sub)}` : ''}</small></td>
      <td class="num">${esc(it.view_count != null ? compact(it.view_count) : it.views || '')}</td>
      <td class="num">${esc(compact(it.like_count))}</td>
      <td><span class="st ${it.status}">${esc(STATUS_LABEL[it.status] || it.status)}</span>${it.quality ? ` <small class="muted">${esc(it.quality)}</small>` : ''}</td>
      <td><span class="fk" title="${esc(kindsOf(it).map((k) => FILE_LABEL[k]).join(', '))}">${kindsOf(it).map((k) => icon(k)).join('')}</span>${size ? `<small class="muted">${esc(bytes(size))}</small>` : ''}</td>
      <td class="why">${esc(it.error || it.note || '')}</td>
    </tr>`;
  }).join('')}</tbody></table></div>`;
}

function renderSites() {
  const have = [...new Set(state.batches.map((b) => b.platform))].filter((p) => SITES[p]);
  if (have.length < 2) { $('#lib-sites').innerHTML = ''; state.site = 'all'; return; }
  if (state.site !== 'all' && !have.includes(state.site)) state.site = 'all';
  $('#lib-sites').innerHTML = `<button type="button" class="${state.site === 'all' ? 'on' : ''}" data-site-filter="all" aria-pressed="${state.site === 'all'}">All</button>`
    + have.map((p) => `<button type="button" data-site="${p}" data-site-filter="${p}" class="${state.site === p ? 'on' : ''}" aria-pressed="${state.site === p}" title="${esc(SITES[p].name)}">${glyph(p)}</button>`).join('');
}

/* ---------- find a video by its number ---------- */
const FIND_FROM = 5; // characters; shorter ones match far too much (the server has the same limit)
const numberish = (q) => q.length >= FIND_FROM && (/^\S+$/.test(q) || /\.\w{2,4}$/.test(q));
let findTimer = 0;

function search(text) {
  state.q = text;
  const q = text.trim();
  clearTimeout(findTimer);
  state.found = numberish(q) ? { q, items: [], busy: true } : null;
  if (state.found) findTimer = setTimeout(() => find(q), 250);
  renderHistory();
}

async function find(q) {
  let found;
  try {
    found = { q, items: (await api(`/find?q=${encodeURIComponent(q)}`)).items };
  } catch (err) {
    found = { q, items: [], error: err.message === 'Not Found' ? 'Restart the app to find videos by number: the one that is running is older than this page.' : err.message };
  }
  if (q !== state.q.trim()) return; // typed on since
  state.found = found;
  renderHistory();
}

function foundHTML(items) {
  const name = (it) => { const b = state.batches.find((x) => x.id === it.batch_id); return b ? b.folder_alias || b.source_name || b.slug : ''; };
  return `<section class="found" aria-label="Videos found"><h3>${plural(items.length, 'video')} found${items.length >= 60 ? ' (the first 60)' : ''}</h3>
    ${gridHTML(items, (it) => [name(it) && `In ${name(it)}`, it.media_id].filter(Boolean).join(' · '))}</section>`;
}

function renderHistory(force = false) {
  const q = state.q.trim().toLowerCase();
  const found = (state.found && state.found.items.filter((it) => state.site === 'all' || it.platform === state.site)) || [];
  const nothing = !state.found ? 'No list matches.' : state.found.busy ? 'Searching…' : state.found.error ? '' : 'No list or video matches.';
  const shown = state.batches.filter((b) => (state.site === 'all' || b.platform === state.site)
    && (!q || [b.folder_alias, b.source_name, b.slug, b.file_name, b.folder, site(b).name].some((v) => (v || '').toLowerCase().includes(q))));
  const key = JSON.stringify([shown, [...state.open], state.show, state.view, [...state.open].map((id) => state.items[id]), found, nothing, state.found?.error]);
  if (!force && key === state.rendered) return;
  state.rendered = key;
  $('#hist-sub').textContent = state.batches.length ? num(state.batches.length) : '';
  const box = $('#history');
  const focused = document.activeElement && box.contains(document.activeElement)
    ? [document.activeElement.closest('[data-id]')?.dataset.id, document.activeElement.dataset.act, document.activeElement.dataset.ref || document.activeElement.dataset.show || document.activeElement.dataset.view] : null;
  if (!state.batches.length) {
    box.innerHTML = `<div class="empty"><span class="tile">${icon('download')}</span><b>Nothing downloaded yet</b>
      <span>Paste links above, or drop a file from the Facebook, Instagram, TikTok, YouTube or Pinterest Chrome extension anywhere on this page.</span></div>`;
  } else {
    box.innerHTML = (state.found?.error ? `<p class="empty-mini">${esc(state.found.error)}</p>` : '')
      + (found.length ? foundHTML(found) : '') + shown.map(batchHTML).join('')
      || `<p class="empty-mini">${nothing}</p>`;
  }
  if (focused && focused[0]) { // keep the keyboard where it was
    const sel = `[data-id="${focused[0]}"] [data-act="${focused[1]}"]${focused[2] ? `[data-ref="${focused[2]}"],[data-id="${focused[0]}"] [data-act="${focused[1]}"][data-show="${focused[2]}"],[data-id="${focused[0]}"] [data-act="${focused[1]}"][data-view="${focused[2]}"]` : ''}`;
    const el = box.querySelector(sel);
    if (el) el.focus({ preventScroll: true });
  }
}

async function refresh() {
  try {
    const [{ batches }, summary] = await Promise.all([api('/batches'), api('/summary')]);
    state.batches = batches;
    state.summary = summary;
    await Promise.all([...state.open].map(async (id) => {
      if (!batches.some((b) => b.id === id)) { state.open.delete(id); return; }
      state.items[id] = (await api(`/batches/${id}`)).items;
    }));
  } catch (err) {
    if (!state.batches.length) $('#history').innerHTML = `<p class="empty-mini">${esc(err.message)}</p>`;
    return;
  }
  renderStats();
  renderSites();
  renderHistory();
}

/* ---------- a list's menu ---------- */
function openMenu(btn, b) {
  const c = b.counts;
  const items = [
    b.folder && ['reveal', 'folder', 'Show in Finder'],
    b.folder && ['copy', 'copy', 'Copy folder path'],
    b.started_at && !(c.queued + c.downloading) && ['fill', 'fill', 'Fill in details, sound…'],
    !b.started_at && ['setup', 'play', 'Choose folder & start'],
    c.failed && ['retry', 'refresh', 'Retry failed'],
    c.queued && ['cancel', 'stop', 'Stop'],
    'hr',
    ['delete', 'trash', 'Remove from list', 'danger'],
  ].filter(Boolean);
  const menu = $('#menu');
  menu.innerHTML = items.map((x) => (x === 'hr' ? '<hr>'
    : `<button type="button" role="menuitem" data-menu="${x[0]}" class="${x[3] || ''}">${icon(x[1])}${esc(x[2])}</button>`)).join('');
  menu.dataset.id = b.id;
  menu.hidden = false;
  const r = btn.getBoundingClientRect();
  const w = menu.offsetWidth;
  const h = menu.offsetHeight;
  menu.style.left = `${Math.max(8, Math.min(r.right - w, innerWidth - w - 8))}px`;
  menu.style.top = `${r.bottom + 6 + h > innerHeight ? r.top - h - 6 : r.bottom + 6}px`;
  menu.opener = btn;
  btn.setAttribute('aria-expanded', 'true');
  menu.querySelector('button').focus();
}

function closeMenu(refocus = false) {
  const menu = $('#menu');
  if (menu.hidden) return;
  menu.hidden = true;
  if (menu.opener) {
    menu.opener.setAttribute('aria-expanded', 'false');
    if (refocus && document.contains(menu.opener)) menu.opener.focus();
  }
}

function askFill() {
  return new Promise((resolve) => {
    const dlg = $('#fill');
    const want = wantPrefs();
    $('#fill-audio').checked = want.audio;
    $('#fill-thumbnail').checked = want.thumbnail;
    const done = (v) => { dlg.onclose = null; if (dlg.open) dlg.close(); resolve(v); };
    $('#fill-yes').onclick = () => done({ want_audio: $('#fill-audio').checked, want_thumbnail: $('#fill-thumbnail').checked });
    $('#fill-no').onclick = () => done(null);
    dlg.onclose = () => done(null);
    dlg.showModal();
  });
}

async function act(name, id, el) {
  const b = state.batches.find((x) => x.id === id);
  if (!b) return;
  try {
    switch (name) {
      case 'toggle':
        if (state.open.has(id)) state.open.delete(id);
        else {
          state.open.add(id);
          renderHistory(true);
          state.items[id] = (await api(`/batches/${id}`)).items;
        }
        renderHistory(true);
        return;
      case 'menu': openMenu(el, b); return;
      case 'show': state.show[id] = el.dataset.show; renderHistory(true); return;
      case 'view':
        state.view = el.dataset.view;
        localStorage.setItem('dlView', state.view);
        renderHistory(true);
        return;
      case 'post': if (el.dataset.ref) await showPost(Number(el.dataset.ref)); return;
      case 'copy': await copy(b.folder, 'Folder path'); return;
      case 'setup':
        await openSetup(await api(`/batches/${id}`));
        return;
      case 'reveal': await send(`/batches/${id}/reveal`, 'POST'); return;
      case 'retry': toast(`Retrying ${plural((await send(`/batches/${id}/retry`, 'POST')).queued, site(b).unit)}`); break;
      case 'cancel': toast(`${plural((await send(`/batches/${id}/cancel`, 'POST')).cancelled, site(b).unit)} stopped`); break;
      case 'fill': {
        const want = await askFill();
        if (!want) return;
        toast(`${plural((await send(`/batches/${id}/fill`, 'POST', want)).queued, site(b).unit)} queued to fill in`);
        state.open.add(id);
        break;
      }
      case 'delete':
        if (!(await confirmBox('Remove this list?', `“${b.folder_alias || b.source_name || b.slug}” and its records leave this page. Downloaded files stay in their folder.`, 'Remove'))) return;
        await send(`/batches/${id}`, 'DELETE');
        state.open.delete(id);
        if (state.batch && state.batch.id === id) closeSetup();
        toast('List removed');
        break;
      default: return;
    }
  } catch (err) {
    toast(err.message, true);
  }
  await Promise.all([refresh(), poll()]);
}

/* ---------- one post's details ---------- */
function sparkline(points) {
  if (points.length < 2) return '';
  const xs = points.map((p) => p[0]);
  const ys = points.map((p) => p[1]);
  const [x0, x1] = [Math.min(...xs), Math.max(...xs)];
  const [y0, y1] = [Math.min(...ys), Math.max(...ys)];
  if (y1 === y0) return '<p class="spark-flat">No change between reads yet.</p>';
  const X = (x) => (x1 === x0 ? 0 : ((x - x0) / (x1 - x0)) * 300);
  const Y = (y) => (y1 === y0 ? 28 : 52 - ((y - y0) / (y1 - y0)) * 46);
  const d = points.map((p, i) => `${i ? 'L' : 'M'}${X(p[0]).toFixed(1)} ${Y(p[1]).toFixed(1)}`).join(' ');
  return `<svg class="spark" viewBox="0 0 300 56" preserveAspectRatio="none" aria-hidden="true"><path class="area" d="${d} L300 56 L0 56 Z"/><path class="line" d="${d}"/></svg>`;
}

async function showPost(ref) {
  let m;
  try { m = await api(`/media/${ref}`); } catch (err) { toast(err.message, true); return; }
  const a = m.author || {};
  const pic = m.files.find((f) => f.kind === 'thumbnail') || m.files.find((f) => f.kind === 'image');
  const row = (k, v) => (v === null || v === undefined || v === '' ? '' : `<dt>${esc(k)}</dt><dd>${v}</dd>`);
  const link = (u) => (u ? `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(u.replace(/^https?:\/\/(www\.)?/, ''))}</a>` : '');
  const tiles = [['Views', m.view_count], ['Likes', m.like_count], ['Comments', m.comment_count], ['Shares', m.share_count], ['Saves', m.save_count]]
    .filter(([, v]) => v != null).map(([k, v]) => `<div><small>${esc(k)}</small><b title="${esc(num(v))}">${esc(compact(v))}</b></div>`).join('');
  const tagText = (t) => `${t.kind === 'hashtag' ? '#' : t.kind === 'mention' || t.kind === 'tagged' ? '@' : ''}${t.tag}`;
  const tags = m.tags.map((t) => `<span class="count" data-kind="${esc(t.kind)}" title="${esc(t.kind)}">${esc(tagText(t))}</span>`).join('');
  const info = [m.kind, m.product !== m.kind && m.product, secs(m.duration_ms), m.width && `${m.width} × ${m.height}`].filter(Boolean).join(' · ');
  const views = m.stats.filter((s) => s.view_count != null).map((s) => [s.captured_at, s.view_count]);
  const likes = m.stats.filter((s) => s.like_count != null).map((s) => [s.captured_at, s.like_count]);
  const trend = views.length >= 2 ? ['Views', views] : likes.length >= 2 ? ['Likes', likes] : null;
  const fileRow = (f) => {
    const d = [bytes(f.size_bytes), f.width && `${f.width}×${f.height}`, secs(f.duration_ms), [f.video_codec, f.audio_codec].filter(Boolean).join(' + '), f.quality && f.quality !== 'Image' && f.quality].filter(Boolean).join(' · ');
    return `<div class="file"><span class="t-ic">${icon(f.kind)}</span>
      <div class="file-text"><code title="${esc(f.path)}">${esc(f.file_name)}</code><small>${esc(FILE_LABEL[f.kind] || f.kind)}${d ? ` · ${esc(d)}` : ''}</small></div>
      <button class="icon-btn" type="button" data-copy="${esc(f.path)}" aria-label="Copy path of ${esc(f.file_name)}">${icon('copy')}</button></div>`;
  };

  $('#post-site').outerHTML = avatar(m.platform, 'avatar small').replace('<span class="avatar small"', '<span id="post-site" class="avatar small"');
  $('#post-title').textContent = `${SITES[m.platform]?.name || m.platform} · ${m.media_id}`;
  const open = $('#post-open');
  open.href = m.canonical_url || m.page_url || '#';
  open.hidden = !(m.canonical_url || m.page_url);
  $('#post-body').innerHTML = `
    <div class="hero">
      ${pic ? `<img src="${fileUrl(pic.id)}" alt="">` : '<span class="noimg"></span>'}
      <div>
        <h3>${esc(m.title || m.media_id)}</h3>
        <div class="when">${esc([m.published_at && `Posted ${when(m.published_at)}`, info].filter(Boolean).join(' · '))}</div>
        ${m.description && m.description.trim() !== (m.title || '').trim() ? `<p class="caption">${esc(m.description)}</p>` : ''}
      </div>
    </div>
    ${tiles ? `<div class="tiles">${tiles}</div>` : ''}
    ${a.id ? `<div class="sect"><h4>Posted by</h4>
      <div class="who">${avatar(m.platform)}
        <div class="who-text"><b>${esc(a.name || a.username || a.author_key)}${a.verified ? svg(I.verified, 'ic verified') : ''}</b>
          <small>${esc([a.username && `@${a.username.replace(/^@/, '')}`, a.followers != null && `${compact(a.followers)} followers`,
            a.posts_count != null && `${compact(a.posts_count)} posts`, a.likes_total != null && `${compact(a.likes_total)} likes`].filter(Boolean).join(' · '))}</small></div>
        ${a.url ? `<a class="btn small" href="${esc(a.url)}" target="_blank" rel="noopener noreferrer">Profile</a>` : ''}
      </div>${a.bio ? `<p class="bio">${esc(a.bio)}</p>` : ''}</div>` : ''}
    ${m.files.length ? `<div class="sect"><h4>Files</h4><div class="files">${m.files.map(fileRow).join('')}</div></div>` : ''}
    ${tags ? `<div class="sect"><h4>Tags</h4><div class="tags">${tags}</div></div>` : ''}
    <div class="sect"><h4>More</h4><dl class="kv">
      ${row('Sound', esc([m.music_title, m.music_artist].filter(Boolean).join(' · ')))}
      ${row('Original sound', m.music_original == null ? '' : m.music_original ? 'Yes' : 'No')}
      ${row('Place', esc(m.location || ''))}
      ${row('Category', esc(m.category || ''))}
      ${row('Language', esc(m.language || ''))}
      ${row('Links to', link(m.link_url))}
      ${row('Page', link(m.canonical_url || m.page_url))}
      ${row('Details read', esc(when(m.details_at)))}
    </dl></div>
    ${m.stats.length ? `<div class="sect"><h4>Counts over time${trend ? ` · ${esc(trend[0])}` : ''}</h4>${trend ? sparkline(trend[1]) : ''}
      <table class="hist"><thead><tr><th>When</th><th>From</th><th>Views</th><th>Likes</th><th>Comments</th><th>Shares</th></tr></thead><tbody>
      ${m.stats.slice().reverse().map((s) => `<tr><td>${esc(when(s.captured_at))}</td><td>${s.origin === 'export' ? 'Extension' : 'Page'}</td>
        <td>${esc(s.views_text || (s.view_count != null ? num(s.view_count) : '—'))}</td><td>${s.like_count != null ? esc(num(s.like_count)) : '—'}</td>
        <td>${s.comment_count != null ? esc(num(s.comment_count)) : '—'}</td><td>${s.share_count != null ? esc(num(s.share_count)) : '—'}</td></tr>`).join('')}
      </tbody></table></div>` : ''}`;
  const dlg = $('#post');
  if (!dlg.open) dlg.showModal();
  $('#post-body').scrollTop = 0;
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
    : '<p class="muted">Folders you download into show up here, so you can pick them again quickly.</p>';
}

/* ---------- wire up ---------- */
function init() {
  $$('.sites .site-dot').forEach((d) => { d.innerHTML = glyph(d.dataset.site); });

  // paste links
  const ta = $('#links-text');
  ta.addEventListener('input', showDetected);
  ta.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); if (!$('#links-go').disabled) $('#links').requestSubmit(); }
  });
  $('#links').addEventListener('submit', importLinks);

  // extension file: button, or drop anywhere
  const input = $('#file');
  $('#pick-file').addEventListener('click', () => input.click());
  input.addEventListener('change', () => { importFile(input.files[0]); input.value = ''; });
  let depth = 0;
  const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes('Files');
  window.addEventListener('dragenter', (e) => { if (!hasFiles(e)) return; e.preventDefault(); depth += 1; $('#dropzone').hidden = false; });
  window.addEventListener('dragover', (e) => { if (hasFiles(e)) e.preventDefault(); });
  window.addEventListener('dragleave', () => { depth = Math.max(0, depth - 1); if (!depth) $('#dropzone').hidden = true; });
  window.addEventListener('drop', (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    depth = 0;
    $('#dropzone').hidden = true;
    importFile(e.dataTransfer.files[0]);
  });

  // setup
  $('#setup').addEventListener('submit', startBatch);
  $('#setup-cancel').addEventListener('click', closeSetup);
  $('#setup-back').addEventListener('click', closeSetup);
  $('#loc-select').addEventListener('change', () => { syncLabel(); updateSetup(); });
  $('#folder-name').addEventListener('input', updateSetup);
  ['#want-video', '#want-audio', '#want-thumbnail'].forEach((id) => $(id).addEventListener('change', updateSetup));
  $('#loc-browse').addEventListener('click', openPicker);

  // folder picker
  $('#pk-list').addEventListener('click', (e) => { const b = e.target.closest('[data-path]'); if (b) browse(b.dataset.path); });
  $('#pk-up').addEventListener('click', () => browse(picker.parent || ''));
  $('#pk-places').addEventListener('click', () => browse(''));
  $('#pk-path').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); browse(e.target.value.trim()); } });
  $('#pk-cancel').addEventListener('click', () => $('#picker').close());
  $('#pk-choose').addEventListener('click', () => {
    state.pickedPath = picker.path;
    $('#picker').close();
    fillLocations(picker.path);
    updateSetup();
  });

  // now downloading
  $('#now-toggle').addEventListener('click', async (e) => {
    await send(`/${e.currentTarget.dataset.act}`, 'POST');
    poll();
  });

  // lists
  const hist = $('#history');
  hist.addEventListener('click', (e) => {
    const el = e.target.closest('[data-act]');
    const card = e.target.closest('[data-id]');
    if (el && el.closest('.found')) { if (el.dataset.ref) showPost(Number(el.dataset.ref)).catch((err) => toast(err.message, true)); return; }
    if (el && card) act(el.dataset.act, Number(card.dataset.id), el);
  });
  hist.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    const el = e.target;
    if (!el.matches('.batch-main, tr[data-act]')) return;
    e.preventDefault();
    act(el.dataset.act, Number(el.closest('[data-id]').dataset.id), el);
  });
  $('#lib-search').addEventListener('input', (e) => search(e.target.value));
  $('#lib-sites').addEventListener('click', (e) => {
    const b = e.target.closest('[data-site-filter]');
    if (!b) return;
    state.site = b.dataset.siteFilter;
    renderSites();
    renderHistory();
  });

  // menu
  const menu = $('#menu');
  menu.addEventListener('click', (e) => {
    const b = e.target.closest('[data-menu]');
    if (!b) return;
    const id = Number(menu.dataset.id);
    closeMenu();
    act(b.dataset.menu, id, b);
  });
  menu.addEventListener('keydown', (e) => {
    const items = $$('button', menu);
    const i = items.indexOf(document.activeElement);
    if (e.key === 'ArrowDown') { e.preventDefault(); items[(i + 1) % items.length].focus(); }
    if (e.key === 'ArrowUp') { e.preventDefault(); items[(i - 1 + items.length) % items.length].focus(); }
    if (e.key === 'Tab') closeMenu();
  });
  document.addEventListener('pointerdown', (e) => { if (!menu.hidden && !menu.contains(e.target) && !e.target.closest('[data-act="menu"]')) closeMenu(); });
  window.addEventListener('scroll', () => closeMenu(), { passive: true });
  window.addEventListener('resize', () => closeMenu());

  // post details
  $('#post-close').addEventListener('click', () => $('#post').close());
  $('#post').addEventListener('click', (e) => {
    if (e.target === e.currentTarget) { $('#post').close(); return; } // the backdrop
    const c = e.target.closest('[data-copy]');
    if (c) copy(c.dataset.copy, 'File path');
  });

  // keys
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !menu.hidden) { closeMenu(true); return; }
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName) || document.querySelector('dialog[open]');
    if (e.key === '/' && !typing) { e.preventDefault(); $('#lib-search').focus(); }
  });

  // saved locations
  $('#locs').addEventListener('change', async (e) => {
    const row = e.target.closest('[data-loc]');
    if (!row || e.target.tagName !== 'INPUT') return;
    try {
      await send(`/locations/${row.dataset.loc}`, 'PATCH', { label: e.target.value.trim() });
      toast('Location name saved');
      await loadLocations();
      if (state.batch) fillLocations($('#loc-select').value);
    } catch (err) { toast(err.message, true); }
  });
  $('#locs').addEventListener('click', async (e) => {
    const b = e.target.closest('[data-act="forget"]');
    if (!b) return;
    try {
      await send(`/locations/${b.closest('[data-loc]').dataset.loc}`, 'DELETE');
      await loadLocations();
      if (state.batch) fillLocations($('#loc-select').value);
    } catch (err) { toast(err.message, true); }
  });

  $('#history').innerHTML = '<div class="skel row"></div><div class="skel row"></div><div class="skel row"></div>';
  showDetected();
  loadLocations();
  tick();
}

// Refresh often while something downloads, rarely when idle
async function tick() {
  await Promise.all([poll(), refresh()]);
  const s = state.status;
  setTimeout(tick, s && s.queued + s.downloading > 0 ? 1500 : 6000);
}

init();
