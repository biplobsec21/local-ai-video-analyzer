/* Settings: the accounts this app posts to, one platform at a time.

   YouTube is connected for real (app/platforms/youtube.py): each channel with how its sign-in stands, adding one
   (Google's sign-in opens in the browser and the page waits for it), signing in again, making one the main channel,
   syncing and removing; and the Google app (OAuth client file) every sign-in goes through. Facebook, Instagram and
   TikTok are not connected yet: their cards say what connecting will do and what it needs. */
import { esc } from '../../shared/html.js';
import { $, ago, api, ask, count, ext, glyph, icon, openExternal, paint, plural, send, toast } from '../platforms/util.js';

const PLATFORMS = [
  { id: 'youtube', name: 'YouTube' },
  { id: 'facebook', name: 'Facebook', what: 'Post your reels to a Facebook Page you manage.',
    needs: ['A Meta developer app with Facebook Login, made with your Facebook account',
      'You as an admin of the Facebook Page'],
    link: ['https://developers.facebook.com/', 'Meta for Developers'] },
  { id: 'instagram', name: 'Instagram', what: 'Post your reels to your Instagram account.',
    needs: ['An Instagram professional account (Business or Creator)', 'A Meta developer app (the same one as Facebook)'],
    link: ['https://developers.facebook.com/', 'Meta for Developers'] },
  { id: 'tiktok', name: 'TikTok', what: 'Post your videos to your TikTok account.',
    needs: ['A TikTok developer app with Login Kit and Content Posting',
      'TikTok’s review of that app: until then, TikTok keeps posts from it private'],
    link: ['https://developers.tiktok.com/', 'TikTok for Developers'] },
];

const st = {
  data: null, // GET /api/platforms
  error: '',
  on: (location.hash.slice(1) && PLATFORMS.some((p) => p.id === location.hash.slice(1))) ? location.hash.slice(1) : 'youtube',
  waiting: null, // { url, since, before: Map(id -> signed_in_at) } while Google's sign-in is open in the browser
  syncing: new Set(), // channel ids being synced
  editMain: false,
};

const yt = () => st.data?.platforms.find((p) => p.id === 'youtube') || null;
const channels = () => yt()?.accounts || [];

async function load() {
  try {
    st.data = await api('/api/platforms');
    st.error = '';
  } catch (err) {
    st.error = err.message;
  }
  render();
}

/* ---------- drawing ---------- */
function render() {
  renderTiles();
  renderPanel();
}

function renderTiles() {
  paint($('#tiles'), PLATFORMS.map((p) => {
    const n = p.id === 'youtube' ? channels().length : 0;
    const bad = p.id === 'youtube' && channels().some((a) => a.status !== 'connected');
    const line = p.id !== 'youtube' ? 'Not connected yet'
      : !st.data ? 'Loading…' : !yt().client ? 'Not set up' : n ? plural(n, 'channel') : 'No channel yet';
    return `<button class="st-tile ${p.id === st.on ? 'on' : ''}" type="button" role="tab" aria-selected="${p.id === st.on}"
        data-platform="${p.id}" data-k="t-${p.id}" data-site="${p.id}">
      <span class="mark">${glyph(p.id)}</span>
      <span class="st-tile-text"><b>${p.name}</b>
        <small>${n && yt()?.client ? `<i class="dot ${bad ? 'warn' : 'ok'}"></i>` : ''}${esc(line)}${bad ? ' · needs you' : ''}</small></span>
    </button>`;
  }).join(''));
}

function renderPanel() {
  const el = $('#panel');
  if (st.error && !st.data) { paint(el, `<p class="callout bad">${icon('warn')}<span>${esc(st.error)}</span></p>`); return; }
  if (!st.data) { paint(el, '<div class="card st-skel"></div>'); return; }
  paint(el, st.on === 'youtube' ? youtubePanel() : laterPanel(PLATFORMS.find((p) => p.id === st.on)));
}

/* When Google ends a channel's sign-in: apps whose consent screen is in "Testing" get 7-day sign-ins.
   null = not known, 0 = no end, else days left. */
function signInLeft(a) {
  if (!a.signed_in_at) return null;
  if (!a.sign_in_ends) return 0;
  return (a.sign_in_ends * 1000 - Date.now()) / 86400000;
}
const inDays = (d) => (d <= 0 ? 'now' : d < 1 ? `in ${Math.max(1, Math.round(d * 24))} h` : `in ${Math.floor(d)} day${Math.floor(d) === 1 ? '' : 's'}`);
const avatar = (a) => (a.thumbnail ? `<img class="st-pic" src="${esc(a.thumbnail)}" alt="" referrerpolicy="no-referrer">`
  : `<span class="st-pic mark" data-site="youtube">${glyph('youtube')}</span>`);

function youtubePanel() {
  const p = yt();
  const list = channels();
  const w = st.waiting;
  const head = `<div class="st-head">
      <span class="mark big" data-site="youtube">${glyph('youtube')}</span>
      <div class="grow"><h3>YouTube</h3>
        <p class="muted">${p.client ? `${plural(list.length, 'channel')} connected. Uploads, syncing and the planner use them.`
    : 'Not set up yet: YouTube needs a Google app first.'}</p></div>
      ${p.client && list.length > 1 ? `<button class="btn small" type="button" id="sync-all" ${st.syncing.size ? 'disabled' : ''}>${icon('refresh')} Sync all</button>` : ''}
      ${p.client ? (w ? '' : `<button class="btn primary" type="button" id="add" data-k="add">+ Add channel</button>`) : ''}
    </div>`;
  if (!p.client) {
    return `<div class="card st-card">${head}
      <p class="callout">${icon('lock')}<span>Every sign-in goes through a Google app of your own (an OAuth client of type
        “Desktop app”). The <a href="/platforms">Platforms page</a> walks you through making one in a few minutes; or, if
        you have its file (<code>client_secret_….json</code>), add it here.</span></p>
      <div class="st-acts"><a class="btn primary" href="/platforms">Set up YouTube</a>
        <button class="btn" type="button" id="client-pick">${icon('file')} Add the Google app file</button></div></div>`;
  }
  const waiting = w ? `<div class="st-wait" role="status"><span class="spin" aria-hidden="true"></span>
      <div class="grow"><b>Finish in your browser</b>
        <p class="muted">Google’s sign-in is open there. Choose the Google account, then the channel (brand channels are listed
          under <b>Choose an account or brand account</b>). This page shows it as soon as you’re done.</p></div>
      <a class="btn small" href="${esc(w.url)}" data-ext-raw>Open it again</a>
      <button class="btn small" type="button" id="stop">Cancel</button></div>` : '';
  const rows = list.length ? list.map(channelRow).join('')
    : '<p class="muted st-empty">No channel connected yet. Press <b>Add channel</b> and choose it on Google’s page.</p>';
  return `<div class="card st-card">${head}${waiting}<ul class="st-list" aria-label="YouTube channels">${rows}</ul></div>
    ${mainCard(p)}
    ${clientCard(p)}`;
}

function channelRow(a) {
  const left = signInLeft(a);
  const expired = a.status !== 'connected';
  const syncing = st.syncing.has(a.id);
  const state = expired ? `<span class="st-state bad"><i class="dot warn"></i>Sign-in ended${a.status_note ? `: ${esc(a.status_note)}` : ''}</span>`
    : left > 0 && left <= 2 ? `<span class="st-state warn"><i class="dot warn"></i>Sign-in ends ${inDays(left)}</span>`
      : `<span class="st-state"><i class="dot ok"></i>Connected</span>`;
  const facts = [
    a.followers != null ? `${count(a.followers)} subscriber${a.followers === 1 ? '' : 's'}` : '',
    a.video_count != null ? `${count(a.video_count)} video${a.video_count === 1 ? '' : 's'}` : '',
    a.views != null ? `${count(a.views)} views` : '',
  ].filter(Boolean).join(' · ');
  const when = [
    a.email ? `Signed in as ${esc(a.email)}` : '',
    left > 2 ? `sign-in ends ${inDays(left)}` : '',
    syncing ? 'syncing…' : a.synced_at ? `synced ${ago(a.synced_at * 1000)}` : 'not synced yet',
  ].filter(Boolean).join(' · ');
  return `<li class="st-row ${expired ? 'expired' : ''}">
    ${avatar(a)}
    <div class="st-who">
      <b>${esc(a.title || a.handle || 'Channel')}${a.matches ? ' <span class="st-main">Main</span>' : ''}</b>
      <small>${esc(a.handle || '')}${facts ? ` · ${facts}` : ''}</small>
      <small class="muted">${state} ${when}</small>
    </div>
    <div class="st-row-acts">
      ${expired ? `<button class="btn small primary" type="button" data-resign="${a.id}">Sign in again</button>` : ''}
      ${!expired ? `<button class="btn small" type="button" data-sync="${a.id}" ${syncing ? 'disabled' : ''} title="Read its videos, playlists and numbers from YouTube">${icon('refresh')} ${syncing ? 'Syncing' : 'Sync'}</button>` : ''}
      ${a.matches ? '' : `<button class="btn small" type="button" data-main="${a.id}" title="Open this channel first and call it Main">Make main</button>`}
      ${ext(a.url, 'Open')}
      <button class="btn small danger" type="button" data-remove="${a.id}" aria-label="Remove ${esc(a.title || a.handle || 'this channel')}" title="Remove from this app">${icon('trash')}</button>
    </div>
  </li>`;
}

function mainCard(p) {
  const main = channels().find((a) => a.matches);
  return `<div class="card st-card st-small">
    <div class="st-line"><div class="grow"><h4>Main channel</h4>
      <p class="muted">The one Platforms opens first. ${main ? `Now: <b>${esc(main.title || main.handle)}</b>${p.expected ? ` (${esc(p.expected)})` : ''}.`
    : p.expected ? `Set to <b>${esc(p.expected)}</b>, which isn’t connected yet.` : 'None set: the newest channel opens first.'}</p></div>
      ${st.editMain ? '' : `<button class="btn small" type="button" id="main-edit">${p.expected ? 'Change' : 'Set'}</button>`}</div>
    ${st.editMain ? `<form id="main-form" class="st-form">
        <input id="main-input" type="text" value="${esc(p.expected || '')}" placeholder="@handle, channel link or UC… id" aria-label="Main channel address" spellcheck="false">
        <button class="btn small primary" type="submit">Save</button>
        <button class="btn small" type="button" id="main-cancel">Cancel</button></form>` : ''}
  </div>`;
}

function clientCard(p) {
  const c = p.client;
  return `<div class="card st-card st-small">
    <div class="st-line">
      <span class="st-ic">${icon('lock')}</span>
      <div class="grow"><h4>Google app</h4>
        <p class="muted">Project <b>${esc(c.project_id || 'unknown')}</b> · client ${esc(c.client_hint)}… Its secret stays in this Mac’s
          Keychain. Every channel signs in through it; if Google shows the app as in <b>Testing</b>, sign-ins end after 7 days.</p></div>
      <button class="btn small" type="button" id="client-pick">${icon('file')} Replace file</button>
      <button class="btn small danger" type="button" id="client-remove">Remove</button>
    </div>
    <p class="st-links">${ext('https://console.cloud.google.com/apis/credentials', 'Google Cloud credentials', 'link')}
      ${ext('https://myaccount.google.com/connections', 'Apps with access to your Google account', 'link')}</p>
  </div>`;
}

function laterPanel(p) {
  return `<div class="card st-card">
    <div class="st-head"><span class="mark big" data-site="${p.id}">${glyph(p.id)}</span>
      <div class="grow"><h3>${p.name}</h3><p class="muted">Not connected yet.</p></div>
      <span class="st-soon">Coming next</span></div>
    <div class="st-later">
      <div><h4>What it will do</h4><p>${esc(p.what)} Uploads and the planner will treat it like a YouTube channel, and you’ll
        add accounts here the same way.</p></div>
      <div><h4>What it needs</h4><ul>${p.needs.map((n) => `<li>${esc(n)}</li>`).join('')}</ul></div>
    </div>
    <p class="callout">${icon('clock')}<span>Connecting ${p.name} is built one platform at a time, after this page. Nothing on
      your ${p.name} account is touched until you connect it here.</span></p>
    <p class="st-links">${ext(p.link[0], p.link[1], 'link')}</p>
  </div>`;
}

/* ---------- doing ---------- */
function choose(id) {
  st.on = id;
  history.replaceState(null, '', `#${id}`);
  render();
}

async function addChannel() {
  try {
    const before = new Map(channels().map((a) => [a.id, a.signed_in_at]));
    const d = await send('/youtube/connect', 'POST');
    if (!d.opened) window.open(d.url, '_blank', 'noopener');
    st.waiting = { url: d.url, since: Date.now(), before };
    render();
    watch();
  } catch (err) {
    toast(err.message, true);
  }
}

/* While the sign-in is open: look every 2 s for a channel that is new or signed in again. */
async function watch() {
  clearTimeout(watch.timer);
  const w = st.waiting;
  if (!w) return;
  if (Date.now() - w.since > 15 * 60 * 1000) { st.waiting = null; render(); return; }
  await load();
  const done = channels().find((a) => !w.before.has(a.id) || (a.signed_in_at && a.signed_in_at !== w.before.get(a.id)));
  if (done && st.waiting === w) {
    st.waiting = null;
    render();
    toast(`${w.before.has(done.id) ? 'Signed in again' : 'Connected'}: ${done.title || done.handle}`);
    return;
  }
  watch.timer = setTimeout(watch, 2000);
}

async function sync(id) {
  st.syncing.add(id);
  render();
  try {
    await send(`/youtube/accounts/${id}/sync`, 'POST');
    for (let k = 0; k < 90; k++) { // a sync takes seconds; stop looking after 3 minutes
      await new Promise((r) => setTimeout(r, 2000));
      const s = await api(`/youtube/accounts/${id}/sync`);
      if (!s.running) {
        const last = s.history?.[0];
        if (last?.error) toast(last.error, true);
        break;
      }
    }
  } catch (err) {
    toast(err.message, true);
  }
  st.syncing.delete(id);
  await load();
}

async function syncAll() {
  for (const a of channels().filter((x) => x.status === 'connected')) sync(a.id);
}

async function makeMain(id) {
  const a = channels().find((x) => x.id === id);
  try {
    await send('/youtube/expected', 'PUT', { address: a.handle || a.account_id });
    toast(`${a.title || a.handle} is the main channel`);
    await load();
  } catch (err) {
    toast(err.message, true);
  }
}

async function saveMain(address) {
  try {
    await send('/youtube/expected', 'PUT', { address });
    st.editMain = false;
    toast(address.trim() ? 'Main channel saved' : 'Main channel cleared');
    await load();
  } catch (err) {
    $('#main-input')?.classList.add('bad');
    toast(err.message, true);
  }
}

async function remove(id) {
  const a = channels().find((x) => x.id === id);
  if (!(await ask(`Remove ${a.handle || a.title}?`, 'Google is told to end this app’s access to this channel, and its sign-in is removed from this Mac. Its videos on YouTube stay, and so does this app’s list of what was uploaded. Your other channels stay connected. You can add it again any time.', 'Remove'))) return;
  try {
    await send(`/youtube/accounts/${id}/disconnect`, 'POST');
    toast(`Removed ${a.handle || a.title}`);
    await load();
  } catch (err) {
    toast(err.message, true);
  }
}

async function useClientFile(file) {
  if (!file) return;
  try {
    await send('/youtube/client', 'POST', { text: await file.text() });
    toast('Google app saved');
    await load();
  } catch (err) {
    toast(err.message, true);
  }
}

async function removeClient() {
  if (!(await ask('Remove the Google app?', 'Its file is deleted from this Mac’s Keychain. Your channels stay listed, but none of them can upload, sync or sign in again until you add the file again.', 'Remove'))) return;
  try {
    await send('/youtube/client', 'DELETE');
    toast('Google app removed');
    await load();
  } catch (err) {
    toast(err.message, true);
  }
}

/* ---------- events ---------- */
document.addEventListener('click', (e) => {
  const a = e.target.closest('a[data-ext], a[data-ext-raw]');
  if (a) { e.preventDefault(); openExternal(a.href); return; }
  const t = e.target.closest('button');
  if (!t) return;
  if (t.dataset.platform) choose(t.dataset.platform);
  else if (t.id === 'add') addChannel();
  else if (t.dataset.resign) addChannel(); // Google asks which channel: the same one signs in again
  else if (t.id === 'stop') { st.waiting = null; clearTimeout(watch.timer); render(); }
  else if (t.dataset.sync) sync(Number(t.dataset.sync));
  else if (t.id === 'sync-all') syncAll();
  else if (t.dataset.main) makeMain(Number(t.dataset.main));
  else if (t.dataset.remove) remove(Number(t.dataset.remove));
  else if (t.id === 'main-edit') { st.editMain = true; render(); $('#main-input')?.focus(); }
  else if (t.id === 'main-cancel') { st.editMain = false; render(); }
  else if (t.id === 'client-pick') $('#client-file').click();
  else if (t.id === 'client-remove') removeClient();
});
document.addEventListener('submit', (e) => {
  if (e.target.id !== 'main-form') return;
  e.preventDefault();
  saveMain($('#main-input').value);
});
$('#client-file').addEventListener('change', (e) => { useClientFile(e.target.files[0]); e.target.value = ''; });
document.addEventListener('keydown', (e) => {
  // arrow keys move between the platform tabs
  const t = e.target.closest?.('.st-tile');
  if (!t || !['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
  const k = PLATFORMS.findIndex((p) => p.id === t.dataset.platform) + (e.key === 'ArrowRight' ? 1 : -1);
  const next = PLATFORMS[(k + PLATFORMS.length) % PLATFORMS.length];
  choose(next.id);
  $(`[data-platform="${next.id}"]`)?.focus();
});
window.addEventListener('hashchange', () => {
  const id = location.hash.slice(1);
  if (PLATFORMS.some((p) => p.id === id) && id !== st.on) { st.on = id; render(); }
});
// back from the browser's sign-in, or after a while: show the channels as they are now
document.addEventListener('visibilitychange', () => { if (!document.hidden && !st.waiting) load(); });

load();
