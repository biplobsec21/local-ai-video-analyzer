/* Platforms → Videos and Playlists: every video of the channel with its real state on YouTube, the uploads on their way
   there, the channel's playlists, and the sync that reads it all from YouTube (app/platforms/sync.py). A video or a
   playlist opens in the side panel. */
import { esc } from '../../shared/html.js';
import { $, API, ago, api, ask, bytes, count, ext, icon, openSide, paint, plural, renderSide, secs, send, sideKind,
  toast, when } from './util.js';
import { isScheduled, retimeButton, retimeFor, retimeSection } from './retime.js';

const PAGE = 40; // rows shown at first
const STALE = 6 * 3600; // opening a channel synced longer ago than this syncs it by itself

const lib = {
  account: null,
  items: null, // null = loading; the videos of the last sync
  playlists: undefined, // null = no sync has read them yet; undefined = not loaded, or the server is too old to say
  uploads: [],
  sync: null, // { running, synced_at, history }
  old: false, // the running server is older than this page: it can't sync yet
  error: '',
  filter: 'all',
  day: '', // upload time: a key of DAYS, or one day as 2026-12-17
  hour: null, // and the hour of the day, 0 to 23
  q: '',
  sort: localStorage.getItem('pfSort') || 'newest',
  shown: PAGE,
};
let deps = { onUploadChange: () => {}, onSignedOut: () => {}, onSynced: () => {}, onHero: () => {}, reelName: () => '' };

export const syncState = () => lib.sync;
export const serverIsOld = () => lib.old;

/* ---------- states ---------- */
const STATE = {
  public: ['Public', 'ok', 'globe', 'Everyone can watch it.'],
  unlisted: ['Unlisted', '', 'link', 'Only people with the link can watch it.'],
  private: ['Private', '', 'lock', 'Only you, and people you invite, can watch it.'],
  scheduled: ['Scheduled', 'info', 'clock', 'YouTube keeps it private until its time, then makes it public.'],
  processing: ['Processing', 'info', 'clock', 'YouTube is still preparing the video.'],
  rejected: ['Rejected', 'bad', 'x', 'YouTube didn’t accept this video.'],
  removed: ['Removed', 'bad', 'trash', 'This video isn’t on YouTube any more.'],
};
export const stateName = (s) => STATE[s]?.[0] || s;

const PROBLEM = {
  duplicate: 'It is the same as a video already on YouTube.', copyright: 'Copyright.', claim: 'A copyright claim.',
  trademark: 'Trademark.', inappropriate: 'YouTube found it inappropriate.', legal: 'A legal reason.',
  length: 'It is too long for this channel.', termsOfUse: 'It breaks YouTube’s terms.',
  uploaderAccountClosed: 'The channel’s account was closed.', uploaderAccountSuspended: 'The channel’s account was suspended.',
  codec: 'YouTube can’t read its video format.', conversion: 'YouTube couldn’t convert it.', emptyFile: 'The file was empty.',
  invalidFile: 'YouTube can’t read the file.', tooSmall: 'The file is too small.', uploadAborted: 'The upload was cut off.',
};

/* The rows: YouTube's videos, plus uploads from here that no sync has seen yet (as they were sent). */
function rows() {
  const byVideo = new Map(lib.uploads.filter((u) => u.video_id).map((u) => [u.video_id, u]));
  const out = (lib.items || []).map((v) => {
    const up = byVideo.get(v.id) || null;
    return { ...v, up, title: v.title || up?.title || 'Untitled', time: Date.parse(v.published_at) / 1000 || up?.finished_at || 0,
      pic: v.thumbnail || (up?.thumbnail_path ? `${API}/uploads/${up.id}/thumbnail.jpg` : '') };
  }).filter((r) => r.state !== 'removed' || r.up); // removed, and taken off the list here: nothing left to show
  const known = new Set(out.map((r) => r.id));
  for (const u of lib.uploads) {
    if (u.status !== 'done' || !u.video_id || known.has(u.video_id)) continue;
    const soon = u.publish_at && u.publish_at * 1000 > Date.now();
    out.push({ id: u.video_id, up: u, title: u.title, state: soon ? 'scheduled' : u.privacy, unsynced: true, late: false,
      publish_at: soon ? new Date(u.publish_at * 1000).toISOString() : null, time: u.finished_at || u.created_at,
      pic: u.thumbnail_path ? `${API}/uploads/${u.id}/thumbnail.jpg` : '', url: u.url, studio_url: u.studio_url });
  }
  return out;
}

const needsLook = (r) => r.late || r.state === 'removed' || r.state === 'rejected' || r.up?.thumbnail_status === 'failed';
const FILTERS = [
  ['all', 'All', () => true],
  ['public', 'Public', (r) => r.state === 'public'],
  ['scheduled', 'Scheduled', (r) => r.state === 'scheduled'],
  ['private', 'Private', (r) => r.state === 'private'],
  ['unlisted', 'Unlisted', (r) => r.state === 'unlisted'],
  ['look', 'Needs a look', needsLook],
  ['here', 'From this app', (r) => Boolean(r.up)],
];
const SORT = {
  newest: ['Newest first', (a, b) => b.time - a.time],
  oldest: ['Oldest first', (a, b) => a.time - b.time],
  views: ['Most viewed', (a, b) => (b.views || 0) - (a.views || 0)],
  title: ['Title A–Z', (a, b) => a.title.localeCompare(b.title)],
};

/* For the notes above the list: how many videos need something. */
export const lateCount = () => rows().filter((r) => r.late).length;
export function showFilter(f, anyTime = false) {
  Object.assign(lib, { filter: f, q: '', shown: PAGE, ...(anyTime ? { day: '', hour: null } : {}) });
  renderLibrary();
}

/* ---------- upload time ----------
   A video's time is when it was uploaded or made public; for a scheduled one, when it goes public (what its row says). */
const timeOf = (r) => new Date(r.state === 'scheduled' && r.publish_at ? r.publish_at : r.time * 1000);
const dayStart = (back = 0) => { const d = new Date(); return new Date(d.getFullYear(), d.getMonth(), d.getDate() - back); };
const between = (from, to) => (t) => t >= from && t < to;
const DAYS = {
  today: ['Today', () => between(dayStart(), dayStart(-1))],
  yesterday: ['Yesterday', () => between(dayStart(1), dayStart())],
  week: ['Last 7 days', () => between(dayStart(6), new Date())],
  month: ['Last 30 days', () => between(dayStart(29), new Date())],
  next: ['Coming up', () => (t) => t > new Date()],
};
function onDay() {
  if (!lib.day) return () => true;
  if (DAYS[lib.day]) return DAYS[lib.day][1]();
  const [y, m, d] = lib.day.split('-').map(Number);
  return between(new Date(y, m - 1, d), new Date(y, m - 1, d + 1));
}
const atHour = (t) => lib.hour === null || t.getHours() === lib.hour;
const hourName = (h) => new Date(2000, 0, 1, h).toLocaleTimeString(undefined, { hour: 'numeric', hour12: true });
const dayName = () => DAYS[lib.day]?.[0] || new Date(`${lib.day}T00:00`).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
const timeName = () => [lib.day && dayName(), lib.hour !== null && hourName(lib.hour)].filter(Boolean).join(' · ');

function setTime(change) {
  Object.assign(lib, change, { shown: PAGE });
  renderLibrary();
}

/* The pill, and the choices under it. Each choice says how many videos it leaves with the rest of what is chosen. */
function renderTime(list) {
  const on = Boolean(lib.day) || lib.hour !== null;
  paint($('#lib-time'), `<button type="button" class="time-pill ${on ? 'on' : ''}" data-k="time" popovertarget="time-menu" aria-haspopup="dialog"
      aria-label="Upload time: ${on ? esc(timeName()) : 'any'}">${icon('clock')}<span>${on ? esc(timeName()) : 'Upload time'}</span>${icon('down')}</button>
    ${on ? `<button type="button" class="icon-btn" id="time-clear" title="Any time" aria-label="Show any upload time">${icon('x')}</button>` : ''}`);
  const choice = (attr, v, name, n, sel, title = '') => `<button type="button" class="time-opt" ${attr}="${v}" data-k="${attr}-${v}" aria-pressed="${sel}"
      ${title ? `title="${esc(title)}"` : ''}>${esc(name)}${n === null ? '' : ` <em>${n}</em>`}</button>`;
  const times = list.map(timeOf);
  const hours = new Map();
  times.filter(onDay()).forEach((t) => hours.set(t.getHours(), (hours.get(t.getHours()) || 0) + 1));
  if (lib.hour !== null && !hours.has(lib.hour)) hours.set(lib.hour, 0);
  paint($('#time-days'), choice('data-day', '', 'Any day', null, !lib.day)
    + Object.entries(DAYS).map(([k, [name, test]]) => choice('data-day', k, name, times.filter(atHour).filter(test()).length, lib.day === k)).join(''));
  paint($('#time-hours'), choice('data-hour', '', 'Any hour', null, lib.hour === null)
    + [...hours].sort(([a], [b]) => a - b).map(([h, n]) => choice('data-hour', h, hourName(h), n, lib.hour === h, `From ${hourName(h)} to ${hourName(h + 1)}`)).join(''));
  const date = $('#time-date');
  const own = DAYS[lib.day] ? '' : lib.day;
  if (date.value !== own && document.activeElement !== date) date.value = own;
}

function placeTimeMenu() {
  const at = $('#lib-time').getBoundingClientRect();
  const menu = $('#time-menu');
  const left = Math.max(12, Math.min(at.left, document.documentElement.clientWidth - menu.offsetWidth - 12));
  Object.assign(menu.style, { left: `${left + window.scrollX}px`, top: `${at.bottom + window.scrollY + 6}px` });
}

function pill(r) {
  if (r.late) return `<span class="pill warn">${icon('warn')}Still private</span>`;
  const [name, tone, ic] = STATE[r.state] || [r.state, '', 'lock'];
  return `<span class="pill ${tone}">${icon(ic)}${esc(name)}</span>`;
}

/* ---------- the view ---------- */
export function libraryView() {
  return `<div id="lib-busy"></div>
    <div class="card lib">
      <div id="lib-bar" class="lib-bar" hidden>
        <div id="lib-filters" class="chips" role="group" aria-label="Show"></div>
        <div class="lib-tools">
          <div id="lib-time" class="time"></div>
          <label class="search">${icon('search')}<input id="lib-q" type="search" placeholder="Search titles or file names" aria-label="Search titles or file names" autocomplete="off"><kbd aria-hidden="true">/</kbd></label>
          <select id="lib-sort" aria-label="Sort">${Object.entries(SORT).map(([k, [n]]) => `<option value="${k}" ${k === lib.sort ? 'selected' : ''}>${n}</option>`).join('')}</select>
        </div>
      </div>
      <div id="lib-list"></div>
    </div>
    <div id="time-menu" class="time-menu" popover role="dialog" aria-label="Upload time">
      <section><h4>Day</h4><div id="time-days" class="time-opts"></div>
        <label class="time-date">One day <input id="time-date" type="date"></label></section>
      <section><h4>Time of day</h4><div id="time-hours" class="time-opts"></div></section>
      <p class="muted small">When a video was uploaded or made public. For a scheduled one, when it goes public.</p>
    </div>`;
}

export function renderLibrary() {
  const el = $('#lib-list');
  if (!el) return;
  renderBusy();
  const all = rows();
  $('#lib-bar').hidden = !all.length;
  const q = lib.q.trim().toLowerCase();
  const inState = FILTERS.find(([k]) => k === lib.filter)[2];
  const found = all.filter((r) => !q || `${r.title} ${r.up?.file_name || ''}`.toLowerCase().includes(q));
  renderTime(found.filter(inState));
  const onTime = onDay();
  const timed = (list) => list.filter((r) => { const t = timeOf(r); return onTime(t) && atHour(t); });
  const active = FILTERS.filter(([k, , fn]) => k === 'all' || k === lib.filter || all.some(fn)).map(([k, n, fn]) => [k, n, timed(all).filter(fn).length]);
  paint($('#lib-filters'), active.map(([k, n, c]) => `<button type="button" class="chip-btn ${k === 'look' ? 'look' : ''}" data-k="f-${k}"
      data-filter="${k}" aria-pressed="${k === lib.filter}">${n} <em>${c}</em></button>`).join(''));
  if ($('#lib-q').value !== lib.q && document.activeElement !== $('#lib-q')) $('#lib-q').value = lib.q;

  if (!all.length) { paint(el, emptyView()); return; }
  const list = timed(found).filter(inState).sort(SORT[lib.sort]?.[1] || SORT.newest[1]);
  if (!list.length) {
    paint(el, `<div class="blank small-blank"><p>No video matches.</p><button class="btn small" type="button" data-filter="all" data-any-time>Show all ${all.length}</button></div>`);
    return;
  }
  paint(el, `<ul class="vlist">${list.slice(0, lib.shown).map(rowView).join('')}</ul>
    ${list.length > lib.shown ? `<div class="more"><button id="lib-more" class="btn" type="button">Show ${Math.min(PAGE, list.length - lib.shown)} more</button></div>` : ''}`);
}

function emptyView() {
  if (lib.items === null && !lib.error) {
    return `<div class="vlist skel-list" aria-label="Loading videos">${'<div class="vrow skel"><span class="vpic"></span><span class="vtext"><i></i><i></i></span></div>'.repeat(5)}</div>`;
  }
  const off = lib.account?.status !== 'connected';
  if (lib.error) return `<div class="blank">${icon('warn')}<h3>Couldn’t load the videos</h3><p>${esc(lib.error)}</p><button id="lib-retry" class="btn" type="button">Try again</button></div>`;
  if (lib.sync?.running) return `<div class="blank"><span class="spin"></span><h3>Reading the channel from YouTube</h3><p>Its videos show here in a moment.</p></div>`;
  if (off) return `<div class="blank">${icon('lock')}<h3>The sign-in ended</h3><p>Connect the channel again to see its videos and upload to it.</p></div>`;
  if (!lib.sync?.synced_at && !lib.old) {
    return `<div class="blank">${icon('refresh')}<h3>Not synced yet</h3><p>Sync to bring in this channel’s videos with their visibility and views. It only reads from YouTube.</p>
      <button class="btn primary" type="button" data-sync>Sync with YouTube</button></div>`;
  }
  return `<div class="blank">${icon('up')}<h3>No videos on this channel yet</h3><p>Upload a reel or any video on this Mac. Uploads carry on in the background, even if you leave this page.</p>
    <button class="btn primary up-open" type="button">${icon('up')} Upload a video</button></div>`;
}

function rowView(r) {
  const bits = [
    r.state === 'scheduled' && r.publish_at ? `Goes public ${when(r.publish_at)}` : r.late ? `Was due ${when(r.due * 1000)}` : ago(r.time),
    r.duration ? secs(r.duration) : '', r.up ? 'From this app' : '',
  ].filter(Boolean);
  const th = r.up?.thumbnail_status;
  const note = th === 'waiting' ? '<span class="vnote">Thumbnail: waiting for YouTube to finish processing</span>'
    : th === 'failed' ? '<span class="vnote bad">Thumbnail not set</span>' : '';
  return `<li><button type="button" class="vrow" data-video="${esc(r.id)}" data-k="v-${esc(r.id)}">
      <span class="vpic">${r.pic ? `<img src="${esc(r.pic)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : icon('img')}</span>
      <span class="vtext"><b>${esc(r.title)}</b><small>${bits.map(esc).join(' · ')}</small>${note}</span>
      ${pill(r)}
      <span class="vviews" title="Views">${r.views == null ? '' : `${icon('eye')}${count(r.views)}<span class="sr"> views</span>`}</span>
      <span class="vgo">${icon('next')}</span>
    </button></li>`;
}

/* ---------- playlists ---------- */
export const playlistsView = () => '<div class="card pls"><div id="pl-list"></div></div>';

const PRIVACY_PILL = (p) => pill({ state: p || 'private' });
const own = (id) => rows().find((r) => r.id === id);
/* YouTube gives an empty or private playlist a grey "no thumbnail" picture: its first video's says more. */
const coverOf = (p) => (p.thumbnail && !p.thumbnail.includes('no_thumbnail') ? p.thumbnail : p.items.map((v) => own(v.id)?.pic || v.thumbnail).find(Boolean) || '');

function renderPlaylists() {
  const el = $('#pl-list');
  if (!el) return;
  const list = lib.playlists;
  if (list?.length) {
    paint(el, `<ul class="pl-grid">${list.map((p) => {
      const pic = coverOf(p);
      return `<li><button type="button" class="pl" data-playlist="${esc(p.id)}" data-k="pl-${esc(p.id)}">
        <span class="pl-pic">${pic ? `<img src="${esc(pic)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : icon('list')}<span class="pl-n">${icon('list')}${plural(p.count ?? p.items.length, 'video')}</span></span>
        <b>${esc(p.title || 'Untitled')}</b>${PRIVACY_PILL(p.privacy)}</button></li>`;
    }).join('')}</ul>`);
    return;
  }
  const blank = (ic, h, p, more = '') => paint(el, `<div class="blank">${ic}<h3>${h}</h3><p>${p}</p>${more}</div>`);
  const on = lib.account?.status === 'connected';
  if (lib.error) blank(icon('warn'), 'Couldn’t load the playlists', esc(lib.error));
  else if (lib.items === null) blank('<span class="spin"></span>', 'Loading the playlists', '');
  else if (lib.old || list === undefined) blank(icon('refresh'), 'Restart the app to see playlists', 'The app that is running is older than this page. What is waiting in its queues carries on after a restart.');
  else if (lib.sync?.running) blank('<span class="spin"></span>', 'Reading the playlists from YouTube', 'They show here in a moment.');
  else if (list === null) blank(icon('refresh'), 'Playlists aren’t synced yet', on ? 'Sync to bring them in. It only reads from YouTube.' : 'Connect the channel again, then sync to bring them in.', on ? '<button class="btn primary" type="button" data-sync>Sync with YouTube</button>' : '');
  else blank(icon('list'), 'No playlists on this channel yet', 'Make one in YouTube Studio, then sync to see it here.',
    ext(`https://studio.youtube.com/channel/${lib.account.account_id}/playlists`, 'Playlists in Studio', 'btn'));
}

sideKind('playlist', (id) => {
  const p = lib.playlists?.find((x) => x.id === id);
  if (!p) return null;
  const pic = coverOf(p);
  const more = (p.count || 0) - p.items.length;
  return { title: p.title || 'Untitled', body: `
    <div class="side-pic">${pic ? `<img src="${esc(pic)}" alt="" referrerpolicy="no-referrer">` : icon('list')}</div>
    <div class="side-acts">${ext(p.url, 'Open on YouTube', 'btn')}${ext(p.studio_url, 'Edit in Studio', 'btn')}</div>
    <p class="pl-facts">${PRIVACY_PILL(p.privacy)}<span class="muted">${plural(p.count ?? p.items.length, 'video')}${p.published_at ? ` · made ${ago(p.published_at)}` : ''}</span></p>
    ${p.description ? `<p class="pl-about">${esc(p.description)}</p>` : ''}
    <section><h3>Videos</h3>${p.items.length ? `<ol class="changes pl-items">${p.items.map((v, i) => {
    const r = own(v.id);
    const vp = r?.pic || v.thumbnail;
    const inner = `<span class="pl-no tnum">${i + 1}</span><span class="vpic">${vp ? `<img src="${esc(vp)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : icon('img')}</span>
      <span class="vtext"><b>${esc(r?.title || v.title || 'Untitled')}</b><small>${r ? `${esc(stateName(r.state))}${r.state === 'scheduled' && r.publish_at ? `, ${esc(when(r.publish_at))}` : ''}${r.views == null ? '' : ` · ${plural(count(r.views), 'view')}`}` : esc(v.channel ? `By ${v.channel}` : 'Not available')}</small></span>`;
    return `<li>${r ? `<button type="button" data-video="${esc(v.id)}">${inner}${icon('next')}</button>` : `<div>${inner}</div>`}</li>`;
  }).join('')}</ol>` : '<p class="muted">Nothing is in it yet.</p>'}
    ${more > 0 && p.items.length ? `<p class="muted small">${plural(more, 'more video')} on YouTube.</p>` : ''}</section>` };
});

/* ---------- uploads on their way, or stopped ---------- */
const BUSY = { queued: ['Waiting', ''], uploading: ['Uploading', 'info'], failed: ['Failed', 'bad'], canceled: ['Canceled', ''] };
function renderBusy() {
  const list = lib.uploads.filter((u) => BUSY[u.status]);
  paint($('#lib-busy'), !list.length ? '' : `<section class="card busy" aria-labelledby="busy-h"><h3 id="busy-h">Uploads</h3>
    ${list.map((u) => {
    const [label, tone] = BUSY[u.status];
    const pct = u.file_size ? Math.min(100, Math.round((u.bytes_sent / u.file_size) * 100)) : 0;
    const going = u.status === 'uploading' || u.status === 'queued';
    return `<article class="up" data-id="${u.id}">
        <div class="up-text"><b title="${esc(u.file_path)}">${esc(u.title)}</b>
          <small class="muted tnum">${u.status === 'uploading' ? `${pct}% · ${bytes(u.bytes_sent)} of ${bytes(u.file_size)}`
    : u.status === 'queued' ? (u.bytes_sent ? `Paused at ${pct}%` : 'Starts after the one before it') : `${bytes(u.file_size)} · ${ago(u.finished_at || u.created_at)}`} · ${u.publish_at ? `goes public ${esc(when(u.publish_at * 1000))}` : esc(u.privacy)}</small>
          ${going ? `<div class="bar" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100" aria-label="Upload of ${esc(u.title)}"><span style="width:${pct}%"></span></div>` : ''}
          ${u.error ? `<p class="up-err">${esc(u.error)}</p>` : ''}</div>
        <span class="pill ${tone}">${label}</span>
        <div class="up-acts">${going ? `<button class="btn small" data-act="cancel" data-k="c-${u.id}" type="button">Cancel</button>`
    : `<button class="btn small" data-act="retry" data-k="r-${u.id}" type="button">Try again</button>
          <button class="icon-btn" data-act="remove" data-k="x-${u.id}" type="button" title="Remove from this list" aria-label="Remove ${esc(u.title)} from this list">${icon('x')}</button>`}</div>
      </article>`;
  }).join('')}</section>`);
}

/* ---------- one video, in the side panel ---------- */
sideKind('video', (id) => {
  const r = rows().find((x) => x.id === id);
  if (!r) return null;
  retimeFor(id);
  const u = r.up;
  const [, , , meaning] = STATE[r.state] || ['', '', '', ''];
  const fact = (k, v) => (v ? `<div><dt>${k}</dt><dd>${v}</dd></div>` : '');
  const gone = r.state === 'removed';
  const inLists = (lib.playlists || []).filter((p) => p.items.some((v) => v.id === id));
  const help = r.late ? `<p class="callout warn">${icon('warn')}<span>It was due to go public ${esc(when(r.due * 1000))}, but YouTube still has it
      private. That happens while your Google API project isn’t audited. Open it in Studio and set it to Public.</span></p>`
    : r.state === 'rejected' ? `<p class="callout bad">${icon('warn')}<span>${esc(PROBLEM[r.problem] || 'YouTube didn’t accept this video.')} Studio says more.</span></p>`
      : gone ? `<p class="callout bad">${icon('trash')}<span>It was deleted on YouTube. The upload below is only this app’s record of it.</span></p>` : '';
  const thumb = !u ? '' : u.thumbnail_status === 'set' ? `<span class="ok">${icon('check')} Custom thumbnail set</span>`
    : u.thumbnail_status === 'waiting' ? '<span class="spin"></span> Waiting for YouTube to finish processing the video'
      : u.thumbnail_status === 'failed' ? `<span class="bad">Not set: ${esc(u.thumbnail_error || 'unknown error')}</span>` : 'Picked by YouTube';
  const reel = u?.project_id ? deps.reelName(u.project_id) : '';
  return { title: r.title, body: `
    <div class="side-pic">${r.pic ? `<img src="${esc(r.pic)}" alt="" referrerpolicy="no-referrer">` : icon('img')}</div>
    <div class="side-acts">${gone ? '' : `${ext(r.url, 'Watch', 'btn')}${ext(r.studio_url, 'Edit in Studio', 'btn')}${retimeButton(r)}`}</div>
    ${help}
    ${gone ? '' : `<dl class="nums">
      <div><dt>Views</dt><dd>${count(r.views)}</dd></div><div><dt>Likes</dt><dd>${count(r.likes)}</dd></div>
      <div><dt>Comments</dt><dd>${count(r.comments)}</dd></div><div><dt>Length</dt><dd>${secs(r.duration) || '—'}</dd></div></dl>`}
    <section><h3>On YouTube</h3><dl class="facts">
      ${fact('Visibility', `${pill(r)}${help ? '' : `<small>${meaning}</small>`}`)}
      ${fact('Goes public', isScheduled(r) ? esc(when(r.publish_at)) : '')}
      ${fact(r.state === 'public' ? 'Published' : 'Added', gone ? '' : esc(when(r.time * 1000)))}
      ${fact('Checked', r.unsynced ? 'Not yet: this is how it was sent. Sync to see how it is now.' : ago(r.synced_at))}
    </dl></section>
    ${retimeSection(r, lib.account)}
    ${inLists.length ? `<section><h3>In playlists</h3><div class="side-acts">${inLists.map((p) => `<button type="button" class="btn small" data-playlist="${esc(p.id)}" data-k="in-${esc(p.id)}">${icon('list')} ${esc(p.title)}</button>`).join('')}</div></section>` : ''}
    ${u ? `<section data-id="${u.id}"><h3>Uploaded from here</h3><dl class="facts">
      ${fact('Sent', `${esc(when((u.finished_at || u.created_at) * 1000))} as ${u.publish_at ? `scheduled for ${esc(when(u.publish_at * 1000))}` : esc(u.privacy)}`)}
      ${fact('Title then', u.title !== r.title ? esc(u.title) : '')}
      ${fact('Reel', esc(reel))}
      ${fact('File', `<span title="${esc(u.file_path)}">${esc(u.file_name)}</span><small>${bytes(u.file_size)}</small>`)}
      ${fact('Thumbnail', thumb)}
      ${fact('Note', u.error ? esc(u.error) : '')}
    </dl>
    <div class="side-acts">
      ${!gone && (u.project_id || u.thumbnail_path) && u.thumbnail_status !== 'waiting' ? `<button class="btn small" data-act="thumb" data-k="side-thumb" type="button" title="Send the current thumbnail (the reel's, or the one next to the file) to this video">${icon('img')} ${u.thumbnail_status === 'set' ? 'Send new thumbnail' : 'Send thumbnail'}</button>` : ''}
      <button class="btn small" data-act="remove" data-k="side-remove" type="button">${icon('x')} Remove from upload list</button>
    </div>
    <p class="muted small">Removing it here doesn’t touch the video on YouTube.</p></section>` : ''}` };
});

/* ---------- sync ---------- */
const STAGE = { waiting: 'Waiting for its turn', channel: 'Reading the channel', list: 'Finding its videos', videos: 'Checking each video', playlists: 'Reading the playlists', saving: 'Saving' };

/* The line under the channel: progress, the last sync, or why it failed. */
export function syncLine() {
  const s = lib.sync;
  if (lib.old) return `<span class="sync-text warn">${icon('warn')}<span>Restart the app to turn on syncing. What is waiting in its queues carries on after that.</span></span>`;
  if (!s) return '<span class="sync-text muted">Checking the last sync…</span>';
  if (s.running) {
    const { stage, done, total } = s.running;
    const pct = stage === 'videos' && total ? 30 + (done / total) * 45
      : stage === 'playlists' ? 75 + (total ? done / total : 0) * 20 : { waiting: 2, channel: 8, list: 20, videos: 30, saving: 97 }[stage] || 5;
    return `<span class="sync-text"><b>${STAGE[stage] || 'Syncing'}…</b>${total && stage !== 'channel' ? ` <span class="muted tnum">${Math.min(done, total)} of ${total}</span>` : ''}</span>
      <span class="bar" role="progressbar" aria-label="Sync with YouTube" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(pct)}"><span style="width:${pct}%"></span></span>`;
  }
  // signed out: the note above the channel says what to do
  if (lib.account.status !== 'connected') return `<span class="sync-text muted">${s.synced_at ? `Last synced ${ago(s.synced_at)}` : 'Not synced yet'}</span>`;
  const last = s.history[0];
  if (last?.error) {
    return `<button type="button" class="sync-text bad" data-k="sync-open" data-side="sync">${icon('warn')}<span>Last sync failed: ${esc(last.error)}</span></button>
      ${last.error_kind === 'sign_in' ? '<button id="yt-reconnect" class="btn small" type="button">Connect again</button>' : ''}`;
  }
  if (!s.synced_at) return '<span class="sync-text muted">Not synced yet</span>';
  const n = last.result.changes?.length || 0;
  return `<button type="button" class="sync-text" data-k="sync-open" data-side="sync"><i class="dot ok"></i><span>Synced ${ago(s.synced_at)} · ${n ? plural(n, 'change') : 'nothing changed'}</span>${icon('next')}</button>`;
}

const changeText = (c) => ({
  new: `New on YouTube${c.to ? `, ${stateName(c.to).toLowerCase()}` : ''}`,
  removed: 'Removed from YouTube',
  state: `${stateName(c.from)} → <b>${stateName(c.to)}</b>`,
  title: `Renamed from “${esc(c.from)}”`,
  schedule: `Now goes public ${c.to ? esc(when(c.to)) : ''}`,
  playlist_new: `New playlist, ${plural(c.to || 0, 'video')}`,
  playlist_removed: 'Playlist removed from YouTube',
  playlist_title: `Playlist renamed from “${esc(c.from || '')}”`,
  playlist_state: `Playlist: ${stateName(c.from)} → <b>${stateName(c.to)}</b>`,
  playlist_videos: `Playlist: ${[c.added && `${plural(c.added, 'video')} added`, c.removed && `${plural(c.removed, 'video')} taken out`].filter(Boolean).join(', ')}`,
})[c.kind] || '';

function result(s) {
  if (s.error) return `<p class="callout bad">${icon('warn')}<span>${esc(s.error)} Nothing was changed here.</span></p>`;
  const r = s.result;
  const sums = [r.first ? `First sync: ${plural(r.videos, 'video')} found` : `${plural(r.videos, 'video')} checked`,
    r.playlists ? plural(r.playlists, 'playlist') : '',
    r.views_gained ? `${count(r.views_gained)} more views` : '',
    r.followers ? `${r.followers > 0 ? '+' : '−'}${plural(Math.abs(r.followers), 'subscriber')}` : ''].filter(Boolean);
  const known = new Set(rows().map((x) => x.id));
  return `<p class="muted">${sums.join(' · ')}</p>
    ${r.changes.length ? `<ul class="changes">${r.changes.slice(0, 100).map((c) => {
    const inner = `<span class="vtext"><b>${esc(c.title || 'Untitled')}</b><small>${changeText(c)}</small></span>`;
    if (lib.playlists?.some((p) => p.id === c.playlist_id)) return `<li><button type="button" data-playlist="${esc(c.playlist_id)}">${inner}${icon('next')}</button></li>`;
    return `<li>${known.has(c.video_id) ? `<button type="button" data-video="${esc(c.video_id)}">${inner}${icon('next')}</button>` : `<div>${inner}</div>`}</li>`;
  }).join('')}</ul>` : '<p>Nothing changed since the sync before.</p>'}`;
}

sideKind('sync', () => {
  const s = lib.sync;
  if (!s) return null;
  const [last, ...earlier] = s.history;
  const busy = Boolean(s.running);
  const off = busy || lib.account.status !== 'connected';
  return { title: 'Sync with YouTube', body: `
    <div class="side-acts">
      <button type="button" class="btn primary" data-sync data-k="side-sync" ${off ? 'disabled' : ''}>${busy ? '<span class="spin"></span> Syncing…' : `${icon('refresh')} Sync this channel`}</button>
      ${deps.channels() > 1 ? `<button id="sync-all" type="button" class="btn" data-k="side-all" ${busy ? 'disabled' : ''}>Sync all ${deps.channels()} channels</button>` : ''}
    </div>
    ${last ? `<section><h3>Last sync · ${ago(last.finished_at)}</h3>${result(last)}</section>` : ''}
    ${earlier.length ? `<section><h3>Earlier</h3>${earlier.map((e) => `<details class="earlier"><summary>${esc(when(e.finished_at * 1000))}
        <small class="${e.error ? 'bad' : 'muted'}">${e.error ? 'failed' : plural(e.result.changes.length, 'change')}</small></summary>${result(e)}</details>`).join('')}</section>` : ''}
    <section class="muted small side-note">
      <p>Sync reads the channel’s details, the list of its videos, and each video’s visibility, scheduled time, views, likes and comments, and its playlists.
        It never changes or deletes anything on YouTube. A channel also syncs by itself when you open it after ${STALE / 3600} hours.</p>
      ${last?.calls ? `<p>The last sync made ${plural(last.calls, 'request')} of the 10,000 YouTube gives your project each day.</p>` : ''}
    </section>` };
});

export async function startSync(quiet = false) {
  const a = lib.account;
  if (!a || a.status !== 'connected' || lib.old || lib.sync?.running) return;
  try {
    const d = await send(`/youtube/accounts/${a.id}/sync`, 'POST');
    if (lib.account?.id !== a.id) return;
    lib.sync = { history: [], synced_at: null, ...lib.sync, running: d.running || { stage: 'waiting', done: 0, total: null } };
    redraw();
    follow(a.id, quiet);
  } catch (err) {
    if (!quiet) toast(err.message, true);
    if (err.status === 409) deps.onSignedOut(); // the sign-in ended since the page was loaded
  }
}

async function syncAll() {
  try {
    const d = await send('/youtube/sync', 'POST');
    toast(`Syncing ${plural(d.accounts.length, 'channel')}`);
    const id = lib.account.id;
    lib.sync = await api(`/youtube/accounts/${id}/sync`);
    redraw();
    follow(id, false);
  } catch (err) {
    toast(err.message, true);
  }
}

/* Watch a running sync until it's done, then show what it found. */
async function follow(id, quiet) {
  clearTimeout(follow.timer);
  if (lib.account?.id !== id) return;
  let s = null;
  try { s = await api(`/youtube/accounts/${id}/sync`); } catch { /* asked again below */ }
  if (lib.account?.id !== id) return;
  if (!s || s.running) {
    if (s) { lib.sync = s; redraw(); }
    follow.timer = setTimeout(() => follow(id, quiet), s ? 600 : 3000);
    return;
  }
  lib.sync = s;
  const last = s.history[0];
  if (last && !last.error) await loadItems();
  if (lib.account?.id !== id) return;
  redraw();
  deps.onSynced(s.account, last);
  if (!last || (quiet && !last.error && !last.result.changes.length)) return;
  if (last.error) { if (!quiet && s.account.status === 'connected') toast(last.error, true); return; }
  const n = last.result.changes.length;
  toast(n ? `Synced: ${plural(n, 'change')}` : 'Synced: nothing changed');
}

function redraw() {
  renderLibrary();
  renderPlaylists();
  renderSide();
  deps.onHero();
}

/* ---------- loading ---------- */
async function loadItems() {
  const id = lib.account.id;
  try {
    const d = await api(`/youtube/accounts/${id}/library`);
    if (lib.account?.id === id) { lib.items = d.items; lib.playlists = d.playlists; lib.error = ''; }
  } catch (err) {
    if (lib.account?.id === id) { lib.error = err.message; lib.items = lib.items || []; }
  }
}

/* The server was started before this page was updated: it has the plain list of recent videos, but no sync. */
async function loadOld(a) {
  lib.old = true;
  lib.items = [];
  redraw();
  if (a.status !== 'connected') return;
  try {
    const d = await api(`/youtube/accounts/${a.id}/videos?limit=50`);
    if (lib.account?.id !== a.id) return;
    lib.items = d.items.map((v) => ({ ...v, duration: null, state: v.privacy || 'private', late: false, synced_at: Date.now() / 1000,
      studio_url: `https://studio.youtube.com/video/${v.id}/edit` }));
  } catch { /* the uploads from here still show */ }
  redraw();
}

export async function openLibrary(account) {
  Object.assign(lib, { account, items: null, playlists: undefined, uploads: [], sync: null, error: '', filter: 'all', day: '', hour: null, q: '', shown: PAGE });
  clearTimeout(follow.timer);
  redraw();
  let s = null;
  try {
    s = await api(`/youtube/accounts/${account.id}/sync`);
  } catch (err) {
    if (lib.account?.id !== account.id) return;
    if (err.status === 404 || err.status === 405) { loadOld(account); return; }
    Object.assign(lib, { error: err.message, items: [], sync: { running: null, synced_at: null, history: [] } });
    redraw();
    return;
  }
  if (lib.account?.id !== account.id) return;
  lib.old = false;
  lib.sync = s;
  await loadItems();
  if (lib.account?.id !== account.id) return;
  redraw();
  deps.onSynced(null, null);
  const now = Date.now() / 1000;
  const tried = s.history[0]?.finished_at || 0;
  if (s.running) follow(account.id, true);
  else if ((now - (s.synced_at || 0) > STALE && (now - tried > 1800 || account.signed_in_at > tried))
    || (lib.playlists === null && s.synced_at && !s.history[0]?.error)) startSync(true); // (synced before playlists were read)
}

/* A scheduled video moved to a new time from here (retime.js): as YouTube now has it, without waiting for a sync. */
export function setPublishAt(videoId, iso, at) {
  const v = (lib.items || []).find((x) => x.id === videoId);
  if (v) v.publish_at = iso; // the upload keeps the time it was sent with
  else lib.uploads.filter((u) => u.video_id === videoId).forEach((u) => { u.publish_at = at; }); // not synced yet
  renderLibrary();
  renderSide();
}

/* The same channel with new details (signed in again, say). */
export function setAccount(account) { lib.account = account; }

export function setUploads(list) {
  lib.uploads = list;
  renderLibrary();
  renderSide();
}

/* ---------- events ---------- */
async function uploadAction(btn) {
  const id = btn.closest('[data-id]').dataset.id;
  const act = btn.dataset.act;
  try {
    if (act === 'cancel') {
      if (!(await ask('Cancel this upload?', 'What was sent so far is dropped. You can start it again later.', 'Cancel upload'))) return;
      await send(`/uploads/${id}/cancel`, 'POST');
    } else if (act === 'retry') {
      await send(`/uploads/${id}/retry`, 'POST');
    } else if (act === 'remove') {
      await api(`/uploads/${id}`, { method: 'DELETE' });
      toast('Removed from the upload list');
    } else if (act === 'thumb') {
      await send(`/uploads/${id}/thumbnail`, 'POST');
      toast('The thumbnail will be sent in a moment.');
    }
    deps.onUploadChange(act);
  } catch (err) {
    toast(err.message, true);
  }
}

export function bindLibrary(d) {
  deps = { ...deps, ...d };
  document.addEventListener('click', (e) => {
    const t = e.target.closest('button');
    if (!t) return;
    if (t.dataset.act) uploadAction(t);
    else if (t.dataset.video) openSide('video', t.dataset.video);
    else if (t.dataset.playlist) openSide('playlist', t.dataset.playlist);
    else if (t.dataset.day !== undefined) setTime({ day: t.dataset.day });
    else if (t.dataset.hour !== undefined) setTime({ hour: t.dataset.hour === '' ? null : Number(t.dataset.hour) });
    else if (t.id === 'time-clear') { setTime({ day: '', hour: null }); $('.time-pill').focus(); }
    else if (t.dataset.filter) showFilter(t.dataset.filter, t.dataset.anyTime !== undefined);
    else if (t.dataset.sync !== undefined) startSync();
    else if (t.id === 'sync-all') syncAll();
    else if (t.id === 'lib-more') { lib.shown += PAGE; renderLibrary(); }
    else if (t.id === 'lib-retry') openLibrary(lib.account);
  });
  document.addEventListener('input', (e) => {
    if (e.target.id === 'lib-q') { lib.q = e.target.value; lib.shown = PAGE; renderLibrary(); }
  });
  document.addEventListener('change', (e) => {
    if (e.target.id === 'lib-sort') { lib.sort = e.target.value; localStorage.setItem('pfSort', lib.sort); renderLibrary(); }
  });
  document.addEventListener('change', (e) => {
    if (e.target.id === 'time-date') setTime({ day: e.target.value });
  });
  // toggle doesn't bubble; the menu is redrawn with each channel
  document.addEventListener('toggle', (e) => {
    if (e.target.id !== 'time-menu') return;
    if (e.newState === 'open') placeTimeMenu();
    else if (document.activeElement === document.body) $('.time-pill')?.focus({ preventScroll: true }); // the pill was redrawn
  }, true);
  window.addEventListener('resize', () => { if ($('#time-menu')?.matches(':popover-open')) placeTimeMenu(); });
  document.addEventListener('keydown', (e) => {
    const q = $('#lib-q');
    if (e.key === '/' && q?.offsetParent && !document.querySelector('dialog[open]') && !e.target.matches('input, textarea, select')) { e.preventDefault(); q.focus(); }
    if (e.key === 'Escape' && e.target === q && q.value) { q.value = ''; lib.q = ''; renderLibrary(); }
  });
  // "5 min ago" moves on
  setInterval(() => { if (!document.hidden && lib.account && !lib.sync?.running) { renderLibrary(); deps.onHero(); } }, 30000);
}
