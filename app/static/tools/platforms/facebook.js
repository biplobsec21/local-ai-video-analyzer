/* Platforms → Facebook: each connected Page with its videos and reels as the last sync found them (app/platforms/sync.py),
   how they are doing, from the numbers kept at each sync (one row a day), and its best times to post (plan.js). It looks
   like the YouTube view: "Post a reel" opens the panel in fbpost.js, and each video shows which file on this Mac it is
   (app/platforms/match.py finds the ones posted some other way). Pages are added and removed in Settings. A video, the
   last sync and the Page's settings open in the side panel (util.js). Its controls use data-fb-* names, apart from
   YouTube's. */
import { esc } from '../../shared/html.js';
import { $, ago, api, count, ext, glyph, icon, openSide, paint, plural, renderSide, secs, send, sideKind, toast, when } from './util.js';
import { bindPost, igScheduled, loadUploads, openPost, renderBusy, stopUploads, uploadsCard } from './fbpost.js';
import { bindWrite, loadPosts, renderPosts } from './fbwrite.js';
import { loadPlan, loadScheduled, planCard } from './plan.js';
import { openRetime, retimeButton, retimeFor, retimeSection } from './retime.js';

const VIEWS = [['videos', 'Videos & reels'], ['times', 'Best times'], ['growth', 'Performance']];
const PAGE = 40; // rows shown at first
const STALE = 6 * 3600; // opening a Page synced longer ago than this syncs it by itself
const SETTINGS = '/settings#facebook';
const suite = (a, part = 'home') => `https://business.facebook.com/latest/${part}?asset_id=${encodeURIComponent(a.account_id)}`;

const fb = {
  platform: null, // the overview's Facebook entry: { app, accounts }
  pages: [],
  page: null,
  selected: Number(localStorage.getItem('pfFbPage')) || null,
  view: ['growth', 'times'].includes(localStorage.getItem('pfFbView')) ? localStorage.getItem('pfFbView') : 'videos',
  drawn: '', // which Page is on screen
  items: null, // null = loading
  sync: null, // { running, synced_at, history }
  stats: null, // { days, gained, measured, window }
  error: '',
  filter: 'all',
  q: '',
  sort: localStorage.getItem('pfFbSort') || 'newest',
  shown: PAGE,
  comingAll: false, // Coming up: every day, not just the next two
  metric: 'followers', // the chart
  // Videos & reels and Performance show the Page or (the switch on top) the Instagram account linked to it
  src: (localStorage.getItem('pfFbSrc') || localStorage.getItem('pfFbPerf')) === 'instagram' ? 'instagram' : 'page',
  ig: null, // its Instagram's, loaded when shown: { id, items, stats, synced_at }
};
let deps = { onPages: () => {}, pickFile: () => {} };
let opened = false; // the main Page opens first, once; after that the one picked stays

/* ---------- states, in Facebook's words ---------- */
const STATE = {
  public: ['Published', 'ok', 'globe', 'Posted on the Page: everyone can see it.'],
  private: ['Not posted', '', 'lock', 'On Facebook as “Only me”, not on the Page: a draft, or a copy used inside another post.'],
  scheduled: ['Scheduled', 'info', 'clock', 'Facebook posts it on the Page at its time.'],
  processing: ['Processing', 'info', 'clock', 'Facebook is still preparing the video.'],
  rejected: ['Failed', 'bad', 'x', 'Facebook couldn’t use this video.'],
  removed: ['Removed', 'bad', 'trash', 'This video isn’t on Facebook any more.'],
};
const stateName = (s) => STATE[s]?.[0] || s;
const pill = (s) => { const [n, tone, ic] = STATE[s] || [s, '', 'lock']; return `<span class="pill ${tone}">${icon(ic)}${esc(n)}</span>`; };
const kindName = (r) => (r.kind === 'reel' ? 'Reel' : r.kind === 'post' ? 'Post' : 'Video');
const titleOf = (r) => r.title || (r.kind === 'reel' ? 'Untitled reel' : 'Untitled video');
const timeOf = (r) => Date.parse(r.publish_at || r.published_at) / 1000 || 0;

const FILTERS = [
  ['all', 'All', () => true],
  ['reels', 'Reels', (r) => r.kind === 'reel'],
  ['videos', 'Videos', (r) => r.kind !== 'reel'],
  ['scheduled', 'Scheduled', (r) => r.state === 'scheduled'],
  ['private', 'Not posted', (r) => r.state === 'private'],
  ['processing', 'Processing', (r) => r.state === 'processing'],
  ['rejected', 'Failed', (r) => r.state === 'rejected'],
];
const gainOf = (r) => (r.ig ? fb.ig?.stats : fb.stats)?.gained?.[r.id] ?? null;
const igOn = () => fb.src === 'instagram' && Boolean(fb.page?.instagram);
const igName = (ig) => (ig.handle ? `@${ig.handle.replace(/^@/, '')}` : ig.title || 'Instagram');
/* The switch between the Page and its Instagram account, on Videos & reels and Performance. */
function srcPick(n) {
  const ig = fb.page?.instagram;
  if (!ig) return '';
  const on = igOn();
  const num = (v) => (v == null ? '' : ` <em>${count(v)}</em>`);
  return `<div class="chips fb-perf-src" role="group" aria-label="Facebook Page or Instagram">
    <button type="button" class="chip-btn" data-fb-src="page" aria-pressed="${!on}" data-k="fs-page">${glyph('facebook')}Facebook Page${num(n?.page)}</button>
    <button type="button" class="chip-btn" data-fb-src="instagram" aria-pressed="${on}" data-k="fs-ig">${glyph('instagram')}Instagram ${esc(igName(ig))}${num(n?.ig)}</button></div>`;
}
const SORT = {
  newest: ['Newest', (a, b) => timeOf(b) - timeOf(a)],
  oldest: ['Oldest', (a, b) => timeOf(a) - timeOf(b)],
  views: ['Most views', (a, b) => (b.views ?? -1) - (a.views ?? -1)],
  week: ['Most views this week', (a, b) => (gainOf(b) ?? -1) - (gainOf(a) ?? -1) || (b.views ?? -1) - (a.views ?? -1)],
  likes: ['Most likes', (a, b) => (b.likes ?? -1) - (a.likes ?? -1)],
  comments: ['Most comments', (a, b) => (b.comments ?? -1) - (a.comments ?? -1)],
};

/* ---------- the panel ---------- */
export function setFacebook(platform) {
  fb.platform = platform;
  fb.pages = platform?.accounts || [];
  const main = fb.pages.find((a) => a.main);
  const pick = (!opened && main) || fb.pages.find((a) => a.id === fb.selected) || main
    || fb.pages.find((a) => a.status === 'connected') || fb.pages[0] || null;
  if (fb.pages.length) opened = true;
  fb.page = pick;
  fb.selected = pick?.id ?? null;
  if (pick) localStorage.setItem('pfFbPage', String(pick.id));
}
export const facebookPages = () => fb.pages;
export const facebookPage = () => fb.page;
/* Post a reel to the Page on screen (or `page`): at a time, with a file (from Exported Items, Best times). */
export function postReel(opts = {}) { openPost(opts); }

export function renderFacebook() {
  const el = $('#panel');
  el.setAttribute('aria-label', 'Facebook');
  if (!fb.page) {
    fb.drawn = '';
    paint(el, emptyPanel());
    return;
  }
  if (fb.drawn !== `page:${fb.page.id}` || !$('#fb-hero')) {
    el.innerHTML = pageView();
    fb.drawn = `page:${fb.page.id}`;
    openPage(fb.page);
    showView(fb.view);
  }
  renderPages();
  renderHero();
  renderList();
  renderGrowth();
  renderSide();
}
export function leaveFacebook() { fb.drawn = ''; clearTimeout(follow.timer); stopUploads(); }

function emptyPanel() {
  const app = fb.platform?.app;
  return `<div class="card blank fb-empty" data-site="facebook"><span class="mark big">${glyph('facebook')}</span>
    <h3>${app ? 'No Facebook Page connected yet' : 'Connect your Facebook Pages'}</h3>
    <p>${app ? 'Press <b>Add Pages</b> in Settings and choose the Pages to show here.'
    : 'Add your Meta app in Settings, then press <b>Add Pages</b>. Your Pages, their reels and their numbers then show here.'}</p>
    <a class="btn primary" href="${SETTINGS}">${app ? 'Add Pages in Settings' : 'Set up in Settings'}</a></div>`;
}

function pageView() {
  return `<div id="fb-pages" class="accts" role="group" aria-label="Your Facebook Pages"></div>
    <div id="fb-notices" class="notices"></div>
    <section id="fb-hero" class="card hero fb-hero" data-site="facebook" aria-label="Page"></section>
    <div class="views" role="tablist" aria-label="Views of this Page">
      ${VIEWS.map(([id, name]) => `<button type="button" role="tab" id="fb-tab-${id}" data-fb-view="${id}" aria-controls="fb-view-${id}">${name}</button>`).join('')}
    </div>
    <div id="fb-view-videos" class="view" role="tabpanel" aria-labelledby="fb-tab-videos">
      <div id="fb-src"></div>
      ${uploadsCard()}
      <section id="fb-coming" class="card fb-coming" aria-labelledby="fb-coming-h" hidden></section>
      <section id="fb-posts" class="card fw-posts" aria-labelledby="fb-posts-h" hidden></section>
      <div class="card lib">
        <div id="fb-lib-h" class="fb-lib-h" hidden></div>
        <div id="fb-bar" class="lib-bar" hidden>
          <div id="fb-filters" class="chips" role="group" aria-label="Show"></div>
          <div class="lib-tools">
            <label class="search">${icon('search')}<input id="fb-q" type="search" placeholder="Search titles and text" aria-label="Search titles and text" autocomplete="off"><kbd aria-hidden="true">/</kbd></label>
            <select id="fb-sort" aria-label="Sort">${Object.entries(SORT).map(([k, [n]]) => `<option value="${k}" ${k === fb.sort ? 'selected' : ''}>${n}</option>`).join('')}</select>
          </div>
        </div>
        <div id="fb-list"></div>
      </div>
    </div>
    <div id="fb-view-times" class="view" role="tabpanel" aria-labelledby="fb-tab-times" hidden>
      <p class="fb-times-note muted small">${icon('clock')} Worked out like YouTube Shorts’ best times: when your audience is awake and scrolling, with the
        Islamic and other occasions of each day. Pick who watches this Page under Audience. Press a time to schedule a reel for it.</p>
      ${planCard()}</div>
    <div id="fb-view-growth" class="view" role="tabpanel" aria-labelledby="fb-tab-growth" hidden><div id="fb-growth" class="fb-growth"></div></div>`;
}

function showView(v) {
  fb.view = v;
  localStorage.setItem('pfFbView', v);
  for (const [id] of VIEWS) {
    const tab = $(`#fb-tab-${id}`);
    if (!tab) return;
    tab.setAttribute('aria-selected', String(id === v));
    tab.tabIndex = id === v ? 0 : -1;
    $(`#fb-view-${id}`).hidden = id !== v;
  }
  if (v === 'times' && fb.page) loadPlan(fb.page);
}

const pic = (a, cls) => (a.thumbnail
  ? `<img class="${cls}" src="${esc(a.thumbnail)}" alt="" referrerpolicy="no-referrer">`
  : `<span class="${cls} mark" data-site="facebook">${glyph('facebook')}</span>`);

function renderPages() {
  paint($('#fb-pages'), fb.pages.map((a) => {
    const on = a.id === fb.page.id;
    return `<button class="acct ${on ? 'on' : ''}" type="button" data-fb-page="${a.id}" data-k="fp-${a.id}" aria-pressed="${on}">
      ${pic(a, 'acct-pic')}
      <span class="acct-text"><b>${esc(a.title || a.handle || 'Page')}</b>
        <small>${a.status !== 'connected' ? '<i class="dot warn"></i>Sign in again' : a.main ? `<span class="fb-main">Main</span> ${count(a.followers)} followers`
    : `${esc(a.handle || '')}${a.handle ? ' · ' : ''}${count(a.followers)} followers`}</small></span>
    </button>`;
  }).join('') + `<a class="acct add" href="${SETTINGS}" title="Add or remove Pages in Settings">
      <span class="acct-plus" aria-hidden="true">+</span><span class="acct-text"><b>Add Pages</b></span></a>`);
}

function renderHero() {
  const a = fb.page;
  const el = $('#fb-hero');
  if (!el || !a) return;
  const off = a.status !== 'connected';
  const busy = Boolean(fb.sync?.running);
  const list = (fb.items || []).filter(inList('all'));
  const reels = list.filter((r) => r.kind === 'reel').length;
  const later = (fb.items || []).filter((r) => r.state === 'scheduled').length;
  const fact = (n, one, many) => (n == null ? '' : `<span><b>${count(n)}</b> ${n === 1 ? one : many}</span>`);
  el.classList.toggle('has-cover', Boolean(a.cover));
  paint(el, `
    ${a.cover ? `<div class="fb-cover" aria-hidden="true"><img src="${esc(a.cover)}" alt="" referrerpolicy="no-referrer"></div>` : ''}
    ${pic(a, 'avatar')}
    <div class="who">
      <h2>${esc(a.title || 'Facebook Page')}${a.main ? ' <span class="fb-cat fb-main">Main</span>' : ''}${a.category ? ` <span class="fb-cat">${esc(a.category)}</span>` : ''}</h2>
      <p class="facts-line">${ext(a.url, esc(a.handle || 'Open Page'), 'quiet')}${fact(a.followers, 'follower', 'followers')}${
  fb.items ? `${fact(reels, 'reel', 'reels')}${fact(list.length - reels, 'video', 'videos')}${later ? fact(later, 'scheduled', 'scheduled') : ''}` : fact(a.video_count, 'video', 'videos')}${fact(a.views, 'view', 'views')}</p>
    </div>
    <div class="acts">
      <button class="btn primary" data-fb-post data-k="fb-hero-post" type="button" ${off ? 'disabled' : ''} title="Post a reel or a wide video to this Page: now, at a time, or as a draft">
        ${icon('up')} <span>Post a reel or video</span></button>
      <button class="btn" data-fb-write data-k="fb-hero-write" type="button" ${off ? 'disabled' : ''} title="Text, photos or a link on this Page: now or at a time">
        ${icon('pen')} <span>Write a post</span></button>
      <button class="btn" data-fb-sync data-k="fb-hero-sync" type="button" ${off || busy ? 'disabled' : ''} title="Read this Page from Facebook again. Nothing on Facebook changes.">
        ${busy ? '<span class="spin" aria-hidden="true"></span> Syncing…' : `${icon('refresh')} <span>Sync<span class="wide-only"> with Facebook</span></span>`}</button>
      <button class="btn icon-only" data-side="fb-page" data-k="fb-hero-set" type="button" title="Page settings" aria-label="Page settings">${icon('gear')}</button>
    </div>
    <div class="sync-line"><div class="sync-now" aria-live="polite">${syncLine()}</div>${ext(suite(a), '<span><span class="wide-only">Meta </span>Business Suite</span>', 'quiet')}</div>`);
  renderNotices();
}

function renderNotices() {
  const a = fb.page;
  const out = [];
  if (a.status !== 'connected') {
    out.push(`<div class="notice bad">${icon('warn')}<p><b>Sign in to ${esc(a.title || 'this Page')} again.</b> ${esc(a.status_note || 'Facebook ended its sign-in.')}</p>
      <a class="btn small primary" href="${SETTINGS}">Sign in again</a></div>`);
  }
  const failed = (fb.items || []).filter((r) => r.state === 'rejected').length;
  if (failed) {
    out.push(`<div class="notice warn">${icon('warn')}<p><b>${plural(failed, 'video')} failed on Facebook.</b> Open ${failed === 1 ? 'it' : 'them'} to see why.</p>
      <button class="btn small" type="button" data-fb-filter="rejected">Show</button></div>`);
  }
  paint($('#fb-notices'), out.join(''));
}

/* ---------- videos and reels ---------- */
/* The list has what is on the Page (or was). The scheduled ones are in Coming up above it, and they and the “Only me”
   ones (not posted) show only under their own chip. */
const APART = ['scheduled', 'private'];
const inList = (k) => (r) => (APART.includes(r.state) ? k === r.state : !APART.includes(k));

function renderList() {
  const el = $('#fb-list');
  if (!el) return;
  const ig = fb.page?.instagram;
  const onIg = igOn();
  if (onIg && fb.ig?.id !== ig.id) loadIg(ig);
  paint($('#fb-src'), srcPick({ page: fb.items ? fb.items.filter(inList('all')).length : null, ig: fb.ig?.items?.length ?? ig?.video_count }));
  renderComing();
  renderPosts();
  const all = (onIg ? fb.ig?.items : fb.items) || [];
  $('#fb-bar').hidden = !all.length;
  const apart = onIg || all.some((r) => APART.includes(r.state));
  const lh = $('#fb-lib-h');
  lh.hidden = !apart;
  const [hd, sub] = onIg ? ['On Instagram', 'Posted reels and posts, with their numbers. Meta lists only what is out: a post scheduled in Business Suite shows after it goes up.']
    : { scheduled: ['Scheduled', 'Every scheduled one, soonest first'],
      private: ['Not posted', 'On Facebook as “Only me”: drafts and copies. Nobody else sees these.'] }[fb.filter]
    || ['On the Page', 'Posted reels and videos, with their numbers'];
  paint(lh, apart ? `<h3>${hd}</h3><small class="muted">${sub}</small>` : '');
  const q = fb.q.trim().toLowerCase();
  const found = all.filter((r) => !q || `${r.title || ''} ${r.description || ''}`.toLowerCase().includes(q));
  const active = FILTERS.filter(([k, , fn]) => k === 'all' || k === fb.filter || all.some(fn));
  paint($('#fb-filters'), active.map(([k, n, fn]) => `<button type="button" class="chip-btn" data-k="ff-${k}" data-fb-filter="${k}"
      aria-pressed="${k === fb.filter}">${onIg && k === 'videos' ? 'Posts' : n} <em>${found.filter(inList(k)).filter(fn).length}</em></button>`).join(''));
  const qEl = $('#fb-q');
  if (qEl.value !== fb.q && document.activeElement !== qEl) qEl.value = fb.q;
  if (!all.length) { paint(el, emptyList()); return; }
  const fn = (FILTERS.find(([k]) => k === fb.filter) || FILTERS[0])[2];
  const list = found.filter(inList(fb.filter)).filter(fn)
    .sort(fb.filter === 'scheduled' ? SORT.oldest[1] : (SORT[fb.sort] || SORT.newest)[1]);
  if (!list.length) {
    paint(el, `<div class="blank small-blank"><p>Nothing matches.</p><button class="btn small" type="button" data-fb-filter="all" data-fb-clear>Show all ${all.length}</button></div>`);
    return;
  }
  paint(el, `<ul class="vlist">${list.slice(0, fb.shown).map(rowView).join('')}</ul>
    ${list.length > fb.shown ? `<div class="more"><button id="fb-more" class="btn" type="button">Show ${Math.min(PAGE, list.length - fb.shown)} more</button></div>` : ''}`);
}

function emptyList() {
  if (igOn()) {
    if (!fb.ig?.items) return `<div class="vlist skel-list" aria-label="Loading posts">${'<div class="vrow skel"><span class="vpic"></span><span class="vtext"><i></i><i></i></span></div>'.repeat(3)}</div>`;
    if (fb.ig.error) return `<div class="blank">${icon('warn')}<h3>Couldn’t load the posts</h3><p>${esc(fb.ig.error)}</p></div>`;
    if (!fb.ig.synced_at) {
      return `<div class="blank">${icon('refresh')}<h3>Not synced yet</h3><p>Its Instagram account syncs with the Page: its posts, views, likes and comments. It only reads.</p>
        <button class="btn primary" type="button" data-fb-sync>Sync with Facebook</button></div>`;
    }
    return `<div class="blank">${glyph('instagram')}<h3>No posts on Instagram yet</h3><p>Posts show here after the next sync, once they are out.</p></div>`;
  }
  if (fb.items === null && !fb.error) {
    return `<div class="vlist skel-list" aria-label="Loading videos">${'<div class="vrow skel"><span class="vpic"></span><span class="vtext"><i></i><i></i></span></div>'.repeat(5)}</div>`;
  }
  if (fb.error) return `<div class="blank">${icon('warn')}<h3>Couldn’t load the videos</h3><p>${esc(fb.error)}</p><button id="fb-retry" class="btn" type="button">Try again</button></div>`;
  if (fb.sync?.running) return '<div class="blank"><span class="spin"></span><h3>Reading the Page from Facebook</h3><p>Its reels and videos show here in a moment.</p></div>';
  if (fb.page.status !== 'connected') return `<div class="blank">${icon('lock')}<h3>The sign-in ended</h3><p>Sign in to this Page again in Settings to see its videos.</p><a class="btn" href="${SETTINGS}">Open Settings</a></div>`;
  if (!fb.sync?.synced_at) {
    return `<div class="blank">${icon('refresh')}<h3>Not synced yet</h3><p>Sync to bring in this Page’s reels and videos with their views, likes and comments. It only reads from Facebook.</p>
      <button class="btn primary" type="button" data-fb-sync>Sync with Facebook</button></div>`;
  }
  return `<div class="blank">${glyph('facebook')}<h3>No videos on this Page yet</h3><p>Reels and videos posted on the Page show here after the next sync.</p></div>`;
}

/* ---------- coming up: what is scheduled, by day ---------- */
const DAY_MS = 86400000;
const clockOf = (ms) => new Date(ms).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
function dayOf(ms) {
  const d = new Date(ms);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const n = Math.round((new Date(d).setHours(0, 0, 0, 0) - today) / DAY_MS);
  return [n === 0 ? 'Today' : n === 1 ? 'Tomorrow' : d.toLocaleDateString(undefined, { weekday: 'long' }),
    d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })];
}
function inTime(ms) {
  const m = Math.round((ms - Date.now()) / 60000);
  if (m < 1) return 'any minute';
  if (m < 60) return `in ${m} min`;
  if (m < 180) return `in ${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ''}`;
  if (m < 24 * 60) return `in ${Math.round(m / 60)} h`;
  const d = Math.round(m / 1440);
  return `in ${d} day${d === 1 ? '' : 's'}`;
}

function renderComing() {
  const el = $('#fb-coming');
  if (!el) return;
  if (igOn()) { comingIg(el); return; }
  const list = (fb.items || []).filter((r) => r.state === 'scheduled' && r.publish_at)
    .sort((a, b) => Date.parse(a.publish_at) - Date.parse(b.publish_at));
  el.hidden = !list.length;
  if (!list.length) { paint(el, ''); return; }
  const days = new Map();
  for (const r of list) {
    const key = new Date(Date.parse(r.publish_at)).toDateString();
    if (!days.has(key)) days.set(key, []);
    days.get(key).push(r);
  }
  const shown = fb.comingAll ? [...days.values()] : [...days.values()].slice(0, 2);
  const left = list.length - shown.reduce((n, rs) => n + rs.length, 0);
  const first = Date.parse(list[0].publish_at);
  const last = dayOf(Date.parse(list.at(-1).publish_at));
  const reels = list.every((r) => r.kind === 'reel');
  const change = (r, cls) => `<button type="button" class="${cls}" data-fb-retime="${esc(r.id)}" data-k="fcr-${esc(r.id)}"
    title="Change when it posts" aria-label="Change the time of ${esc(titleOf(r))}">${icon('clock')}<span>Change time</span></button>`;
  paint(el, `
    <div class="card-title fc-head"><span class="fc-ic">${icon('clock')}</span>
      <div><h3 id="fb-coming-h">Coming up</h3>
        <p class="muted small"><b>${plural(list.length, reels ? 'reel' : 'post')}</b> scheduled · next ${esc(inTime(first))} · until ${esc(`${last[0]} ${last[1]}`)}</p></div>
      ${ext(suite(fb.page, 'posts/scheduled_posts'), '<span>Business Suite</span>', 'btn small quiet')}</div>
    ${shown.map((rs) => { const [name, date] = dayOf(Date.parse(rs[0].publish_at)); return `<div class="fc-day">
      <h4><b>${esc(name)}</b><span>${esc(date)}</span><em>${plural(rs.length, reels ? 'reel' : 'post')}</em></h4>
      <ul class="fc-list">${rs.map((r) => { const at = Date.parse(r.publish_at); return `<li class="fc-row">
        <button type="button" class="fc-main" data-fb-video="${esc(r.id)}" data-k="fc-${esc(r.id)}">
          <span class="fc-time"><b>${esc(clockOf(at))}</b><small>${esc(inTime(at))}</small></span>
          <span class="vpic fb-pic fc-pic">${r.thumbnail ? `<img src="${esc(r.thumbnail)}" alt="" loading="lazy" referrerpolicy="no-referrer" data-fb-img>` : icon('img')}
            <span class="fb-kind ${r.kind === 'reel' ? 'is-reel' : ''}">${kindName(r)}</span></span>
          <span class="vtext"><b>${esc(titleOf(r))}</b><small>${[kindName(r), secs(r.duration), r.file?.name && r.file.how !== 'none' ? `File: ${r.file.reel || r.file.name}` : ''].filter(Boolean).map(esc).join(' · ')}</small></span>
        </button>${change(r, 'btn small fc-change')}</li>`; }).join('')}</ul></div>`; }).join('')}
    ${left || (fb.comingAll && days.size > 2) ? `<div class="fc-foot"><button type="button" class="btn small" data-fb-coming data-k="fc-more">${
      left ? `Show all ${list.length} · ${plural(days.size, 'day')}` : 'Show the next two days only'}</button></div>` : ''}
    `);
}

/* A scheduled reel moved to a new time from here (retime.js): as Facebook now has it, without waiting for a sync. */
export function fbMoved(videoId, iso) {
  const v = (fb.items || []).find((x) => x.id === videoId);
  if (v) v.publish_at = iso;
  renderList();
  renderSide();
  loadScheduled();
}

/* Instagram has no scheduling for apps: a reel posted from here at a time waits on this Mac, which sends it half an
   hour before and posts it then (fbpost.js). Those are the only scheduled ones the app knows of. */
function comingIg(el) {
  const list = igScheduled();
  el.hidden = !list.length;
  if (!list.length) { paint(el, ''); return; }
  const days = new Map();
  for (const u of list) {
    const key = new Date(u.publish_at * 1000).toDateString();
    if (!days.has(key)) days.set(key, []);
    days.get(key).push(u);
  }
  const shown = fb.comingAll ? [...days.values()] : [...days.values()].slice(0, 2);
  const left = list.length - shown.reduce((n, us) => n + us.length, 0);
  const last = dayOf(list.at(-1).publish_at * 1000);
  paint(el, `
    <div class="card-title fc-head"><span class="fc-ic">${icon('clock')}</span>
      <div><h3 id="fb-coming-h">Coming up on Instagram</h3>
        <p class="muted small"><b>${plural(list.length, 'reel')}</b> scheduled from this app · next ${esc(inTime(list[0].publish_at * 1000))} · until ${esc(`${last[0]} ${last[1]}`)}</p></div></div>
    ${shown.map((us) => { const [name, date] = dayOf(us[0].publish_at * 1000); return `<div class="fc-day">
      <h4><b>${esc(name)}</b><span>${esc(date)}</span><em>${plural(us.length, 'reel')}</em></h4>
      <ul class="fc-list">${us.map((u) => { const at = u.publish_at * 1000; const sent = u.file_size && u.bytes_sent >= u.file_size; return `<li class="fc-row" data-fp-id="${u.id}">
        <div class="fc-main">
          <span class="fc-time"><b>${esc(clockOf(at))}</b><small>${esc(inTime(at))}</small></span>
          <span class="vpic fb-pic fc-pic">${glyph('instagram')}<span class="fb-kind is-reel">Reel</span></span>
          <span class="vtext"><b title="${esc(u.file_path)}">${esc(u.title)}</b><small>${esc(sent ? 'Sent to Instagram, posted at its time' : 'Waits on this Mac: sent 30 minutes before its time')}</small></span>
        </div><button class="btn small fc-change" data-fp-act="cancel" data-k="fci-${u.id}" type="button">Cancel</button></li>`; }).join('')}</ul></div>`; }).join('')}
    ${left || (fb.comingAll && days.size > 2) ? `<div class="fc-foot"><button type="button" class="btn small" data-fb-coming data-k="fc-more">${
      left ? `Show all ${list.length} · ${plural(days.size, 'day')}` : 'Show the next two days only'}</button></div>` : ''}
    <p class="fc-note muted small">Keep this app running at those times: this Mac posts them. Reels scheduled in Meta Business Suite aren’t listed:
      Meta doesn’t show them to apps, so they appear under On Instagram once they are out.</p>`);
}

function rowView(r) {
  if (r.ig) return igRow(r);
  const g = gainOf(r);
  const bits = [r.state === 'scheduled' && r.publish_at ? `Posts ${when(r.publish_at)}` : ago(r.published_at), secs(r.duration),
    r.likes ? plural(r.likes, 'like') : '', r.comments ? plural(r.comments, 'comment') : ''].filter(Boolean);
  return `<li><button type="button" class="vrow" data-fb-video="${esc(r.id)}" data-k="fv-${esc(r.id)}">
      <span class="vpic fb-pic">${r.thumbnail ? `<img src="${esc(r.thumbnail)}" alt="" loading="lazy" referrerpolicy="no-referrer" data-fb-img>` : icon('img')}
        <span class="fb-kind ${r.kind === 'reel' ? 'is-reel' : ''}">${kindName(r)}</span></span>
      <span class="vtext"><b>${esc(titleOf(r))}</b><small>${bits.map(esc).join(' · ')}</small>${g ? `<span class="vnote fb-up">+${count(g)} views this week</span>` : ''}${fileChip(r)}</span>
      ${pill(r.state)}
      <span class="vviews" title="Views">${r.views == null ? '' : `${icon('eye')}${count(r.views)}<span class="sr"> views</span>`}</span>
      <span class="vgo">${icon('next')}</span>
    </button></li>`;
}

function igRow(r) {
  const g = gainOf(r);
  const bits = [ago(r.published_at), r.likes ? plural(r.likes, 'like') : '', r.comments ? plural(r.comments, 'comment') : ''].filter(Boolean);
  return `<li><a class="vrow" href="${esc(r.url || '#')}" target="_blank" rel="noopener" data-k="fi-${esc(r.id)}" title="Open on Instagram">
      <span class="vpic fb-pic">${r.thumbnail ? `<img src="${esc(r.thumbnail)}" alt="" loading="lazy" referrerpolicy="no-referrer" data-fb-img>` : glyph('instagram')}
        <span class="fb-kind ${r.kind === 'reel' ? 'is-reel' : ''}">${kindName(r)}</span></span>
      <span class="vtext"><b>${esc(titleOf(r))}</b><small>${bits.map(esc).join(' · ')}</small>${g ? `<span class="vnote fb-up">+${count(g)} views this week</span>` : ''}</span>
      ${pill('public')}
      <span class="vviews" title="Views">${r.views == null ? '' : `${icon('eye')}${count(r.views)}<span class="sr"> views</span>`}</span>
      <span class="vgo">${icon('ext')}</span>
    </a></li>`;
}

/* Which file on this Mac the video is (match.py): posted from here, found, or picked by hand. */
const HOW = { upload: 'Posted from this app', match: 'Found by its length and words', hand: 'You picked it' };
function fileChip(r) {
  const f = r.file;
  if (!f || f.how === 'none' || !f.name) return '';
  return `<span class="vnote fb-file" title="${esc(`${HOW[f.how] || ''}: ${f.path || ''}`)}">${icon('file')}${esc(f.reel || f.name)}</span>`;
}

function fileSection(r) {
  const f = r.file;
  const box = fb.files?.id === r.id ? fb.files : null;
  const now = !f ? '<p class="muted small">Not matched to a file on this Mac yet. The next sync looks again, or pick it here.</p>'
    : f.how === 'none' ? '<p class="muted small">You said none of the files on this Mac is this video.</p>'
      : f.gone ? '<p class="muted small">Its file isn’t on this Mac any more (or its folder was taken off Exported Items).</p>'
        : `<p class="fb-file-now">${icon('file')}<span><b>${esc(f.name)}</b>${f.reel ? `<small>Reel: ${esc(f.reel)}</small>` : ''}<small class="muted">${esc(HOW[f.how] || '')}</small></span></p>`;
  const list = !box ? `<button class="btn small" type="button" data-fb-files="${esc(r.id)}">${f && f.how !== 'none' ? 'Change' : 'Find its file'}</button>`
    : box.items === null ? '<p class="muted small"><span class="spin"></span> Looking for files about as long…</p>'
      : `<div class="fb-cands" role="group" aria-label="Files about as long as this video">${box.items.length ? box.items.map((c) => `<button type="button" class="fb-cand ${f?.checksum === c.checksum ? 'on' : ''}" data-fb-link="${esc(c.checksum)}">
          <b>${esc(c.name)}</b><small>${[c.reel ? `Reel: ${c.reel}` : '', secs(c.duration), c.gap ? `${c.gap}s off` : 'same length', c.words ? plural(c.words, 'word') + ' in common' : ''].filter(Boolean).map(esc).join(' · ')}</small></button>`).join('')
        : '<p class="muted small">No file on this Mac is about as long. Add its folder in Exported Items.</p>'}
        <button type="button" class="btn small ghost" data-fb-link="">None of these</button></div>`;
  return `<section><h3>On this Mac</h3>${now}${list}</section>`;
}

async function findFiles(id) {
  fb.files = { id, items: null };
  renderSide();
  try {
    const d = await api(`/facebook/accounts/${fb.page.id}/videos/${encodeURIComponent(id)}/files`);
    if (fb.files?.id === id) fb.files.items = d.items;
  } catch (err) { toast(err.message, true); fb.files = null; }
  renderSide();
}

async function linkFile(checksum) {
  const id = fb.files?.id;
  if (!id) return;
  try {
    const d = await send(`/facebook/accounts/${fb.page.id}/videos/${encodeURIComponent(id)}/file`, 'PUT', { checksum: checksum || null });
    const r = (fb.items || []).find((x) => x.id === id);
    if (r) r.file = d.file;
    fb.files = null;
    toast(checksum ? 'Saved: this video is that file' : 'Saved: none of these files');
    renderList();
    renderSide();
  } catch (err) { toast(err.message, true); }
}

sideKind('fb-video', (id) => {
  const r = (fb.items || []).find((x) => x.id === id);
  if (!r) return null;
  const fact = (k, v) => (v ? `<div><dt>${k}</dt><dd>${v}</dd></div>` : '');
  const g = gainOf(r);
  retimeFor(id, fb.page);
  const help = r.state === 'rejected' ? `<p class="callout bad">${icon('warn')}<span>${esc(r.problem || STATE.rejected[3])}</span></p>` : '';
  return { title: titleOf(r), body: `
    <div class="side-pic">${r.thumbnail ? `<img src="${esc(r.thumbnail)}" alt="" referrerpolicy="no-referrer" data-fb-img>` : icon('img')}</div>
    <div class="side-acts">${ext(r.url, r.kind === 'reel' ? 'Watch the reel' : 'Watch', 'btn')}${ext(r.studio_url, r.state === 'scheduled' ? 'Edit in Business Suite' : 'Business Suite', 'btn')}${retimeButton(r)}</div>
    ${help}
    <dl class="nums">
      <div><dt>Views</dt><dd>${count(r.views)}</dd></div><div><dt>Likes</dt><dd>${count(r.likes)}</dd></div>
      <div><dt>Comments</dt><dd>${count(r.comments)}</dd></div><div><dt>Length</dt><dd>${secs(r.duration) || '—'}</dd></div></dl>
    ${g != null ? `<p class="ok-line fb-week">${icon('eye')} <b>+${count(g)}</b> views in the last ${fb.stats.window} days</p>` : ''}
    <section><h3>On Facebook</h3><dl class="facts">
      ${fact('Type', kindName(r))}
      ${fact('State', `${pill(r.state)}<small>${STATE[r.state]?.[3] || ''}</small>`)}
      ${fact('Posts', r.state === 'scheduled' && r.publish_at ? esc(when(r.publish_at)) : '')}
      ${fact(r.state === 'public' ? 'Posted' : 'Added', r.published_at ? esc(when(r.published_at)) : '')}
      ${fact('Checked', ago(r.synced_at))}
    </dl></section>
    ${retimeSection(r, fb.page)}
    ${fileSection(r)}
    ${r.description ? `<section><h3>Text</h3><p class="fb-text">${esc(r.description)}</p></section>` : ''}` };
});

/* ---------- performance ---------- */
/* The Page's numbers, or (switch above) those of the Instagram account linked to it: the same tiles, chart and lists,
   from its own sync (it syncs with the Page) and the numbers kept a day. */
function renderGrowth() {
  const el = $('#fb-growth');
  if (!el) return;
  const ig = fb.page?.instagram;
  const onIg = igOn();
  if (onIg && fb.ig?.id !== ig.id) loadIg(ig);
  const src = onIg ? { items: fb.ig?.items, stats: fb.ig?.stats, acct: { ...ig, ...(fb.ig?.acct || {}) }, synced: fb.ig?.synced_at }
    : { items: fb.items, stats: fb.stats, acct: fb.page, synced: fb.sync?.synced_at };
  const pick = srcPick();
  if (onIg && !src.items) {
    paint(el, `${pick}<div class="card blank">${icon('clock')}<h3>Loading Instagram…</h3></div>`);
    return;
  }
  const items = (src.items || []).filter((r) => r.state !== 'removed');
  if (!items.length && !src.stats?.days?.length) {
    paint(el, `${pick}<div class="card blank">${icon('spark')}<h3>Nothing to measure yet</h3><p>${onIg
      ? (fb.ig?.error ? esc(fb.ig.error) : src.synced ? 'This Instagram account has no posts yet.' : 'Sync the Page first: its Instagram account syncs with it.')
      : src.synced ? 'This Page has no videos yet.' : 'Sync the Page first: its numbers are kept from then on, one point a day.'}</p></div>`);
    return;
  }
  const st = src.stats;
  const days = st?.days || [];
  const first = days[0];
  const reels = items.filter((r) => r.kind === 'reel');
  const posted = items.filter((r) => r.state === 'public');
  const sum = (list, k) => list.reduce((n, r) => n + (r[k] || 0), 0);
  const gained = Object.values(st?.gained || {}).reduce((n, v) => n + v, 0);
  const avg = (list) => (list.length ? Math.round(sum(list, 'views') / list.length) : null);
  const delta = (now, then, label) => (then == null || now == null || days.length < 2 ? ''
    : `<small class="${now >= then ? 'up' : 'down'}">${now >= then ? '▲' : '▼'} ${count(Math.abs(now - then))} ${label}</small>`);
  const since = first ? new Date(`${first.day}T12:00`).toLocaleDateString(undefined, { day: 'numeric', month: 'short' }) : '';
  const tile = (label, value, more) => `<div class="fb-tile"><span>${label}</span><b>${value}</b>${more || ''}</div>`;
  const week = st?.window || 7;
  const noViews = onIg && src.acct.views !== true; // the sign-in has no instagram_manage_insights (yet)
  const top = topList(posted, week, st, onIg);
  paint(el, `${pick}
    ${noViews ? `<p class="callout">${icon('eye')}<span>Instagram views need Meta’s <code>instagram_manage_insights</code> permission:
      add it to your Meta app, then press <b>Sign in again</b> in Settings → Instagram. Followers, likes and comments are here meanwhile.</span></p>` : ''}
    <div class="fb-tiles">
      ${tile('Followers', count(src.acct.followers), delta(src.acct.followers, first?.followers, `since ${since}`))}
      ${tile(`Views in ${week} days`, st && !noViews ? count(gained) : '—', `<small>${noViews ? 'needs Meta’s insights permission' : st?.measured ? `on all ${onIg ? 'posts' : 'videos'}` : 'counted from the first sync'}</small>`)}
      ${tile('Average views a reel', noViews ? '—' : count(avg(reels.filter((r) => r.state === 'public'))), `<small>${plural(reels.length, 'reel')}</small>`)}
      ${tile('Likes and comments', count(sum(posted, 'likes') + sum(posted, 'comments')), `<small>${count(posted.length ? Math.round((sum(posted, 'likes') + sum(posted, 'comments')) / posted.length) : null)} a post</small>`)}
    </div>
    <section class="card fb-chart-card">
      <div class="card-title"><h3>${fb.metric === 'followers' ? 'Followers' : `Views on ${onIg ? 'posts' : 'videos'}`} over time</h3>
        <div class="chips" role="group" aria-label="Show">
          <button type="button" class="chip-btn" data-fb-metric="followers" aria-pressed="${fb.metric === 'followers'}" data-k="fm-f">Followers</button>
          <button type="button" class="chip-btn" data-fb-metric="views" aria-pressed="${fb.metric === 'views'}" data-k="fm-v">Views</button></div></div>
      ${chart(days, fb.metric)}
    </section>
    <section class="card fb-top">
      <div class="card-title"><h3>${top.weekly ? `Most watched in the last ${week} days` : 'Most watched'}</h3><span class="muted small">${top.weekly ? 'views gained' : 'all-time views'}</span></div>
      ${top.html}
    </section>
    <section class="card fb-split">
      <div class="card-title"><h3>${onIg ? 'Reels and posts' : 'Reels and videos'}</h3></div>
      ${split(posted, onIg)}
    </section>`);
}

async function loadIg(ig) {
  fb.ig = { id: ig.id, items: null, stats: null };
  try {
    const [lib, stats] = await Promise.all([api(`/instagram/accounts/${ig.id}/library`), api(`/accounts/${ig.id}/stats`).catch(() => null)]);
    if (fb.ig?.id === ig.id) Object.assign(fb.ig, { items: lib.items.map((v) => ({ ...v, ig: true })), stats, synced_at: lib.synced_at });
  } catch (err) {
    if (fb.ig?.id === ig.id) Object.assign(fb.ig, { items: [], error: err.message });
  }
  if (fb.ig?.id === ig.id) { renderList(); renderGrowth(); }
}

/* One line, one measure, one axis: followers or views a day. A point a day is kept at each sync, so it fills in. */
function chart(days, metric) {
  const pts = days.filter((d) => d[metric] != null).map((d) => ({ day: d.day, v: d[metric] }));
  const name = metric === 'followers' ? 'followers' : 'views';
  if (pts.length < 2) {
    return `<p class="fb-chart-note">${icon('clock')}<span>${pts.length ? `<b>${count(pts[0].v)}</b> ${name} today. ` : ''}
      The app keeps one point a day, each time the Page syncs (it syncs by itself when you open it after ${STALE / 3600} hours).
      The line draws once there are two days.</span></p>`;
  }
  const W = 640, H = 200, L = 46, R = 58, T = 14, B = 26;
  let lo = Math.min(...pts.map((p) => p.v)), hi = Math.max(...pts.map((p) => p.v));
  if (lo === hi) { lo = Math.max(0, lo - 1); hi += 1; }
  const step = nice((hi - lo) / 3);
  lo = Math.floor(lo / step) * step;
  hi = Math.ceil(hi / step) * step;
  const t0 = Date.parse(pts[0].day), t1 = Date.parse(pts.at(-1).day);
  const x = (d) => L + ((Date.parse(d) - t0) / (t1 - t0 || 1)) * (W - L - R);
  const y = (v) => T + (1 - (v - lo) / (hi - lo || 1)) * (H - T - B);
  const line = pts.map((p, i) => `${i ? 'L' : 'M'}${x(p.day).toFixed(1)},${y(p.v).toFixed(1)}`).join('');
  const ticks = [];
  for (let v = lo; v <= hi + step / 2; v += step) ticks.push(v);
  const short = (d) => new Date(`${d}T12:00`).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
  const last = pts.at(-1);
  return `<div class="fb-chart" data-fb-chart='${esc(JSON.stringify(pts.map((p) => [p.day, p.v, x(p.day), y(p.v)])))}' data-name="${name}">
    <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(`${name} from ${short(pts[0].day)} (${count(pts[0].v)}) to ${short(last.day)} (${count(last.v)})`)}">
      ${ticks.map((v) => `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text class="tick" x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${axis(v)}</text>`).join('')}
      <path class="area" d="${line}L${x(last.day)},${H - B}L${L},${H - B}Z"/>
      <path class="line" d="${line}"/>
      <circle class="end" cx="${x(last.day)}" cy="${y(last.v)}" r="4.5"/>
      <text class="endv" x="${x(last.day) + 9}" y="${y(last.v) + 4}">${count(last.v)}</text>
      <text class="tick" x="${L}" y="${H - 6}">${short(pts[0].day)}</text>
      <text class="tick" x="${W - R}" y="${H - 6}" text-anchor="end">${short(last.day)}</text>
      <line class="cross" x1="0" x2="0" y1="${T}" y2="${H - B}" hidden/>
      <circle class="hov" r="4.5" hidden/>
    </svg>
    <div class="fb-tip" hidden></div>
    <details class="fb-table"><summary>Show as a table</summary><table><thead><tr><th>Day</th><th>${name[0].toUpperCase() + name.slice(1)}</th></tr></thead>
      <tbody>${pts.slice().reverse().map((p) => `<tr><td>${esc(short(p.day))}</td><td>${count(p.v)}</td></tr>`).join('')}</tbody></table></details>
  </div>`;
}
function nice(n) {
  const p = 10 ** Math.floor(Math.log10(Math.max(n, 1)));
  return [1, 2, 5, 10].map((m) => m * p).find((s) => s >= n) || p * 10;
}
// full numbers under 10k, so close ticks (1,180 · 1,200 · 1,220) don't all read "1.2k"
const axis = (v) => new Intl.NumberFormat(undefined, v >= 10000 ? { notation: 'compact' } : {}).format(v);

/* Bars from one baseline: the five videos that gained most views lately, or (no week measured yet) the most viewed. */
function topList(posted, week, st, ig) {
  const gain = (r) => st?.gained?.[r.id] ?? null;
  const weekly = Boolean(st?.measured) && posted.some((r) => gain(r) > 0);
  const val = (r) => (weekly ? gain(r) || 0 : r.views || 0);
  const list = posted.filter((r) => val(r) > 0).sort((a, b) => val(b) - val(a)).slice(0, 5);
  if (!list.length) return { weekly, html: `<p class="muted">No views yet${weekly ? ` in the last ${week} days` : ''}.</p>` };
  const max = val(list[0]);
  // a Page's video opens its panel here; an Instagram post opens on Instagram
  const open = (r) => (ig ? `<a href="${esc(r.url || '#')}" target="_blank" rel="noopener" title="${esc(titleOf(r))} (opens Instagram)">`
    : `<button type="button" data-fb-video="${esc(r.id)}" data-k="ft-${esc(r.id)}" title="${esc(titleOf(r))}">`);
  return { weekly, html: `<ol class="fb-bars">${list.map((r) => `<li>${open(r)}
      <span class="fb-bar-name"><span class="fb-kind ${r.kind === 'reel' ? 'is-reel' : ''}">${kindName(r)}</span>${esc(titleOf(r))}</span>
      <span class="fb-bar-track"><span class="fb-bar" style="width:${Math.max(2, (val(r) / max) * 100).toFixed(1)}%"></span></span>
      <span class="fb-bar-v">${count(val(r))}</span>${ig ? '</a>' : '</button>'}</li>`).join('')}</ol>` };
}

function split(posted, ig) {
  const part = (list, name) => {
    const n = list.length;
    const views = list.reduce((s, r) => s + (r.views || 0), 0);
    return `<div><dt>${name}</dt><dd><b>${count(n)}</b> posted · <b>${count(n ? Math.round(views / n) : null)}</b> views each on average</dd></div>`;
  };
  return `<dl class="facts">${part(posted.filter((r) => r.kind === 'reel'), 'Reels')}${part(posted.filter((r) => r.kind !== 'reel'), ig ? 'Posts and videos' : 'Videos')}</dl>`;
}

function hover(e) {
  const box = e.target.closest('.fb-chart');
  if (!box) return;
  const svgEl = $('svg', box);
  const pts = JSON.parse(box.dataset.fbChart);
  const rect = svgEl.getBoundingClientRect();
  const vx = ((e.clientX - rect.left) / rect.width) * svgEl.viewBox.baseVal.width;
  const p = pts.reduce((a, b) => (Math.abs(b[2] - vx) < Math.abs(a[2] - vx) ? b : a));
  const cross = $('.cross', svgEl), dot = $('.hov', svgEl), tip = $('.fb-tip', box);
  cross.setAttribute('x1', p[2]); cross.setAttribute('x2', p[2]); cross.removeAttribute('hidden');
  dot.setAttribute('cx', p[2]); dot.setAttribute('cy', p[3]); dot.removeAttribute('hidden');
  tip.replaceChildren();
  const b = document.createElement('b'); b.textContent = count(p[1]);
  const s = document.createElement('span'); s.textContent = ` ${box.dataset.name} · ${new Date(`${p[0]}T12:00`).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' })}`;
  tip.append(b, s);
  tip.hidden = false;
  const k = rect.width / svgEl.viewBox.baseVal.width;
  tip.style.left = `${Math.min(rect.width - tip.offsetWidth, Math.max(0, p[2] * k - tip.offsetWidth / 2))}px`;
  tip.style.top = `${Math.max(0, p[3] * k - tip.offsetHeight - 12)}px`;
}
function unhover(e) {
  const box = e.target.closest('.fb-chart');
  if (!box || box.contains(e.relatedTarget)) return;
  box.querySelectorAll('.cross, .hov, .fb-tip').forEach((n) => n.setAttribute('hidden', ''));
}

/* ---------- sync ---------- */
const STAGE = { waiting: 'Waiting for its turn', channel: 'Reading the Page', list: 'Finding its reels', videos: 'Reading its videos', scheduled: 'Reading what’s scheduled', saving: 'Saving' };

function syncLine() {
  const s = fb.sync;
  if (!s) return '<span class="sync-text muted">Checking the last sync…</span>';
  if (s.running) {
    const { stage, done } = s.running;
    const pct = { waiting: 2, channel: 10, list: 25, videos: 45 + Math.min(40, (done || 0) / 10), scheduled: 90, saving: 97 }[stage] || 5;
    return `<span class="sync-text"><b>${STAGE[stage] || 'Syncing'}…</b>${done && stage === 'videos' ? ` <span class="muted tnum">${done} so far</span>` : ''}</span>
      <span class="bar" role="progressbar" aria-label="Sync with Facebook" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(pct)}"><span style="width:${pct}%"></span></span>`;
  }
  if (fb.page.status !== 'connected') return `<span class="sync-text muted">${s.synced_at ? `Last synced ${ago(s.synced_at)}` : 'Not synced yet'}</span>`;
  const last = s.history[0];
  if (last?.error) return `<button type="button" class="sync-text bad" data-k="fb-sync-open" data-side="fb-sync">${icon('warn')}<span>Last sync failed: ${esc(last.error)}</span></button>`;
  if (!s.synced_at) return '<span class="sync-text muted">Not synced yet</span>';
  const n = last.result.changes?.length || 0;
  const said = last.result.first ? `first sync, ${plural(last.result.videos, 'video')} found` : n ? plural(n, 'change') : 'nothing changed';
  return `<button type="button" class="sync-text" data-k="fb-sync-open" data-side="fb-sync"><i class="dot ok"></i><span>Synced ${ago(s.synced_at)} · ${said}</span>${icon('next')}</button>`;
}

const changeText = (c) => ({
  new: `New on Facebook${c.to ? `, ${stateName(c.to).toLowerCase()}` : ''}`,
  removed: 'Removed from Facebook',
  state: `${stateName(c.from)} → <b>${stateName(c.to)}</b>`,
  title: `Text changed from “${esc(c.from)}”`,
  schedule: `Now posts ${c.to ? esc(when(c.to)) : ''}`,
})[c.kind] || '';

function result(s) {
  if (s.error) return `<p class="callout bad">${icon('warn')}<span>${esc(s.error)} Nothing was changed here.</span></p>`;
  const r = s.result;
  const sums = [r.first ? `First sync: ${plural(r.videos, 'video')} found` : `${plural(r.videos, 'video')} checked`,
    r.reels != null ? `${plural(r.reels, 'reel')} among them` : '',
    r.views_gained ? `${count(r.views_gained)} more views` : '',
    r.followers ? `${r.followers > 0 ? '+' : '−'}${plural(Math.abs(r.followers), 'follower')}` : ''].filter(Boolean);
  const known = new Set((fb.items || []).map((x) => x.id));
  return `<p class="muted">${sums.join(' · ')}</p>
    ${r.changes.length ? `<ul class="changes">${r.changes.slice(0, 100).map((c) => {
    const inner = `<span class="vtext"><b>${esc(c.title || 'Untitled')}</b><small>${changeText(c)}</small></span>`;
    return `<li>${known.has(c.video_id) ? `<button type="button" data-fb-video="${esc(c.video_id)}">${inner}${icon('next')}</button>` : `<div>${inner}</div>`}</li>`;
  }).join('')}</ul>` : '<p>Nothing changed since the sync before.</p>'}`;
}

/* The Page's Instagram account is synced with it (right after it): its posts, for the Time Sheet. */
function igSync() {
  const ig = fb.sync?.account?.instagram || fb.page?.instagram;
  if (!ig) return '';
  const views = ig.views === true ? ''
    : `<p class="callout">${icon('eye')}<span>Views need Meta’s <code>instagram_manage_insights</code> permission: add it to your Meta app,
      then press <b>Allow Instagram</b> in Settings and keep every permission on.${typeof ig.views === 'string' ? ` <small class="muted">Meta said: ${esc(ig.views)}</small>` : ''}</span></p>`;
  return `<section class="side-note"><h3>Instagram</h3>
    <p class="muted small">${esc(ig.handle || ig.title || 'Its Instagram account')} is synced with this Page: each post with its time, caption,
      views, likes and comments, read through the Page. Nothing on Instagram changes.</p>
    <p class="small">${ig.synced_at ? `Synced ${ago(ig.synced_at)} · ${plural(ig.video_count || 0, 'post')}${ig.views === true ? ' · with views' : ''}` : 'Not synced yet: it is, with the Page’s next sync.'}</p>
    ${ig.synced_at ? views : ''}</section>`;
}

sideKind('fb-sync', () => {
  const s = fb.sync;
  if (!s || !fb.page) return null;
  const [last, ...earlier] = s.history;
  const busy = Boolean(s.running);
  const live = fb.pages.filter((a) => a.status === 'connected').length;
  return { title: 'Sync with Facebook', body: `
    <div class="side-acts">
      <button type="button" class="btn primary" data-fb-sync data-k="fb-side-sync" ${busy || fb.page.status !== 'connected' ? 'disabled' : ''}>${busy ? '<span class="spin"></span> Syncing…' : `${icon('refresh')} Sync this Page`}</button>
      ${live > 1 ? `<button id="fb-sync-all" type="button" class="btn" data-k="fb-side-all" ${busy ? 'disabled' : ''}>Sync all ${live} Pages</button>` : ''}
    </div>
    ${last ? `<section><h3>Last sync · ${ago(last.finished_at)}</h3>${result(last)}</section>` : ''}
    ${earlier.length ? `<section><h3>Earlier</h3>${earlier.map((e) => `<details class="earlier"><summary>${esc(when(e.finished_at * 1000))}
        <small class="${e.error ? 'bad' : 'muted'}">${e.error ? 'failed' : e.result.first ? 'first sync' : plural(e.result.changes.length, 'change')}</small></summary>${result(e)}</details>`).join('')}</section>` : ''}
    <section class="muted small side-note">
      <p>Sync reads the Page’s name, picture and followers, and each reel and video with its state, views, likes and comments. It never changes or deletes
        anything on Facebook. A Page also syncs by itself when you open it after ${STALE / 3600} hours, and keeps one set of numbers a day for Performance.</p>
      ${last?.calls ? `<p>The last sync made ${plural(last.calls, 'request')} to Facebook.</p>` : ''}
    </section>
    ${igSync()}` };
});

sideKind('fb-page', () => {
  const a = fb.page;
  if (!a) return null;
  const off = a.status !== 'connected';
  const fact = (k, v) => (v ? `<div><dt>${k}</dt><dd>${v}</dd></div>` : '');
  return { title: 'Page settings', body: `
    <div class="find-head">${pic(a, 'find-pic')}
      <div class="grow"><h3>${esc(a.title || 'Facebook Page')}</h3><p class="muted">${esc(a.handle || a.account_id)}${a.category ? ` · ${esc(a.category)}` : ''}</p></div></div>
    <section><h3>Sign-in</h3>
      ${off ? `<p class="callout bad">${icon('warn')}<span>${esc(a.status_note || 'Facebook ended this Page’s sign-in.')}</span></p>`
    : `<p class="ok-line">${icon('check')} Stays signed in: a Page’s login has no end date</p>`}
      <dl class="facts">${fact('Signed in as', esc(a.email || ''))}${fact('Connected', esc(when(a.connected_at * 1000)))}${fact('Page ID', esc(a.account_id))}</dl>
      <div class="side-acts"><a class="btn ${off ? 'primary' : ''}" href="${SETTINGS}">${off ? 'Sign in again' : 'Manage in Settings'}</a></div></section>
    <section><h3>Main Page</h3>
      ${a.main ? `<p class="ok-line">${icon('check')} This is your main Page: it is listed and opened first.</p>
        <div class="side-acts"><button type="button" class="btn small" data-fb-main="" data-k="fb-unmain">Stop being main</button></div>`
    : `<p class="muted">The main Page is listed first and opens first when you come to Facebook here.${fb.pages.some((x) => x.main) ? ` Now: <b>${esc(fb.pages.find((x) => x.main).title)}</b>.` : ''}</p>
        <div class="side-acts"><button type="button" class="btn small primary" data-fb-main="${a.id}" data-k="fb-main">Make main</button></div>`}</section>
    <section><h3>On Facebook</h3><div class="side-acts">${ext(a.url, 'Open the Page', 'btn')}${ext(suite(a), 'Business Suite', 'btn')}${ext(suite(a, 'insights/'), 'Insights', 'btn')}</div></section>
    <section><h3>Posting</h3><p class="muted">Reels go up public on the Page, now, at a time (15 minutes to 29 days ahead) or as a draft.
      Facebook takes reels of 3 to 90 seconds from apps, and up to 30 a day per Page.</p>
      <button class="btn small primary" type="button" data-fb-post ${a.status === 'connected' ? '' : 'disabled'}>${icon('up')} Post a reel or video</button></section>` };
});

async function startSync(quiet = false) {
  const a = fb.page;
  if (!a || a.status !== 'connected' || fb.sync?.running) return;
  try {
    const d = await send(`/facebook/accounts/${a.id}/sync`, 'POST');
    if (fb.page?.id !== a.id) return;
    fb.sync = { history: [], synced_at: null, ...fb.sync, running: d.running || { stage: 'waiting', done: 0 } };
    redraw();
    follow(a.id, quiet);
  } catch (err) {
    if (!quiet) toast(err.message, true);
  }
}

async function syncAll() {
  try {
    const d = await send('/facebook/sync', 'POST');
    toast(`Syncing ${plural(d.accounts.length, 'Page')}`);
    const id = fb.page.id;
    fb.sync = await api(`/facebook/accounts/${id}/sync`);
    redraw();
    follow(id, false);
  } catch (err) { toast(err.message, true); }
}

/* Watch a running sync until it's done, then show what it found. */
async function follow(id, quiet) {
  clearTimeout(follow.timer);
  if (fb.page?.id !== id) return;
  let s = null;
  try { s = await api(`/facebook/accounts/${id}/sync`); } catch { /* asked again below */ }
  if (fb.page?.id !== id) return;
  if (!s || s.running) {
    if (s) { fb.sync = s; redraw(); }
    follow.timer = setTimeout(() => follow(id, quiet), s ? 700 : 3000);
    return;
  }
  fb.sync = s;
  const last = s.history[0];
  fb.pages = fb.pages.map((x) => (x.id === id ? s.account : x));
  fb.page = s.account;
  if (last && !last.error) await loadItems();
  if (fb.page?.id !== id) return;
  redraw();
  deps.onPages(fb.pages);
  if (!last || (quiet && !last.error && !last.result.changes.length)) return;
  if (last.error) { if (!quiet) toast(last.error, true); return; }
  const n = last.result.changes.length;
  toast(last.result.first ? `Synced: ${plural(last.result.videos, 'video')} found` : n ? `Synced: ${plural(n, 'change')}` : 'Synced: nothing changed');
}

function redraw() {
  if (!$('#fb-hero')) return;
  renderPages();
  renderHero();
  renderList();
  renderGrowth();
  renderSide();
}

async function loadItems() {
  const id = fb.page.id;
  try {
    const [lib, stats] = await Promise.all([api(`/facebook/accounts/${id}/library`), api(`/accounts/${id}/stats`).catch(() => null)]);
    if (fb.page?.id === id) { fb.items = lib.items; fb.stats = stats; fb.error = ''; fb.ig = null; }
  } catch (err) {
    if (fb.page?.id === id) { fb.error = err.message; fb.items = fb.items || []; }
  }
}

async function openPage(page) {
  Object.assign(fb, { items: null, sync: null, stats: null, ig: null, error: '', filter: 'all', q: '', shown: PAGE });
  clearTimeout(follow.timer);
  redraw();
  let s;
  try {
    s = await api(`/facebook/accounts/${page.id}/sync`);
  } catch (err) {
    if (fb.page?.id !== page.id) return;
    Object.assign(fb, { error: err.message, items: [], sync: { running: null, synced_at: null, history: [] } });
    redraw();
    return;
  }
  if (fb.page?.id !== page.id) return;
  fb.sync = s;
  loadUploads();
  loadPosts();
  if (fb.view === 'times') loadPlan(page);
  await loadItems();
  if (fb.page?.id !== page.id) return;
  redraw();
  const now = Date.now() / 1000;
  const tried = s.history[0]?.finished_at || 0;
  if (s.running) follow(page.id, true);
  else if (now - (s.synced_at || 0) > STALE && (now - tried > 1800 || page.signed_in_at > tried)) startSync(Boolean(s.synced_at));
}

async function makeMain(id) {
  try {
    const d = await send('/facebook/main', 'PUT', { account_pk: id });
    fb.pages = d.accounts;
    fb.page = fb.pages.find((x) => x.id === fb.page?.id) || fb.page;
    const now = fb.pages.find((x) => x.main);
    toast(now ? `${now.title || 'This Page'} is the main Page` : 'No main Page: the most followed is listed first');
    redraw();
    deps.onPages(fb.pages);
  } catch (err) { toast(err.message, true); }
}

function selectPage(id) {
  const a = fb.pages.find((x) => x.id === id);
  if (!a || a.id === fb.page?.id) return;
  fb.page = a;
  fb.selected = a.id;
  localStorage.setItem('pfFbPage', String(a.id));
  renderFacebook();
}

/* ---------- events ---------- */
export function bindFacebook(d) {
  deps = { ...deps, ...d };
  // a reel sent: read the Page again a little later, so it shows in the list
  bindPost({ pickFile: (cb) => deps.pickFile(cb), pages: () => fb.pages, page: () => fb.page, igComing: igOn,
    onUploads: () => { if (igOn()) renderComing(); },
    onPost: loadPosts,
    onDone: () => setTimeout(() => { if (fb.page && !fb.sync?.running) startSync(true); }, 4000) });
  bindWrite({ pages: () => fb.pages, page: () => fb.page, hidden: igOn, onSent: () => loadUploads(true) });
  document.addEventListener('click', (e) => {
    const t = e.target.closest('button');
    if (!t) return;
    if (t.dataset.fbPage) selectPage(Number(t.dataset.fbPage));
    else if (t.dataset.fbView) showView(t.dataset.fbView);
    else if (t.dataset.fbMain !== undefined) makeMain(t.dataset.fbMain ? Number(t.dataset.fbMain) : null);
    else if (t.dataset.fbVideo) { fb.files = null; openSide('fb-video', t.dataset.fbVideo); }
    else if (t.dataset.fbRetime) { fb.files = null; openSide('fb-video', t.dataset.fbRetime); openRetime(t.dataset.fbRetime, fb.page); }
    else if (t.dataset.fbComing !== undefined) { fb.comingAll = !fb.comingAll; renderList(); }
    else if (t.dataset.fbPost !== undefined) openPost();
    else if (t.dataset.fbFiles) findFiles(t.dataset.fbFiles);
    else if (t.dataset.fbLink !== undefined) linkFile(t.dataset.fbLink);
    else if (t.dataset.fbFilter) {
      fb.filter = t.dataset.fbFilter;
      if (t.dataset.fbClear !== undefined) fb.q = '';
      fb.shown = PAGE;
      showView('videos');
      renderList();
    } else if (t.dataset.fbMetric) { fb.metric = t.dataset.fbMetric; renderGrowth(); }
    else if (t.dataset.fbSrc) {
      fb.src = t.dataset.fbSrc;
      localStorage.setItem('pfFbSrc', fb.src);
      Object.assign(fb, { filter: 'all', shown: PAGE });
      renderList(); renderGrowth(); renderBusy();
    }
    else if (t.dataset.fbSync !== undefined) startSync();
    else if (t.id === 'fb-sync-all') syncAll();
    else if (t.id === 'fb-more') { fb.shown += PAGE; renderList(); }
    else if (t.id === 'fb-retry') openPage(fb.page);
  });
  document.addEventListener('input', (e) => {
    if (e.target.id === 'fb-q') { fb.q = e.target.value; fb.shown = PAGE; renderList(); }
  });
  document.addEventListener('change', (e) => {
    if (e.target.id === 'fb-sort') { fb.sort = e.target.value; localStorage.setItem('pfFbSort', fb.sort); renderList(); }
  });
  document.addEventListener('keydown', (e) => {
    const q = $('#fb-q');
    if (e.key === '/' && q?.offsetParent && !document.querySelector('dialog[open]') && !e.target.matches('input, textarea, select')) { e.preventDefault(); q.focus(); }
    if (e.key === 'Escape' && e.target === q && q.value) { q.value = ''; fb.q = ''; renderList(); }
    if (e.target.role === 'tab' && e.target.dataset.fbView && ['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) {
      e.preventDefault();
      const at = VIEWS.findIndex(([v]) => v === e.target.dataset.fbView);
      const [v] = VIEWS.at({ ArrowLeft: at - 1, ArrowRight: at + 1, Home: 0, End: -1 }[e.key] % VIEWS.length);
      showView(v);
      $(`#fb-tab-${v}`).focus();
    }
  });
  document.addEventListener('pointermove', hover);
  document.addEventListener('pointerout', unhover);
  // Facebook's picture addresses run out after some days; the next sync brings new ones
  document.addEventListener('error', (e) => {
    if (e.target.matches?.('img[data-fb-img]')) e.target.replaceWith(Object.assign(document.createElement('span'), { className: 'fb-noimg', innerHTML: icon('img') }));
  }, true);
  // "5 min ago" moves on
  setInterval(() => { if (!document.hidden && $('#fb-hero') && !fb.sync?.running) { renderHero(); renderList(); } }, 30000);
}
