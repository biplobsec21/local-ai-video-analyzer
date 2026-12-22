/* Exported Items: every finished video on this Mac by folder, with the channels and playlists it is on. An item is
   known by its checksum, so a renamed, moved or copied file is still the same one (app/exported/). One video is uploaded
   on the Platforms page; several at once, to several channels, from here (bulk.js). */
import { esc } from '../../shared/html.js';
import { foldButton, isOpen, nested, parents, setOpen, tree } from './folders.js';
import { batchLine, bindBulk, renderBatch, renderPicks, tickBox } from './bulk.js';
import { $, ago, api, ask, bindSide, bytes, count, ext, icon, openExternal, openSide, paint, plural, renderSide, secs, send,
  sideKind, svg, toast, when } from '../platforms/util.js';

const ROOT = '/api/exported-items';
const PAGE = 60; // rows shown at first
const ASK = new URLSearchParams(location.search);

const state = {
  items: null, // null = loading
  channels: [],
  folders: [],
  tree: tree([]), // the same, as they lie in each other
  checked: 0, // when the folders were last looked through (ms)
  sync: null, // what was there before a sync, to say what it changed
  series: [], // folders with a list of their shorts (index.csv): [{folder, file, zone, rows}]
  scan: null,
  syncing: false,
  limit: null,
  error: '',
  // what is shown; kept in the address, so going back from an upload shows the same list
  folder: ASK.get('folder') || '',
  show: ASK.get('show') || 'all',
  channel: Number(ASK.get('channel')) || 0, // 0 = any
  playlist: ASK.get('playlist') || '',
  theme: ASK.get('theme') || '', // in a series
  view: localStorage.getItem('exSeriesView') || 'plan', // a series as: plan | calendar | files
  sort: localStorage.getItem('exSort') || 'newest',
  q: '',
  shown: PAGE,
};

/* ---------- what an item is ---------- */
const STATE = {
  public: ['Public', 'ok', 'globe'], unlisted: ['Unlisted', '', 'link'], private: ['Private', '', 'lock'], scheduled: ['Scheduled', 'info', 'clock'],
  processing: ['Processing', 'info', 'clock'], rejected: ['Rejected', 'bad', 'x'], removed: ['Removed', 'bad', 'trash'],
  queued: ['Waiting to upload', 'info', 'clock'], uploading: ['Uploading', 'info', 'up'], failed: ['Upload failed', 'bad', 'warn'],
  draft: ['Draft', '', 'lock'], // a Facebook reel saved as a draft, until the Page's next sync
};
const NOT_THERE = new Set(['removed', 'rejected', 'failed']);
const isThere = (u) => !NOT_THERE.has(u.state);
const chan = (id) => state.channels.find((c) => c.id === id) || {};
const chanName = (id) => chan(id).title || chan(id).handle || 'a channel';
const ups = (it) => it.uploads.filter((u) => !state.channel || u.account_id === state.channel);
const isOn = (it) => ups(it).some(isThere);
const inFolder = (it, f) => it.files.some((x) => x.folder === f || x.folder.startsWith(`${f}/`));

const SHOW = [
  ['all', 'All', () => true],
  ['on', 'Uploaded', isOn],
  ['off', 'Not uploaded', (it) => !isOn(it) && !it.gone],
  ['scheduled', 'Scheduled', (it) => ups(it).some((u) => u.state === 'scheduled')],
  ['loose', 'In no playlist', (it) => isOn(it) && ups(it).filter(isThere).every((u) => u.playlists && !u.playlists.length)],
  ['look', 'Needs a look', (it) => it.gone || (it.older.length && !isOn(it)) || (ups(it).some((u) => !isThere(u)) && !isOn(it))],
];
const SORT = {
  newest: ['Newest first', (a, b) => b.at - a.at],
  oldest: ['Oldest first', (a, b) => a.at - b.at],
  name: ['Name A–Z', (a, b) => a.name.localeCompare(b.name, undefined, { numeric: true })],
  size: ['Biggest first', (a, b) => b.size - a.size],
};
const shortSum = (s) => (s.startsWith('upload-') ? '' : s.slice(0, 8));
const folderName = (path) => state.tree.by.get(path)?.name.split('/').pop() || path.split('/').pop();

function found(it) {
  const q = state.q.trim().toLowerCase();
  const r = rowOf.get(it.checksum);
  return !q || [it.name, it.checksum, it.reel?.name, r?.title, r?.theme, ...it.files.map((f) => f.name), ...it.uploads.map((u) => u.title)].some((t) => t?.toLowerCase().includes(q));
}

/* ---------- a series: a folder with a list of its shorts (app/series.py) ---------- */
const byChecksum = new Map(); // checksum -> item
const rowOf = new Map(); // checksum -> its line in a series list
function index() {
  byChecksum.clear();
  rowOf.clear();
  for (const it of state.items || []) byChecksum.set(it.checksum, it);
  for (const s of state.series) for (const r of s.rows) if (r.checksum) rowOf.set(r.checksum, r);
}
const seriesHere = () => state.series.find((s) => s.folder === state.folder) || null;
const isSeries = (path) => state.series.some((s) => s.folder === path);
const calendarIcon = () => svg('<rect x="4" y="5.5" width="16" height="14.5" rx="2.5"/><path d="M4 10.5h16M8.5 3.5v4M15.5 3.5v4"/>');
const RS = { // how a planned short stands: [name, tone, icon]
  up: ['Uploaded', 'ok', 'check'], sched: ['Scheduled', 'info', 'clock'], going: ['Uploading', 'info', 'up'],
  late: ['Late', 'warn', 'warn'], todo: ['Planned', '', 'clock'], missing: ['Video not found', 'bad', 'x'],
};
function rowState(r) {
  const it = r.checksum && byChecksum.get(r.checksum);
  if (!it || it.gone) return 'missing';
  const mine = ups(it).filter(isThere);
  if (mine.some((u) => ['public', 'private', 'unlisted'].includes(u.state))) return 'up';
  if (mine.some((u) => u.state === 'scheduled')) return 'sched';
  if (mine.length) return 'going';
  return r.at && r.at * 1000 < Date.now() ? 'late' : 'todo';
}
const DAY = 86400000;
const midnight = (ms) => { const d = new Date(ms); d.setHours(0, 0, 0, 0); return d.getTime(); };
const dayKey = (at) => (at ? String(midnight(at * 1000)) : 'none');
function dayName(at) {
  const ms = at * 1000;
  const away = Math.round((midnight(ms) - midnight(Date.now())) / DAY);
  const date = new Date(ms).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });
  return ({ '-1': 'Yesterday', 0: 'Today', 1: 'Tomorrow' })[away] ? `${({ '-1': 'Yesterday', 0: 'Today', 1: 'Tomorrow' })[away]} · ${date}` : date;
}
const clock = (at) => new Date(at * 1000).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
const shortDate = (at) => new Date(at * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
const seriesPic = (r) => (r.thumbnail ? `<img src="${ROOT}/series-picture?path=${encodeURIComponent(r.thumbnail)}" alt="" loading="lazy">`
  : r.checksum ? `<img src="${ROOT}/${r.checksum}/picture.jpg" alt="" loading="lazy">` : icon('img'));
const rowPill = (r) => { const [n, tone, ic] = RS[r.st]; return `<span class="pill ${tone}">${icon(ic)}${n}</span>`; };
const rowUpload = (r) => (r.item && !isOn(r.item) && !r.item.gone
  ? `<a class="btn small xup" href="${uploadUrl(r.item)}" data-upload="${state.channel || ''}" aria-label="Upload ${esc(r.title)}">${icon('up')} Upload</a>` : '');

function seriesRows(s) {
  const show = SHOW.find(([k]) => k === state.show)?.[2] || (() => true);
  const q = state.q.trim().toLowerCase();
  return s.rows.map((r) => ({ ...r, item: r.checksum ? byChecksum.get(r.checksum) : null, st: rowState(r) }))
    .filter((r) => (r.item ? show(r.item) && inPlaylist(r.item) : state.show === 'all' && !state.playlist)
      && (!state.theme || r.theme === state.theme)
      && (!q || [r.title, r.theme, String(r.number), r.video.split('/').pop()].some((t) => t?.toLowerCase().includes(q))));
}

function renderSeries(s) {
  const el = $('#series');
  if (!s) { paint(el, ''); return; }
  const all = s.rows.map((r) => ({ ...r, st: rowState(r) }));
  const n = (k) => all.filter((r) => r.st === k).length;
  const done = n('up') + n('sched'); // on YouTube, as the folders count it
  const next = all.find((r) => r.st === 'late') || all.find((r) => r.st === 'todo');
  const dated = all.filter((r) => r.at);
  const span = dated.length ? ` · ${shortDate(dated[0].at)} – ${shortDate(dated[dated.length - 1].at)}` : '';
  const parts = [['up', 'live'], ['sched', 'scheduled'], ['going', 'uploading'], ['late', 'late'], ['missing', 'not found']];
  const themes = Object.entries(all.reduce((m, r) => (r.theme ? { ...m, [r.theme]: (m[r.theme] || 0) + 1 } : m), {})).sort((a, b) => b[1] - a[1]);
  const view = (k, label, ic) => `<button type="button" data-view="${k}" data-k="vw-${k}" aria-pressed="${state.view === k}">${ic}${label}</button>`;
  paint(el, `<div class="shead">
      <div class="shead-top">
        <div class="grow"><h2>${esc(s.folder.split('/').pop())}</h2>
          <p class="muted">${plural(all.length, 'short')}${esc(span)} · from ${esc(s.file)}</p></div>
        <div class="vswitch" role="group" aria-label="Show the series as">${view('plan', 'Plan', icon('list'))}${view('calendar', 'Calendar', calendarIcon())}${view('files', 'Files', icon('folder'))}</div>
      </div>
      <div class="sbar" role="img" aria-label="${done} of ${all.length} uploaded">${parts.map(([k]) => (n(k) ? `<i class="st-${k}" style="width:${(n(k) / all.length) * 100}%"></i>` : '')).join('')}</div>
      <div class="sstats"><span><b>${done}</b> of ${all.length} uploaded</span>${parts.filter(([k]) => n(k)).map(([k, w]) => `<span class="key st-${k}"><i></i>${n(k)} ${w}</span>`).join('')}
        <span class="key"><i></i>${all.length - done - n('going') - n('missing')} to go</span></div>
      ${next ? `<div class="snext"><span class="snext-pic">${seriesPic(next)}</span><span class="grow"><small class="${next.st === 'late' ? 'warn-text' : 'muted'}">${next.st === 'late' ? 'Late: was planned for' : 'Next up'} ${next.at ? esc(dayName(next.at)) + ', ' + esc(clock(next.at)) : ''}</small>
        <b>${next.number}. ${esc(next.title)}</b></span>${rowUpload({ ...next, item: byChecksum.get(next.checksum) })}</div>` : done === all.length ? `<p class="sdone">${icon('check')} Every short of this series is uploaded.</p>` : ''}
      ${themes.length > 1 ? `<div class="themes" role="group" aria-label="Theme"><button type="button" class="chip-btn" data-theme="" data-k="th-" aria-pressed="${!state.theme}">All themes</button>${themes.map(([t, c]) => `<button type="button" class="chip-btn" data-theme="${esc(t)}" data-k="th-${esc(t)}" aria-pressed="${state.theme === t}">${esc(t)} <em>${c}</em></button>`).join('')}</div>` : ''}
    </div>`);
}

function planView(rows) {
  const groups = [];
  for (const r of rows) {
    const k = dayKey(r.at);
    if (groups.at(-1)?.k !== k) groups.push({ k, at: r.at, rows: [] });
    groups.at(-1).rows.push(r);
  }
  const today = dayKey(Date.now() / 1000);
  return `<div class="sp-list">${groups.map((g) => `<section class="sp-day ${g.k === today ? 'is-today' : ''}"><h3>${g.at ? esc(dayName(g.at)) : 'No date'}</h3>
    <ul>${g.rows.map((r) => `<li class="prow st-${r.st}">${tickBox(r.item, r.title)}<button type="button" class="pmain" ${r.item ? `data-item="${esc(r.item.checksum)}"` : 'disabled'} data-k="pr-${r.number}">
      <span class="pnum">${r.number}</span><span class="ppic">${seriesPic(r)}</span>
      <span class="ptext"><b>${esc(r.title)}</b><small>${[r.at ? esc(clock(r.at)) : '', r.theme ? `<span class="theme">${esc(r.theme)}</span>` : '', r.seconds || r.item?.duration ? secs(r.seconds || r.item.duration) : '', esc(r.video.split('/').pop())].filter(Boolean).join('<span class="dot-sep"> · </span>')}</small></span>
      ${rowPill(r)}</button>${rowUpload(r)}</li>`).join('')}</ul></section>`).join('')}</div>`;
}

function calendarView(rows) {
  const dated = rows.filter((r) => r.at);
  const byDay = new Map();
  for (const r of dated) byDay.set(dayKey(r.at), [...(byDay.get(dayKey(r.at)) || []), r]);
  const months = [];
  if (dated.length) {
    const first = new Date(Math.min(...dated.map((r) => r.at)) * 1000);
    const last = new Date(Math.max(...dated.map((r) => r.at)) * 1000);
    for (let d = new Date(first.getFullYear(), first.getMonth(), 1); d <= last; d = new Date(d.getFullYear(), d.getMonth() + 1, 1)) months.push(d);
  }
  const monday = new Date(2024, 0, 1); // a Monday
  const weekdays = [...Array(7)].map((_, i) => new Date(monday.getTime() + i * DAY).toLocaleDateString(undefined, { weekday: 'short' }));
  const today = midnight(Date.now());
  const weekOf = (ms) => { const d = new Date(ms); return new Date(d.getFullYear(), d.getMonth(), d.getDate() - ((d.getDay() + 6) % 7)).getTime(); };
  const firstWeek = dated.length ? weekOf(Math.min(...dated.map((r) => r.at)) * 1000) : 0;
  const lastWeek = dated.length ? weekOf(Math.max(...dated.map((r) => r.at)) * 1000) : 0;
  const month = (m) => {
    const days = new Date(m.getFullYear(), m.getMonth() + 1, 0).getDate();
    // only the weeks of the series: none before its first day or after its last
    let from = 1;
    while (from <= days && weekOf(new Date(m.getFullYear(), m.getMonth(), from).getTime()) < firstWeek) from++;
    let to = days;
    while (to >= from && weekOf(new Date(m.getFullYear(), m.getMonth(), to).getTime()) > lastWeek) to--;
    const cells = [...Array((new Date(m.getFullYear(), m.getMonth(), from).getDay() + 6) % 7)].map(() => '<div class="cday blank-day" aria-hidden="true"></div>');
    for (let d = from; d <= to; d++) {
      const ms = new Date(m.getFullYear(), m.getMonth(), d).getTime();
      const evs = byDay.get(String(ms)) || [];
      cells.push(`<div class="cday ${ms === today ? 'is-today' : ''} ${ms < today ? 'past' : ''} ${evs.length ? '' : 'is-empty'}">
        <span class="cnum"><span aria-hidden="true">${d}</span><span class="cfull">${esc(new Date(ms).toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' }))}</span></span>
        ${evs.map((r) => `<button type="button" class="cev st-${r.st}" ${r.item ? `data-item="${esc(r.item.checksum)}"` : 'disabled'} data-k="ce-${r.number}" title="${esc(`${r.number}. ${r.title} · ${clock(r.at)} · ${RS[r.st][0]}`)}">
          <i aria-hidden="true"></i><span class="ctime">${esc(clock(r.at))}</span><b>${r.number}. ${esc(r.title)}</b><span class="sr"> · ${RS[r.st][0]}</span></button>`).join('')}</div>`);
    }
    return `<section class="cmonth"><h3>${esc(m.toLocaleDateString(undefined, { month: 'long', year: 'numeric' }))}</h3>
      <div class="cgrid">${weekdays.map((w) => `<span class="cwd" aria-hidden="true">${esc(w)}</span>`).join('')}${cells.join('')}</div></section>`;
  };
  const undated = rows.filter((r) => !r.at);
  return `<div class="cal">${months.map(month).join('')}
    <p class="ckey">${['up', 'sched', 'late', 'todo'].map((k) => `<span class="key st-${k}"><i></i>${RS[k][0]}</span>`).join('')}</p>
    ${undated.length ? `<p class="muted small">${plural(undated.length, 'short')} without a date: see them in the plan.</p>` : ''}</div>`;
}
const inPlaylist = (it) => !state.playlist || ups(it).some((u) => u.playlists?.some((p) => p.id === state.playlist));

/* ---------- drawing ---------- */
function render() {
  const all = state.items || [];
  index();
  if (state.folder && state.items && !state.scan && !state.tree.by.has(state.folder)) state.folder = ''; // it was taken off
  renderFresh();
  renderFolders(all);
  renderBar(all);
  renderList(all);
  renderPicks();
  renderBatch();
  renderSide();
  const at = new URLSearchParams();
  for (const k of ['folder', 'channel', 'playlist', 'theme']) if (state[k]) at.set(k, state[k]);
  if (state.show !== 'all') at.set('show', state.show);
  const want = `${location.pathname}${at.size ? `?${at}` : ''}`;
  if (want !== location.pathname + location.search) history.replaceState(null, '', want);
}

function renderFresh() {
  const busy = Boolean(state.sync) || state.syncing; // (the folders are also looked through by themselves)
  paint($('#add-folder'), `${icon('folder')} Add folder`);
  paint($('#rescan'), busy ? '<span class="spin"></span> Syncing…' : `${icon('refresh')} Sync`);
  $('#rescan').disabled = busy;
  $('#add-folder').disabled = !state.items;
  const on = state.channels.filter((c) => c.status === 'connected');
  const oldest = on.some((c) => !c.synced_at) ? 0 : Math.min(...on.map((c) => c.synced_at));
  const left = state.scan?.total ? `Reading new videos: ${state.scan.done} of ${state.scan.total}` : '';
  const yt = !state.items ? '' : !on.length ? 'Connect a channel on the Platforms page to see where each video is.'
    : state.syncing ? '<span class="spin"></span> Reading your channels…'
      : oldest ? `Channels synced ${ago(oldest)}` : 'Not every channel was synced yet: press Sync';
  const here = !state.items ? '' : state.scan ? (left ? '' : '<span class="spin"></span> Looking through the folders…')
    : `${plural(state.items.filter((it) => !it.gone).length, 'video')} on this Mac${state.checked ? ', folders checked just now' : ''}`;
  paint($('#fresh'), `${left ? `<span>${left}</span>` : ''}${here ? `<span>${here}</span>` : ''}${batchLine()}<span>${yt}</span>${state.limit ? `<span class="warn-text">Only the first ${state.limit} videos are listed. Add a smaller folder instead of a wide one.</span>` : ''}`);
}

function renderFolders(all) {
  const rows = state.tree.list.map((f) => {
    const inside = all.filter((it) => inFolder(it, f.path));
    return { ...f, total: inside.length, on: inside.filter(isOn).length };
  }).filter((f) => f.total || f.root);
  const row = (path, name, on, total, d, title, away, f) => `<li class="${f?.kids.length ? 'has-kids' : ''}"><button type="button" class="folder" data-folder="${esc(path)}" data-k="fo-${esc(path)}" aria-pressed="${state.folder === path}"
      style="--d:${Math.min(d, 4)}" title="${esc(isSeries(path) ? `${title}\nA series: shown as a plan and a calendar` : title)}">${isSeries(path) ? calendarIcon() : icon(path ? 'folder' : 'list')}<span class="fo-text"><b>${esc(name)}</b>
      <small>${away ? 'Drive not connected' : `${on} of ${total} uploaded`}</small></span>
      <span class="fo-bar" aria-hidden="true"><i style="width:${total ? (on / total) * 100 : 0}%"></i></span></button>${f?.kids.length ? foldButton(f) : ''}</li>`;
  $('#folders').hidden = !state.items;
  paint($('#folders'), `<h2>Folders</h2><ul>${row('', 'All folders', all.filter(isOn).length, all.length, 0, 'Every folder')}
    ${rows.filter((f) => parents(state.tree, f.path).every(isOpen)).map((f) => row(f.path, f.name, f.on, f.total, f.depth, f.path, f.away, f)).join('')}</ul>`);
  paint($('#folder-pick'), `<option value="">All folders (${all.length})</option>${rows.map((f) => `<option value="${esc(f.path)}">${'  '.repeat(f.depth)}${esc(f.name)} (${f.on} of ${f.total})</option>`).join('')}`);
  $('#folder-pick').value = state.folder;

  const f = rows.find((x) => x.path === state.folder);
  paint($('#where'), !f ? '' : `<div class="where"><span class="path" title="${esc(f.path)}">${icon('folder')}<bdi>${esc(f.path.replace(/^\/Users\/[^/]+/, '~'))}</bdi></span>
    <span class="where-acts">${f.kids.length && !(seriesHere() && state.view !== 'files') && !state.q.trim() ? `<button id="fold-all" class="link" type="button">${f.kids.every(isOpen) ? 'Close all' : 'Open all'}</button>` : ''}
      <button id="folder-off" class="link" type="button">Take off the list</button></span></div>
    ${f.group ? `<div class="where part"><span>Only the folders you uploaded from or added are listed here. Other videos in “${esc(f.name)}” are not.</span><button id="folder-whole" class="btn small" type="button">List the whole folder</button></div>` : ''}`);
}

function renderBar(all) {
  const base = all.filter((it) => (!state.folder || inFolder(it, state.folder)) && inPlaylist(it));
  paint($('#chips'), SHOW.map(([k, n, fn]) => [k, n, base.filter(fn).length]).filter(([k, , c]) => c || ['all', 'on', 'off'].includes(k) || k === state.show)
    .map(([k, n, c]) => `<button type="button" class="chip-btn ${k === 'look' ? 'look' : ''}" data-show="${k}" data-k="sh-${k}" aria-pressed="${k === state.show}">${n} <em>${c}</em></button>`).join(''));
  paint($('#channel'), `<option value="0">Any channel</option>${state.channels.filter((c) => c.status === 'connected' || c.id === state.channel).map((c) => `<option value="${c.id}">${esc(c.title || c.handle)}</option>`).join('')}`);
  $('#channel').value = String(state.channel);
  $('#channel').hidden = state.channels.length < 2;
  const lists = state.channels.filter((c) => c.playlists.length && (!state.channel || c.id === state.channel));
  paint($('#playlist'), `<option value="">Any playlist</option>${lists.map((c) => `<optgroup label="${esc(c.title || c.handle)}">${c.playlists.map((p) => `<option value="${esc(p.id)}">${esc(p.title)}</option>`).join('')}</optgroup>`).join('')}`);
  $('#playlist').value = state.playlist;
  $('#playlist').hidden = !lists.length;
  paint($('#sort'), Object.entries(SORT).map(([k, [n]]) => `<option value="${k}">${n}</option>`).join(''));
  $('#sort').value = state.sort;
  $('#sort').hidden = Boolean(seriesHere()) && state.view !== 'files'; // a plan keeps its own order
  $('#bar').classList.toggle('wait', !state.items);
}

const pill = (u) => {
  const [name, tone, ic] = STATE[u.state] || [u.state, '', 'lock'];
  return `<span class="pill ${tone}">${icon(ic)}${esc(name)}${u.state === 'uploading' ? ` ${Math.round(u.progress * 100)}%` : ''}</span>`;
};
const face = (c) => (c.thumbnail ? `<img class="face" src="${esc(c.thumbnail)}" alt="" referrerpolicy="no-referrer">` : '<span class="face"></span>');
const picture = (it) => (it.gone ? icon('trash') : `<img src="${ROOT}/${it.checksum}/picture.jpg" alt="" loading="lazy">`);

/* The small sign on the picture: on a channel, on its way there, or something went wrong. */
function mark(it) {
  const there = ups(it).filter(isThere);
  if (!there.length) return ups(it).length ? `<span class="mk bad">${icon('warn')}</span>` : '';
  return there.some((u) => ['public', 'private', 'unlisted'].includes(u.state)) ? `<span class="mk ok">${icon('check')}</span>` : `<span class="mk info">${icon('clock')}</span>`;
}

function whereLine(u) {
  const pl = u.playlists === null ? '<small class="muted">Playlists not checked yet</small>'
    : u.playlists.length ? u.playlists.map((p) => `<span class="pltag" title="${esc(p.title)}">${icon('list')}<span>${esc(p.title)}</span></span>`).join('') : '<small class="muted">In no playlist</small>';
  return `<span class="on">${face(chan(u.account_id))}<span class="on-text"><span class="on-top"><b>${esc(chanName(u.account_id))}</b>${pill(u)}</span>
    ${isThere(u) && u.status === 'done' ? `<span class="on-lists">${pl}</span>` : ''}</span></span>`;
}

function rowView(it) {
  const mine = ups(it);
  const note = it.older.length && !isOn(it) ? `An older version of this file is on ${chanName(it.older[0].account_id)}`
    : it.siblings.length && !isOn(it) ? `Another export of this reel is on ${chanName(it.siblings[0].account_id)}` : '';
  const r = rowOf.get(it.checksum);
  const bits = [r ? `No. ${r.number}` : '', folderName(it.files[0].folder), it.duration ? secs(it.duration) : '', bytes(it.size), ago(it.at)].filter(Boolean);
  return `<li class="xrow">${tickBox(it, r?.title || it.name)}<button type="button" class="xmain" data-item="${esc(it.checksum)}" data-k="it-${esc(it.checksum)}">
      <span class="xpic">${picture(it)}${mark(it)}</span>
      <span class="vtext"><b>${esc(r?.title || it.name)}</b><small>${bits.map(esc).join(' · ')}</small>
        <span class="xsum">${shortSum(it.checksum) ? `<code title="Checksum">${shortSum(it.checksum)}</code>` : ''}${it.files.length > 1 ? `<small>${it.files.length} copies</small>` : ''}${it.gone ? '<small class="bad">File moved or deleted</small>' : ''}</span></span>
      <span class="xwhere">${mine.length ? mine.map(whereLine).join('') : `<span class="none">${state.channel ? `Not on ${esc(chanName(state.channel))}` : 'Not uploaded yet'}</span>`}
        ${note ? `<small class="warn-text">${icon('warn')}${esc(note)}</small>` : ''}</span></button>
    ${!isOn(it) && !it.gone ? `<a class="btn small xup" href="${uploadUrl(it)}" data-upload="${state.channel || ''}" aria-label="Upload ${esc(it.name)}">${icon('up')} Upload</a>` : ''}</li>`;
}
// in a series, the upload is scheduled for its planned time (when that is still ahead)
function uploadUrl(it, c = null) {
  const at = rowOf.get(it.checksum)?.at;
  const later = at && at * 1000 > Date.now() + 15 * 60000 ? `&at=${encodeURIComponent(new Date(at * 1000).toISOString())}` : '';
  const fb = c?.platform === 'facebook' ? `&site=facebook&page=${c.id}` : '';
  return `/platforms?file=${encodeURIComponent(it.files[0].path)}${later}${fb}`;
}

let order = []; // the checksums in the list, all of them (not only the ones shown so far)
function renderList(all) {
  const el = $('#list');
  order = [];
  if (!state.items || !all.length) paint($('#series'), '');
  if (!state.items) {
    paint(el, state.error ? `<div class="blank">${icon('warn')}<h3>Couldn’t load the videos</h3><p>${esc(state.error)}</p><button id="again" class="btn" type="button">Try again</button></div>`
      : `<div class="vlist skel-list" aria-label="Loading videos">${'<div class="vrow skel"><span class="vpic"></span><span class="vtext"><i></i><i></i></span></div>'.repeat(6)}</div>`);
    return;
  }
  if (!all.length) {
    paint(el, state.scan ? '<div class="blank"><span class="spin"></span><h3>Looking for finished videos</h3><p>The first time takes a moment.</p></div>'
      : `<div class="blank">${icon('folder')}<h3>No finished videos yet</h3><p>Export a reel, or add the folder your finished videos are in.</p><button class="btn primary" type="button" data-add>Add folder</button></div>`);
    return;
  }
  const s = seriesHere();
  renderSeries(s);
  if (s && state.view !== 'files') {
    const rows = seriesRows(s);
    if (state.view !== 'calendar') order = rows.filter((r) => r.item).map((r) => r.item.checksum);
    paint(el, rows.length ? (state.view === 'calendar' ? calendarView(rows) : planView(rows))
      : '<div class="blank small-blank"><p>No short matches.</p><button id="clear" class="btn small" type="button">Show all videos</button></div>');
    return;
  }
  const list = all.filter((it) => (!state.folder || inFolder(it, state.folder)) && inPlaylist(it)).filter(SHOW.find(([k]) => k === state.show)?.[2] || (() => true))
    .filter(found).sort(SORT[state.sort]?.[1] || SORT.newest[1]);
  if (!list.length) {
    const done = state.show === 'off' && !state.q && !state.playlist;
    paint(el, `<div class="blank small-blank">${done ? `${icon('check')}<h3>Everything here is uploaded</h3>` : '<p>No video matches.</p>'}<button id="clear" class="btn small" type="button">Show all videos</button></div>`);
    return;
  }
  if (state.tree.by.get(state.folder)?.kids.length) { // the folders in it open and close here too
    const n = nested(state.tree, state.folder, list, { row: rowView, uploaded: isOn, max: state.shown, all: Boolean(state.q.trim()) });
    order = n.order;
    paint(el, n.html);
    return;
  }
  order = list.map((it) => it.checksum);
  paint(el, `<ul class="xlist">${list.slice(0, state.shown).map(rowView).join('')}</ul>
    ${list.length > state.shown ? `<div class="more"><button id="more" class="btn" type="button">Show ${Math.min(PAGE, list.length - state.shown)} more of ${list.length - state.shown}</button></div>` : ''}`);
}

/* ---------- one item, in the side panel ---------- */
sideKind('item', (sum) => {
  const it = (state.items || []).find((x) => x.checksum === sum);
  if (!it) return null;
  const tick = (on) => `<span class="tick ${on ? 'on' : ''}">${on ? icon('check') : ''}</span>`;
  const onChannel = (c) => {
    const all = it.uploads.filter((u) => u.account_id === c.id);
    const there = all.filter(isThere);
    return `<li class="ch"><div class="ch-head">${tick(there.length)}${face(c)}<b>${esc(c.title || c.handle)}</b>
        ${!all.length && !it.gone && c.status === 'connected' ? `<a class="btn small" href="${uploadUrl(it, c)}" data-upload="${c.platform === 'facebook' ? '' : c.id}">${icon('up')} ${c.platform === 'facebook' ? 'Post reel' : 'Upload'}</a>` : ''}</div>
      ${all.map((u) => `<div class="ch-up"><p>${pill(u)}<small class="muted">${u.state === 'scheduled' && u.publish_at ? `Goes public ${esc(when(u.publish_at * 1000))}` : `Uploaded ${esc(when(u.at * 1000))}`}${u.views ? ` · ${plural(count(u.views), 'view')}` : ''}</small></p>
        <p class="ch-title">${esc(u.title)}</p>${u.error && u.status === 'failed' ? `<p class="bad small">${esc(u.error)}</p>` : ''}
        ${!isThere(u) || u.status !== 'done' ? '' : u.playlists === null ? '<p class="muted small">Its playlists weren’t checked yet. Press “Sync” on the page.</p>'
    : c.playlists.length ? `<ul class="pl-ticks" aria-label="Playlists">${c.playlists.map((p) => { const on = u.playlists.some((x) => x.id === p.id); return `<li>${tick(on)}<span class="${on ? '' : 'muted'}">${esc(p.title)}<span class="sr">: ${on ? 'in it' : 'not in it'}</span></span></li>`; }).join('')}</ul>`
      : '<p class="muted small">This channel has no playlists.</p>'}
        ${u.found ? `<p class="muted small">${u.found === 'hand' ? 'You said this video is this file.' : 'Posted some other way: found by its length and words.'} Change it on Platforms → Facebook.</p>` : ''}
        ${u.url && u.state !== 'removed' ? `<div class="side-acts">${ext(u.url, 'Watch')}${ext(u.studio_url, u.platform === 'facebook' ? 'Business Suite' : 'Edit in Studio')}</div>` : ''}</div>`).join('')}</li>`;
  };
  const shown = state.channels.filter((c) => c.status === 'connected' || it.uploads.some((u) => u.account_id === c.id))
    .sort((a, b) => it.uploads.some((u) => u.account_id === b.id) - it.uploads.some((u) => u.account_id === a.id));
  const real = shortSum(it.checksum);
  const r = rowOf.get(it.checksum);
  const rs = r && { ...r, st: rowState(r) };
  return { title: r?.title || it.name, body: `
    ${rs ? `<p class="splan">${calendarIcon()}<span>No. ${r.number}${r.theme ? ` · ${esc(r.theme)}` : ''} · ${r.at ? `planned for <b>${esc(when(r.at * 1000))}</b>` : 'no date planned'}</span>${rowPill(rs)}</p>` : ''}
    ${it.gone ? `<p class="callout bad">${icon('warn')}<span>The file was moved to a folder that isn’t listed, or deleted. Add its folder to find it again: it is recognised by its checksum.</span></p>`
    : `<video class="xvideo" controls preload="none" playsinline poster="${ROOT}/${it.checksum}/picture.jpg" src="${ROOT}/${it.checksum}/video"></video>`}
    ${it.older.length ? `<p class="callout warn">${icon('warn')}<span>This file was made again after an upload. ${esc(chanName(it.older[0].account_id))} has the older version, “${esc(it.older[0].title)}”.</span></p>` : ''}
    ${it.siblings.length ? `<p class="callout">${icon('list')}<span>Another export of this reel, “${esc(it.siblings[0].name)}”, is on ${esc(chanName(it.siblings[0].account_id))}.</span></p>` : ''}
    <section><h3>Channels and playlists</h3>${shown.length ? `<ul class="chs">${shown.map(onChannel).join('')}</ul>` : '<p class="muted">No channel is connected. Connect one on the Platforms page.</p>'}</section>
    ${real ? `<section><h3>Checksum</h3><div class="sum-line"><code>${esc(it.checksum)}</code><button type="button" class="btn small" data-copy="${esc(it.checksum)}" data-k="copy">Copy</button></div>
      <p class="muted small">It is worked out from what is in the file, so a renamed, moved or copied video is still recognised, and one that was made again is not.</p></section>` : ''}
    <section><h3>${it.files.length > 1 ? `${it.files.length} copies on this Mac` : 'File'}</h3><ul class="files">${it.files.map((f) => `<li><div><b>${esc(f.name)}</b><small class="muted">${esc(f.folder.replace(/^\/Users\/[^/]+/, '~'))}</small></div>
      ${it.gone ? '' : `<button type="button" class="btn small" data-reveal="${esc(f.path)}">Show in Finder</button>`}</li>`).join('')}</ul>
      <dl class="facts">${it.gone ? '' : `<div><dt>Made</dt><dd>${esc(when(it.at * 1000))}</dd></div>`}<div><dt>Size</dt><dd>${bytes(it.size)}${it.width ? ` · ${it.width} × ${it.height}` : ''}${it.duration ? ` · ${secs(it.duration)}` : ''}</dd></div>
      ${it.reel ? `<div><dt>Reel</dt><dd>${esc(it.reel.name)}</dd></div>` : ''}</dl></section>` };
});

/* ---------- loading ---------- */
async function load() {
  clearTimeout(load.timer);
  try {
    const d = await api(ROOT);
    const first = !state.items;
    if (state.scan && !d.scan) state.checked = Date.now();
    Object.assign(state, { ...d, error: '', tree: tree(d.folders) });
    if (first && state.folder) setOpen(parents(state.tree, state.folder), true); // the address can name one deep inside
    if (state.sync && !d.scan && !d.syncing) sayChanges();
  } catch (err) {
    if (err.status === 404) err.message = 'Restart the app to turn this page on: the one that is running is older than the page.';
    if (!state.items) state.error = err.message;
  }
  render();
  const moving = state.scan || state.syncing || state.items?.some((it) => it.uploads.some((u) => u.status === 'uploading' || u.status === 'queued'));
  if (moving && !document.hidden) load.timer = setTimeout(load, 1500);
}
async function scan() {
  try { state.scan = (await send(`${ROOT}/scan`, 'POST')).scan; } catch { /* load says what is wrong */ }
  await load();
}

/* Sync: the folders on this Mac into the app's list, and every connected channel and Page (it only reads there). */
const snapshot = () => ({
  files: new Map(state.items.flatMap((it) => it.files.filter(() => !it.gone).map((f) => [f.path, it.checksum]))),
  states: new Map(state.items.flatMap((it) => it.uploads.map((u) => [u.id, u.state]))),
  at: new Map(state.channels.map((c) => [c.id, c.synced_at])),
});
async function syncAll() {
  if (!state.items) return;
  state.sync = snapshot();
  const has = (site) => state.channels.some((c) => c.platform === site && c.status === 'connected');
  const errors = [];
  await Promise.all(['youtube', 'facebook'].filter(has).map(async (site) => { // (Instagram is read with its Page)
    try { await send(`/${site}/sync`, 'POST'); state.syncing = true; } catch (err) { errors.push(err.message); }
  }));
  if (errors.length) toast(errors.join(' '), true);
  await scan();
}
function sayChanges() {
  const was = state.sync;
  const now = snapshot();
  state.sync = null;
  const added = [...now.files.keys()].filter((p) => !was.files.has(p)).length;
  const gone = [...was.files.keys()].filter((p) => !now.files.has(p)).length;
  const made = [...now.files].filter(([p, sum]) => was.files.has(p) && was.files.get(p) !== sum).length;
  const moved = [...now.states].filter(([id, s]) => was.states.get(id) !== s).length;
  const missed = state.channels.filter((c) => c.status === 'connected' && c.synced_at === was.at.get(c.id)).map((c) => c.title || c.handle);
  const parts = [added && `${plural(added, 'new video')}`, gone && `${gone} no longer there`, made && `${made} made again`, moved && `${plural(moved, 'upload')} changed on your channels`].filter(Boolean);
  toast(`${missed.length ? `Couldn’t read ${missed.join(', ')}. ` : ''}${parts.length ? `Synced: ${parts.join(', ')}` : missed.length ? 'Nothing else changed.' : 'Synced: everything was up to date'}`, missed.length > 0);
}

/* ---------- the folder picker ---------- */
const picker = { path: '', parent: '' };
async function browse(path) {
  try {
    const d = await api(`/files?path=${encodeURIComponent(path)}`);
    Object.assign(picker, { path: d.path, parent: d.parent });
    $('#pk-path').value = d.path;
    $('#pk-up').disabled = !d.path;
    $('#pk-add').disabled = !d.path;
    $('#pk-note').textContent = d.path ? `${d.files.length ? plural(d.files.length, 'video') : 'No videos'} here. Folders inside it are included.` : '';
    $('#pk-list').innerHTML = d.dirs.map((x) => `<button type="button" class="pk-item" data-dir="${esc(x.path)}">${icon('folder')}${esc(x.name)}</button>`).join('')
      || '<p class="muted pk-empty">No folders in here.</p>';
  } catch (err) { toast(err.message, true); }
}
async function addFolder(path = picker.path) {
  try {
    const d = await send(`${ROOT}/folders`, 'POST', { path });
    $('#picker').close();
    toast(path === picker.path ? 'Folder added' : 'Reading the whole folder…');
    Object.assign(state, { folder: d.path, show: 'all', q: '', playlist: '', shown: PAGE, scan: state.scan || { done: 0, total: null } });
    $('#q').value = '';
    await load();
  } catch (err) { toast(err.message, true); }
}
async function removeFolder() {
  const path = state.folder;
  if (!(await ask('Take this folder off the list?', 'Its videos stay on this Mac and on YouTube. You can add the folder again at any time.', 'Take off'))) return;
  try {
    await send(`${ROOT}/folders/remove`, 'POST', { path });
    state.folder = '';
    await load();
  } catch (err) { toast(err.message, true); }
}

/* ---------- events ---------- */
const set = (change) => { Object.assign(state, { shown: PAGE, ...change }); render(); };
function fold(path, on) {
  setOpen([path], on);
  if (!on && state.folder.startsWith(`${path}/`)) set({ folder: path, theme: '' }); // the one shown would be out of sight
  else render();
}
function clear() { $('#q').value = ''; set({ folder: '', show: 'all', channel: 0, playlist: '', q: '', theme: '' }); }

document.addEventListener('click', async (e) => {
  const link = e.target.closest('a');
  if (link?.dataset.ext !== undefined) { e.preventDefault(); openExternal(link.href); return; }
  // the Platforms page opens on the channel it was asked for
  if (link?.dataset.upload) localStorage.setItem('pfYtAccount', link.dataset.upload);
  const t = e.target.closest('button');
  if (!t) return;
  const d = t.dataset;
  if (d.folder !== undefined) { setOpen([d.folder], true); set({ folder: d.folder, theme: '' }); }
  else if (d.fold) fold(d.fold, !isOpen(d.fold));
  else if (d.more !== undefined) set({ shown: state.shown + PAGE });
  else if (t.id === 'fold-all') { const { kids } = state.tree.by.get(state.folder); setOpen(kids, !kids.every(isOpen)); render(); }
  else if (t.id === 'folder-whole') addFolder(state.folder);
  else if (d.view) { localStorage.setItem('exSeriesView', d.view); set({ view: d.view }); }
  else if (d.theme !== undefined) set({ theme: d.theme });
  else if (d.show) set({ show: d.show });
  else if (d.item) openSide('item', d.item);
  else if (d.dir) browse(d.dir);
  else if (d.add !== undefined || t.id === 'add-folder') { $('#picker').showModal(); browse(picker.path); }
  else if (d.reveal) send(`${ROOT}/reveal`, 'POST', { path: d.reveal }).catch((err) => toast(err.message, true));
  else if (d.copy) {
    try { await navigator.clipboard.writeText(d.copy); toast('Checksum copied'); } catch { toast('Couldn’t copy it. Select the text and copy it instead.', true); }
  } else if (t.id === 'rescan') syncAll();
  else if (t.id === 'again') load();
  else if (t.id === 'clear') clear();
  else if (t.id === 'more') set({ shown: state.shown + PAGE });
  else if (t.id === 'folder-off') removeFolder();
  else if (t.id === 'pk-up') browse(picker.parent);
  else if (t.id === 'pk-cancel') $('#picker').close();
  else if (t.id === 'pk-add') addFolder();
});
document.addEventListener('input', (e) => { if (e.target.id === 'q') set({ q: e.target.value }); });
document.addEventListener('change', (e) => {
  const v = e.target.value;
  if (e.target.id === 'folder-pick') set({ folder: v, theme: '' });
  else if (e.target.id === 'channel') set({ channel: Number(v), playlist: '' });
  else if (e.target.id === 'playlist') set({ playlist: v });
  else if (e.target.id === 'sort') { localStorage.setItem('exSort', v); set({ sort: v }); }
});
document.addEventListener('keydown', (e) => {
  const q = $('#q');
  const f = e.target.dataset?.folder && state.tree.by.get(e.target.dataset.folder);
  if (f?.kids.length && ['ArrowRight', 'ArrowLeft'].includes(e.key) && !e.metaKey && !e.altKey) { e.preventDefault(); fold(f.path, e.key === 'ArrowRight'); }
  if (e.target.id === 'pk-path' && e.key === 'Enter') { e.preventDefault(); browse(e.target.value); }
  if (e.key === '/' && !document.querySelector('dialog[open]') && !e.target.matches('input, textarea, select')) { e.preventDefault(); q.focus(); }
  if (e.key === 'Escape' && e.target === q && q.value) { q.value = ''; set({ q: '' }); }
});
// a picture that can't be made shows an icon instead of a broken image
document.addEventListener('error', (e) => { if (e.target.matches?.('.xpic img')) e.target.outerHTML = icon('img'); }, true);
document.addEventListener('visibilitychange', () => { if (!document.hidden) scan(); });
$('#side').addEventListener('close', () => document.querySelector('#side video')?.pause());

bindSide();
bindBulk({ items: () => state.items || [], item: (sum) => byChecksum.get(sum), order: () => order, channels: () => state.channels,
  channel: () => state.channel, planned: (sum) => rowOf.get(sum)?.at || null, title: (sum) => rowOf.get(sum)?.title || byChecksum.get(sum)?.name || '',
  isThere, state: pill, reload: load });
render();
load().then(scan);
