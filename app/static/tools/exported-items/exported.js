/* Exported Items: every finished video on this Mac by folder, with the channels and playlists it is on. An item is
   known by its checksum, so a renamed, moved or copied file is still the same one (app/exported/). It only shows
   things: uploading is done on the Platforms page. */
import { esc } from '../../shared/html.js';
import { $, ago, api, ask, bindSide, bytes, count, ext, icon, openExternal, openSide, paint, plural, renderSide, secs, send,
  sideKind, toast, when } from '../platforms/util.js';

const ROOT = '/api/exported-items';
const PAGE = 60; // rows shown at first
const ASK = new URLSearchParams(location.search);

const state = {
  items: null, // null = loading
  channels: [],
  folders: [],
  scan: null,
  syncing: false,
  limit: null,
  error: '',
  // what is shown; kept in the address, so going back from an upload shows the same list
  folder: ASK.get('folder') || '',
  show: ASK.get('show') || 'all',
  channel: Number(ASK.get('channel')) || 0, // 0 = any
  playlist: ASK.get('playlist') || '',
  sort: localStorage.getItem('exSort') || 'newest',
  q: '',
  shown: PAGE,
};

/* ---------- what an item is ---------- */
const STATE = {
  public: ['Public', 'ok', 'globe'], unlisted: ['Unlisted', '', 'link'], private: ['Private', '', 'lock'], scheduled: ['Scheduled', 'info', 'clock'],
  processing: ['Processing', 'info', 'clock'], rejected: ['Rejected', 'bad', 'x'], removed: ['Removed from YouTube', 'bad', 'trash'],
  queued: ['Waiting to upload', 'info', 'clock'], uploading: ['Uploading', 'info', 'up'], failed: ['Upload failed', 'bad', 'warn'],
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
const folderName = (path) => state.folders.find((f) => f.path === path)?.name.split('/').pop() || path.split('/').pop();

function found(it) {
  const q = state.q.trim().toLowerCase();
  return !q || [it.name, it.checksum, it.reel?.name, ...it.files.map((f) => f.name), ...it.uploads.map((u) => u.title)].some((t) => t?.toLowerCase().includes(q));
}
const inPlaylist = (it) => !state.playlist || ups(it).some((u) => u.playlists?.some((p) => p.id === state.playlist));

/* ---------- drawing ---------- */
function render() {
  const all = state.items || [];
  if (state.folder && state.items && !state.scan && !state.folders.some((f) => f.path === state.folder)) state.folder = ''; // it was taken off
  renderFresh();
  renderFolders(all);
  renderBar(all);
  renderList(all);
  renderSide();
  const at = new URLSearchParams();
  for (const k of ['folder', 'channel', 'playlist']) if (state[k]) at.set(k, state[k]);
  if (state.show !== 'all') at.set('show', state.show);
  const want = `${location.pathname}${at.size ? `?${at}` : ''}`;
  if (want !== location.pathname + location.search) history.replaceState(null, '', want);
}

function renderFresh() {
  const busy = Boolean(state.scan);
  paint($('#add-folder'), `${icon('folder')} Add folder`);
  paint($('#rescan'), busy ? '<span class="spin"></span> Checking…' : `${icon('refresh')} Check folders`);
  $('#rescan').disabled = busy;
  $('#add-folder').disabled = !state.items;
  const on = state.channels.filter((c) => c.status === 'connected');
  const oldest = on.some((c) => !c.synced_at) ? 0 : Math.min(...on.map((c) => c.synced_at));
  const left = busy && state.scan.total ? `Reading new videos: ${state.scan.done} of ${state.scan.total}` : '';
  const yt = !state.items ? '' : !on.length ? 'Connect a channel on the Platforms page to see where each video is.'
    : state.syncing ? '<span class="spin"></span> Checking YouTube…'
      : `${oldest ? `YouTube checked ${ago(oldest)}` : 'Not every channel was checked on YouTube yet'} · <button id="sync" class="link" type="button">Check now</button>`;
  paint($('#fresh'), `${left ? `<span>${left}</span>` : ''}<span>${yt}</span>${state.limit ? `<span class="warn-text">Only the first ${state.limit} videos are listed. Add a smaller folder instead of a wide one.</span>` : ''}`);
}

function renderFolders(all) {
  const depth = new Map();
  const rows = state.folders.map((f) => {
    depth.set(f.path, f.parent ? depth.get(f.parent) + 1 : 0);
    const inside = all.filter((it) => inFolder(it, f.path));
    return { ...f, depth: depth.get(f.path), total: inside.length, on: inside.filter(isOn).length };
  }).filter((f) => f.total || f.root);
  const row = (path, name, on, total, d, title, away) => `<li><button type="button" class="folder" data-folder="${esc(path)}" data-k="fo-${esc(path)}" aria-pressed="${state.folder === path}"
      style="--d:${Math.min(d, 4)}" title="${esc(title)}">${icon(path ? 'folder' : 'list')}<span class="fo-text"><b>${esc(name)}</b>
      <small>${away ? 'Drive not connected' : `${on} of ${total} uploaded`}</small></span>
      <span class="fo-bar" aria-hidden="true"><i style="width:${total ? (on / total) * 100 : 0}%"></i></span></button></li>`;
  $('#folders').hidden = !state.items;
  paint($('#folders'), `<h2>Folders</h2><ul>${row('', 'All folders', all.filter(isOn).length, all.length, 0, 'Every folder')}
    ${rows.map((f) => row(f.path, f.name, f.on, f.total, f.depth, f.path, f.away)).join('')}</ul>`);
  paint($('#folder-pick'), `<option value="">All folders (${all.length})</option>${rows.map((f) => `<option value="${esc(f.path)}">${'  '.repeat(f.depth)}${esc(f.name)} (${f.on} of ${f.total})</option>`).join('')}`);
  $('#folder-pick').value = state.folder;

  const f = rows.find((x) => x.path === state.folder);
  paint($('#where'), !f ? '' : `<div class="where"><span class="path" title="${esc(f.path)}">${icon('folder')}<bdi>${esc(f.path.replace(/^\/Users\/[^/]+/, '~'))}</bdi></span>
    <button id="folder-off" class="link" type="button">Take off the list</button></div>`);
}

function renderBar(all) {
  const base = all.filter((it) => (!state.folder || inFolder(it, state.folder)) && inPlaylist(it));
  paint($('#chips'), SHOW.map(([k, n, fn]) => [k, n, base.filter(fn).length]).filter(([k, , c]) => c || ['all', 'on', 'off'].includes(k) || k === state.show)
    .map(([k, n, c]) => `<button type="button" class="chip-btn ${k === 'look' ? 'look' : ''}" data-show="${k}" data-k="sh-${k}" aria-pressed="${k === state.show}">${n} <em>${c}</em></button>`).join(''));
  paint($('#channel'), `<option value="0">Any channel</option>${state.channels.map((c) => `<option value="${c.id}">${esc(c.title || c.handle)}</option>`).join('')}`);
  $('#channel').value = String(state.channel);
  $('#channel').hidden = state.channels.length < 2;
  const lists = state.channels.filter((c) => c.playlists.length && (!state.channel || c.id === state.channel));
  paint($('#playlist'), `<option value="">Any playlist</option>${lists.map((c) => `<optgroup label="${esc(c.title || c.handle)}">${c.playlists.map((p) => `<option value="${esc(p.id)}">${esc(p.title)}</option>`).join('')}</optgroup>`).join('')}`);
  $('#playlist').value = state.playlist;
  $('#playlist').hidden = !lists.length;
  paint($('#sort'), Object.entries(SORT).map(([k, [n]]) => `<option value="${k}">${n}</option>`).join(''));
  $('#sort').value = state.sort;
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
  const bits = [folderName(it.files[0].folder), it.duration ? secs(it.duration) : '', bytes(it.size), ago(it.at)].filter(Boolean);
  return `<li class="xrow"><button type="button" class="xmain" data-item="${esc(it.checksum)}" data-k="it-${esc(it.checksum)}">
      <span class="xpic">${picture(it)}${mark(it)}</span>
      <span class="vtext"><b>${esc(it.name)}</b><small>${bits.map(esc).join(' · ')}</small>
        <span class="xsum">${shortSum(it.checksum) ? `<code title="Checksum">${shortSum(it.checksum)}</code>` : ''}${it.files.length > 1 ? `<small>${it.files.length} copies</small>` : ''}${it.gone ? '<small class="bad">File moved or deleted</small>' : ''}</span></span>
      <span class="xwhere">${mine.length ? mine.map(whereLine).join('') : `<span class="none">${state.channel ? `Not on ${esc(chanName(state.channel))}` : 'Not uploaded yet'}</span>`}
        ${note ? `<small class="warn-text">${icon('warn')}${esc(note)}</small>` : ''}</span></button>
    ${!isOn(it) && !it.gone ? `<a class="btn small xup" href="${uploadUrl(it)}" data-upload="${state.channel || ''}" aria-label="Upload ${esc(it.name)}">${icon('up')} Upload</a>` : ''}</li>`;
}
const uploadUrl = (it) => `/platforms?file=${encodeURIComponent(it.files[0].path)}`;

function renderList(all) {
  const el = $('#list');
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
  const list = all.filter((it) => (!state.folder || inFolder(it, state.folder)) && inPlaylist(it)).filter(SHOW.find(([k]) => k === state.show)?.[2] || (() => true))
    .filter(found).sort(SORT[state.sort]?.[1] || SORT.newest[1]);
  if (!list.length) {
    const done = state.show === 'off' && !state.q && !state.playlist;
    paint(el, `<div class="blank small-blank">${done ? `${icon('check')}<h3>Everything here is uploaded</h3>` : '<p>No video matches.</p>'}<button id="clear" class="btn small" type="button">Show all videos</button></div>`);
    return;
  }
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
        ${!all.length && !it.gone && c.status === 'connected' ? `<a class="btn small" href="${uploadUrl(it)}" data-upload="${c.id}">${icon('up')} Upload</a>` : ''}</div>
      ${all.map((u) => `<div class="ch-up"><p>${pill(u)}<small class="muted">${u.state === 'scheduled' && u.publish_at ? `Goes public ${esc(when(u.publish_at * 1000))}` : `Uploaded ${esc(when(u.at * 1000))}`}${u.views ? ` · ${plural(count(u.views), 'view')}` : ''}</small></p>
        <p class="ch-title">${esc(u.title)}</p>${u.error && u.status === 'failed' ? `<p class="bad small">${esc(u.error)}</p>` : ''}
        ${!isThere(u) || u.status !== 'done' ? '' : u.playlists === null ? '<p class="muted small">Its playlists weren’t checked yet. Press “Check now” on the page.</p>'
    : c.playlists.length ? `<ul class="pl-ticks" aria-label="Playlists">${c.playlists.map((p) => { const on = u.playlists.some((x) => x.id === p.id); return `<li>${tick(on)}<span class="${on ? '' : 'muted'}">${esc(p.title)}<span class="sr">: ${on ? 'in it' : 'not in it'}</span></span></li>`; }).join('')}</ul>`
      : '<p class="muted small">This channel has no playlists.</p>'}
        ${u.url && u.state !== 'removed' ? `<div class="side-acts">${ext(u.url, 'Watch')}${ext(u.studio_url, 'Edit in Studio')}</div>` : ''}</div>`).join('')}</li>`;
  };
  const shown = state.channels.filter((c) => c.status === 'connected' || it.uploads.some((u) => u.account_id === c.id))
    .sort((a, b) => it.uploads.some((u) => u.account_id === b.id) - it.uploads.some((u) => u.account_id === a.id));
  const real = shortSum(it.checksum);
  return { title: it.name, body: `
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
    const was = state.syncing;
    Object.assign(state, { ...d, error: '' });
    if (was && !d.syncing) toast('YouTube checked');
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
async function addFolder() {
  try {
    const d = await send(`${ROOT}/folders`, 'POST', { path: picker.path });
    $('#picker').close();
    toast('Folder added');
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
function clear() { $('#q').value = ''; set({ folder: '', show: 'all', channel: 0, playlist: '', q: '' }); }

document.addEventListener('click', async (e) => {
  const link = e.target.closest('a');
  if (link?.dataset.ext !== undefined) { e.preventDefault(); openExternal(link.href); return; }
  // the Platforms page opens on the channel it was asked for
  if (link?.dataset.upload) localStorage.setItem('pfYtAccount', link.dataset.upload);
  const t = e.target.closest('button');
  if (!t) return;
  const d = t.dataset;
  if (d.folder !== undefined) set({ folder: d.folder });
  else if (d.show) set({ show: d.show });
  else if (d.item) openSide('item', d.item);
  else if (d.dir) browse(d.dir);
  else if (d.add !== undefined || t.id === 'add-folder') { $('#picker').showModal(); browse(picker.path); }
  else if (d.reveal) send(`${ROOT}/reveal`, 'POST', { path: d.reveal }).catch((err) => toast(err.message, true));
  else if (d.copy) {
    try { await navigator.clipboard.writeText(d.copy); toast('Checksum copied'); } catch { toast('Couldn’t copy it. Select the text and copy it instead.', true); }
  } else if (t.id === 'rescan') scan();
  else if (t.id === 'again') load();
  else if (t.id === 'clear') clear();
  else if (t.id === 'more') set({ shown: state.shown + PAGE });
  else if (t.id === 'folder-off') removeFolder();
  else if (t.id === 'pk-up') browse(picker.parent);
  else if (t.id === 'pk-cancel') $('#picker').close();
  else if (t.id === 'pk-add') addFolder();
  else if (t.id === 'sync') {
    try { await send('/youtube/sync', 'POST'); state.syncing = true; await load(); } catch (err) { toast(err.message, true); }
  }
});
document.addEventListener('input', (e) => { if (e.target.id === 'q') set({ q: e.target.value }); });
document.addEventListener('change', (e) => {
  const v = e.target.value;
  if (e.target.id === 'folder-pick') set({ folder: v });
  else if (e.target.id === 'channel') set({ channel: Number(v), playlist: '' });
  else if (e.target.id === 'playlist') set({ playlist: v });
  else if (e.target.id === 'sort') { localStorage.setItem('exSort', v); set({ sort: v }); }
});
document.addEventListener('keydown', (e) => {
  const q = $('#q');
  if (e.target.id === 'pk-path' && e.key === 'Enter') { e.preventDefault(); browse(e.target.value); }
  if (e.key === '/' && !document.querySelector('dialog[open]') && !e.target.matches('input, textarea, select')) { e.preventDefault(); q.focus(); }
  if (e.key === 'Escape' && e.target === q && q.value) { q.value = ''; set({ q: '' }); }
});
// a picture that can't be made shows an icon instead of a broken image
document.addEventListener('error', (e) => { if (e.target.matches?.('.xpic img')) e.target.outerHTML = icon('img'); }, true);
document.addEventListener('visibilitychange', () => { if (!document.hidden) scan(); });
$('#side').addEventListener('close', () => document.querySelector('#side video')?.pause());

bindSide();
render();
load().then(scan);
