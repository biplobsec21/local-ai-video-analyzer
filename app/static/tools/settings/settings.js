/* Settings: the accounts this app posts to, one platform at a time.

   YouTube is connected for real (app/platforms/youtube.py): each channel with how its sign-in stands, adding one
   (Google's sign-in opens in the browser and the page waits for it), signing in again, making one the main channel,
   syncing and removing; and the Google app (OAuth client file) every sign-in goes through. Facebook Pages connect
   through the user's own Meta app (app/platforms/facebook.py): its App ID and secret are added here, then Facebook's
   login opens in the browser and every Page shared there is connected. Instagram and TikTok are not connected yet:
   their cards say what connecting will do and what it needs. */
import { esc } from '../../shared/html.js';
import { $, ago, api, ask, count, ext, glyph, icon, openExternal, paint, plural, send, toast } from '../platforms/util.js';

const PLATFORMS = [
  { id: 'youtube', name: 'YouTube' },
  { id: 'facebook', name: 'Facebook' },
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
  waiting: null, // { platform, url, since, before: Map(id -> signed_in_at) } while a sign-in is open in the browser
  syncing: new Set(), // channel ids being synced
  editMain: false,
  fbForm: false, // the Meta app form is open (to add or replace the app)
};

const yt = () => st.data?.platforms.find((p) => p.id === 'youtube') || null;
const fb = () => st.data?.platforms.find((p) => p.id === 'facebook') || null;
const channels = () => yt()?.accounts || [];
const pages = () => fb()?.accounts || [];
const accountsOf = (platform) => (platform === 'facebook' ? pages() : channels());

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
    const live = p.id === 'youtube' || p.id === 'facebook';
    const list = live ? accountsOf(p.id) : [];
    const n = list.length;
    const bad = list.some((a) => a.status !== 'connected');
    const ready = p.id === 'youtube' ? yt()?.client : fb()?.app;
    const line = !live ? 'Not connected yet' : !st.data ? 'Loading…' : !ready ? 'Not set up'
      : n ? plural(n, p.id === 'youtube' ? 'channel' : 'Page') : `No ${p.id === 'youtube' ? 'channel' : 'Page'} yet`;
    return `<button class="st-tile ${p.id === st.on ? 'on' : ''}" type="button" role="tab" aria-selected="${p.id === st.on}"
        data-platform="${p.id}" data-k="t-${p.id}" data-site="${p.id}">
      <span class="mark">${glyph(p.id)}</span>
      <span class="st-tile-text"><b>${p.name}</b>
        <small>${n && ready ? `<i class="dot ${bad ? 'warn' : 'ok'}"></i>` : ''}${esc(line)}${bad ? ' · needs you' : ''}</small></span>
    </button>`;
  }).join(''));
}

function renderPanel() {
  const el = $('#panel');
  if (st.error && !st.data) { paint(el, `<p class="callout bad">${icon('warn')}<span>${esc(st.error)}</span></p>`); return; }
  if (!st.data) { paint(el, '<div class="card st-skel"></div>'); return; }
  paint(el, st.on === 'youtube' ? youtubePanel() : st.on === 'facebook' ? facebookPanel()
    : laterPanel(PLATFORMS.find((p) => p.id === st.on)));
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
  const w = st.waiting?.platform === 'youtube' ? st.waiting : null;
  const head = `<div class="st-head">
      <span class="mark big" data-site="youtube">${glyph('youtube')}</span>
      <div class="grow"><h3>YouTube</h3>
        <p class="muted">${p.client ? `${plural(list.length, 'channel')} connected. Uploads, syncing and the planner use them.`
    : 'Not set up yet: YouTube needs a Google app first.'}</p></div>
      ${p.client && list.length > 1 ? `<button class="btn small" type="button" id="sync-all" ${st.syncing.size ? 'disabled' : ''}>${icon('refresh')} Sync all</button>` : ''}
      ${p.client ? (w ? '' : `<button class="btn primary" type="button" data-add="youtube" data-k="add">+ Add channel</button>`) : ''}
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
      ${expired ? `<button class="btn small primary" type="button" data-add="youtube">Sign in again</button>` : ''}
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

/* ---------- Facebook ---------- */
function facebookPanel() {
  const p = fb();
  if (!p) return '<div class="card st-skel"></div>';
  const list = pages();
  const w = st.waiting?.platform === 'facebook' ? st.waiting : null;
  const head = `<div class="st-head">
      <span class="mark big" data-site="facebook">${glyph('facebook')}</span>
      <div class="grow"><h3>Facebook</h3>
        <p class="muted">${p.app ? `${plural(list.length, 'Page')} connected.` : 'Not set up yet: Facebook needs your Meta app first.'}</p></div>
      ${p.app && !w ? `<button class="btn primary" type="button" data-add="facebook" data-k="fb-add">+ Add Pages</button>` : ''}
    </div>`;
  if (!p.app || st.fbForm) return `<div class="card st-card">${head}${fbSetup(p)}</div>`;
  const waiting = w ? `<div class="st-wait" role="status"><span class="spin" aria-hidden="true"></span>
      <div class="grow"><b>Finish in your browser</b>
        <p class="muted">Facebook’s login is open there. Continue as yourself, then on <b>Edit access</b> tick every Page to
          connect and leave the permissions on. This page shows them as soon as you’re done.</p></div>
      <a class="btn small" href="${esc(w.url)}" data-ext-raw>Open it again</a>
      <button class="btn small" type="button" id="stop">Cancel</button></div>` : '';
  const rows = list.length ? list.map(pageRow).join('')
    : '<p class="muted st-empty">No Page connected yet. Press <b>Add Pages</b> and choose them on Facebook’s page.</p>';
  return `<div class="card st-card">${head}${waiting}<ul class="st-list" aria-label="Facebook Pages">${rows}</ul>
      <p class="callout">${icon('clock')}<span>Connected Pages show on Platforms → Facebook with their reels and numbers, the
        main Page first. Posting reels to them from there is the next step being built; nothing is posted until then.</span></p></div>
    ${fbAppCard(p)}`;
}

function pageRow(a) {
  const expired = a.status !== 'connected';
  const state = expired ? `<span class="st-state bad"><i class="dot warn"></i>Sign-in ended</span>`
    : `<span class="st-state"><i class="dot ok"></i>Connected</span>`;
  const pic = a.thumbnail ? `<img class="st-pic" src="${esc(a.thumbnail)}" alt="" referrerpolicy="no-referrer">`
    : `<span class="st-pic mark" data-site="facebook">${glyph('facebook')}</span>`;
  const facts = [a.handle ? esc(a.handle) : '', a.followers != null ? `${count(a.followers)} follower${a.followers === 1 ? '' : 's'}` : '']
    .filter(Boolean).join(' · ');
  return `<li class="st-row ${expired ? 'expired' : ''}">
    ${pic}
    <div class="st-who">
      <b>${esc(a.title || 'Page')}${a.main ? ' <span class="st-main">Main</span>' : ''}</b>
      <small>${facts || 'Facebook Page'}</small>
      <small class="muted">${state} ${a.email ? `Signed in as ${esc(a.email)}` : ''}${expired && a.status_note ? ` · ${esc(a.status_note)}` : ''}</small>
    </div>
    <div class="st-row-acts">
      ${expired ? '<button class="btn small primary" type="button" data-add="facebook">Sign in again</button>'
    : `<button class="btn small" type="button" data-fb-refresh="${a.id}" title="Read its name, picture and followers again">${icon('refresh')} Refresh</button>`}
      ${a.main ? '' : `<button class="btn small" type="button" data-fb-main="${a.id}" title="List this Page first and open it first on Platforms">Make main</button>`}
      ${ext(a.url, 'Open')}
      <button class="btn small danger" type="button" data-fb-remove="${a.id}" aria-label="Remove ${esc(a.title || 'this Page')}" title="Remove from this app">${icon('trash')}</button>
    </div>
  </li>`;
}

function fbSetup(p) {
  const cid = p.app?.config_id || '';
  return `<ol class="st-steps">
      <li><b>Open your app</b> on ${ext('https://developers.facebook.com/apps/', 'Meta for Developers', 'link')}. It needs
        <b>Facebook Login</b> (or Facebook Login for Business) with the Page permissions <code>pages_show_list</code>,
        <code>pages_read_engagement</code> and <code>pages_manage_posts</code>.</li>
      <li><b>This app’s return address.</b> While your Meta app is in <b>Development</b> mode, Meta allows a
        <code>localhost</code> address by itself, so there is nothing to do. Otherwise add it in <b>Facebook Login → Settings →
        Valid OAuth Redirect URIs</b>:
        <span class="st-copy"><code>${esc(p.redirect_uri)}</code><button class="btn small" type="button" data-copy="${esc(p.redirect_uri)}">Copy</button></span></li>
      <li><b>Copy the App ID and App Secret</b> from <b>App settings → Basic</b> into the boxes below. The secret goes to
        this Mac’s Keychain and is never shown again.</li>
    </ol>
    <form id="fb-app-form" class="st-app-form" autocomplete="off">
      <label>App ID<input id="fb-app-id" name="app_id" inputmode="numeric" value="${esc(p.app?.app_id || '')}" required spellcheck="false"></label>
      <label>App Secret<input name="app_secret" type="password" required spellcheck="false" autocomplete="new-password"></label>
      <details ${cid ? 'open' : ''}><summary>My app uses Facebook Login for Business</summary>
        <label>Configuration ID<input name="config_id" inputmode="numeric" value="${esc(cid)}" spellcheck="false"></label>
        <p class="muted small">From <b>Facebook Login for Business → Configurations</b>. Its permissions are used instead of the list above.</p>
      </details>
      <div class="st-acts"><button class="btn primary" type="submit">Save and check</button>
        ${p.app ? '<button class="btn" type="button" id="fb-app-cancel">Cancel</button>' : ''}</div>
    </form>`;
}

function fbAppCard(p) {
  const a = p.app;
  return `<div class="card st-card st-small">
    <div class="st-line">
      <span class="st-ic">${icon('lock')}</span>
      <div class="grow"><h4>Meta app</h4>
        <p class="muted">${a.name ? `<b>${esc(a.name)}</b> · ` : ''}App ID ${esc(a.app_id)}${a.config_id ? ` · Login for Business configuration ${esc(a.config_id)}` : ''}.
          Its secret stays in this Mac’s Keychain. Every Page signs in through it.</p></div>
      <button class="btn small" type="button" id="fb-app-edit">Replace</button>
      <button class="btn small danger" type="button" id="fb-app-remove">Remove</button>
    </div>
    <p class="st-links"><span class="st-copy muted">Return address <code>${esc(p.redirect_uri)}</code>
      <button class="btn small" type="button" data-copy="${esc(p.redirect_uri)}">Copy</button></span>
      ${ext(`https://developers.facebook.com/apps/${encodeURIComponent(a.app_id)}/`, 'Open the app', 'link')}
      ${ext('https://www.facebook.com/settings/?tab=business_tools', 'Apps with access to your Facebook', 'link')}</p>
  </div>`;
}

async function fbSaveApp(form) {
  const f = new FormData(form);
  const btn = form.querySelector('[type="submit"]');
  btn.disabled = true;
  btn.textContent = 'Checking with Facebook…';
  try {
    await send('/facebook/app', 'POST', { app_id: f.get('app_id') || '', app_secret: f.get('app_secret') || '', config_id: f.get('config_id') || '' });
    st.fbForm = false;
    toast('Meta app saved. Now press Add Pages.');
    await load();
  } catch (err) {
    toast(err.message, true);
    btn.disabled = false;
    btn.textContent = 'Save and check';
  }
}

async function fbRemoveApp() {
  if (!(await ask('Remove the Meta app?', 'Its App ID and secret are deleted from this Mac’s Keychain. Your Pages stay listed, but none of them can sign in again until you add the app again.', 'Remove'))) return;
  try {
    await send('/facebook/app', 'DELETE');
    toast('Meta app removed');
    await load();
  } catch (err) {
    toast(err.message, true);
  }
}

async function fbRefresh(id) {
  try {
    const d = await send(`/facebook/accounts/${id}/refresh`, 'POST');
    toast(`Refreshed ${d.account.title}`);
  } catch (err) {
    toast(err.message, true);
  }
  await load();
}

async function fbRemove(id) {
  const a = pages().find((x) => x.id === id);
  if (!(await ask(`Remove ${a.title}?`, 'Its sign-in is removed from this Mac. Posts on Facebook stay. If it is the last Page you connected, Facebook is also told to remove this app’s access for you. You can add it again any time.', 'Remove'))) return;
  try {
    await send(`/facebook/accounts/${id}/disconnect`, 'POST');
    toast(`Removed ${a.title}`);
    await load();
  } catch (err) {
    toast(err.message, true);
  }
}

async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast('Copied');
  } catch {
    toast('Couldn’t copy: select the address and copy it.', true);
  }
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

async function connect(platform) {
  try {
    const before = new Map(accountsOf(platform).map((a) => [a.id, a.signed_in_at]));
    const d = await send(`/${platform}/connect`, 'POST');
    if (!d.opened) window.open(d.url, '_blank', 'noopener');
    st.waiting = { platform, url: d.url, since: Date.now(), before };
    render();
    watch();
  } catch (err) {
    toast(err.message, true);
  }
}

/* While the sign-in is open: look every 2 s for an account that is new or signed in again. */
async function watch() {
  clearTimeout(watch.timer);
  const w = st.waiting;
  if (!w) return;
  if (Date.now() - w.since > 15 * 60 * 1000) { st.waiting = null; render(); return; }
  await load();
  const fresh = accountsOf(w.platform).filter((a) => !w.before.has(a.id) || (a.signed_in_at && a.signed_in_at !== w.before.get(a.id)));
  const done = fresh[0];
  if (done && st.waiting === w) {
    st.waiting = null;
    render();
    toast(fresh.length > 1 ? `Connected ${fresh.length} Pages` : `${w.before.has(done.id) ? 'Signed in again' : 'Connected'}: ${done.title || done.handle}`);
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

async function fbMain(id) {
  const a = pages().find((x) => x.id === id);
  try {
    await send('/facebook/main', 'PUT', { account_pk: id });
    toast(`${a?.title || 'This Page'} is the main Page`);
    await load();
  } catch (err) {
    toast(err.message, true);
  }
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
  else if (t.dataset.add) connect(t.dataset.add); // signing in again is the same: the site asks which account
  else if (t.dataset.fbRefresh) fbRefresh(Number(t.dataset.fbRefresh));
  else if (t.dataset.fbRemove) fbRemove(Number(t.dataset.fbRemove));
  else if (t.id === 'fb-app-edit') { st.fbForm = true; render(); $('#fb-app-id')?.focus(); }
  else if (t.id === 'fb-app-cancel') { st.fbForm = false; render(); }
  else if (t.id === 'fb-app-remove') fbRemoveApp();
  else if (t.dataset.copy) copy(t.dataset.copy);
  else if (t.id === 'stop') { st.waiting = null; clearTimeout(watch.timer); render(); }
  else if (t.dataset.sync) sync(Number(t.dataset.sync));
  else if (t.id === 'sync-all') syncAll();
  else if (t.dataset.main) makeMain(Number(t.dataset.main));
  else if (t.dataset.fbMain) fbMain(Number(t.dataset.fbMain));
  else if (t.dataset.remove) remove(Number(t.dataset.remove));
  else if (t.id === 'main-edit') { st.editMain = true; render(); $('#main-input')?.focus(); }
  else if (t.id === 'main-cancel') { st.editMain = false; render(); }
  else if (t.id === 'client-pick') $('#client-file').click();
  else if (t.id === 'client-remove') removeClient();
});
document.addEventListener('submit', (e) => {
  if (e.target.id === 'main-form') { e.preventDefault(); saveMain($('#main-input').value); }
  if (e.target.id === 'fb-app-form') { e.preventDefault(); fbSaveApp(e.target); }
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
