/* Platforms: connect YouTube (Facebook, TikTok and Instagram come later), see the channel, upload videos.

   YouTube goes through three states: set up (add the Google OAuth client file), connect (sign in in the browser),
   connected. A connected channel has one header (upload, sync, settings) and four views: its videos (library.js), the
   best upload times and the trends (plan.js), and where each reel is. Details open in a panel from the right.
   Secrets never reach this page. */
import { esc } from '../../shared/html.js';
import { openThumbEditor } from '../../shared/thumb-editor.js';
import { bindLibrary, lateCount, libraryView, playlistsView, openLibrary, renderLibrary, serverIsOld, setAccount, setPublishAt,
  setUploads, showFilter, startSync, stateName, syncLine, syncState } from './library.js';
import { addVideos, batchBusy, batchCount, batchCounts, batchDrawn, batchLimit, batchOn, batchRefresh, batchRows, batchWhen, bindBatch,
  clearBatch, inBatch, renderBatchWhen, sendBatch, startAt } from './batch.js';
import { bindRetime } from './retime.js';
import { bindFacebook, fbMoved, leaveFacebook, postReel, renderFacebook, setFacebook } from './facebook.js';
import { bindPlan, bindRadar, loadPlan, loadRadar, loadScheduled, planAccount, planCard, radarCard, upcomingSlots } from './plan.js';
import { $, API, I, ago, api, ask, bindSide, bytes, closeSide, count, ext, glyph, icon, openExternal, openSide, paint, plural,
  renderSide, secs, send, sideKind, svg, toast, when } from './util.js';

const VIEWS = [['videos', 'Videos'], ['playlists', 'Playlists'], ['times', 'Best times'], ['trends', 'Trends'], ['reels', 'Reels']];
const viewFromHash = () => VIEWS.find(([v]) => v === location.hash.slice(1))?.[0] || 'videos';

// which platform is shown: ?site=facebook, else the last one picked
const siteAsked = new URLSearchParams(location.search).get('site');
if (['youtube', 'facebook'].includes(siteAsked)) localStorage.setItem('pfSite', siteAsked);
const state = {
  site: ['youtube', 'facebook'].includes(siteAsked) ? siteAsked : localStorage.getItem('pfSite') === 'facebook' ? 'facebook' : 'youtube',
  data: null,
  view: viewFromHash(),
  accounts: [], // every connected YouTube channel
  account: null, // the one shown
  selected: Number(localStorage.getItem('pfYtAccount')) || null,
  find: null, // the main channel looked up publicly: { address, channel, connected, can_look_up }
  uploads: [],
  reels: [],
  waiting: null, // { url, since } while the user signs in in the browser
  form: blankForm(),
  map: null, // where each reel is uploaded: { channels, platforms, reels, other }
  mapAll: localStorage.getItem('pfMapAll') === '1', // show reels not uploaded anywhere too
  regen: null, // the SEO part being written again from the upload form
  drawn: '', // which YouTube view is on screen, to avoid redrawing the form while typing
  trendsFor: null, // the channel the trends were loaded for
};

function blankForm() {
  return {
    file: null, // { path, name, size, reel_export_id, seo, match, written }
    auto: null, // what the picked file filled in, to replace while unchanged
    title: '',
    description: '',
    tags: [],
    privacy: 'private',
    account_id: null, // the channel it goes to (the one on screen by default)
    made_for_kids: localStorage.getItem('pfKids') === null ? null : localStorage.getItem('pfKids') === '1',
    ai_label: localStorage.getItem('pfAi') === '1', // made or changed with AI: YouTube shows its label
    category_id: localStorage.getItem('pfCategory') || '22',
    sendThumb: true, // send the reel's thumbnail with the upload
    publish_at: '', // with privacy 'scheduled': when YouTube makes it public (ISO time)
  };
}

const base = (p) => p.split('/').pop();

/* ---------- YouTube panel ---------- */
function renderPanel() {
  if (!state.data) return;
  if (state.site === 'facebook') { state.drawn = 'facebook'; renderFacebook(); return; }
  $('#panel').setAttribute('aria-label', 'YouTube');
  const yt = state.data?.platforms.find((p) => p.id === 'youtube');
  if (!yt) return;
  const view = !yt.client ? 'setup' : !state.account ? 'connect' : 'connected';
  if (view === 'connected') {
    if (state.drawn !== `connected:${state.account.id}`) {
      $('#panel').innerHTML = connectedView();
      state.drawn = `connected:${state.account.id}`;
      state.uploads = [];
      openLibrary(state.account);
      if (state.map) renderMap();
      loadMap();
      loadPlan(state.account);
      showView(state.view);
    } else {
      planAccount(state.account);
      setAccount(state.account);
    }
    renderAccounts();
    renderHero();
    renderLibrary();
    renderSide();
  } else {
    $('#panel').innerHTML = view === 'setup' ? setupView(yt) : connectView(yt);
    state.drawn = view;
  }
}

/* The views are all on the page; one shows. Trends ask YouTube (2 searches), so only once they are looked at. */
function showView(v) {
  state.view = v;
  for (const [id] of VIEWS) {
    const on = id === v;
    const tab = $(`#tab-${id}`);
    if (!tab) return;
    tab.setAttribute('aria-selected', String(on));
    tab.tabIndex = on ? 0 : -1;
    $(`#view-${id}`).hidden = !on;
  }
  const key = `${state.account.id}:${state.account.status}`;
  if (v === 'trends' && state.trendsFor !== key) { state.trendsFor = key; loadRadar(); }
}
function goTo(v) {
  if (location.hash.slice(1) !== v) history.pushState(null, '', `#${v}`);
  showView(v);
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
  return `<label class="field expected"><span>Main channel <span class="opt">shown first; you can connect more channels too</span></span>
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
  return `<div id="yt-accounts" class="accts" role="group" aria-label="Your YouTube channels"></div>
    <div id="notices" class="notices"></div>
    <section id="yt-channel" class="card hero" aria-label="Channel"></section>
    <div class="views" role="tablist" aria-label="Views of this channel">
      ${VIEWS.map(([id, name]) => `<button type="button" role="tab" id="tab-${id}" data-view="${id}" aria-controls="view-${id}">${name}</button>`).join('')}
    </div>
    <div id="view-videos" class="view" role="tabpanel" aria-labelledby="tab-videos">${libraryView()}</div>
    <div id="view-playlists" class="view" role="tabpanel" aria-labelledby="tab-playlists" hidden>${playlistsView()}</div>
    <div id="view-times" class="view" role="tabpanel" aria-labelledby="tab-times" hidden>${planCard()}</div>
    <div id="view-trends" class="view" role="tabpanel" aria-labelledby="tab-trends" hidden>${radarCard()}</div>
    <div id="view-reels" class="view" role="tabpanel" aria-labelledby="tab-reels" hidden>
      <div class="card map">
        <div class="card-title"><h3>Where your reels are</h3><span id="map-sub" class="muted"></span>
          <label class="map-all"><input type="checkbox" id="map-all" ${state.mapAll ? 'checked' : ''}> Show reels not uploaded yet</label></div>
        <div id="yt-map" class="map-wrap" tabindex="0" role="region" aria-label="Reels by channel"></div>
      </div>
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
  paint(el, state.accounts.map((a) => {
    const on = a.id === state.account.id;
    const left = signInLeft(a);
    const ending = left > 0 && left <= 2;
    return `<button class="acct ${on ? 'on' : ''}" type="button" data-account="${a.id}" data-k="a-${a.id}" aria-pressed="${on}">
      ${avatar(a, 'acct-pic')}
      <span class="acct-text"><b>${esc(a.title || a.handle || 'Channel')}</b>
        <small>${a.status !== 'connected' ? '<i class="dot warn"></i>Sign in again'
    : ending ? `<i class="dot warn"></i>Sign-in ends ${inDays(left)}` : `${esc(a.handle || '')}${a.matches ? ' · Main' : ''}`}</small></span>
    </button>`;
  }).join('') + (w
    ? `<div class="acct waiting-chip"><span class="spin" aria-hidden="true"></span>
        <span class="acct-text"><b>Finish in your browser…</b>
        <small><a href="${esc(w.url)}" data-ext-raw>Open sign-in again</a> · <button id="yt-stop" class="link" type="button">Cancel</button></small></span></div>`
    : `<button id="yt-connect" class="acct add" type="button" title="Connect another account or brand channel">
        <span class="acct-plus" aria-hidden="true">+</span><span class="acct-text"><b>Add channel</b></span></button>`));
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

const mainMissing = () => {
  const { expected } = state.data.platforms[0];
  return expected && !state.accounts.some((a) => a.matches) ? expected : null;
};

/* How to connect the main channel, in the side panel. */
sideKind('find', () => {
  const expected = mainMissing();
  if (!expected) return null;
  const f = state.find?.address === expected ? state.find : null;
  const c = f?.channel;
  const name = c?.title || expected;
  return { title: 'Connect your main channel', body: `
    <div class="find-head">
      ${c ? avatar(c, 'find-pic') : `<span class="find-pic mark" data-site="youtube">${glyph('youtube')}</span>`}
      <div class="grow"><h3>${esc(name)}</h3>
        <p class="muted">${c ? `${esc(c.handle || expected)} · ${count(c.followers)} subscribers · ${count(c.video_count)} videos` : 'Not connected here yet'}</p></div>
      ${c ? ext(c.url, 'View') : ''}
    </div>
    ${f && !c && f.can_look_up ? `<p class="msg">YouTube has no channel at ${esc(expected)}. Check the address below.</p>` : ''}
    ${findSteps(name)}
    <details class="find-more"><summary>It isn’t in Google’s list?</summary>${findMore()}</details>
    <section>${expectedField(state.data.platforms[0])}</section>
    <div class="side-acts"><button id="find-hide" class="btn small" type="button">Don’t remind me</button></div>` };
});

async function loadFind() {
  const expected = state.data?.platforms[0].expected;
  if (!expected || !state.accounts.length || state.accounts.some((a) => a.matches)) return;
  if (state.find?.address === expected) return;
  try {
    state.find = await api('/youtube/find');
  } catch {
    state.find = { address: expected, channel: null, can_look_up: false };
  }
  renderNotices();
  renderSide();
}

function selectAccount(id) {
  const a = state.accounts.find((x) => x.id === id);
  if (!a || a.id === state.account?.id) return;
  state.account = a;
  state.selected = a.id;
  localStorage.setItem('pfYtAccount', String(a.id));
  renderPanel();
  loadUploads();
}

/* ---------- the channel: one header, and what needs doing ---------- */
function renderHero() {
  const a = state.account;
  const el = $('#yt-channel');
  if (!el || !a) return;
  const off = a.status !== 'connected';
  const busy = Boolean(syncState()?.running);
  const fact = (n, one, many) => (n == null ? '' : `<span><b>${count(n)}</b> ${n === 1 ? one : many}</span>`);
  paint(el, `
    ${avatar(a)}
    <div class="who">
      <h2>${esc(a.title || 'YouTube channel')}</h2>
      <p class="facts-line">${ext(a.url, esc(a.handle || 'Open channel'), 'quiet')}${fact(a.followers, 'subscriber', 'subscribers')}${fact(a.video_count, 'video', 'videos')}${fact(a.views, 'view', 'views')}</p>
    </div>
    <div class="acts">
      <button class="btn primary up-open" data-k="hero-up" type="button" ${off ? 'disabled' : ''}>${icon('up')} ${hasDraft() ? 'Continue upload' : 'New upload'}</button>
      <button class="btn" data-sync data-k="hero-sync" type="button" ${off || busy || serverIsOld() ? 'disabled' : ''} title="Read this channel from YouTube again. Nothing on YouTube changes.">
        ${busy ? '<span class="spin" aria-hidden="true"></span> Syncing…' : `${icon('refresh')} <span>Sync<span class="wide-only"> with YouTube</span></span>`}</button>
      <button class="btn icon-only" data-side="channel" data-k="hero-set" type="button" title="Channel settings" aria-label="Channel settings">${icon('gear')}</button>
    </div>
    <div class="sync-line"><div class="sync-now" aria-live="polite">${syncLine()}</div>${ext('https://studio.youtube.com/', '<span><span class="wide-only">YouTube </span>Studio</span>', 'quiet')}</div>`);
  renderNotices();
}

/* What needs doing, most urgent first. Nothing to do: nothing shows. */
function renderNotices() {
  const el = $('#notices');
  const a = state.account;
  if (!el || !a) return;
  const out = [];
  const note = (tone, ic, text, button) => out.push(`<div class="notice ${tone}">${icon(ic)}<p>${text}</p>${button}</div>`);
  const left = signInLeft(a);
  if (a.status !== 'connected') {
    note('bad', 'warn', `<b>Sign in to ${esc(a.title || a.handle || 'this channel')} again.</b> ${esc(a.status_note || 'The sign-in stopped working.')}`,
      state.waiting ? '' : '<button id="yt-reconnect" class="btn small primary" type="button">Connect again</button>');
  } else if (left > 0 && left <= 2) {
    note('warn', 'clock', `<b>The sign-in ends ${inDays(left)}.</b> Uploads stop then, until you sign in again.`,
      '<button class="btn small" type="button" data-side="channel" data-k="n-sign">Make it last</button>');
  }
  const late = lateCount();
  if (late) {
    note('warn', 'lock', `<b>${plural(late, 'scheduled video')} ${late === 1 ? 'is' : 'are'} still private</b> although ${late === 1 ? 'its' : 'their'} time has passed. Publish ${late === 1 ? 'it' : 'them'} in YouTube Studio.`,
      '<button id="show-late" class="btn small" type="button">Show</button>');
  }
  const missing = mainMissing();
  if (missing && localStorage.getItem('pfFindHidden') !== missing) {
    const c = state.find?.address === missing ? state.find.channel : null;
    note('', 'mail', `<b>Your main channel, ${esc(c?.title || missing)}, isn’t connected.</b>`,
      '<button class="btn small" type="button" data-side="find" data-k="n-find">How to connect it</button>');
  }
  paint(el, out.join(''));
}

/* The channel's settings, in the side panel: its sign-in, the main channel, and disconnecting. */
sideKind('channel', () => {
  const a = state.account;
  if (!a) return null;
  const left = signInLeft(a);
  const off = a.status !== 'connected';
  return { title: 'Channel settings', body: `
    <div class="find-head">${avatar(a, 'find-pic')}
      <div class="grow"><h3>${esc(a.title || 'YouTube channel')}</h3><p class="muted">${esc(a.handle || a.account_id)}</p></div></div>
    <section><h3>Sign-in</h3>
      ${off ? `<p class="callout bad">${icon('warn')}<span>${esc(a.status_note || 'The sign-in stopped working.')}</span></p>`
    : left > 0 ? `<p class="callout ${left <= 2 ? 'warn' : ''}">${icon('clock')}<span><b>Ends ${day(a.sign_in_ends)} (${inDays(left)}).</b> Your Google app is in <b>Testing</b>, so
          Google ends sign-ins after 7 days. Publish the app (Audience → <b>Publish app</b>), then sign in again here: the new sign-in has no end date.</span></p>`
      : left === 0 ? `<p class="ok-line">${icon('check')} Stays signed in: no end date</p>` : ''}
      <dl class="facts"><div><dt>Google account</dt><dd>${a.email ? esc(a.email) : 'Not known yet. Sign in again to show it.'}</dd></div>
        <div><dt>Scheduled times</dt><dd>${a.can_edit ? 'Can be changed from here' : 'Changed in YouTube Studio'}<small>${a.can_edit
    ? 'The sign-in lets the app edit videos; it only ever moves a scheduled time.'
    : 'Sign in again and allow the app to edit your videos to change them from here.'}</small></dd></div></dl>
      <div class="side-acts">
        ${state.waiting ? '<span class="chip"><span class="spin" aria-hidden="true"></span>Waiting for the browser…</span>'
    : `<button id="yt-resign" class="btn ${off || left > 0 ? 'primary' : ''}" type="button" title="Sign in with the same account and pick this channel">Sign in again</button>`}
        ${left > 0 ? ext('https://console.cloud.google.com/auth/audience', 'Publish the app', 'btn') : ''}
      </div></section>
    <section>${expectedField(state.data.platforms[0])}</section>
    <section><h3>Disconnect</h3><p class="muted">Google is told to end this app’s access and the sign-in is removed from this Mac. Videos on YouTube stay.</p>
      <div class="side-acts"><button id="yt-disconnect" class="btn danger" type="button">Disconnect this channel</button></div></section>` };
});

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
// a datetime-local input's value for an ISO time, in this Mac's time zone
const localInput = (iso) => {
  const d = new Date(iso);
  const z = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${z(d.getMonth() + 1)}-${z(d.getDate())}T${z(d.getHours())}:${z(d.getMinutes())}`;
};
const hasDraft = () => Boolean(batchOn() || state.form.file || state.form.title.trim() || state.form.description.trim() || state.form.tags.length);
const target = () => state.accounts.find((a) => a.id === state.form.account_id) || state.account;

/* Open the upload panel; at: an ISO time, to schedule the upload for it. */
function openUpload(at = '') {
  const d = $('#upload');
  if (!d || !state.account) return;
  const ok = state.accounts.filter((a) => a.status === 'connected');
  if (!ok.some((a) => a.id === state.form.account_id)) state.form.account_id = (state.account.status === 'connected' ? state.account : ok[0] || state.account).id;
  if (!state.form.file && !batchOn()) state.form.ai_label = localStorage.getItem('pfAi') === '1'; // as answered last
  if (at) {
    state.form.privacy = 'scheduled';
    if (batchOn()) startAt(at); else state.form.publish_at = at;
  }
  renderForm();
  if (!d.open) d.showModal();
  (batchOn() ? $('#bt-add') : state.form.file ? $('#f-title') : $('[data-reel], #f-pick'))?.focus();
}

function closeUpload() {
  const d = $('#upload');
  if (!d?.open) return;
  readForm();
  d.close();
}

/* Audience, visibility and category: the same questions for one video and for a list of them. */
function settingsFields(f) {
  return `<fieldset class="field"><legend>Made for kids? <b class="req" aria-hidden="true">*</b> <span class="opt">YouTube requires an answer</span></legend>
          <div class="opts two">
            <label class="opt-card"><input type="radio" name="kids" value="0" ${f.made_for_kids === false ? 'checked' : ''}>
              <span><b>No, it’s not made for kids</b><small>Comments and the usual features stay on</small></span></label>
            <label class="opt-card"><input type="radio" name="kids" value="1" ${f.made_for_kids === true ? 'checked' : ''}>
              <span><b>Yes, it’s made for kids</b><small>Comments and some features are turned off</small></span></label>
          </div>
        </fieldset>
        <label class="fp-check"><input type="checkbox" id="f-ai-label" ${f.ai_label ? 'checked' : ''}><span class="fp-box" aria-hidden="true">${icon('check')}</span>
          <span><b>Made or changed with AI</b><small>YouTube shows viewers a label. It asks for this when realistic people, places, events or voices were made or changed with AI.</small></span></label>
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
          <select id="f-cat">${CATEGORIES.map(([id, n]) => `<option value="${id}" ${f.category_id === id ? 'selected' : ''}>${n}</option>`).join('')}</select></label>`;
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

    ${batchOn() ? `<fieldset id="bt-all" class="dr-body batch">
      <section class="dr-video" aria-labelledby="h-video">
        <h3 id="h-video" class="sec"><span class="num">1</span>Videos <span class="opt">each with its own title, description and tags</span></h3>
        ${batchRows()}
      </section>
      <section class="dr-details" aria-labelledby="h-details">
        <h3 id="h-details" class="sec"><span class="num">2</span>For all of them</h3>
        ${settingsFields(f)}
        <div id="bt-limit">${batchLimit()}</div>
      </section>
    </fieldset>` : `<div class="dr-body">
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
        ${settingsFields(f)}
      </section>
    </div>`}

    <footer class="dr-foot">
      <div id="f-ready" class="ready" aria-live="polite"></div>
      <p id="f-msg" class="msg" role="alert" hidden></p>
      <div class="dr-acts">
        <button id="f-clear" class="btn ghost" type="button" ${hasDraft() ? '' : 'hidden'}>Discard draft</button>
        <button id="f-later" class="btn" type="button">Close</button>
        <button id="f-go" class="btn primary" type="submit" title="Upload (⌘ Return)">${icon('up')} <span id="f-go-label"></span></button>
      </div>
    </footer>`;
  if (batchOn()) batchDrawn();
  counts();
  renderWhen();
}

/* "Scheduled": the planner's next free times as one-click choices, or any time. */
let slotsCache = { account: null, items: [] };
function whenPane() {
  const f = state.form;
  if (batchOn()) return batchWhen();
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
  if (batchOn()) { renderBatchWhen(); return; }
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

const reelPicks = new Set(); // the latest reels ticked, to add several at once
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
      <div class="reels">${reels.map((r) => `<div class="reel-box ${reelPicks.has(String(r.id)) ? 'on' : ''}"><button type="button" class="reel" data-reel="${r.id}" ${r.file_exists === false ? 'disabled title="The file is no longer there"' : ''}>
        <span class="rthumb"><video src="${API}/preview?path=${encodeURIComponent(r.file_path)}#t=1" preload="metadata" muted playsinline tabindex="-1"></video>
          ${r.duration ? `<i>${secs(r.duration)}</i>` : ''}</span>
        <span class="rtext"><b>${esc(r.project_name || r.file_name)}</b><small class="muted">${[bytes(r.size_bytes), ago(r.created_at)].filter(Boolean).join(' · ')}</small></span>
      </button>${r.file_exists === false ? '' : `<label class="tick" title="Pick several"><input type="checkbox" data-reel-tick="${r.id}" ${reelPicks.has(String(r.id)) ? 'checked' : ''} aria-label="Pick ${esc(r.project_name || r.file_name)}"></label>`}</div>`).join('')}</div>
      <button id="reel-add" class="btn primary" type="button" ${reelPicks.size ? '' : 'hidden'}>Add ${plural(reelPicks.size, 'video')}</button>`
    : '<p class="hint">Reels you export in the Reel Generator show up here, ready to upload.</p>'}
    <button id="f-pick" class="pick" type="button">${icon('folder')}<span><b>Choose videos on this Mac</b><small class="muted">One, or several at once · MP4, MOV, WebM and more</small></span></button>`;
}

function seoNote(file) {
  if (file.looking) return '<p class="seo-note muted">Looking for this video’s reel and its SEO…</p>';
  const m = file.match;
  if (file.written) return writtenNote(file.written);
  if (!m) return '';
  const how = m.how === 'id' ? `by its number [${esc(m.file_id)}]` : m.how === 'fingerprint' ? 'as the same video' : 'by where it was exported';
  return file.seo
    ? `<p class="seo-note ok">${icon('check')}<span>Title, description and tags from the SEO of the reel <b>${esc(m.name)}</b>, found ${how}.</span></p>`
    : `<p class="seo-note muted">This is the reel <b>${esc(m.name)}</b> (found ${how}). It has no SEO yet: write it in Reel Generator → SEO.</p>`;
}

/* The title, description and tags are from a text file next to the video: what it says to check first, and the rest. */
function writtenNote(w) {
  const rows = (list) => list.map((n) => `<b>${esc(n.name)}</b>${n.text ? `<span>${esc(n.text)}</span>` : ''}`).join('');
  return `<p class="seo-note ok">${icon('check')}<span>Title, description and tags from <b>${esc(w.name)}</b>, next to the video.</span></p>
    ${w.check.length ? `<div class="file-notes warn">${icon('warn')}<div>${rows(w.check)}</div></div>` : ''}
    ${w.notes.length ? `<details class="file-notes"><summary>Your other notes in that file</summary><div>${rows(w.notes)}</div></details>` : ''}`;
}

/* The reel's thumbnail: make or edit it here, and send it with the upload. */
function thumbRow(file) {
  if (file.looking) return '';
  const pid = file.match?.project_id;
  const t = file.thumb;
  if (!pid && !t) return '<p class="thumb-row muted small">No custom thumbnail: YouTube will pick a frame. To send your own, put it next to the video, named like it with -thumbnail.jpg at the end.</p>';
  return `<div class="thumb-row">
    ${t && !pid ? `<span class="thumb-pic ${t.width > t.height ? 'wide' : 'tall'}"><img src="${esc(t.url)}" alt="Thumbnail"></span>`
    : t ? `<button type="button" id="f-thumb-img" class="thumb-pic ${t.width > t.height ? 'wide' : 'tall'}" title="Edit the thumbnail"><img src="${esc(t.url)}" alt="Thumbnail"></button>`
    : `<span class="thumb-pic empty">${icon('img')}</span>`}
    <div class="grow"><b>Thumbnail</b>${t?.file ? `<small class="muted">${esc(t.file)}</small>` : ''}
      ${t ? `<label class="thumb-send"><input type="checkbox" id="f-sendthumb" ${state.form.sendThumb ? 'checked' : ''}> Send it with this upload</label>
        <small class="muted">Set once YouTube has processed the video. The channel must be verified.</small>`
      : '<small class="muted">None yet: YouTube will pick a frame.</small>'}
    </div>
    ${pid ? `<button type="button" id="f-thumb" class="btn small">${icon('img')} ${t && !t.file ? 'Edit' : 'Make one'}</button>` : ''}
  </div>`;
}

/* Where this reel is already: so it isn't uploaded twice by mistake. byName: a video that isn't a reel is looked up by
   its file name. */
function whereRow(file, byName = false) {
  const pid = file.match?.project_id;
  const reel = pid && state.map?.reels.find((r) => r.project_id === pid);
  const named = byName && !pid ? (state.map?.other || []).filter((u) => u.file_name === file.name && u.state !== 'removed') : [];
  const ups = [...(reel?.uploads || []), ...named].filter((u) => u.status !== 'failed');
  if (!ups.length) return '';
  return `<div class="where-row">${icon('map')}<div><b>${named.length ? 'A video with this file name is already uploaded' : 'Already uploaded'}</b>
    ${ups.map((u) => `<span>${glyph(u.platform)} ${esc(u.account || '')}${u.handle ? ` <small class="muted">${esc(u.handle)}</small>` : ''} · ${u.status === 'done' ? `${esc(stateName(u.state || u.privacy).toLowerCase())}, ${ago(u.at)}${u.url ? ` · ${ext(u.url, 'Watch', 'link')}` : ''}` : 'uploading now'}</span>`).join('')}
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
      ${file.seo && !file.written ? `${b('title', 'New titles', 'The AI writes 3 new titles from the transcript')}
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
  file.written = r.written;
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
  if (batchOn()) batchRefresh();
  else if (state.form.file && $('#upload')?.open) renderVideoPane();
}

function renderMap() {
  const el = $('#yt-map');
  if (!el || !state.map) return;
  const m = state.map;
  const chans = m.channels.filter((c) => c.status !== 'disconnected' || m.reels.some((r) => r.uploads.some((u) => u.account_id === c.id)))
    .sort((x, y) => (y.id === state.account?.id) - (x.id === state.account?.id)); // the channel on screen first
  const soon = m.platforms.filter((p) => !p.ready);
  const uploaded = m.reels.filter((r) => r.uploads.some((u) => u.status !== 'failed'));
  const rows = state.mapAll ? m.reels : m.reels.filter((r) => r.uploads.length || r.removed?.length);
  $('#map-sub').textContent = m.reels.length ? `${uploaded.length} of ${m.reels.length} reels uploaded` : '';
  if (!rows.length && !m.other.length) {
    paint(el, `<p class="blank">${m.reels.length ? 'No reel is uploaded yet. Each upload shows here, by channel.' : 'Reels you make in the Reel Generator show here with every channel they are on.'}</p>`);
    return;
  }
  const cell = (ups) => {
    if (!ups.length) return '<td class="none">—</td>';
    return `<td>${ups.map((u) => {
      const s = u.state === 'removed' ? ['bad', icon('x'), 'removed from YouTube'] : u.state === 'rejected' ? ['bad', icon('x'), 'rejected by YouTube'] : u.status === 'done' ? ['ok', icon('check'), stateName(u.state || u.privacy).toLowerCase()] : u.status === 'failed' ? ['bad', icon('x'), 'failed'] : ['busy', '<i class="dot"></i>', u.status === 'queued' ? 'queued' : 'uploading'];
      const th = u.thumbnail_status === 'set' ? ' · thumbnail ✓' : u.thumbnail_status === 'waiting' ? ' · thumbnail soon' : u.thumbnail_status === 'failed' ? ' · thumbnail ✕' : '';
      const tip = `${u.title}${u.error ? ` — ${u.error}` : ''}${u.thumbnail_error ? ` — thumbnail: ${u.thumbnail_error}` : ''}`;
      return `<span class="mcell ${s[0]}" title="${esc(tip)}">${s[1]}${u.url && u.state !== 'removed' ? `<a href="${esc(u.url)}" data-ext>${esc(s[2])}</a>` : esc(s[2])}<small class="muted">${esc(ago(u.at))}${th}</small></span>`;
    }).join('')}</td>`;
  };
  // a reel that is nowhere yet, and was exported: upload it from here
  const uploadBtn = (r) => {
    const file = !r.uploads.length && state.reels.find((x) => x.project_id === r.project_id);
    return file ? `<button type="button" class="link map-up" data-map-reel="${file.id}">${icon('up')} Upload</button>` : '';
  };
  const head = `<tr><th scope="col">Reel</th>${chans.map((c) => `<th scope="col"><span class="mch">${glyph(c.platform)}${esc(c.title || c.handle || '')}</span>${c.handle ? `<small class="muted">${esc(c.handle)}</small>` : ''}</th>`).join('')}
</tr>`;
  const body = rows.map((r) => `<tr><th scope="row"><b>${esc(r.name)}</b>${r.duration ? `<small class="muted">${secs(r.duration)}</small>` : ''}${uploadBtn(r)}</th>
    ${chans.map((c) => cell([...r.uploads, ...(r.removed || [])].filter((u) => u.account_id === c.id))).join('')}</tr>`).join('');
  const other = m.other.length ? `<tr class="sep"><th colspan="${1 + chans.length}">Other videos (not from a reel)</th></tr>
    ${m.other.map((u) => `<tr><th scope="row"><b>${esc(u.title)}</b><small class="muted">${esc(u.file_name)}</small></th>
      ${chans.map((c) => cell(u.account_id === c.id ? [u] : [])).join('')}</tr>`).join('')}` : '';
  paint(el, `<table class="map-table"><thead>${head}</thead><tbody>${body}${other}</tbody></table>
    ${soon.length ? `<p class="muted small map-soon">${soon.map((p) => esc(p.name)).join(', ').replace(/, ([^,]*)$/, ' and $1')} ${soon.length > 1 ? 'get' : 'gets'} a column here once ${soon.length > 1 ? 'they' : 'it'} can be connected.</p>` : ''}`);
}

function renderVideoPane() {
  const el = $('#f-video');
  if (el) el.innerHTML = videoPane();
  counts();
}

function pendingTag() { return ($('#f-tags')?.value || '').trim().replace(/^#/, ''); }

function counts() {
  if (batchOn()) { batchCounts(); return; }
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
  if (!$('#f-account')) return;
  if ($('#f-title')) { // one video; the rows of a list keep their own
    f.title = $('#f-title').value;
    f.description = $('#f-desc').value;
    if (pendingTag()) { addTags($('#f-tags').value); $('#f-tags').value = ''; }
  }
  f.privacy = $('input[name=privacy]:checked')?.value || 'private';
  const kids = $('input[name=kids]:checked')?.value;
  f.made_for_kids = kids == null ? null : kids === '1';
  f.ai_label = $('#f-ai-label')?.checked || false;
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
    } catch { /* nothing known about it: the file name is the title */ }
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

/* One video: the usual form. Several, or one more for the list: the list (batch.js). */
function chooseFiles(files) {
  reelPicks.clear();
  if (!files.length || batchBusy()) return;
  if (files.length === 1 && !batchOn()) { chooseFile(files[0]); return; }
  readForm();
  const f = state.form;
  const was = f.file;
  const added = addVideos(files, was && { path: was.path, title: f.title, description: f.description, tags: [...f.tags], sendThumb: f.sendThumb });
  if (was) Object.assign(f, { file: null, auto: null, title: '', description: '', tags: [] });
  if (added < files.length) toast(`${plural(files.length - added, 'video was', 'videos were')} in the list already`);
  if ($('#upload')?.open) renderForm();
}

function chooseReels(ids) {
  chooseFiles(ids.map((id) => state.reels.find((x) => String(x.id) === String(id))).filter(Boolean)
    .map((r) => ({ path: r.file_path, name: r.file_name, size: r.size_bytes, duration: r.duration, reel_export_id: r.id,
      title: r.project_name, text: r.text })));
}

async function submitUpload(e) {
  e?.preventDefault();
  readForm();
  if (batchOn()) { sendBatch(); return; }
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
      category_id: f.category_id, made_for_kids: f.made_for_kids, ai_label: f.ai_label, reel_export_id: f.file.reel_export_id || null,
      project_id: f.file.match?.project_id || null, thumbnail: Boolean(f.file.thumb && f.sendThumb),
    });
    localStorage.setItem('pfKids', f.made_for_kids ? '1' : '0');
    localStorage.setItem('pfAi', f.ai_label ? '1' : '0');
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

/* ---------- loading ---------- */
async function load() {
  try {
    state.data = await api('');
  } catch (err) {
    if (state.data) return; // a poll that failed: what is shown stays
    $('#panel').innerHTML = `<div class="card blank">${icon('warn')}<h3>Couldn’t load your channels</h3><p>${esc(err.message)}</p>
      <button id="yt-reload" class="btn" type="button">Try again</button></div>`;
    return;
  }
  setFacebook(state.data.platforms.find((p) => p.id === 'facebook'));
  const yt = state.data.platforms.find((p) => p.id === 'youtube');
  const before = state.account?.id;
  state.accounts = yt.accounts;
  let pick = state.accounts.find((a) => a.id === state.selected);
  if (state.waiting) {
    // a channel added (or signed in again) since Connect was pressed: show it
    const fresh = state.accounts.find((a) => (a.signed_in_at || 0) * 1000 >= state.waiting.since - 2000);
    if (fresh) {
      state.waiting = null;
      pick = fresh;
      state.drawn = ''; // a new sign-in: read everything of it again
      toast(`Connected ${fresh.handle || fresh.title}`);
    }
  }
  pick = pick || state.accounts.find((a) => a.matches) || state.accounts[0] || null;
  state.account = pick;
  state.selected = pick?.id ?? null;
  if (pick) localStorage.setItem('pfYtAccount', String(pick.id));
  renderPlatforms();
  renderPanel();
  loadFind();
  if (state.account && state.account.id !== before) {
    loadUploads();
    if (!before) loadReels();
  }
}

/* The platforms line: YouTube and Facebook are picked here; Instagram is posted to from Facebook's panel; the
   others are coming. */
function renderPlatforms() {
  paint($('#platforms'), state.data.platforms.map((p) => {
    if (p.id === 'instagram') {
      return `<li class="soon" data-site="instagram" title="Post a reel on Facebook has Also post to Instagram">${glyph(p.id)}<span>${esc(p.name)}</span><small>With Facebook</small></li>`;
    }
    if (p.soon) return `<li class="soon" data-site="${p.id}">${glyph(p.id)}<span>${esc(p.name)}</span><small>Soon</small></li>`;
    const list = p.accounts || [];
    const dot = list.length ? `<i class="dot ${list.some((a) => a.status !== 'connected') ? 'warn' : 'ok'}"></i>` : '';
    const on = state.site === p.id;
    return `<li class="on" data-site="${p.id}"><button type="button" class="site-pick" data-site-pick="${p.id}" data-k="site-${p.id}" aria-pressed="${on}"
      title="${esc(`${p.name}: ${list.length ? plural(list.length, p.id === 'facebook' ? 'Page' : 'channel') : 'nothing connected'}`)}">${glyph(p.id)}<span>${esc(p.name)}</span>${dot}</button></li>`;
  }).join(''));
}

function pickSite(site) {
  if (site === state.site) return;
  closeSide();
  if (state.site === 'facebook') leaveFacebook();
  state.site = site;
  localStorage.setItem('pfSite', site);
  const url = new URL(location.href);
  url.searchParams.delete('site');
  history.replaceState(null, '', url.pathname + url.search + location.hash);
  state.drawn = '';
  renderPlatforms();
  renderPanel();
}

async function loadUploads() {
  if (!state.account) return;
  const id = state.account.id;
  try {
    const d = await api(`/uploads?account_id=${id}&limit=200`);
    if (state.account?.id !== id) return; // another channel was picked meanwhile
    const was = new Map(state.uploads.map((u) => [u.id, u]));
    state.uploads = d.items;
    for (const u of d.items) {
      const w = was.get(u.id);
      if (!w) continue;
      if (w.status !== u.status) {
        if (u.status === 'done') { toast(`Uploaded “${u.title}”`); startSync(true); }
        if (u.status === 'failed') toast(`Upload failed: ${u.error}`, true);
        loadMap();
      } else if (w.thumbnail_status !== u.thumbnail_status) {
        if (u.thumbnail_status === 'set') toast(`Thumbnail set on “${u.title}”`);
        if (u.thumbnail_status === 'failed') toast(`Thumbnail not set: ${u.thumbnail_error}`, true);
        loadMap();
      }
    }
    setUploads(d.items);
    renderNotices();
  } catch { /* next poll */ }
}

async function loadReels() {
  try {
    state.reels = (await api('/reels')).items;
  } catch { state.reels = []; }
  renderMap();
  const asked = new URLSearchParams(location.search);
  const want = asked.get('file');
  if (want && asked.get('site') === 'facebook') { // Exported Items: post this file to a Page
    history.replaceState(null, '', location.pathname + location.hash);
    const at = asked.get('at') && Date.parse(asked.get('at')) > Date.now() + 15 * 60000 ? asked.get('at') : '';
    postReel({ file: { path: want, name: base(want) }, at, page: Number(asked.get('page')) || null });
  } else if (want) {
    history.replaceState(null, '', location.pathname + location.hash);
    const r = state.reels.find((x) => x.file_path === want);
    if (r) chooseReels([r.id]);
    else chooseFiles([{ path: want, name: base(want) }]);
    // at: when a series plans it (Exported Items), to schedule it then; not one that is (nearly) past
    const at = asked.get('at') && Date.parse(asked.get('at')) > Date.now() + 15 * 60000 ? asked.get('at') : '';
    if (state.account?.status === 'connected') openUpload(at);
  } else if ($('#upload')?.open && !state.form.file && !batchOn()) renderVideoPane();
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
/* For YouTube a click on a video picks it, and the ticks pick several, in more than one folder too; for Facebook
   (pickTo) it is always one. */
const picker = { path: '', parent: '', files: [], picked: new Map(), last: -1 };
async function browse(path) {
  try {
    const d = await api(`/files?path=${encodeURIComponent(path)}`);
    picker.path = d.path;
    picker.parent = d.parent;
    $('#pk-path').value = d.path;
    $('#pk-up').disabled = !d.path;
    picker.files = d.files;
    picker.last = -1;
    const rows = [
      ...d.dirs.map((x) => `<button type="button" class="pk-item" data-dir="${esc(x.path)}"><span class="pk-ic" aria-hidden="true">${x.kind === 'drive' ? '⛁' : x.kind === 'home' ? '⌂' : '▸'}</span>${esc(x.name)}</button>`),
      ...d.files.map((x, i) => {
        const btn = `<button type="button" class="pk-item file" data-file="${esc(x.path)}" data-size="${x.size}">${icon('file')}<span class="grow">${esc(x.name)}</span><small class="muted">${bytes(x.size)}</small></button>`;
        if (pickTo) return btn;
        return inBatch(x.path) ? `<div class="pk-row in"><label class="tick"><input type="checkbox" checked disabled aria-label="In the list already"></label>${btn.replace('<button', '<button disabled')}</div>`
          : `<div class="pk-row"><label class="tick"><input type="checkbox" data-pick="${i}" aria-label="Pick ${esc(x.name)}"></label>${btn}</div>`;
      }),
    ];
    $('#pk-list').innerHTML = rows.join('') || '<p class="muted pk-empty">No folders or videos in here.</p>';
    drawPicks();
  } catch (err) {
    toast(err.message, true);
  }
}

const pickable = () => picker.files.filter((x) => !inBatch(x.path));
function drawPicks() {
  const n = picker.picked.size;
  const here = pickable();
  const all = here.length > 0 && here.every((x) => picker.picked.has(x.path));
  $('#pk-list').classList.toggle('picking', n > 0);
  document.querySelectorAll('#pk-list [data-pick]').forEach((c) => {
    c.checked = picker.picked.has(picker.files[c.dataset.pick].path);
    c.closest('.pk-row').classList.toggle('on', c.checked);
  });
  $('#pk-all').hidden = Boolean(pickTo) || here.length < 2;
  $('#pk-all').textContent = all ? 'Untick all here' : `Tick all ${here.length} here`;
  $('#pk-all').dataset.all = all ? '1' : '';
  $('#pk-n').textContent = pickTo ? '' : n ? `${plural(n, 'video')} ticked` : 'Click a video to pick it, or tick several';
  $('#pk-add').hidden = Boolean(pickTo);
  $('#pk-add').disabled = !n;
  $('#pk-add').textContent = n ? `Add ${plural(n, 'video')}` : 'Add videos';
}

/* Tick or untick a video; with Shift, every one from the last tick to here. */
function tickPick(i, on, range = false) {
  const [from, to] = range && picker.last >= 0 ? [Math.min(picker.last, i), Math.max(picker.last, i)] : [i, i];
  for (const x of picker.files.slice(from, to + 1)) {
    if (inBatch(x.path)) continue;
    if (on) picker.picked.set(x.path, { path: x.path, name: x.name, size: x.size }); else picker.picked.delete(x.path);
  }
  picker.last = i;
  drawPicks();
}

// pickTo: who gets the file (Facebook's "Post a reel"); none: YouTube's upload form
let pickTo = null;
function openPicker(to = null) {
  pickTo = to;
  picker.picked.clear();
  $('#picker-title').textContent = to ? 'Choose a video' : 'Choose videos';
  if (!to) readForm();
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
    state.uploads = [];
    state.drawn = '';
    closeSide();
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
    if (t.dataset.sitePick) { pickSite(t.dataset.sitePick); return; }
    if (t.dataset.view) { goTo(t.dataset.view); return; }
    if (t.dataset.side) { openSide(t.dataset.side); return; }
    if (t.dataset.mapReel) { openUpload(); chooseReels([t.dataset.mapReel]); return; }
    if (t.dataset.account) { selectAccount(Number(t.dataset.account)); return; }
    if (t.dataset.reel) {
      if (reelPicks.size) t.parentElement.querySelector('[data-reel-tick]').click(); // picking several: it ticks
      else chooseReels([t.dataset.reel]);
      return;
    }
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
      if (!pickTo && picker.picked.size) { t.parentElement.querySelector('[data-pick]').click(); return; } // picking several: it ticks
      $('#picker').close();
      const file = { path: t.dataset.file, name: base(t.dataset.file), size: Number(t.dataset.size) };
      if (pickTo) { const to = pickTo; pickTo = null; to(file); } else chooseFiles([file]);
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
      case 'yt-connect': case 'yt-reconnect': case 'find-connect': case 'yt-resign': connect(); break;
      case 'yt-reload': load(); break;
      case 'show-late': goTo('videos'); showFilter('look', true); $('#view-videos').scrollIntoView({ block: 'nearest' }); break;
      case 'find-hide': localStorage.setItem('pfFindHidden', state.data.platforms[0].expected || ''); closeSide(); renderNotices(); break;
      case 'yt-stop': state.waiting = null; renderPanel(); break;
      case 'yt-disconnect': disconnect(); break;
      case 'yt-client-remove':
        ask('Use a different client file?', 'The saved Google client is removed from the Keychain. You then add a new JSON file.', 'Remove')
          .then((ok) => ok && api('/youtube/client', { method: 'DELETE' }).then(load));
        break;
      case 'f-pick': case 'f-change': openPicker(); break;
      case 'f-thumb': case 'f-thumb-img': editThumb(); break;
      case 'f-clear':
        if (batchBusy()) break;
        ask(batchOn() ? `Discard these ${plural(batchCount(), 'video')}?` : 'Discard this draft?',
          `The chosen ${batchOn() ? 'videos, titles, descriptions' : 'video, title, description'} and tags are cleared. ${batchOn() ? 'The files stay, and videos already in the queue go on.' : 'Nothing is uploaded.'}`, 'Discard')
          .then((ok) => { if (ok) { const to = state.form.account_id; state.form = blankForm(); clearBatch(); state.form.account_id = to; renderForm(); } });
        break;
      case 'up-close': case 'f-later': closeUpload(); break;
      case 'pk-up': browse(picker.parent || ''); break;
      case 'pk-places': browse(''); break;
      case 'pk-cancel': $('#picker').close(); break;
      case 'pk-all': for (const x of pickable()) { if (t.dataset.all) picker.picked.delete(x.path); else picker.picked.set(x.path, { path: x.path, name: x.name, size: x.size }); }
        drawPicks();
        break;
      case 'pk-add': { const files = [...picker.picked.values()]; $('#picker').close(); chooseFiles(files); break; }
      case 'reel-add': chooseReels([...reelPicks]); break;
      default: break;
    }
  });
  document.addEventListener('submit', (e) => { if (e.target.id === 'yt-form') submitUpload(e); });
  document.addEventListener('input', (e) => {
    if (e.target.id === 'f-tags' && e.target.value.includes(',')) { addTags(e.target.value); e.target.value = ''; redrawTags(); return; }
    if (e.target.closest('#yt-form')) counts();
  });
  // Shift with a tick picks the range; the change event doesn't say whether Shift was down
  let shift = false;
  $('#pk-list').addEventListener('click', (e) => { if (e.isTrusted) shift = e.shiftKey; }, true);
  document.addEventListener('change', (e) => {
    if (e.target.dataset.pick !== undefined) tickPick(Number(e.target.dataset.pick), e.target.checked, shift);
    if (e.target.dataset.reelTick !== undefined) {
      if (e.target.checked) reelPicks.add(e.target.dataset.reelTick); else reelPicks.delete(e.target.dataset.reelTick);
      e.target.closest('.reel-box').classList.toggle('on', e.target.checked);
      $('#reel-add').hidden = !reelPicks.size;
      $('#reel-add').textContent = `Add ${plural(reelPicks.size, 'video')}`;
    }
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
    if (e.target.role === 'tab' && e.target.dataset.view && ['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) {
      e.preventDefault();
      const at = VIEWS.findIndex(([v]) => v === e.target.dataset.view);
      const to = { ArrowLeft: at - 1, ArrowRight: at + 1, Home: 0, End: -1 }[e.key];
      const [v] = VIEWS.at(to % VIEWS.length);
      goTo(v);
      $(`#tab-${v}`).focus();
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
  dr.addEventListener('close', () => renderHero());
  window.addEventListener('popstate', () => { if (state.account) showView(viewFromHash()); });
  document.addEventListener('focusout', (e) => {
    if (e.target.id === 'f-tags' && pendingTag()) { addTags(e.target.value); e.target.value = ''; redrawTags(); }
  });
}

bind();
bindSide();
bindBatch({
  form: () => state.form,
  target,
  lookUp,
  localInput,
  message: formMsg,
  redraw: renderForm,
  add: () => openPicker(),
  where: (file) => whereRow(file, true),
  // the list was sent: left is how many stay in it because they couldn't be added
  onSent: ({ to, sent, left, scheduled }) => {
    if (!left) {
      state.form = blankForm();
      clearBatch();
      $('#upload').close();
      toast(`${plural(sent, 'video is', 'videos are')} in the queue for ${to.title || to.handle}${sent > 1 ? ', one after another' : ''}. ${scheduled ? 'YouTube makes each public at its time. ' : ''}You can keep working.`);
    }
    if (!sent) return;
    slotsCache = { account: null, items: [] };
    loadScheduled();
    if (to.id !== state.account.id) selectAccount(to.id);
    else loadUploads();
    loadMap();
    tick(); // poll quickly while they upload
  },
});
bindPlan({ toast, icon, glyph, schedule: (at) => (state.site === 'facebook' ? postReel({ at }) : openUpload(at)),
  youtube: () => state.account, onSignedOut: load });
bindRadar();
bindLibrary({
  channels: () => state.accounts.filter((a) => a.status === 'connected').length,
  reelName: (id) => state.map?.reels.find((r) => r.project_id === id)?.name || '',
  onHero: renderHero,
  onSignedOut: load,
  onUploadChange: (act) => { loadUploads(); loadMap(); if (act !== 'remove') tick(); },
  // a sync finished (account: the channel as it is now), or the saved videos were loaded (account is null)
  onSynced: (account, last) => {
    if (account) {
      state.accounts = state.accounts.map((x) => (x.id === account.id ? account : x));
      if (state.account?.id === account.id) { state.account = account; setAccount(account); planAccount(account); }
      renderPlatforms();
      renderAccounts();
    }
    renderHero();
    if (last && !last.error) { loadMap(); loadScheduled(); slotsCache = { account: null, items: [] }; }
  },
});
bindRetime({
  account: () => state.account,
  connect, // sign in again, allowing the app to edit videos
  // a scheduled video was moved: the list, the upload card and the planner's taken times
  onChanged: (videoId, d, account) => {
    if (account?.platform === 'facebook') { fbMoved(videoId, d.publish_at); return; }
    setPublishAt(videoId, d.publish_at, d.at); loadScheduled(); loadUploads(); slotsCache = { account: null, items: [] };
  },
});
bindFacebook({
  pickFile: (cb) => openPicker(cb),
  // a Page synced: its numbers in the platforms line
  onPages: (pages) => {
    const p = state.data?.platforms.find((x) => x.id === 'facebook');
    if (p) { p.accounts = pages; renderPlatforms(); }
  },
});
load().then(tick);
