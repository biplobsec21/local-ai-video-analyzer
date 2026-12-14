/* Platforms: connect YouTube (Facebook, TikTok and Instagram come later), see the channel, upload videos.

   YouTube goes through three states: set up (add the Google OAuth client file), connect (sign in in the browser),
   connected (channel, upload form, uploads, recent videos). Secrets never reach this page. */
import { esc } from '../../shared/html.js';
import { openThumbEditor } from '../../shared/thumb-editor.js';
import { bindPlan, bindRadar, loadPlan, loadRadar, loadScheduled, planAccount, planCard, radarCard, upcomingSlots } from './plan.js';

const $ = (sel, root = document) => root.querySelector(sel);
const API = '/api/platforms';

const state = {
  data: null,
  tab: 'youtube',
  accounts: [], // every connected YouTube channel
  account: null, // the one shown
  selected: Number(localStorage.getItem('pfYtAccount')) || null,
  find: null, // the main channel looked up publicly: { address, channel, connected, can_look_up }
  videos: null, // null = loading, [] = none
  videosError: '',
  uploads: [],
  uploading: null,
  reels: [],
  waiting: null, // { url, since } while the user signs in in the browser
  form: blankForm(),
  map: null, // where each reel is uploaded: { channels, platforms, reels, other }
  mapAll: localStorage.getItem('pfMapAll') === '1', // show reels not uploaded anywhere too
  regen: null, // the SEO part being written again from the upload form
  drawn: '', // which YouTube view is on screen, to avoid redrawing the form while typing
};

function blankForm() {
  return {
    file: null, // { path, name, size, reel_export_id, seo, match }
    auto: null, // what the picked file filled in, to replace while unchanged
    title: '',
    description: '',
    tags: [],
    privacy: 'private',
    account_id: null, // the channel it goes to (the one on screen by default)
    made_for_kids: localStorage.getItem('pfKids') === null ? null : localStorage.getItem('pfKids') === '1',
    category_id: localStorage.getItem('pfCategory') || '22',
    sendThumb: true, // send the reel's thumbnail with the upload
    publish_at: '', // with privacy 'scheduled': when YouTube makes it public (ISO time)
  };
}

/* ---------- icons ---------- */
const svg = (d, cls = 'ic') => `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
const GLYPH = {
  youtube: '<rect x="3" y="6" width="18" height="12" rx="4"/><path d="M10.5 9.5l4 2.5-4 2.5z"/>',
  facebook: '<path d="M14.5 21v-7.5h2.6l.4-3.2h-3V8.4c0-.9.3-1.5 1.6-1.5h1.6V4.1A21 21 0 0015.4 4c-2.3 0-3.9 1.4-3.9 4v2.3H9v3.2h2.5V21"/>',
  tiktok: '<path d="M14 4v10.5a3.5 3.5 0 11-3.5-3.5M14 4c.5 2.5 2.2 4 5 4.2"/>',
  instagram: '<rect x="4" y="4" width="16" height="16" rx="5"/><circle cx="12" cy="12" r="3.6"/><circle cx="16.6" cy="7.4" r=".6"/>',
};
const I = {
  ext: '<path d="M14 5h5v5M19 5l-8 8M17 14v4a1 1 0 01-1 1H6a1 1 0 01-1-1V8a1 1 0 011-1h4"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  warn: '<path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17h.01"/>',
  lock: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 018 0v3"/>',
  file: '<path d="M14 3H7a2 2 0 00-2 2v14a2 2 0 002 2h10a2 2 0 002-2V8z"/><path d="M14 3v5h5"/>',
  up: '<path d="M12 16V4m0 0l-4 4m4-4l4 4M4 16v2a2 2 0 002 2h12a2 2 0 002-2v-2"/>',
  refresh: '<path d="M20 11a8 8 0 00-14.6-4.5L4 8M4 4v4h4M4 13a8 8 0 0014.6 4.5L20 16m0 4v-4h-4"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  folder: '<path d="M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2z"/>',
  reel: '<rect x="3" y="5" width="18" height="14" rx="2.5"/><path d="M3 9.5h18M7.5 5l2 4.5M13 5l2 4.5M10 13v3.5l3.2-1.75z"/>',
  eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
  mail: '<rect x="3" y="5" width="18" height="14" rx="2.5"/><path d="M3.5 7l8.5 6 8.5-6"/>',
  spark: '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5L18 18M6 18l2.5-2.5M15.5 8.5L18 6"/>',
  img: '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="9" cy="10" r="1.8"/><path d="M21 16l-5-5-8 8"/>',
  map: '<path d="M9 4L3 6v14l6-2 6 2 6-2V4l-6 2z"/><path d="M9 4v14M15 6v14"/>',
  unplug: '<path d="M7 17l-3 3M17 7l3-3M9 11l-2 2a3 3 0 004 4l2-2M15 13l2-2a3 3 0 00-4-4l-2 2M4 4l16 16"/>',
};
const icon = (n) => svg(I[n] || '');
const glyph = (p) => svg(GLYPH[p] || '');

/* ---------- helpers ---------- */
async function api(path, opts = {}) {
  const res = await fetch(API + path, opts);
  let data = null;
  try { data = await res.json(); } catch { /* empty */ }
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
  toast.timer = setTimeout(() => t.classList.remove('show'), bad ? 7000 : 3500);
}

function ask(title, text, yes) {
  const d = $('#ask');
  $('#ask-title').textContent = title;
  $('#ask-text').textContent = text;
  $('#ask-yes').textContent = yes;
  d.showModal();
  return new Promise((resolve) => {
    const done = (v) => { d.close(); resolve(v); };
    $('#ask-yes').onclick = () => done(true);
    $('#ask-no').onclick = () => done(false);
    d.oncancel = () => resolve(false);
  });
}

const nf = new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 });
const count = (n) => (n == null ? '—' : nf.format(n));
function bytes(n) {
  if (n == null) return '';
  const u = ['B', 'KB', 'MB', 'GB'];
  let i = 0;
  while (n >= 1000 && i < u.length - 1) { n /= 1000; i += 1; }
  return `${n.toFixed(n >= 100 || i === 0 ? 0 : 1)} ${u[i]}`;
}
function ago(when) {
  const t = typeof when === 'number' ? when * 1000 : Date.parse(when);
  if (!t) return '';
  const s = (Date.now() - t) / 1000;
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  if (s < 86400 * 30) return `${Math.floor(s / 86400)} d ago`;
  return new Date(t).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
}
function secs(d) {
  if (!d) return '';
  const m = Math.floor(d / 60);
  return `${m}:${String(Math.round(d % 60)).padStart(2, '0')}`;
}
const base = (p) => p.split('/').pop();
/* Web pages open in the system browser through the server: the desktop app's window can't open them itself. */
function openExternal(url) {
  send('/open', 'POST', { url }).catch(() => window.open(url, '_blank', 'noopener'));
}
const ext = (url, label, cls = 'btn small') => `<a class="${cls}" href="${esc(url)}" data-ext>${label} ${icon('ext')}</a>`;

/* ---------- platform tabs ---------- */
function renderTabs() {
  const list = state.data?.platforms || [];
  $('#platforms').innerHTML = list.map((p) => {
    const yt = p.id === 'youtube';
    const accs = yt ? state.accounts : [];
    const expired = accs.some((a) => a.status !== 'connected');
    const sub = p.soon ? 'Coming soon'
      : accs.length > 1 ? `${accs.length} channels`
        : accs.length ? (expired ? 'Sign in again' : esc(accs[0].handle || accs[0].title))
          : p.client ? 'Ready to connect' : 'Not set up';
    const dot = !accs.length ? '' : expired ? 'warn' : 'ok';
    return `<button class="pf-tab ${p.id === state.tab ? 'on' : ''}" data-site="${p.id}" ${p.soon ? 'disabled aria-disabled="true"' : ''}
        aria-pressed="${p.id === state.tab}">
      <span class="mark">${glyph(p.id)}</span>
      <span class="pf-tab-text"><b>${esc(p.name)}</b><small>${dot ? `<i class="dot ${dot}"></i>` : ''}${sub}</small></span>
    </button>`;
  }).join('');
}

/* ---------- YouTube panel ---------- */
function renderPanel() {
  const yt = state.data?.platforms.find((p) => p.id === 'youtube');
  if (!yt) return;
  const view = !yt.client ? 'setup' : !state.account ? 'connect' : 'connected';
  if (view === 'connected') {
    if (state.drawn !== `connected:${state.account.id}`) {
      $('#panel').innerHTML = connectedView();
      state.drawn = `connected:${state.account.id}`;
      renderVideos();
      if (state.map) renderMap();
      loadMap();
      loadPlan(state.account).then(() => loadRadar());
    } else planAccount(state.account);
    renderAccounts();
    renderFind();
    renderChannel();
    renderUploads();
  } else {
    $('#panel').innerHTML = view === 'setup' ? setupView(yt) : connectView(yt);
    state.drawn = view;
  }
}

const CONSOLE = 'https://console.cloud.google.com';
function setupView(yt) {
  const steps = [
    ['Create a Google Cloud project', 'Any name works, for example “Footage Analyzer”. It’s free; no billing is needed.',
      ext(`${CONSOLE}/projectcreate`, 'New project')],
    ['Turn on YouTube Data API v3', 'With the new project selected at the top of the page, press <b>Enable</b>.',
      ext(`${CONSOLE}/apis/library/youtube.googleapis.com`, 'YouTube Data API v3')],
    ['Set up the sign-in screen', `Press <b>Get started</b>: app name “Footage Analyzer”, your email, audience
      <b>External</b>. Then under <b>Audience</b> press <b>Publish app</b> (“In production”). Left in “Testing”, the
      sign-in stops working after 7 days.`, ext(`${CONSOLE}/auth/overview`, 'Google Auth Platform')],
    ['Make a Desktop app client', 'Under <b>Clients</b> press <b>Create client</b>, choose application type <b>Desktop app</b>, then <b>Create</b>.',
      ext(`${CONSOLE}/auth/clients/create`, 'Create client')],
    ['Download its JSON file', 'In the box that opens press <b>Download JSON</b> (or the download button next to the client in the list) and add it below.', ''],
  ];
  return `<div class="card setup">
    <div class="card-head">
      <span class="mark big" data-site="youtube">${glyph('youtube')}</span>
      <div class="grow">
        <h2>Set up YouTube access</h2>
        <p class="muted">Once, about five minutes. You make your own Google sign-in for this app, so the uploads go
          straight from this Mac to your channel; no other service is involved.</p>
      </div>
    </div>
    <ol class="steps">
      ${steps.map(([t, p, a], i) => `<li><span class="num">${i + 1}</span><div class="step-text"><b>${t}</b><p>${p}</p></div>${a}</li>`).join('')}
    </ol>
    <label id="client-drop" class="drop" tabindex="0">
      ${svg(I.up, 'ic big')}
      <b>Drop the client JSON file here</b>
      <span class="muted">client_secret_….json · or <u>choose it</u></span>
      <input id="client-file" type="file" accept=".json,application/json" hidden>
    </label>
    ${expectedField(yt)}
    <p class="privacy">${icon('lock')}<span>The file holds your app’s client secret. It’s kept in this Mac’s Keychain,
      never in the app’s database, its logs or this page.</span></p>
  </div>`;
}

function expectedField(yt) {
  return `<label class="field expected"><span>Main channel <span class="opt">marked ✓ in your list; you can connect more channels too</span></span>
    <input id="yt-expected" type="url" inputmode="url" spellcheck="false" autocomplete="off"
      placeholder="https://www.youtube.com/@yourchannel" value="${esc(yt.expected ? `https://www.youtube.com/${yt.expected.startsWith('UC') ? `channel/${yt.expected}` : yt.expected}` : '')}">
  </label>`;
}

function connectView(yt) {
  const w = state.waiting;
  return `<div class="card connect">
    <span class="mark huge" data-site="youtube">${glyph('youtube')}</span>
    <h2>Connect your YouTube channel</h2>
    <p class="muted lead">Google opens in your browser. Sign in with the account that owns the channel and allow
      both things it asks for. Then come back here.</p>
    ${expectedField(yt)}
    ${w ? `<div class="waiting"><span class="spin" aria-hidden="true"></span>
        <div><b>Waiting for you to finish in the browser…</b>
        <small class="muted">Didn’t open? <a href="${esc(w.url)}" data-ext-raw>Open Google’s sign-in page</a></small></div>
        <button id="yt-stop" class="btn small" type="button">Cancel</button></div>`
      : `<button id="yt-connect" class="btn primary big" type="button">${glyph('youtube')} Connect YouTube channel</button>`}
    ${yt.expected ? `<details class="find-more wide"><summary>Not sure which Google account has ${esc(yt.expected)}?</summary>
      ${findSteps(yt.expected, false)}${findMore()}</details>` : ''}
    <ul class="tips">
      <li>If the channel is a brand account, choose it in Google’s list of accounts and channels.</li>
      <li>Google may say <i>“Google hasn’t verified this app”</i>. It’s your own app: choose <b>Advanced</b>, then
        <b>Go to Footage Analyzer</b>.</li>
      <li>Tick both boxes: manage your YouTube videos and view your YouTube account.</li>
    </ul>
    <p class="foot muted">Google Cloud project <b>${esc(yt.client.project_id || yt.client.client_hint)}</b> ·
      <button id="yt-client-remove" class="link" type="button">use a different client file</button></p>
  </div>`;
}

function connectedView() {
  return `<div id="yt-accounts" class="accts" aria-label="Your YouTube channels"></div>
    <div id="yt-find"></div>
    <div id="yt-banner"></div>
    <div id="yt-channel" class="card channel"></div>
    ${planCard()}
    ${radarCard()}
    <div class="card queue">
      <div class="card-title"><h3>Uploads</h3><span id="yt-up-sub" class="muted"></span></div>
      <div id="yt-uploads" class="ups"></div>
    </div>
    <div class="card map">
      <div class="card-title"><h3>Where your reels are</h3><span id="map-sub" class="muted"></span>
        <label class="map-all"><input type="checkbox" id="map-all" ${state.mapAll ? 'checked' : ''}> Show reels not uploaded yet</label></div>
      <div id="yt-map" class="map-wrap"></div>
    </div>
    <div class="card videos">
      <div class="card-title"><h3>Recent videos</h3>
        <button id="yt-videos-refresh" class="icon-btn" type="button" title="Refresh" aria-label="Refresh recent videos">${icon('refresh')}</button></div>
      <div id="yt-videos" class="vgrid"></div>
    </div>`;
}

const avatar = (a, cls = 'avatar') => (a.thumbnail
  ? `<img class="${cls}" src="${esc(a.thumbnail)}" alt="" referrerpolicy="no-referrer">`
  : `<span class="${cls} mark" data-site="youtube">${glyph('youtube')}</span>`);

/* The channel list: one chip per connected channel, and "Add channel" (or the wait for the browser sign-in). */
/* When Google ends a channel's sign-in: apps whose consent screen is in "Testing" get 7-day sign-ins.
   null = not known (connected before this was kept), 0 = no end date, else days left (may be fractional). */
function signInLeft(a) {
  if (!a.signed_in_at) return null;
  if (!a.sign_in_ends) return 0;
  return (a.sign_in_ends * 1000 - Date.now()) / 86400000;
}
const day = (t) => new Date(t * 1000).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });
function inDays(d) {
  if (d <= 0) return 'now';
  if (d < 1) return `in ${Math.max(1, Math.round(d * 24))} h`;
  return `in ${Math.floor(d)} day${Math.floor(d) === 1 ? '' : 's'}`;
}

function renderAccounts() {
  const el = $('#yt-accounts');
  if (!el) return;
  const w = state.waiting;
  el.innerHTML = state.accounts.map((a) => {
    const on = a.id === state.account.id;
    const left = signInLeft(a);
    const ending = left > 0 && left <= 2;
    return `<button class="acct ${on ? 'on' : ''}" type="button" data-account="${a.id}" aria-pressed="${on}"
        title="${esc([a.handle || a.title, a.email ? `Signed in as ${a.email}` : '', left > 0 ? `Sign-in ends ${day(a.sign_in_ends)}` : ''].filter(Boolean).join(' · '))}">
      ${avatar(a, 'acct-pic')}
      <span class="acct-text"><b>${esc(a.title || a.handle || 'Channel')}${a.matches ? ` <i class="main" title="Main channel">${icon('check')}</i>` : ''}</b>
        <small>${a.status !== 'connected' ? '<i class="dot warn"></i>Sign in again'
          : ending ? `<i class="dot warn"></i>Sign-in ends ${inDays(left)}` : esc(a.handle || '')}</small></span>
    </button>`;
  }).join('') + (w
    ? `<div class="acct waiting-chip"><span class="spin" aria-hidden="true"></span>
        <span class="acct-text"><b>Finish in your browser…</b>
        <small><a href="${esc(w.url)}" data-ext-raw>Open sign-in again</a> · <button id="yt-stop" class="link" type="button">Cancel</button></small></span></div>`
    : `<button id="yt-connect" class="acct add" type="button" title="Connect another YouTube channel">
        <span class="acct-plus" aria-hidden="true">+</span><span class="acct-text"><b>Add channel</b><small>Another account or brand channel</small></span></button>`);
}

/* Helping find the main channel when it isn't connected: Google never tells an app which account owns a channel,
   but YouTube's own account switcher shows it, and Google's sign-in then lists that account's brand channels. */
function findSteps(name, withConnect = true) {
  const w = state.waiting;
  return `<ol class="find-steps">
    <li><span class="num">1</span><div class="step-text"><b>Find the Google account that owns it</b>
      <p>On YouTube in Chrome, click your picture, then <b>Switch account</b>. Every channel is listed under the email it
      belongs to; look for <b>${esc(name)}</b>. Not there? Sign in to Chrome with your other Google accounts too.</p></div>
      ${ext('https://www.youtube.com/channel_switcher', 'YouTube’s channel list')}</li>
    <li><span class="num">2</span><div class="step-text"><b>Connect with that account</b>
      <p>On Google’s page choose that email. Then, under <b>Choose an account or brand account</b>, pick
      <b>${esc(name)}</b>, not your personal name.</p></div>
      ${withConnect ? (w ? '<span class="chip"><span class="spin" aria-hidden="true"></span>Waiting for the browser…</span>'
        : `<button id="find-connect" class="btn small primary" type="button">${glyph('youtube')} Connect this channel</button>`) : ''}</li>
  </ol>`;
}

function findMore() {
  return `<div class="find-more-body">
    <p>Access given in <b>YouTube Studio → Settings → Permissions</b> doesn’t carry over to apps like this one. Ask the
      channel’s owner to add your Google account as <b>Owner</b> or <b>Manager</b> of the channel’s brand account
      (Brand accounts → the channel → <b>Manage permissions</b>). If it isn’t a brand account, sign in as the account
      that owns it.</p>
    ${ext('https://myaccount.google.com/brandaccounts', 'Brand accounts')}
  </div>`;
}

function renderFind() {
  const el = $('#yt-find');
  if (!el) return;
  const expected = state.data.platforms[0].expected;
  if (!expected || state.accounts.some((a) => a.matches) || localStorage.getItem('pfFindHidden') === expected) {
    el.innerHTML = '';
    return;
  }
  const f = state.find?.address === expected ? state.find : null;
  const c = f?.channel;
  const name = c?.title || expected;
  el.innerHTML = `<div class="card find">
    <div class="find-head">
      ${c ? avatar(c, 'find-pic') : `<span class="find-pic mark" data-site="youtube">${glyph('youtube')}</span>`}
      <div class="grow">
        <p class="eyebrow">Main channel · not connected yet</p>
        <h3>${esc(name)}</h3>
        <p class="muted">${esc(c?.handle || expected)}${c ? ` · ${count(c.followers)} subscribers · ${count(c.video_count)} videos` : ''}</p>
      </div>
      ${c ? ext(c.url, 'View channel') : ''}
      <button id="find-hide" class="icon-btn" type="button" title="Hide" aria-label="Hide this help">${icon('x')}</button>
    </div>
    ${f && !c && f.can_look_up ? `<p class="msg">YouTube has no channel at ${esc(expected)}. Check the address under Main channel.</p>` : ''}
    ${findSteps(name)}
    <details class="find-more"><summary>It isn’t in Google’s list?</summary>${findMore()}</details>
    <details class="find-more" ${f && !c && f.can_look_up ? 'open' : ''}><summary>Change the main channel</summary>
      <div class="find-more-body">${expectedField(state.data.platforms[0])}</div></details>
  </div>`;
}

async function loadFind() {
  const expected = state.data?.platforms[0].expected;
  if (!expected || !state.accounts.length || state.accounts.some((a) => a.matches)) return;
  if (state.find?.address === expected) return;
  try {
    state.find = await api('/youtube/find');
  } catch {
    state.find = { address: expected, channel: null, can_look_up: false };
  }
  renderFind();
}

function selectAccount(id) {
  const a = state.accounts.find((x) => x.id === id);
  if (!a || a.id === state.account?.id) return;
  state.account = a;
  state.selected = a.id;
  localStorage.setItem('pfYtAccount', String(a.id));
  state.videos = null;
  state.uploads = [];
  renderTabs();
  renderPanel();
  loadVideos();
  loadUploads();
}

function renderChannel() {
  const a = state.account;
  const el = $('#yt-channel');
  if (!el) return;
  const match = a.matches === true ? `<span class="chip ok">${icon('check')} Main channel</span>` : '';
  el.innerHTML = `
    ${avatar(a)}
    <div class="who">
      <h2>${esc(a.title || 'YouTube channel')} ${match}</h2>
      <p class="muted">${a.handle ? esc(a.handle) : esc(a.account_id)}</p>
      <p class="signed-in">${icon('mail')}${a.email
        ? `<span>Connected with <b>${esc(a.email)}</b></span>`
        : `<span>Google account not known yet.</span> <button id="yt-email" class="link" type="button"
            title="Sign in again with the same account and pick this channel">Sign in again to show it</button>`}</p>
      ${a.status === 'connected' && signInLeft(a) === 0 ? `<p class="signed-in ok">${icon('check')}<span>Stays signed in: no end date</span></p>` : ''}
    </div>
    <dl class="stats">
      <div><dt>Subscribers</dt><dd>${count(a.followers)}</dd></div>
      <div><dt>Videos</dt><dd>${count(a.video_count)}</dd></div>
    </dl>
    <div class="acts">
      <button class="btn primary up-open" type="button" ${a.status !== 'connected' ? 'disabled' : ''}>${icon('up')} ${hasDraft() ? 'Continue upload' : 'New upload'}</button>
      ${ext(a.url, 'Channel')}
      ${ext('https://studio.youtube.com/', 'Studio')}
      <button id="yt-disconnect" class="icon-btn" type="button" title="Disconnect this channel" aria-label="Disconnect ${esc(a.handle || a.title || 'this channel')}">${icon('unplug')}</button>
    </div>
    ${a.status === 'connected' && signInLeft(a) > 0 ? lastsNote(a) : ''}`;
  const banner = $('#yt-banner');
  banner.innerHTML = a.status !== 'connected'
    ? `<div class="banner warn">${icon('warn')}<span>${esc(a.status_note || 'The sign-in stopped working.')}</span>
        <button id="yt-reconnect" class="btn small primary" type="button">Connect again</button></div>`
    : '';
}

/* A sign-in that Google will end: say when, and how to make it last. */
function lastsNote(a) {
  const left = signInLeft(a);
  return `<div class="lasts ${left <= 2 ? 'soon' : ''}">
    ${icon('clock')}
    <div class="grow"><b>Sign-in ends ${day(a.sign_in_ends)} (${inDays(left)})</b>
      <p>Your Google app is in <b>Testing</b>, so Google ends sign-ins after 7 days. Publish the app (Audience → <b>Publish
      app</b>), then sign in again here: the new sign-in has no end date.</p></div>
    <div class="lasts-acts">
      ${ext('https://console.cloud.google.com/auth/audience', 'Publish the app')}
      <button id="yt-resign" class="btn small primary" type="button">Sign in again</button>
    </div>
  </div>`;
}

/* ---------- upload panel ----------
   "New upload" opens a panel from the right: the video on the left, its details on the right, and a footer that says
   what's still missing. Closing it keeps the draft; Esc or a click outside closes it. */
const CATEGORIES = [['22', 'People & Blogs'], ['27', 'Education'], ['24', 'Entertainment'], ['29', 'Nonprofits & Activism'],
  ['26', 'Howto & Style'], ['25', 'News & Politics'], ['1', 'Film & Animation'], ['10', 'Music'], ['19', 'Travel & Events']];
const PRIVACY = [
  ['private', 'Private', 'Only you, and people you invite'],
  ['unlisted', 'Unlisted', 'Anyone with the link'],
  ['public', 'Public', 'Everyone on YouTube'],
  ['scheduled', 'Scheduled', 'Uploads now, goes public at a time you pick'],
];
const when = (iso) => new Date(iso).toLocaleString(undefined, { weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit', hour12: true });
// a datetime-local input's value for an ISO time, in this Mac's time zone
const localInput = (iso) => {
  const d = new Date(iso);
  const z = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${z(d.getMonth() + 1)}-${z(d.getDate())}T${z(d.getHours())}:${z(d.getMinutes())}`;
};
const hasDraft = () => Boolean(state.form.file || state.form.title.trim() || state.form.description.trim() || state.form.tags.length);
const target = () => state.accounts.find((a) => a.id === state.form.account_id) || state.account;

function openUpload() {
  const d = $('#upload');
  if (!d || !state.account) return;
  const ok = state.accounts.filter((a) => a.status === 'connected');
  if (!ok.some((a) => a.id === state.form.account_id)) state.form.account_id = (state.account.status === 'connected' ? state.account : ok[0] || state.account).id;
  renderForm();
  if (!d.open) d.showModal();
  document.documentElement.classList.add('drawer-open');
  (state.form.file ? $('#f-title') : $('[data-reel], #f-pick'))?.focus();
}

function closeUpload() {
  const d = $('#upload');
  if (!d?.open) return;
  readForm();
  d.close();
}

function renderForm() {
  const el = $('#yt-form');
  if (!el) return;
  const f = state.form;
  const to = target();
  const ok = state.accounts.filter((a) => a.status === 'connected');
  el.innerHTML = `
    <header class="dr-head">
      <div class="dr-title">
        <h2 id="upload-title">New upload</h2>
        <label class="to">${to ? avatar(to, 'to-pic') : ''}<span class="sr">Upload to</span>
          <select id="f-account" aria-label="Channel to upload to">${ok.map((a) => `<option value="${a.id}" ${a.id === to?.id ? 'selected' : ''}>${esc(a.title || a.handle)}${a.handle ? ` · ${esc(a.handle)}` : ''}</option>`).join('')}</select>
        </label>
      </div>
      <button id="up-close" class="icon-btn" type="button" title="Close (Esc). Your draft is kept." aria-label="Close">${icon('x')}</button>
    </header>

    <div class="dr-body">
      <section class="dr-video" aria-labelledby="h-video">
        <h3 id="h-video" class="sec"><span class="num">1</span>Video</h3>
        <div id="f-video">${videoPane()}</div>
      </section>

      <section class="dr-details" aria-labelledby="h-details">
        <h3 id="h-details" class="sec"><span class="num">2</span>Details</h3>
        <div id="f-ai">${aiBar()}</div>
        <label class="field"><span>Title <b class="req" aria-hidden="true">*</b><span class="count" id="c-title"></span></span>
          <input id="f-title" type="text" maxlength="100" value="${esc(f.title)}" placeholder="Something people would search for" required autocomplete="off"></label>
        <div id="f-titles">${titleOpts()}</div>
        <label class="field"><span>Description <span class="count" id="c-desc"></span></span>
          <textarea id="f-desc" rows="6" placeholder="Tell viewers what the video is about. #Hashtags here show above the title.">${esc(f.description)}</textarea></label>
        <div id="f-descs">${descOpts()}</div>
        <div class="field"><span id="l-tags">Tags <span class="opt">Enter or comma after each</span><span class="count" id="c-tags"></span></span>
          <div class="tags" id="f-tagbox">
            ${f.tags.map((t, i) => `<span class="tag">${esc(t)}<button type="button" data-tag="${i}" aria-label="Remove tag ${esc(t)}">${icon('x')}</button></span>`).join('')}
            <input id="f-tags" type="text" aria-labelledby="l-tags" placeholder="${f.tags.length ? '' : 'islam, dua, reminder'}" autocomplete="off">
          </div>
        </div>

        <h3 class="sec"><span class="num">3</span>Audience and visibility</h3>
        <fieldset class="field"><legend>Made for kids? <b class="req" aria-hidden="true">*</b> <span class="opt">YouTube requires an answer</span></legend>
          <div class="opts two">
            <label class="opt-card"><input type="radio" name="kids" value="0" ${f.made_for_kids === false ? 'checked' : ''}>
              <span><b>No, it’s not made for kids</b><small>Comments and the usual features stay on</small></span></label>
            <label class="opt-card"><input type="radio" name="kids" value="1" ${f.made_for_kids === true ? 'checked' : ''}>
              <span><b>Yes, it’s made for kids</b><small>Comments and some features are turned off</small></span></label>
          </div>
        </fieldset>
        <fieldset class="field"><legend>Visibility</legend>
          <div class="opts four">
            ${PRIVACY.map(([v, n, d]) => `<label class="opt-card"><input type="radio" name="privacy" value="${v}" ${f.privacy === v ? 'checked' : ''}>
              <span><b>${n}</b><small>${d}</small></span></label>`).join('')}
          </div>
        </fieldset>
        <div id="f-when">${whenPane()}</div>
        <p class="note">${icon('lock')}<span>Until Google audits your API project, YouTube keeps videos uploaded through it
          <b>private</b>, whatever you choose here. You can change it in YouTube Studio later.
          ${ext('https://support.google.com/youtube/contact/yt_api_form', 'Request the audit', 'link')}</span></p>
        <label class="field cat"><span>Category</span>
          <select id="f-cat">${CATEGORIES.map(([id, n]) => `<option value="${id}" ${f.category_id === id ? 'selected' : ''}>${n}</option>`).join('')}</select></label>
      </section>
    </div>

    <footer class="dr-foot">
      <div id="f-ready" class="ready" aria-live="polite"></div>
      <p id="f-msg" class="msg" role="alert" hidden></p>
      <div class="dr-acts">
        <button id="f-clear" class="btn ghost" type="button" ${hasDraft() ? '' : 'hidden'}>Discard draft</button>
        <button id="f-later" class="btn" type="button">Close</button>
        <button id="f-go" class="btn primary" type="submit" title="Upload (⌘ Return)">${icon('up')} <span id="f-go-label"></span></button>
      </div>
    </footer>`;
  counts();
  renderWhen();
}

/* "Scheduled": the planner's next free times as one-click choices, or any time. */
let slotsCache = { account: null, items: [] };
function whenPane() {
  const f = state.form;
  if (f.privacy !== 'scheduled') return '';
  const items = slotsCache.account === target()?.id ? slotsCache.items : null;
  const free = (items || []).filter((s) => !s.booked).slice(0, 12);
  return `<div class="field when">
    <span>Goes public at <b class="req" aria-hidden="true">*</b> <span class="opt">YouTube keeps it private until then</span></span>
    ${items === null ? '<p class="muted small">Loading your planned times…</p>' : free.length ? `<div class="when-slots" role="group" aria-label="Planned upload times">
      ${free.map((s) => `<button type="button" class="when-slot ${f.publish_at && Date.parse(f.publish_at) === Date.parse(s.at) ? 'on' : ''}" data-when="${esc(s.at)}"
          title="${esc(s.idea ? `Reel idea: ${s.idea}` : '')}">
        <small>${esc(s.day)}${s.rank === 1 ? ' · ★ Best' : ''}</small><b>${esc(s.time)}</b><small>${esc(s.group)}</small></button>`).join('')}
    </div>` : '<p class="muted small">No free planned time in the next 7 days: pick one below.</p>'}
    <label class="when-any"><span class="muted small">Or any time:</span>
      <input id="f-when-at" type="datetime-local" value="${f.publish_at ? localInput(f.publish_at) : ''}" min="${localInput(new Date(Date.now() + 15 * 60000).toISOString())}"></label>
    ${f.publish_at ? `<p class="when-pick">${icon('clock')} Goes public <b>${esc(when(f.publish_at))}</b></p>` : ''}
    <p class="muted small">The video uploads now and stays private; YouTube makes it public at this time. While your API
      project isn’t audited (see below), YouTube may keep it private: then press Publish in YouTube Studio at that time.</p>
  </div>`;
}

async function renderWhen() {
  const el = $('#f-when');
  if (!el) return;
  el.innerHTML = whenPane();
  const to = target();
  if (state.form.privacy === 'scheduled' && to && slotsCache.account !== to.id) {
    try { slotsCache = { account: to.id, items: await upcomingSlots(to) }; } catch { slotsCache = { account: to.id, items: [] }; }
    if ($('#f-when')) $('#f-when').innerHTML = whenPane();
    counts();
  }
}

function videoPane() {
  const f = state.form;
  if (f.file) {
    return `<div class="player">
        <video src="${API}/preview?path=${encodeURIComponent(f.file.path)}" preload="metadata" playsinline controls></video>
      </div>
      <div class="file-row">
        ${icon('file')}<div class="grow"><b title="${esc(f.file.path)}">${esc(f.file.name)}</b>
          <small class="muted">${[f.file.reel_export_id ? 'From Reel Generator' : '', bytes(f.file.size), f.file.duration ? secs(f.file.duration) : ''].filter(Boolean).join(' · ')}</small></div>
        <button id="f-change" class="btn small" type="button">Change</button>
      </div>${seoNote(f.file)}${thumbRow(f.file)}${whereRow(f.file)}`;
  }
  const reels = state.reels.slice(0, 8);
  return `${reels.length ? `<p class="hint">Your latest reels from the Reel Generator</p>
      <div class="reels">${reels.map((r) => `<button type="button" class="reel" data-reel="${r.id}" ${r.file_exists === false ? 'disabled title="The file is no longer there"' : ''}>
        <span class="rthumb"><video src="${API}/preview?path=${encodeURIComponent(r.file_path)}#t=1" preload="metadata" muted playsinline tabindex="-1"></video>
          ${r.duration ? `<i>${secs(r.duration)}</i>` : ''}</span>
        <span class="rtext"><b>${esc(r.project_name || r.file_name)}</b><small class="muted">${[bytes(r.size_bytes), ago(r.created_at)].filter(Boolean).join(' · ')}</small></span>
      </button>`).join('')}</div>`
    : '<p class="hint">Reels you export in the Reel Generator show up here, ready to upload.</p>'}
    <button id="f-pick" class="pick" type="button">${icon('folder')}<span><b>Choose a video on this Mac</b><small class="muted">MP4, MOV, WebM and more</small></span></button>`;
}

function seoNote(file) {
  if (file.looking) return '<p class="seo-note muted">Looking for this video’s reel and its SEO…</p>';
  const m = file.match;
  if (!m) return '';
  const how = m.how === 'id' ? `by its number [${esc(m.file_id)}]` : m.how === 'fingerprint' ? 'as the same video' : 'by where it was exported';
  return file.seo
    ? `<p class="seo-note ok">${icon('check')}<span>Title, description and tags from the SEO of the reel <b>${esc(m.name)}</b>, found ${how}.</span></p>`
    : `<p class="seo-note muted">This is the reel <b>${esc(m.name)}</b> (found ${how}). It has no SEO yet: write it in Reel Generator → SEO.</p>`;
}

/* The reel's thumbnail: make or edit it here, and send it with the upload. */
function thumbRow(file) {
  if (file.looking) return '';
  const pid = file.match?.project_id;
  if (!pid) return '<p class="thumb-row muted small">A custom thumbnail can be made for reels from the Reel Generator. Otherwise YouTube picks one.</p>';
  const t = file.thumb;
  return `<div class="thumb-row">
    ${t ? `<button type="button" id="f-thumb-img" class="thumb-pic ${t.width > t.height ? 'wide' : 'tall'}" title="Edit the thumbnail"><img src="${esc(t.url)}" alt="Thumbnail"></button>`
    : `<span class="thumb-pic empty">${icon('img')}</span>`}
    <div class="grow"><b>Thumbnail</b>
      ${t ? `<label class="thumb-send"><input type="checkbox" id="f-sendthumb" ${state.form.sendThumb ? 'checked' : ''}> Send it with this upload</label>
        <small class="muted">Set once YouTube has processed the video. The channel must be verified.</small>`
      : '<small class="muted">None yet: YouTube will pick a frame.</small>'}
    </div>
    <button type="button" id="f-thumb" class="btn small">${icon('img')} ${t ? 'Edit' : 'Make one'}</button>
  </div>`;
}

/* Where this reel is already: so it isn't uploaded twice by mistake. */
function whereRow(file) {
  const pid = file.match?.project_id;
  const reel = pid && state.map?.reels.find((r) => r.project_id === pid);
  const ups = (reel?.uploads || []).filter((u) => u.status !== 'failed');
  if (!ups.length) return '';
  return `<div class="where-row">${icon('map')}<div><b>Already uploaded</b>
    ${ups.map((u) => `<span>${glyph(u.platform)} ${esc(u.account || '')}${u.handle ? ` <small class="muted">${esc(u.handle)}</small>` : ''} · ${u.status === 'done' ? `${esc(u.privacy)}, ${ago(u.at)}${u.url ? ` · ${ext(u.url, 'Watch', 'link')}` : ''}` : 'uploading now'}</span>`).join('')}
  </div></div>`;
}

/* The reel's SEO from the upload form: other titles and earlier descriptions to pick, and the AI writing again. */
function aiBar() {
  const file = state.form.file;
  const pid = file?.match?.project_id;
  if (!pid || file.looking) return '';
  const busy = state.regen;
  const b = (part, label, hint) => `<button type="button" class="btn small" data-regen="${part}" title="${hint}" ${busy ? 'disabled' : ''}>${busy === part ? '<span class="spin"></span>' : icon('spark')} ${label}</button>`;
  return `<div class="ai-bar">
    <div class="ai-acts">
      ${file.seo ? `${b('title', 'New titles', 'The AI writes 3 new titles from the transcript')}
        ${b('description', 'New description', 'The AI writes the description again (the current one is kept as an option)')}
        ${b('tags', 'New tags', 'The AI writes the tags and hashtags again')}
        ${b('all', 'Regenerate all SEO', 'Plans again from the transcript, looks up searches again, and writes everything again')}`
      : b('all', 'Write SEO for this reel', 'The AI plans from the transcript, looks up searches and writes the title, description and tags')}
    </div>
    <input type="text" id="f-ask" maxlength="300" placeholder="Ask for something different (optional): shorter, warmer, a question…" ${busy ? 'disabled' : ''}>
    ${busy ? `<p class="muted small">${busy === 'all' ? 'Planning, looking up searches and writing… about a minute.' : 'Writing… about 15 seconds.'} Saved with the reel too.</p>` : ''}
  </div>`;
}

function titleOpts() {
  const seo = state.form.file?.seo;
  const opts = [seo?.title, ...(seo?.titles || [])].filter((t, i, a) => t && a.indexOf(t) === i && t !== state.form.title);
  if (!opts.length) return '';
  return `<div class="opts-pick"><small class="muted">Other titles: click to use</small>
    ${opts.slice(0, 8).map((t) => `<button type="button" class="pick-chip" data-pick-title="${esc(t)}">${esc(t)}</button>`).join('')}</div>`;
}

function descOpts() {
  const seo = state.form.file?.seo;
  const cur = state.form.description;
  const opts = [seo?.description, ...(seo?.descriptions || [])].filter((d, i, a) => d && a.indexOf(d) === i && d !== cur);
  if (!opts.length) return '';
  return `<details class="opts-pick desc"><summary><small class="muted">Other descriptions (${opts.length}): click one to use it</small></summary>
    ${opts.map((d, i) => `<button type="button" class="pick-desc" data-pick-desc="${i}"><span>${esc(d.replace(/\s+/g, ' '))}</span><small class="muted">${d.length} characters</small></button>`).join('')}</details>`;
}

function descChoices() {
  const seo = state.form.file?.seo;
  const cur = state.form.description;
  return [seo?.description, ...(seo?.descriptions || [])].filter((d, i, a) => d && a.indexOf(d) === i && d !== cur);
}

function renderSeoBits() {
  for (const [id, fn] of [['#f-ai', aiBar], ['#f-titles', titleOpts], ['#f-descs', descOpts]]) {
    const el = $(id);
    if (el) el.innerHTML = fn();
  }
}

async function lookUp(file) {
  const r = await api(`/reel-seo?path=${encodeURIComponent(file.path)}`);
  file.seo = r.seo;
  file.match = r.match;
  file.thumb = r.thumbnail;
  file.fetched = true;
}

async function regenerate(part) {
  readForm();
  const file = state.form.file;
  const pid = file?.match?.project_id;
  if (!pid || state.regen) return;
  state.regen = part;
  renderSeoBits();
  try {
    const res = await fetch(`/api/reel-generator/projects/${pid}/seo`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ part, instruction: $('#f-ask')?.value || '', language: file.seo?.language || 'auto', research: true }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `Error ${res.status}`);
    await lookUp(file);
    if (state.form.file !== file) return;
    readForm();
    const f = state.form;
    const seo = file.seo;
    if (seo && (part === 'title' || part === 'all')) f.title = seo.title.slice(0, 100);
    if (seo && (part === 'description' || part === 'all')) f.description = seo.description.slice(0, 4500);
    if (seo && (part === 'tags' || part === 'all')) {
      f.tags = [...seo.tags];
      if (part === 'tags') f.description = seo.description.slice(0, 4500); // the hashtags at its end changed
    }
    f.auto = { title: f.title, description: f.description, tags: JSON.stringify(f.tags) };
    if ($('#upload')?.open) {
      $('#f-title').value = f.title;
      $('#f-desc').value = f.description;
      redrawTags();
      renderVideoPane();
    }
    toast(part === 'all' ? 'SEO written again' : 'Written again: the earlier one is under “Other…”');
  } catch (e) {
    toast(e.message, true);
  } finally {
    state.regen = null;
    renderSeoBits();
  }
}

function editThumb() {
  const file = state.form.file;
  const pid = file?.match?.project_id;
  if (!pid) return;
  openThumbEditor({ projectId: pid, name: file.match.name, onSaved: (t) => {
    file.thumb = t;
    if (t) state.form.sendThumb = true;
    if (state.form.file === file && $('#upload')?.open) renderVideoPane();
  } });
}

/* ---------- where each reel is ---------- */
async function loadMap() {
  try {
    state.map = await api('/map');
  } catch { return; }
  renderMap();
  if (state.form.file && $('#upload')?.open) renderVideoPane();
}

function renderMap() {
  const el = $('#yt-map');
  if (!el || !state.map) return;
  const m = state.map;
  const chans = m.channels.filter((c) => c.status !== 'disconnected' || m.reels.some((r) => r.uploads.some((u) => u.account_id === c.id)));
  const soon = m.platforms.filter((p) => !p.ready);
  const uploaded = m.reels.filter((r) => r.uploads.some((u) => u.status !== 'failed'));
  const rows = state.mapAll ? m.reels : m.reels.filter((r) => r.uploads.length);
  $('#map-sub').textContent = m.reels.length ? `${uploaded.length} of ${m.reels.length} reels uploaded` : '';
  if (!rows.length && !m.other.length) {
    el.innerHTML = `<p class="muted pad">${m.reels.length ? 'No reel is uploaded yet. Each upload shows here, by channel.' : 'Reels you make in the Reel Generator show here with every channel they are on.'}</p>`;
    return;
  }
  const cell = (ups) => {
    if (!ups.length) return '<td class="none">—</td>';
    return `<td>${ups.map((u) => {
      const s = u.status === 'done' ? ['ok', icon('check'), u.privacy] : u.status === 'failed' ? ['bad', icon('x'), 'failed'] : ['busy', '<i class="dot"></i>', u.status === 'queued' ? 'queued' : 'uploading'];
      const th = u.thumbnail_status === 'set' ? ' · thumbnail ✓' : u.thumbnail_status === 'waiting' ? ' · thumbnail soon' : u.thumbnail_status === 'failed' ? ' · thumbnail ✕' : '';
      const tip = `${u.title}${u.error ? ` — ${u.error}` : ''}${u.thumbnail_error ? ` — thumbnail: ${u.thumbnail_error}` : ''}`;
      return `<span class="mcell ${s[0]}" title="${esc(tip)}">${s[1]}${u.url ? `<a href="${esc(u.url)}" data-ext>${esc(s[2])}</a>` : esc(s[2])}<small class="muted">${esc(ago(u.at))}${th}</small></span>`;
    }).join('')}</td>`;
  };
  const head = `<tr><th scope="col">Reel</th>${chans.map((c) => `<th scope="col"><span class="mch">${glyph(c.platform)}${esc(c.title || c.handle || '')}</span>${c.handle ? `<small class="muted">${esc(c.handle)}</small>` : ''}</th>`).join('')}
    ${soon.map((p) => `<th scope="col" class="soon"><span class="mch">${glyph(p.id)}${esc(p.name)}</span><small class="muted">coming soon</small></th>`).join('')}</tr>`;
  const body = rows.map((r) => `<tr><th scope="row"><b>${esc(r.name)}</b>${r.duration ? `<small class="muted">${secs(r.duration)}</small>` : ''}</th>
    ${chans.map((c) => cell(r.uploads.filter((u) => u.account_id === c.id))).join('')}${soon.map(() => '<td class="none soon">—</td>').join('')}</tr>`).join('');
  const other = m.other.length ? `<tr class="sep"><th colspan="${1 + chans.length + soon.length}">Other videos (not from a reel)</th></tr>
    ${m.other.map((u) => `<tr><th scope="row"><b>${esc(u.title)}</b><small class="muted">${esc(u.file_name)}</small></th>
      ${chans.map((c) => cell(u.account_id === c.id ? [u] : [])).join('')}${soon.map(() => '<td class="none soon">—</td>').join('')}</tr>`).join('')}` : '';
  el.innerHTML = `<table class="map-table"><thead>${head}</thead><tbody>${body}${other}</tbody></table>`;
}

function renderVideoPane() {
  const el = $('#f-video');
  if (el) el.innerHTML = videoPane();
  counts();
}

function pendingTag() { return ($('#f-tags')?.value || '').trim().replace(/^#/, ''); }

function counts() {
  const t = $('#f-title'); const d = $('#f-desc');
  if (!t) return;
  const f = state.form;
  const tl = t.value.length;
  const dl = new TextEncoder().encode(d.value).length;
  const tags = [...f.tags, pendingTag()].filter(Boolean);
  const gl = tags.reduce((s, x) => s + x.length + (x.includes(' ') ? 2 : 0), 0) + Math.max(0, tags.length - 1);
  const set = (id, n, max) => { const el = $(id); el.textContent = `${n}/${max}`; el.classList.toggle('over', n > max); };
  set('#c-title', tl, 100);
  set('#c-desc', dl, 5000);
  set('#c-tags', gl, 500);
  // what's still missing, shown next to the Upload button
  const kids = $('input[name=kids]:checked');
  const scheduled = ($('input[name=privacy]:checked')?.value || f.privacy) === 'scheduled';
  const missing = [
    !f.file && 'a video', !t.value.trim() && 'a title', !kids && 'the “made for kids” answer',
    scheduled && !f.publish_at && 'a time to go public',
  ].filter(Boolean);
  const over = dl > 5000 || gl > 500 || /[<>]/.test(t.value + d.value);
  const ready = !missing.length && !over;
  $('#f-ready').innerHTML = ready
    ? `<span class="ok">${icon('check')} Ready to upload to <b>${esc(target()?.title || 'YouTube')}</b></span>`
    : over ? `<span class="warn">${icon('warn')} ${/[<>]/.test(t.value + d.value) ? 'YouTube doesn’t allow < or > in the title or description.' : 'Something is over YouTube’s limit.'}</span>`
      : `<span class="todo">Still needed: ${missing.join(', ')}</span>`;
  const priv = $('input[name=privacy]:checked')?.value || 'private';
  $('#f-go-label').textContent = priv === 'scheduled' ? (f.publish_at ? `Upload, public ${when(f.publish_at)}` : 'Upload and schedule')
    : `Upload as ${priv}`;
  $('#f-go').setAttribute('aria-disabled', String(!ready));
  $('#f-go').classList.toggle('off', !ready);
  $('#f-clear').hidden = !(f.file || t.value.trim() || d.value.trim() || tags.length);
}

function addTags(text) {
  const f = state.form;
  for (const t of text.split(',').map((x) => x.trim().replace(/^#/, '')).filter(Boolean)) {
    if (!f.tags.some((x) => x.toLowerCase() === t.toLowerCase())) f.tags.push(t);
  }
}

function redrawTags() {
  const box = $('#f-tagbox');
  if (!box) return;
  box.querySelectorAll('.tag').forEach((n) => n.remove());
  box.insertAdjacentHTML('afterbegin', state.form.tags.map((t, i) => `<span class="tag">${esc(t)}<button type="button" data-tag="${i}" aria-label="Remove tag ${esc(t)}">${icon('x')}</button></span>`).join(''));
  $('#f-tags').placeholder = state.form.tags.length ? '' : 'islam, dua, reminder';
  counts();
}

function readForm() {
  const f = state.form;
  if (!$('#f-title')) return;
  f.title = $('#f-title').value;
  f.description = $('#f-desc').value;
  if (pendingTag()) { addTags($('#f-tags').value); $('#f-tags').value = ''; }
  f.privacy = $('input[name=privacy]:checked')?.value || 'private';
  const kids = $('input[name=kids]:checked')?.value;
  f.made_for_kids = kids == null ? null : kids === '1';
  f.category_id = $('#f-cat')?.value || '22';
  f.account_id = Number($('#f-account')?.value) || f.account_id;
}

function formMsg(text) {
  const m = $('#f-msg');
  if (!m) return;
  m.textContent = text || '';
  m.hidden = !text;
}

/* A picked video: fill in the title, description and tags from its reel's SEO (Reel Generator → SEO). The reel is
   found wherever the file is: its export path, the same bytes, or the [number] in its name. What the previous file
   filled in is replaced while you haven't changed it; your own typing is kept. */
async function chooseFile(file) {
  readForm();
  state.form.file = file;
  if (!file.fetched && file.path) {
    file.looking = true;
    if ($('#upload')?.open) { renderVideoPane(); renderSeoBits(); }
    try {
      await lookUp(file);
    } catch { /* no reel: the file name is the title */ }
    file.looking = false;
    if (state.form.file !== file) return; // another file was picked meanwhile
    if ($('#upload')?.open) readForm();
  }
  const f = state.form;
  const seo = file.seo;
  const auto = f.auto || {};
  const untouched = (now, before) => !String(now).trim() || now === before;
  const title = (seo?.title || file.title || file.name.replace(/\.[^.]+$/, '')).slice(0, 100);
  const description = (seo?.description || file.text || '').slice(0, 4500);
  const tags = seo?.tags?.length ? [...seo.tags] : [];
  if (untouched(f.title, auto.title)) f.title = title;
  if (untouched(f.description, auto.description)) f.description = description;
  if (!f.tags.length || JSON.stringify(f.tags) === auto.tags) f.tags = tags;
  f.auto = { title: f.title, description: f.description, tags: JSON.stringify(f.tags) };
  if ($('#upload')?.open) {
    $('#f-title').value = f.title;
    $('#f-desc').value = f.description;
    redrawTags();
    renderVideoPane();
    renderSeoBits();
    $('#f-title').focus();
  }
}

function chooseReel(id) {
  const r = state.reels.find((x) => String(x.id) === String(id));
  if (!r) return;
  chooseFile({ path: r.file_path, name: r.file_name, size: r.size_bytes, duration: r.duration, reel_export_id: r.id,
    title: r.project_name, text: r.text });
}

async function submitUpload(e) {
  e?.preventDefault();
  readForm();
  const f = state.form;
  if (!f.file) { formMsg('Choose a video first.'); return; }
  if (!f.title.trim()) { $('#f-title').focus(); formMsg('Give the video a title.'); return; }
  if (f.made_for_kids === null) { $('input[name=kids]')?.focus(); formMsg('Say whether the video is made for kids: YouTube requires an answer.'); return; }
  if (f.privacy === 'scheduled' && !f.publish_at) { formMsg('Pick when the video goes public.'); return; }
  if ($('#f-go').classList.contains('off')) { formMsg('Fix what’s marked above first.'); return; }
  formMsg('');
  const btn = $('#f-go');
  btn.disabled = true;
  const to = target();
  try {
    await send(`/youtube/accounts/${to.id}/uploads`, 'POST', {
      file_path: f.file.path, title: f.title, description: f.description, tags: f.tags,
      privacy: f.privacy === 'scheduled' ? 'private' : f.privacy, publish_at: f.privacy === 'scheduled' ? f.publish_at : null,
      category_id: f.category_id, made_for_kids: f.made_for_kids, reel_export_id: f.file.reel_export_id || null,
      project_id: f.file.match?.project_id || null, thumbnail: Boolean(f.file.thumb && f.sendThumb),
    });
    localStorage.setItem('pfKids', f.made_for_kids ? '1' : '0');
    localStorage.setItem('pfCategory', f.category_id);
    state.form = blankForm();
    $('#upload').close();
    toast(f.privacy === 'scheduled' ? `Uploading to ${to.title || to.handle}. It goes public ${when(f.publish_at)}.`
      : `Uploading to ${to.title || to.handle}. You can keep working.`);
    slotsCache = { account: null, items: [] };
    loadScheduled();
    if (to.id !== state.account.id) selectAccount(to.id);
    else loadUploads();
    loadMap();
    tick(); // poll quickly while it uploads
  } catch (err) {
    formMsg(err.message);
  } finally {
    btn.disabled = false;
  }
}

/* ---------- uploads ---------- */
const STATUS = {
  queued: ['Waiting', ''], uploading: ['Uploading', 'info'], done: ['Uploaded', 'ok'], failed: ['Failed', 'bad'], canceled: ['Canceled', ''],
};

function renderUploads() {
  const el = $('#yt-uploads');
  if (!el) return;
  const items = state.uploads;
  $('#yt-up-sub').textContent = items.length ? `${items.length}` : '';
  if (!items.length) {
    el.innerHTML = `<div class="empty">${icon('up')}<p class="muted">Nothing uploaded from here yet. Uploads carry on in
      the background, even if you leave this page.</p>
      <button class="btn primary up-open" type="button" ${state.account.status !== 'connected' ? 'disabled' : ''}>${icon('up')} Upload a video</button></div>`;
    return;
  }
  el.innerHTML = items.map((u) => {
    const [label, tone] = STATUS[u.status] || [u.status, ''];
    const pct = u.file_size ? Math.min(100, Math.round((u.bytes_sent / u.file_size) * 100)) : 0;
    const busy = u.status === 'uploading' || u.status === 'queued';
    return `<article class="up ${u.status}" data-id="${u.id}">
      <div class="up-top">
        <b class="up-title" title="${esc(u.file_path)}">${esc(u.title)}</b>
        <span class="badge ${tone}">${u.status === 'uploading' ? '<i class="dot"></i>' : ''}${label}</span>
      </div>
      <small class="muted">${esc(u.file_name)} · ${bytes(u.file_size)} · ${u.publish_at ? 'scheduled' : u.privacy} · ${ago(u.finished_at || u.created_at)}</small>
      ${u.publish_at && !['failed', 'canceled'].includes(u.status) ? `<span class="sched ${u.publish_at * 1000 < Date.now() ? 'past' : ''}">${icon('clock')}
        ${u.publish_at * 1000 < Date.now() ? 'Went public' : 'Goes public'} <b>${esc(when(u.publish_at * 1000))}</b></span>` : ''}
      ${busy ? `<div class="bar"><span style="width:${pct}%"></span></div>
        <small class="muted tnum">${u.status === 'queued' ? (u.bytes_sent ? `Paused at ${pct}%` : 'Starts after the one before it') : `${pct}% · ${bytes(u.bytes_sent)} of ${bytes(u.file_size)}`}</small>` : ''}
      ${u.error ? `<p class="up-err">${esc(u.error)}</p>` : ''}
      ${thumbState(u)}
      <div class="up-acts">
        ${u.url ? ext(u.url, 'Watch') : ''}
        ${u.studio_url ? ext(u.studio_url, 'Edit in Studio') : ''}
        ${busy ? '<button class="btn small" data-act="cancel" type="button">Cancel</button>' : ''}
        ${['failed', 'canceled'].includes(u.status) ? '<button class="btn small" data-act="retry" type="button">Try again</button>' : ''}
        ${u.status === 'done' && u.project_id && u.thumbnail_status !== 'waiting' ? `<button class="btn small" data-act="thumb" type="button" title="Send the reel's current thumbnail to this video">${u.thumbnail_status === 'set' ? 'Send new thumbnail' : 'Send thumbnail'}</button>` : ''}
        ${busy ? '' : `<button class="icon-btn" data-act="remove" type="button" title="Remove from this list (it stays on the map of where your reels are)" aria-label="Remove ${esc(u.title)} from this list">${icon('x')}</button>`}
      </div>
    </article>`;
  }).join('');
}

function thumbState(u) {
  if (!u.thumbnail_status) return '';
  const pic = u.thumbnail_path ? `<img src="${API}/uploads/${u.id}/thumbnail.jpg" alt="">` : '';
  if (u.thumbnail_status === 'set') return `<p class="up-thumb ok">${pic}${icon('check')} Custom thumbnail set</p>`;
  if (u.thumbnail_status === 'waiting') return `<p class="up-thumb">${pic}<span class="spin"></span> Thumbnail: waiting for YouTube to finish processing the video</p>`;
  return `<p class="up-thumb bad">${pic}Thumbnail not set: ${esc(u.thumbnail_error || 'unknown error')}</p>`;
}

async function uploadAction(btn) {
  const id = btn.closest('[data-id]').dataset.id;
  const act = btn.dataset.act;
  try {
    if (act === 'cancel') {
      if (!(await ask('Cancel this upload?', 'What was sent so far is dropped. You can start it again later.', 'Cancel upload'))) return;
      await send(`/uploads/${id}/cancel`, 'POST');
    } else if (act === 'retry') {
      await send(`/uploads/${id}/retry`, 'POST');
      tick();
      return;
    } else if (act === 'remove') {
      await api(`/uploads/${id}`, { method: 'DELETE' });
    } else if (act === 'thumb') {
      await send(`/uploads/${id}/thumbnail`, 'POST');
      toast('The thumbnail will be sent in a moment.');
    }
    await loadUploads();
  } catch (err) {
    toast(err.message, true);
  }
}

/* ---------- recent videos ---------- */
function renderVideos() {
  const el = $('#yt-videos');
  if (!el) return;
  if (state.videosError) { el.innerHTML = `<p class="muted pad">${esc(state.videosError)}</p>`; return; }
  if (state.videos === null) { el.innerHTML = Array.from({ length: 3 }, () => '<div class="v skel"><div class="thumb"></div><p></p></div>').join(''); return; }
  if (!state.videos.length) { el.innerHTML = '<p class="muted pad">No videos on this channel yet.</p>'; return; }
  el.innerHTML = state.videos.map((v) => `<a class="v" href="${esc(v.url)}" data-ext title="${esc(v.title)}">
      <div class="thumb">${v.thumbnail ? `<img src="${esc(v.thumbnail)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : ''}
        ${v.privacy && v.privacy !== 'public' ? `<span class="pv">${icon('lock')}${esc(v.privacy)}</span>` : ''}</div>
      <b>${esc(v.title)}</b>
      <small class="muted">${icon('eye')}${count(v.views)} · ${ago(v.published_at)}</small>
    </a>`).join('');
}

/* ---------- loading ---------- */
async function load() {
  try {
    state.data = await api('');
  } catch (err) {
    $('#panel').innerHTML = `<div class="card"><p class="msg">${esc(err.message)}</p></div>`;
    return;
  }
  const yt = state.data.platforms.find((p) => p.id === 'youtube');
  const before = state.account?.id;
  state.accounts = yt.accounts;
  let pick = state.accounts.find((a) => a.id === state.selected);
  if (state.waiting) {
    // a channel added (or signed in again) since Connect was pressed: show it
    const fresh = state.accounts.find((a) => (a.checked_at || 0) * 1000 >= state.waiting.since - 2000);
    if (fresh) {
      state.waiting = null;
      pick = fresh;
      toast(`Connected ${fresh.handle || fresh.title}`);
    }
  }
  pick = pick || state.accounts.find((a) => a.matches) || state.accounts[0] || null;
  state.account = pick;
  state.selected = pick?.id ?? null;
  if (pick) localStorage.setItem('pfYtAccount', String(pick.id));
  if (pick && pick.id !== before) { state.videos = null; state.uploads = []; }
  renderTabs();
  renderPanel();
  loadFind();
  if (state.account && state.account.id !== before) {
    loadVideos();
    loadUploads();
    if (!before) loadReels();
  }
}

async function loadVideos() {
  if (!state.account || state.account.status !== 'connected') return;
  state.videos = null;
  state.videosError = '';
  renderVideos();
  try {
    state.videos = (await api(`/youtube/accounts/${state.account.id}/videos`)).items;
  } catch (err) {
    state.videosError = err.message;
  }
  renderVideos();
}

async function loadUploads() {
  if (!state.account) return;
  try {
    const d = await api(`/uploads?account_id=${state.account.id}`);
    const was = new Map(state.uploads.map((u) => [u.id, u.status]));
    const thumbWas = new Map(state.uploads.map((u) => [u.id, u.thumbnail_status]));
    state.uploads = d.items;
    state.uploading = d.uploading;
    for (const u of d.items) {
      if (was.get(u.id) && was.get(u.id) !== u.status) {
        if (u.status === 'done') { toast(`Uploaded “${u.title}”`); loadVideos(); }
        loadMap();
        if (u.status === 'failed') toast(`Upload failed: ${u.error}`, true);
      } else if (thumbWas.has(u.id) && thumbWas.get(u.id) !== u.thumbnail_status) {
        if (u.thumbnail_status === 'set') toast(`Thumbnail set on “${u.title}”`);
        if (u.thumbnail_status === 'failed') toast(`Thumbnail not set: ${u.thumbnail_error}`, true);
        loadMap();
      }
    }
    renderUploads();
  } catch { /* next poll */ }
}

async function loadReels() {
  try {
    state.reels = (await api('/reels')).items;
  } catch { state.reels = []; }
  const want = new URLSearchParams(location.search).get('file');
  if (want) {
    history.replaceState(null, '', location.pathname);
    const r = state.reels.find((x) => x.file_path === want);
    if (r) chooseReel(r.id);
    else chooseFile({ path: want, name: base(want) });
    if (state.account?.status === 'connected') openUpload();
  } else if ($('#upload')?.open && !state.form.file) renderVideoPane();
}

/* Poll: quickly while waiting for a sign-in or uploading, slowly otherwise. */
async function tick() {
  let wait = 10000;
  try {
    if (state.waiting) {
      await load();
      wait = state.waiting && Date.now() - state.waiting.since < 15 * 60 * 1000 ? 2000 : 10000;
      if (state.waiting && wait === 10000) { state.waiting = null; renderPanel(); }
    } else if (state.account) {
      await loadUploads();
      if (state.uploads.some((u) => u.status === 'uploading' || u.status === 'queued')) wait = 1500;
    }
  } finally {
    clearTimeout(tick.timer);
    tick.timer = setTimeout(tick, document.hidden ? Math.max(wait, 10000) : wait);
  }
}

/* ---------- file picker ---------- */
const picker = { path: '', parent: '' };
async function browse(path) {
  try {
    const d = await api(`/files?path=${encodeURIComponent(path)}`);
    picker.path = d.path;
    picker.parent = d.parent;
    $('#pk-path').value = d.path;
    $('#pk-up').disabled = !d.path;
    const rows = [
      ...d.dirs.map((x) => `<button type="button" class="pk-item" data-dir="${esc(x.path)}"><span class="pk-ic" aria-hidden="true">${x.kind === 'drive' ? '⛁' : x.kind === 'home' ? '⌂' : '▸'}</span>${esc(x.name)}</button>`),
      ...d.files.map((x) => `<button type="button" class="pk-item file" data-file="${esc(x.path)}" data-size="${x.size}">${icon('file')}<span class="grow">${esc(x.name)}</span><small class="muted">${bytes(x.size)}</small></button>`),
    ];
    $('#pk-list').innerHTML = rows.join('') || '<p class="muted pk-empty">No folders or videos in here.</p>';
  } catch (err) {
    toast(err.message, true);
  }
}

function openPicker() {
  readForm();
  $('#picker').showModal();
  browse(picker.path || (state.reels[0] ? state.reels[0].file_path.replace(/\/[^/]+$/, '') : ''));
}

/* ---------- set up and connect ---------- */
async function addClient(file) {
  if (!file) return;
  if (file.size > 20000) { toast('That file is too big to be a Google client file.', true); return; }
  try {
    await send('/youtube/client', 'POST', { text: await file.text() });
    toast('Client added. Now connect your channel.');
    await load();
  } catch (err) {
    toast(err.message, true);
  }
}

async function saveExpected(input) {
  try {
    const d = await send('/youtube/expected', 'PUT', { address: input.value });
    state.data.platforms[0].expected = d.expected;
    input.classList.remove('bad');
    state.find = null;
    await load(); // which channel is the main one changed
  } catch (err) {
    input.classList.add('bad');
    toast(err.message, true);
  }
}

async function connect() {
  try {
    const d = await send('/youtube/connect', 'POST');
    state.waiting = { url: d.url, since: Date.now() };
    if (!d.opened) window.open(d.url, '_blank', 'noopener');
    renderPanel();
    tick();
  } catch (err) {
    toast(err.message, true);
  }
}

async function disconnect() {
  const a = state.account;
  if (!(await ask(`Disconnect ${a.handle || a.title}?`, 'Google is told to end this app’s access to this channel and its sign-in is removed from this Mac. Videos on YouTube and the upload list stay. Your other channels stay connected.', 'Disconnect'))) return;
  try {
    await send(`/youtube/accounts/${a.id}/disconnect`, 'POST');
    state.account = null;
    state.selected = null;
    state.videos = null;
    state.uploads = [];
    state.drawn = '';
    toast('Disconnected');
    await load();
  } catch (err) {
    toast(err.message, true);
  }
}

/* ---------- events ---------- */
function bind() {
  document.addEventListener('click', (e) => {
    const a = e.target.closest('a[data-ext], a[data-ext-raw]');
    if (a) { e.preventDefault(); openExternal(a.href); return; }
    const t = e.target.closest('button');
    if (!t) return;
    if (t.closest('#platforms')) { state.tab = t.dataset.site; renderTabs(); return; }
    if (t.dataset.act) { uploadAction(t); return; }
    if (t.dataset.account) { selectAccount(Number(t.dataset.account)); return; }
    if (t.dataset.reel) { chooseReel(t.dataset.reel); return; }
    if (t.dataset.regen) { regenerate(t.dataset.regen); return; }
    if (t.dataset.pickTitle !== undefined) {
      $('#f-title').value = t.dataset.pickTitle;
      readForm();
      renderSeoBits();
      counts();
      return;
    }
    if (t.dataset.pickDesc !== undefined) {
      const d = descChoices()[Number(t.dataset.pickDesc)];
      if (d) { $('#f-desc').value = d; readForm(); renderSeoBits(); counts(); }
      return;
    }
    if (t.dataset.when) { state.form.publish_at = t.dataset.when; renderWhen(); counts(); return; }
    if (t.dataset.dir !== undefined) { browse(t.dataset.dir); return; }
    if (t.dataset.file) {
      $('#picker').close();
      chooseFile({ path: t.dataset.file, name: base(t.dataset.file), size: Number(t.dataset.size) });
      return;
    }
    if (t.dataset.tag !== undefined) {
      state.form.tags.splice(Number(t.dataset.tag), 1);
      redrawTags();
      $('#f-tags').focus();
      return;
    }
    if (t.classList.contains('up-open')) { openUpload(); return; }
    switch (t.id) {
      case 'yt-connect': case 'yt-reconnect': case 'find-connect': case 'yt-email': case 'yt-resign': connect(); break;
      case 'find-hide': localStorage.setItem('pfFindHidden', state.data.platforms[0].expected || ''); renderFind(); break;
      case 'yt-stop': state.waiting = null; renderPanel(); break;
      case 'yt-disconnect': disconnect(); break;
      case 'yt-videos-refresh':
        loadVideos();
        api(`/youtube/accounts/${state.account.id}?refresh=1`).then((a) => {
          state.account = a;
          state.accounts = state.accounts.map((x) => (x.id === a.id ? a : x));
          renderAccounts();
          renderChannel();
        }).catch(() => {});
        break;
      case 'yt-client-remove':
        ask('Use a different client file?', 'The saved Google client is removed from the Keychain. You then add a new JSON file.', 'Remove')
          .then((ok) => ok && api('/youtube/client', { method: 'DELETE' }).then(load));
        break;
      case 'f-pick': case 'f-change': openPicker(); break;
      case 'f-thumb': case 'f-thumb-img': editThumb(); break;
      case 'f-clear':
        ask('Discard this draft?', 'The chosen video, title, description and tags are cleared. Nothing is uploaded.', 'Discard')
          .then((ok) => { if (ok) { const to = state.form.account_id; state.form = blankForm(); state.form.account_id = to; renderForm(); } });
        break;
      case 'up-close': case 'f-later': closeUpload(); break;
      case 'pk-up': browse(picker.parent || ''); break;
      case 'pk-places': browse(''); break;
      case 'pk-cancel': $('#picker').close(); break;
      default: break;
    }
  });
  document.addEventListener('submit', (e) => { if (e.target.id === 'yt-form') submitUpload(e); });
  document.addEventListener('input', (e) => {
    if (e.target.id === 'f-tags' && e.target.value.includes(',')) { addTags(e.target.value); e.target.value = ''; redrawTags(); return; }
    if (e.target.closest('#yt-form')) counts();
  });
  document.addEventListener('change', (e) => {
    if (e.target.id === 'f-account') { readForm(); renderForm(); }
    if (e.target.id === 'f-sendthumb') state.form.sendThumb = e.target.checked;
    if (e.target.id === 'map-all') { state.mapAll = e.target.checked; localStorage.setItem('pfMapAll', state.mapAll ? '1' : '0'); renderMap(); }
    if (e.target.name === 'privacy') { state.form.privacy = e.target.value; renderWhen(); }
    if (e.target.id === 'f-when-at') {
      state.form.publish_at = e.target.value ? new Date(e.target.value).toISOString() : '';
      renderWhen();
    }
    if (e.target.name === 'kids' || e.target.name === 'privacy' || e.target.id === 'f-when-at') counts();
    if (e.target.id === 'client-file') addClient(e.target.files[0]);
    if (e.target.id === 'yt-expected') saveExpected(e.target);
  });
  document.addEventListener('keydown', (e) => {
    if (e.target.id === 'client-drop' && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); $('#client-file').click(); }
    if (e.target.id === 'pk-path' && e.key === 'Enter') { e.preventDefault(); browse(e.target.value.trim()); }
    if (e.target.id === 'f-tags') {
      if (e.key === 'Enter') { e.preventDefault(); if (pendingTag()) { addTags(e.target.value); e.target.value = ''; redrawTags(); } }
      if (e.key === 'Backspace' && !e.target.value && state.form.tags.length) { state.form.tags.pop(); redrawTags(); }
    }
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter' && $('#upload')?.open) { e.preventDefault(); submitUpload(); }
  });
  // drop the client file on the drop box (or anywhere while setting up)
  document.addEventListener('dragover', (e) => {
    if (!$('#client-drop')) return;
    e.preventDefault();
    $('#client-drop').classList.add('over');
  });
  document.addEventListener('dragleave', (e) => { if (!e.relatedTarget) $('#client-drop')?.classList.remove('over'); });
  document.addEventListener('drop', (e) => {
    if (!$('#client-drop')) return;
    e.preventDefault();
    $('#client-drop').classList.remove('over');
    addClient(e.dataTransfer.files[0]);
  });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) tick(); });
  // the upload panel: Esc or a click on the dimmed page closes it and keeps the draft
  const dr = $('#upload');
  dr.addEventListener('cancel', (e) => { e.preventDefault(); closeUpload(); });
  dr.addEventListener('click', (e) => { if (e.target === dr) closeUpload(); });
  dr.addEventListener('close', () => { document.documentElement.classList.remove('drawer-open'); if (state.account) renderChannel(); });
  document.addEventListener('focusout', (e) => {
    if (e.target.id === 'f-tags' && pendingTag()) { addTags(e.target.value); e.target.value = ''; redrawTags(); }
  });
}

bind();
bindPlan({ toast, icon, glyph });
bindRadar();
load().then(tick);
