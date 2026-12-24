/* Platforms → Facebook → "Post a reel or video" (a vertical video goes up as a reel, a wide one as a video): a panel from the right like YouTube's upload panel. The video on the left (your
   latest reels from the Reel Generator, or any file on this Mac), the caption and when on the right: now, at a time
   (Best times' free slots are one click), or as a draft. The upload queue (app/platforms/worker.py) sends it and Facebook
   publishes it; the reels on their way show in a card above the list, with Cancel and Try again.
   A Page with a linked Instagram account offers "Also post to Instagram": the same reel and caption go there too
   (app/platforms/instagram.py). Instagram can't schedule through its API, so this Mac posts a scheduled one at its time.
   Controls use data-fp-* and fp- names, apart from YouTube's form. */
import { esc } from '../../shared/html.js';
import { $, API, ago, api, bytes, glyph, icon, paint, plural, secs, send, toast, when } from './util.js';
import { upcomingSlots } from './plan.js';

const MIN = 3;
const MAX = 90; // seconds: what Meta takes as a reel through the API
const AHEAD_MIN = 15 * 60 * 1000;
const AHEAD_MAX = 29 * 86400 * 1000; // Meta: within 29 days
const WHEN = [
  ['now', 'Post now', 'Goes on the Page as soon as it’s sent'],
  ['scheduled', 'Schedule', 'Facebook posts it at a time you pick'],
  ['draft', 'Save as draft', 'Kept in Meta Business Suite, not posted'],
];
const BUSY = { queued: ['Waiting', ''], uploading: ['Sending', 'info'], failed: ['Failed', 'bad'], canceled: ['Canceled', ''] };
// a reel that is up, but whose cover isn't yet (or was refused)
const COVER = { waiting: ['Adding cover', 'info'], failed: ['Cover not set', 'bad'] };
const coverOf = (u) => (u.status === 'done' && !u.ig ? COVER[u.thumbnail_status] : null);

const post = {
  page: null, // the Page it goes to
  pages: [],
  reels: null, // Reel Generator exports, null = not read yet
  file: null, // { path, name, size, duration, reel_export_id, project_id, seo, looking }
  caption: '',
  title: '',
  auto: { caption: '', title: '' }, // what the picked video filled in, to replace while unchanged
  cover: true, // send the video's own cover with it
  ai: localStorage.getItem('pfAi') === '1', // made or changed with AI: Facebook and Instagram show their label
  when: 'now',
  at: '', // ISO, for "scheduled"
  slots: null, // { page, items }
  sending: false,
  uploads: [], // this Page's uploads from here
  timer: 0,
  ig: localStorage.getItem('pfFbIg') !== '0', // also post to the Page's Instagram (when it has one)
  igCap: 'same', // same | own: Instagram's caption
  igCaption: '',
  igTime: 'same', // same | now | at: Instagram's time
  igAt: '', // ISO, for "at"
  fbStory: localStorage.getItem('pfFbStory') === '1', // also share to the Page's story
  igStory: localStorage.getItem('pfIgStory') === '1', // also share to the Instagram story
};
// onUploads: the list changed; onPost: a post (fbwrite.js) went up; igComing: the page shows the Instagram reels waiting for their time itself (Coming up)
let deps = { pickFile: () => {}, onDone: () => {}, pages: () => [], page: () => null, onUploads: () => {}, onPost: () => {}, igComing: () => false };

const localInput = (iso) => {
  const d = new Date(iso);
  const z = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${z(d.getMonth() + 1)}-${z(d.getDate())}T${z(d.getHours())}:${z(d.getMinutes())}`;
};
const base = (p) => p.split('/').pop();
/* A wide video (16:9) isn't a reel: it goes up as a Facebook video, of any length, on the Page only. */
const isWide = (f) => Boolean(f?.width && f?.height && f.width > f.height);
const okLength = (f) => !f.duration || isWide(f) || (f.duration >= MIN && f.duration <= MAX + 0.5);
const noun = () => (isWide(post.file) ? 'video' : 'reel');

/* ---------- the panel ---------- */
export async function openPost({ at = '', file = null, page = null } = {}) {
  const d = $('#fb-post');
  if (!d) return;
  post.pages = deps.pages().filter((a) => a.status === 'connected');
  post.page = post.pages.find((a) => a.id === (page ?? deps.page()?.id)) || post.page || post.pages[0] || null;
  if (!post.page) { toast('Connect a Page in Settings first.', true); return; }
  if (at) { post.when = 'scheduled'; post.at = at; }
  if (!post.file) post.ai = localStorage.getItem('pfAi') === '1'; // as answered last
  render();
  if (!d.open) d.showModal();
  if (file) await useFile(file);
  if (post.reels === null) loadReels();
  if (post.when === 'scheduled') loadSlots();
}

function close() {
  const d = $('#fb-post');
  if (d?.open) { read(); d.close(); }
}

const hasDraft = () => Boolean(post.file || post.caption.trim() || post.title.trim());

function render() {
  const el = $('#fp-form');
  if (!el) return;
  el.innerHTML = `
    <header class="dr-head">
      <div class="dr-title">
        <h2 id="fp-title-h">Post a reel or video</h2>
        <label class="to">${post.page?.thumbnail ? `<img class="to-pic" src="${esc(post.page.thumbnail)}" alt="" referrerpolicy="no-referrer">` : `<span class="to-pic mark" data-site="facebook">${glyph('facebook')}</span>`}<span class="sr">Post to</span>
          <select id="fp-page" aria-label="Page to post to">${post.pages.map((a) => `<option value="${a.id}" ${a.id === post.page?.id ? 'selected' : ''}>${esc(a.title || a.handle)}</option>`).join('')}</select>
        </label>
      </div>
      <button id="fp-close" class="icon-btn" type="button" title="Close (Esc). Your draft is kept." aria-label="Close">${icon('x')}</button>
    </header>
    <div class="dr-body">
      <section class="dr-video" aria-labelledby="fp-h-video">
        <h3 id="fp-h-video" class="sec"><span class="num">1</span>Video</h3>
        <div id="fp-video">${videoPane()}</div>
      </section>
      <section class="dr-details" aria-labelledby="fp-h-details">
        <h3 id="fp-h-details" class="sec"><span class="num">2</span>Caption</h3>
        <div id="fp-seo">${seoBits()}</div>
        <label class="field"><span>Caption <span class="opt">Shown with the video. #Hashtags go here.</span><span class="count" id="fp-c-cap"></span></span>
          <textarea id="fp-caption" rows="7" maxlength="10000" placeholder="What is this video about? A first line that makes people stop, then #hashtags.">${esc(post.caption)}</textarea></label>
        <label class="field"><span>Title <span class="opt">Optional: Facebook shows it in some places</span><span class="count" id="fp-c-title"></span></span>
          <input id="fp-title" type="text" maxlength="255" value="${esc(post.title)}" placeholder="Left empty: the caption’s first line" autocomplete="off"></label>
        <div id="fp-ai-row">${aiRow()}</div>

        <h3 class="sec"><span class="num">3</span>When</h3>
        <fieldset class="field"><legend class="sr">When it goes on the Page</legend>
          <div class="opts three">${WHEN.map(([v, n, d]) => `<label class="opt-card"><input type="radio" name="fp-when" value="${v}" ${post.when === v ? 'checked' : ''}>
            <span><b>${n}</b><small>${d}</small></span></label>`).join('')}</div>
        </fieldset>
        <div id="fp-when">${whenPane()}</div>
        <div id="fp-fb-story-row">${storyRow('facebook')}</div>
        <div id="fp-ig">${igPane()}</div>
        <p class="note" id="fp-note">${noteRow()}</p>
      </section>
    </div>
    <footer class="dr-foot">
      <div id="fp-ready" class="ready" aria-live="polite"></div>
      <p id="fp-msg" class="msg" role="alert" hidden></p>
      <div class="dr-acts">
        <button id="fp-clear" class="btn ghost" type="button" ${hasDraft() ? '' : 'hidden'}>Discard draft</button>
        <button id="fp-later" class="btn" type="button">Close</button>
        <button id="fp-go" class="btn primary" type="submit" title="Post (⌘ Return)">${icon('up')} <span id="fp-go-label"></span></button>
      </div>
    </footer>`;
  counts();
}

function videoPane() {
  const f = post.file;
  if (f) {
    const bad = !okLength(f);
    const wide = isWide(f);
    return `<div class="player ${wide ? 'wide' : ''}"><video src="${API}/preview?path=${encodeURIComponent(f.path)}" preload="metadata" playsinline controls data-fp-player></video></div>
      <div class="file-row">${icon('file')}<div class="grow"><b title="${esc(f.path)}">${esc(f.name)}</b>
        <small class="muted">${[f.reel_export_id ? 'From Reel Generator' : '', f.size ? bytes(f.size) : '', f.duration ? secs(f.duration) : ''].filter(Boolean).join(' · ')}</small></div>
        <button id="fp-change" class="btn small" type="button">Change</button></div>
      ${wide ? `<p class="callout">${icon('globe')}<span><b>Wide video:</b> it goes up as a Facebook video, not a reel, so it can be longer than ${MAX} seconds.</span></p>` : ''}
      ${bad ? `<p class="callout bad">${icon('warn')}<span>This vertical video is ${secs(f.duration)} long. Facebook takes reels of ${MIN} to ${MAX} seconds from apps: post it in Meta Business Suite, or pick a shorter one.</span></p>` : ''}
      ${f.looking ? '<p class="seo-note muted">Looking for this video’s reel and its SEO…</p>' : f.facebook ? `<p class="seo-note ok">${icon('check')}<span>Facebook caption from <b>${esc(f.facebook.name)}</b>, next to the video.</span></p>` : f.seoFrom ? `<p class="seo-note ok">${icon('check')}<span>Caption from the SEO of the reel <b>${esc(f.seoFrom)}</b>.</span></p>` : ''}
      ${coverRow(f)}${whereRow(f)}`;
  }
  const reels = (post.reels || []).slice(0, 8);
  return `${post.reels === null ? '<p class="hint">Loading your latest reels…</p>' : reels.length ? `<p class="hint">Your latest reels from the Reel Generator</p>
    <div class="reels">${reels.map((r) => `<button type="button" class="reel" data-fp-reel="${r.id}" ${okLength(r) ? '' : `title="${secs(r.duration)}: longer than Facebook takes from apps"`}>
      <span class="rthumb"><video src="${API}/preview?path=${encodeURIComponent(r.file_path)}#t=1" preload="metadata" muted playsinline tabindex="-1"></video>${r.duration ? `<i>${secs(r.duration)}</i>` : ''}</span>
      <span class="rtext"><b>${esc(r.project_name || r.file_name)}</b><small class="muted">${[bytes(r.size_bytes), ago(r.created_at)].filter(Boolean).join(' · ')}</small></span>
    </button>`).join('')}</div>` : '<p class="hint">Reels you export in the Reel Generator show up here.</p>'}
    <button id="fp-pick" class="pick" type="button">${icon('folder')}<span><b>Choose a video on this Mac</b><small class="muted">A vertical one of ${MIN} to ${MAX} seconds, or a wide one (16:9) of any length</small></span></button>`;
}

function noteRow() {
  return isWide(post.file) ? `${icon('lock')}<span>Videos go up <b>public</b> on the Page.</span>`
    : `${icon('lock')}<span>Reels go up <b>public</b> on the Page; Facebook doesn’t take other audiences for Page reels.
      A Page can get 30 reels a day from apps.</span>`;
}

/* Meta's "AI info" label (reels only: stories can't carry it). */
function aiRow() {
  if (isWide(post.file)) {
    return `<p class="fp-off">${icon('warn')}<span><b>AI label:</b> Facebook lets apps add it to reels only. If this video was made or changed with AI, add the label in Meta Business Suite after it’s up.</span></p>`;
  }
  return `<label class="fp-check"><input type="checkbox" id="fp-ai" ${post.ai ? 'checked' : ''}><span class="fp-box" aria-hidden="true">${icon('check')}</span>
    <span><b>Made or changed with AI</b><small>${igOn() ? 'Facebook and Instagram show' : 'Facebook shows'} viewers an AI label on the reel. Meta asks for this when a realistic video or voice was made or changed with AI.</small></span></label>`;
}

/* The cover that goes with the reel: its Facebook cover from the Reel Generator, or the picture next to the video. */
function coverRow(f) {
  if (f.looking || f.cover === undefined) return '';
  const c = f.cover;
  if (!c) return `<p class="thumb-row muted small">No cover of its own: people see a frame of the video. To send your own, put it next to the video, named like it with -facebook-cover.jpg ${isWide(f) ? '' : '(and -instagram-cover.jpg) '}or -thumbnail.jpg at the end.</p>`;
  return `<div class="thumb-row"><span class="thumb-pic ${c.width > c.height ? 'wide' : 'tall'}"><img src="${esc(c.url)}" alt="Cover"></span>
    <div class="grow"><b>Cover</b>${c.file ? `<small class="muted">${esc(c.file)}</small>` : ''}
      <label class="thumb-send"><input type="checkbox" id="fp-cover" ${post.cover ? 'checked' : ''}> Send it with this ${noun()}</label>
      ${post.cover ? `<small class="muted">${igOn() ? 'Instagram gets it with the reel, Facebook' : 'Added'} right after the video, once Facebook has processed it.</small>` : '<small class="muted">People see a frame of the video.</small>'}</div></div>`;
}

/* Where this reel already is (from the map of where each reel is): so it isn't posted twice by mistake. */
function whereRow(f) {
  const on = (f.where || []).filter((u) => u.status !== 'failed');
  if (!on.length) return '';
  return `<div class="where-row">${icon('map')}<div><b>Already up</b>${on.map((u) => `<span>${glyph(u.platform)} ${esc(u.account || '')} · ${u.status === 'done' ? ago(u.at) : 'on its way'}${u.url ? ` · <a href="${esc(u.url)}" data-ext>Watch</a>` : ''}</span>`).join('')}</div></div>`;
}

function seoBits() {
  const s = post.file?.seo;
  const alts = (s?.descriptions || []).filter((d) => d && d !== post.caption).slice(0, 3);
  if (!alts.length) return '';
  return `<details class="seo-alts"><summary>${plural(alts.length, 'other caption')} from the reel’s SEO</summary>
    ${alts.map((d, i) => `<button type="button" class="alt" data-fp-alt="${i}">${esc(d.slice(0, 220))}${d.length > 220 ? '…' : ''}</button>`).join('')}</details>`;
}

function whenPane() {
  if (post.when !== 'scheduled') return '';
  const items = post.slots?.page === post.page?.id ? post.slots.items : null;
  const free = (items || []).filter((s) => !s.booked && Date.parse(s.at) < Date.now() + AHEAD_MAX).slice(0, 12);
  return `<div class="field when"><span>Posts at <b class="req" aria-hidden="true">*</b> <span class="opt">This Page’s best times, from Best times</span></span>
    ${items === null ? '<p class="muted small">Loading the best times…</p>' : free.length ? `<div class="when-slots" role="group" aria-label="Best times">
      ${free.map((s) => `<button type="button" class="when-slot ${post.at && Date.parse(post.at) === Date.parse(s.at) ? 'on' : ''}" data-fp-when="${esc(s.at)}" title="${esc(s.idea ? `Idea: ${s.idea}` : '')}">
        <small>${esc(s.day)}${s.rank === 1 ? ' · ★ Best' : ''}</small><b>${esc(s.time)}</b><small>${esc(s.group)}</small></button>`).join('')}</div>`
    : '<p class="muted small">No free best time in the next 7 days: pick one below.</p>'}
    <label class="when-any"><span class="muted small">Or any time:</span>
      <input id="fp-at" type="datetime-local" value="${post.at ? localInput(post.at) : ''}" min="${localInput(new Date(Date.now() + AHEAD_MIN).toISOString())}" max="${localInput(new Date(Date.now() + AHEAD_MAX).toISOString())}"></label>
    ${post.at ? `<p class="when-pick">${icon('clock')} Posts <b>${esc(when(post.at))}</b></p>` : ''}
    <p class="muted small">The ${noun()} is sent now and Facebook posts it at this time (15 minutes to 29 days ahead).</p></div>`;
}

/* ---------- stories and Instagram ----------
   Like Meta Business Suite: Instagram takes the Facebook caption and time, or its own; each side can also share the
   video to its story. Instagram and stories can't be scheduled through Meta's API, so this Mac posts those at their
   time (the server holds them in the queue until then). */
const STORY_MAX = 60; // seconds, Facebook and Instagram
const IG_STORY_BYTES = 100 * 1024 * 1024;
const IG_CAP = 2200;
const IG_TAGS = 30;
const igOf = () => post.page?.instagram || null;
const igOn = () => Boolean(post.ig && igOf()?.can_post && !isWide(post.file));
const igText = () => (post.igCap === 'own' ? post.igCaption : post.caption);
const hashtags = (t) => (t.match(/#/g) || []).length;
/* Why a story can't go with this reel ('' when it can). */
function storyWhy(site) {
  const f = post.file;
  if (site === 'facebook' && post.when === 'draft') return 'Not with a draft: stories go up at once.';
  if (f?.duration && f.duration > STORY_MAX + 0.5) return `Stories take up to ${STORY_MAX} seconds; this reel is ${secs(f.duration)}.`;
  if (site === 'instagram' && f?.size > IG_STORY_BYTES) return `Instagram stories take files up to 100 MB; this one is ${bytes(f.size)}.`;
  return '';
}
const fbStory = () => post.fbStory && !isWide(post.file) && !storyWhy('facebook');
const igStory = () => igOn() && post.igStory && !storyWhy('instagram');
/* Instagram's time: null (now), an ISO time, or undefined (still to pick). */
function igAt() {
  if (post.igTime === 'same') return post.when === 'scheduled' ? (post.at || undefined) : post.when === 'now' ? null : undefined;
  if (post.igTime === 'now') return null;
  return post.igAt || undefined;
}

function storyRow(site) {
  if (isWide(post.file)) return '';
  const why = storyWhy(site);
  const on = site === 'facebook' ? fbStory() : igStory();
  const where = site === 'facebook' ? 'the Page’s story' : 'the Instagram story';
  const note = why || (site === 'facebook'
    ? (post.when === 'scheduled' ? 'At the reel’s time, posted from this Mac. Stories show for 24 hours, without the caption.'
      : 'Shows for 24 hours, without the caption.')
    : 'At Instagram’s time. Shows for 24 hours, without the caption.');
  return `<label class="fp-check ${why ? 'off' : ''}"><input type="checkbox" id="fp-${site === 'facebook' ? 'fb' : 'ig'}-story" ${on ? 'checked' : ''} ${why ? 'disabled' : ''}>
    <span class="fp-box" aria-hidden="true">${icon('check')}</span>
    <span><b>Also share to ${where}</b><small>${esc(note)}</small></span></label>`;
}

function igPane() {
  const ig = igOf();
  if (!ig) return '';
  const h = '<h3 class="sec"><span class="num">4</span>Instagram</h3>';
  if (isWide(post.file)) return `${h}<p class="fp-off">${icon('warn')}<span>Wide videos go to Facebook only. Instagram and stories are for vertical ones.</span></p>`;
  const name = esc(ig.handle || ig.title || 'Instagram');
  const pic = ig.thumbnail ? `<img src="${esc(ig.thumbnail)}" alt="" referrerpolicy="no-referrer">` : '';
  if (!ig.can_post) {
    return `${h}<div class="fp-ig off"><div class="fp-ig-head"><span class="fp-ig-mark" data-site="instagram">${pic}${glyph('instagram')}</span>
      <span><b>${name} is linked to this Page</b><small>To post there too, allow Instagram once in
        <a href="/settings#instagram">Settings → Instagram</a>.</small></span></div></div>`;
  }
  const on = igOn();
  const head = `<label class="fp-ig-head">
    <input type="checkbox" id="fp-ig-on" ${on ? 'checked' : ''}>
    <span class="fp-ig-mark" data-site="instagram">${pic}${glyph('instagram')}</span>
    <span><b>Also post to Instagram <em>${name}</em></b><small>${on ? 'As a reel that also shows in the feed.' : 'Off: only Facebook gets this reel.'}</small></span>
    <i class="fp-switch" aria-hidden="true"></i></label>`;
  if (!on) return `${h}<div class="fp-ig">${head}</div>`;
  const seg = (name2, val, opts) => `<div class="seg" role="radiogroup">${opts.map(([v, label, dis]) => `<label><input type="radio" name="${name2}" value="${v}" ${val === v ? 'checked' : ''} ${dis ? 'disabled' : ''}><span>${label}</span></label>`).join('')}</div>`;
  const draft = post.when === 'draft';
  const at = igAt();
  const t = igText();
  const timeNote = post.igTime === 'same'
    ? (draft ? '<p class="fp-warn">Facebook keeps this one as a draft: pick when Instagram gets it.</p>'
      : post.when === 'scheduled' ? `<p class="muted small">${at ? `Posts <b>${esc(when(at))}</b>, from this Mac` : 'At the time you pick for Facebook'}: Instagram can’t schedule from apps, so leave the app running then.</p>`
        : '<p class="muted small">Posts as soon as it’s sent.</p>')
    : post.igTime === 'now' ? '<p class="muted small">Posts as soon as it’s sent.</p>'
      : `<label class="when-any"><span class="muted small">Posts at:</span>
          <input id="fp-ig-at" type="datetime-local" value="${post.igAt ? localInput(post.igAt) : ''}" min="${localInput(new Date(Date.now() + AHEAD_MIN).toISOString())}" max="${localInput(new Date(Date.now() + AHEAD_MAX).toISOString())}"></label>
        ${post.igAt ? `<p class="when-pick">${icon('clock')} Posts <b>${esc(when(post.igAt))}</b>, from this Mac</p>` : ''}
        <p class="muted small">Instagram can’t schedule from apps: this Mac sends it half an hour before and posts it at this time, so leave the app running then.</p>`;
  return `${h}<div class="fp-ig on">${head}
    <div class="fp-ig-body">
      <div class="fp-ig-row"><span class="fp-ig-label">Caption</span>
        ${seg('fp-ig-cap', post.igCap, [['same', 'Same as Facebook'], ['own', 'Its own caption']])}</div>
      ${post.igCap === 'own' ? `<label class="field"><span class="sr">Instagram caption</span>
        <textarea id="fp-ig-caption" rows="5" maxlength="10000" placeholder="The caption for Instagram. #Hashtags go here (up to 30).">${esc(post.igCaption)}</textarea></label>` : ''}
      <p class="fp-ig-count muted small tnum" id="fp-ig-count">${t.length}/${IG_CAP.toLocaleString()} characters · ${hashtags(t)}/${IG_TAGS} hashtags</p>
      <div class="fp-ig-row"><span class="fp-ig-label">When</span>
        ${seg('fp-ig-time', post.igTime, [['same', 'Same as Facebook', draft], ['now', 'Now'], ['at', 'Its own time']])}</div>
      <div id="fp-ig-when">${timeNote}</div>
      ${storyRow('instagram')}
    </div></div>`;
}
function igCount() {
  const c = $('#fp-ig-count');
  if (!c) return;
  const t = igText();
  c.textContent = `${t.length}/${IG_CAP.toLocaleString()} characters · ${hashtags(t)}/${IG_TAGS} hashtags`;
  c.classList.toggle('bad', t.length > IG_CAP || hashtags(t) > IG_TAGS);
}
function igTrouble() {
  if (!igOn()) return [];
  const out = [];
  const t = igText();
  if (post.igCap === 'own' && !t.trim()) out.push('an Instagram caption');
  if (t.length > IG_CAP) out.push(`an Instagram caption of up to ${IG_CAP.toLocaleString()} characters`);
  if (hashtags(t) > IG_TAGS) out.push(`${IG_TAGS} hashtags or fewer for Instagram`);
  if (post.igTime === 'same' && post.when === 'draft') out.push('a time for Instagram');
  if (post.igTime === 'at') {
    const ms = Date.parse(post.igAt);
    if (!ms) out.push('a time for Instagram');
    else if (ms < Date.now() + AHEAD_MIN) out.push('an Instagram time at least 15 minutes ahead');
    else if (ms > Date.now() + AHEAD_MAX) out.push('an Instagram time within 29 days');
  }
  return out;
}
/* What goes where, for the ready line and the button. */
function plan() {
  const fbWhen = post.when === 'draft' ? 'draft' : post.when === 'scheduled' ? (post.at ? when(post.at) : 'later') : 'now';
  const out = [`Facebook ${fbWhen}`];
  if (igOn()) { const a = igAt(); out.push(`Instagram ${a ? when(a) : a === null ? 'now' : '…'}`); }
  const st = (fbStory() ? 1 : 0) + (igStory() ? 1 : 0);
  if (st) out.push(st === 2 ? '2 stories' : fbStory() ? 'Page story' : 'Instagram story');
  return out;
}

async function loadSlots() {
  const page = post.page;
  if (!page || post.slots?.page === page.id) { paint($('#fp-when'), whenPane()); return; }
  paint($('#fp-when'), whenPane());
  let items = [];
  try { items = await upcomingSlots(page); } catch { /* any time is still there */ }
  post.slots = { page: page.id, items };
  paint($('#fp-when'), whenPane());
  counts();
}

function read() {
  if (!$('#fp-caption')) return;
  post.caption = $('#fp-caption').value;
  post.title = $('#fp-title').value;
  if ($('#fp-ig-caption')) post.igCaption = $('#fp-ig-caption').value;
}
/* Repaint the parts that depend on the time and the video: the story rows and Instagram. */
function paintOptions() {
  paint($('#fp-ai-row'), aiRow());
  paint($('#fp-note'), noteRow());
  paint($('#fp-fb-story-row'), storyRow('facebook'));
  paint($('#fp-ig'), igPane());
}

/* What is still missing, and the button's words. */
function missing() {
  const f = post.file;
  const out = [];
  if (!f) out.push('a video');
  else if (f.looking && !f.width) out.push('a moment to read the video');
  else if (!okLength(f)) out.push(`a video of ${MIN} to ${MAX} seconds, or a wide one`);
  if (!post.caption.trim()) out.push('a caption');
  if (post.when === 'scheduled') {
    const t = Date.parse(post.at);
    if (!t) out.push('a time');
    else if (t < Date.now() + AHEAD_MIN) out.push('a time at least 15 minutes ahead');
    else if (t > Date.now() + AHEAD_MAX) out.push('a time within 29 days');
  }
  return [...out, ...igTrouble()];
}

function counts() {
  read();
  const c = $('#fp-c-cap');
  if (!c) return;
  c.textContent = post.caption.length ? `${post.caption.length}` : '';
  $('#fp-c-title').textContent = post.title.length ? `${post.title.length}/255` : '';
  igCount();
  const m = missing();
  const many = igOn() || fbStory();
  paint($('#fp-ready'), m.length ? `<span class="muted">Still needed: ${esc(m.join(', '))}</span>`
    : `<span class="ok-line">${icon('check')} Ready${many ? `: ${esc(plan().join(' · '))}` : post.when === 'scheduled' ? `: posts ${esc(when(post.at))}` : post.when === 'draft' ? ': saved as a draft' : ''}</span>`);
  $('#fp-go-label').textContent = post.sending ? 'Adding…' : igOn() ? (post.when === 'draft' ? 'Save draft and post' : post.when === 'scheduled' ? 'Schedule to both' : 'Post to both')
    : post.when === 'scheduled' ? `Schedule ${noun()}` : post.when === 'draft' ? 'Save draft' : `Post ${noun()}`;
  $('#fp-go').disabled = post.sending || m.length > 0;
  $('#fp-clear').hidden = !hasDraft();
}

/* ---------- choosing the video ---------- */
async function loadReels() {
  try { post.reels = (await api('/reels')).items; } catch { post.reels = []; }
  if (!post.file && $('#fp-video')) paint($('#fp-video'), videoPane());
}

async function useReel(id) {
  const r = (post.reels || []).find((x) => x.id === id);
  if (!r) return;
  await useFile({ path: r.file_path, name: r.file_name, size: r.size_bytes, duration: r.duration, width: r.width, height: r.height, reel_export_id: r.id,
    project_id: r.project_id, seo: r.seo || null, seoFrom: r.seo ? r.project_name : '' });
}

/* A file picked or handed over (Exported Items, a reel): fill the caption with the one written for Facebook
   next to it, else from its reel's SEO. What you typed stays. */
export async function useFile(file) {
  read();
  post.file = { ...file, name: file.name || base(file.path), looking: !file.seo };
  if (file.seo) fill(file.seo);
  paintVideo();
  const [seo, map] = await Promise.all([
    api(`/reel-seo?path=${encodeURIComponent(file.path)}`).catch(() => null),
    api('/map').catch(() => null)]);
  if (post.file?.path !== file.path) return;
  if (seo) {
    if (seo.video) Object.assign(post.file, seo.video);
    post.file.project_id = post.file.project_id || seo.match?.project_id || null;
    if (seo.seo && !file.seo) { post.file.seo = seo.seo; post.file.seoFrom = seo.match?.name || seo.written?.name || ''; }
    post.file.facebook = seo.facebook || null;
    post.file.cover = seo.cover; // undefined: the app wasn't restarted since covers were added
    read();
    if (post.file.seo || seo.facebook) fill(post.file.seo || {}, seo.facebook?.caption);
  }
  const pid = post.file.project_id;
  post.file.where = pid ? (map?.reels.find((r) => r.project_id === pid)?.uploads || []) : [];
  post.file.looking = false;
  paintVideo();
}

function fill(seo, caption = '') {
  const now = { caption: caption || seo.description || seo.title || '', title: seo.title || '' };
  for (const k of ['caption', 'title']) {
    if (!now[k] || (post[k].trim() && post[k] !== post.auto[k])) continue;
    post[k] = now[k];
    post.auto[k] = now[k];
  }
  if ($('#fp-caption')) { $('#fp-caption').value = post.caption; $('#fp-title').value = post.title; }
}

function paintVideo() {
  read();
  paint($('#fp-video'), videoPane());
  paint($('#fp-seo'), seoBits());
  paintOptions();
  counts();
}

/* ---------- sending ---------- */
async function go() {
  read();
  if (missing().length || post.sending) return;
  post.sending = true;
  counts();
  const msg = $('#fp-msg');
  msg.hidden = true;
  try {
    const f = post.file;
    const u = await send(`/facebook/accounts/${post.page.id}/uploads`, 'POST', {
      file_path: f.path, description: post.caption.trim(), title: post.title.trim(), when: post.when,
      publish_at: post.when === 'scheduled' ? new Date(post.at).toISOString() : null,
      reel_export_id: f.reel_export_id || null, project_id: f.project_id || null, cover: Boolean(f.cover && post.cover), ai_label: post.ai && !isWide(f), facebook_story: fbStory(),
      instagram: igOn(), instagram_caption: igOn() && post.igCap === 'own' ? post.igCaption.trim() : null,
      instagram_when: post.igTime === 'at' ? 'scheduled' : post.igTime,
      instagram_publish_at: post.igTime === 'at' && post.igAt ? new Date(post.igAt).toISOString() : null,
      instagram_story: igStory() });
    toast(`Sending “${u.title}”: ${plan().join(' · ')}`);
    // a fresh panel for the next one (it keeps the Page, the "when" and the story choices)
    Object.assign(post, { file: null, caption: '', title: '', at: '', slots: null, sending: false,
      igCap: 'same', igCaption: '', igTime: 'same', igAt: '', cover: true });
    $('#fb-post').close();
    render();
    loadUploads(true);
  } catch (err) {
    post.sending = false;
    counts();
    msg.textContent = err.message;
    msg.hidden = false;
  }
}

/* ---------- the reels on their way ---------- */
export function uploadsCard() {
  return '<div id="fp-busy"></div>';
}

export async function loadUploads(soon = false) {
  clearTimeout(post.timer);
  const page = deps.page();
  if (!page) return;
  try {
    const ig = page.instagram;
    const [d, g] = await Promise.all([api(`/uploads?account_id=${page.id}&limit=50`),
      ig ? api(`/uploads?account_id=${ig.id}&limit=50`) : { items: [] }]);
    if (deps.page()?.id !== page.id) return;
    const was = new Map(post.uploads.map((u) => [u.id, u]));
    post.uploads = [...d.items, ...g.items.map((u) => ({ ...u, ig: true }))].sort((a, b) => b.id - a.id);
    let done = false;
    for (const u of post.uploads) {
      const w = was.get(u.id);
      if (w && w.thumbnail_status !== u.thumbnail_status && !u.ig) {
        if (u.thumbnail_status === 'set') { done = true; toast(`Cover set on “${u.title}”`); }
        if (u.thumbnail_status === 'failed') toast(`Cover not set: ${u.thumbnail_error}`, true);
      }
      if (!w || w.status === u.status) continue;
      if (u.status === 'done' && u.post_as === 'post') {
        toast(u.publish_at ? `“${u.title}” is on Facebook: it posts ${when(u.publish_at * 1000)}` : `Posted “${u.title}”`);
        deps.onPost();
      } else if (u.status === 'done') {
        done = true;
        toast(u.post_as === 'story' ? `Shared “${u.title}” to ${u.ig ? 'the Instagram' : 'the Page’s'} story`
          : u.ig ? `Posted “${u.title}” to Instagram`
          : u.publish_at ? `“${u.title}” is on Facebook: it posts ${when(u.publish_at * 1000)}` : u.privacy === 'draft' ? `“${u.title}” is saved as a draft` : `Posted “${u.title}”`);
      }
      if (u.status === 'failed') toast(u.post_as === 'post' ? u.error : `Not posted${u.ig ? ' to Instagram' : ''}${u.post_as === 'story' ? ' (story)' : ''}: ${u.error}`, true);
    }
    renderBusy();
    if (done) deps.onDone();
  } catch { /* next look */ }
  // (a scheduled Instagram post or story waiting for its time is only looked at now and then)
  const later = (u) => (u.ig || u.post_as === 'story') && u.status === 'queued' && u.publish_at && u.publish_at * 1000 > Date.now() + 60000;
  const busy = post.uploads.some((u) => (u.status === 'queued' && !later(u)) || u.status === 'uploading');
  const waiting = post.uploads.some(later);
  const covers = post.uploads.some((u) => coverOf(u) && u.thumbnail_status === 'waiting');
  if (busy || soon || covers || waiting) post.timer = setTimeout(loadUploads, busy ? 1500 : soon || covers ? 4000 : 30000);
}

export function stopUploads() { clearTimeout(post.timer); post.uploads = []; deps.onUploads(); }

const igWaiting = (u) => u.ig && u.post_as !== 'story' && u.status === 'queued' && u.publish_at && u.publish_at * 1000 > Date.now();
/* The Instagram reels this Mac posts at their time (Instagram has no scheduling for apps), soonest first. */
export const igScheduled = () => post.uploads.filter(igWaiting).sort((a, b) => a.publish_at - b.publish_at);

export function renderBusy() {
  const list = post.uploads.filter((u) => (BUSY[u.status] || coverOf(u)) && !(deps.igComing() && igWaiting(u)));
  paint($('#fp-busy'), !list.length ? '' : `<section class="card busy" aria-labelledby="fp-busy-h"><h3 id="fp-busy-h">${list.some((u) => ['post', 'video'].includes(u.post_as)) ? 'On their way' : 'Reels on their way'}</h3>
    ${list.map((u) => {
    const cover = coverOf(u);
    let [label, tone] = cover || BUSY[u.status];
    const pct = u.file_size ? Math.min(100, Math.round((u.bytes_sent / u.file_size) * 100)) : 0;
    const going = u.status === 'uploading' || u.status === 'queued';
    // Instagram and stories: a scheduled one waits here until its time (Instagram's is sent half an hour before)
    const mac = u.ig || u.post_as === 'story';
    const igWait = mac && u.status === 'queued' && u.publish_at && u.publish_at * 1000 > Date.now();
    const ready = igWait && pct >= 100;
    if (igWait) [label, tone] = ready ? ['Ready', 'info'] : ['Scheduled', 'info'];
    const plan = u.publish_at ? `posts ${esc(when(u.publish_at * 1000))}${mac ? ' from this Mac' : ''}` : u.privacy === 'draft' ? 'as a draft' : 'posts when sent';
    const story = u.post_as === 'story' ? '<span class="fp-tag">Story</span>' : u.post_as === 'post' ? '<span class="fp-tag">Post</span>' : u.post_as === 'video' ? '<span class="fp-tag">Video</span>' : '';
    const words = u.post_as === 'post' && !u.file_size; // nothing to count
    const site = u.ig ? `<span class="fp-site" data-site="instagram" title="Instagram">${glyph('instagram')}</span>`
      : `<span class="fp-site" data-site="facebook" title="Facebook">${glyph('facebook')}</span>`;
    return `<article class="up" data-fp-id="${u.id}">
      <div class="up-text"><b title="${esc(u.file_path)}">${site}${esc(u.title)}${story}</b>
        <small class="muted tnum">${words && u.status !== 'queued' ? (going ? 'Sending' : ago(u.finished_at || u.created_at)) : u.status === 'uploading' ? `${pct}% · ${bytes(u.bytes_sent)} of ${bytes(u.file_size)}`
    : ready ? 'Sent to Instagram, posted at its time' : igWait ? (u.ig ? 'Waits on this Mac: sent 30 minutes before its time' : 'Waits on this Mac until its time')
      : u.status === 'queued' ? (u.bytes_sent ? `Paused at ${pct}%` : 'Starts after the one before it') : `${bytes(u.file_size)} · ${ago(u.finished_at || u.created_at)}`} · ${cover ? (u.publish_at ? plan : `the ${u.post_as === 'video' ? 'video' : 'reel'} is on Facebook`) : plan}</small>
        ${going && !igWait && !words ? `<div class="bar" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100" aria-label="Sending ${esc(u.title)}"><span style="width:${pct}%"></span></div>` : ''}
        ${u.error || (cover && u.thumbnail_error) ? `<p class="up-err">${esc(u.error || u.thumbnail_error)}</p>` : ''}</div>
      <span class="pill ${tone}">${label}</span>
      <div class="up-acts">${going ? `<button class="btn small" data-fp-act="cancel" data-k="fpc-${u.id}" type="button">Cancel</button>`
    : cover && u.thumbnail_status === 'waiting' ? '' : `<button class="btn small" data-fp-act="${cover ? 'cover' : 'retry'}" data-k="fpr-${u.id}" type="button">Try again</button>
        <button class="icon-btn" data-fp-act="remove" data-k="fpx-${u.id}" type="button" title="Remove from this list" aria-label="Remove ${esc(u.title)} from this list">${icon('x')}</button>`}</div>
    </article>`;
  }).join('')}</section>`);
  deps.onUploads();
}

async function act(btn) {
  const id = btn.closest('[data-fp-id]').dataset.fpId;
  try {
    if (btn.dataset.fpAct === 'cancel') await send(`/uploads/${id}/cancel`, 'POST');
    else if (btn.dataset.fpAct === 'retry') await send(`/uploads/${id}/retry`, 'POST');
    else if (btn.dataset.fpAct === 'cover') await send(`/uploads/${id}/thumbnail`, 'POST');
    else { await api(`/uploads/${id}`, { method: 'DELETE' }); toast('Removed from the list'); }
  } catch (err) { toast(err.message, true); }
  loadUploads(true);
}

/* ---------- events ---------- */
export function bindPost(d) {
  deps = { ...deps, ...d };
  const dlg = $('#fb-post');
  dlg.addEventListener('click', (e) => {
    if (e.target === dlg) { close(); return; }
    const t = e.target.closest('button');
    if (!t) return;
    if (t.id === 'fp-close' || t.id === 'fp-later') close();
    else if (t.id === 'fp-clear') { Object.assign(post, { file: null, caption: '', title: '', at: '' }); render(); }
    else if (t.id === 'fp-pick' || t.id === 'fp-change') { read(); deps.pickFile((f) => useFile(f)); }
    else if (t.dataset.fpReel) useReel(Number(t.dataset.fpReel));
    else if (t.dataset.fpWhen) { read(); post.at = t.dataset.fpWhen; paint($('#fp-when'), whenPane()); paintOptions(); counts(); }
    else if (t.dataset.fpAlt !== undefined) {
      const alts = (post.file?.seo?.descriptions || []).filter((x) => x && x !== post.caption);
      const pick = alts[Number(t.dataset.fpAlt)];
      if (pick) { $('#fp-caption').value = pick; counts(); paint($('#fp-seo'), seoBits()); }
    }
  });
  dlg.addEventListener('input', (e) => {
    if (['fp-caption', 'fp-title', 'fp-ig-caption'].includes(e.target.id)) counts();
  });
  dlg.addEventListener('change', (e) => {
    if (e.target.name === 'fp-when') {
      post.when = e.target.value;
      if (post.when === 'scheduled') loadSlots(); else paint($('#fp-when'), '');
      read();
      paintOptions();
      counts();
    } else if (e.target.id === 'fp-cover') {
      post.cover = e.target.checked;
      paint($('#fp-video'), videoPane());
    } else if (e.target.id === 'fp-ai') {
      post.ai = e.target.checked;
      localStorage.setItem('pfAi', post.ai ? '1' : '0');
    } else if (e.target.id === 'fp-ig-on') {
      read();
      post.ig = e.target.checked;
      localStorage.setItem('pfFbIg', post.ig ? '1' : '0');
      paint($('#fp-video'), videoPane());
      paintOptions();
      counts();
    } else if (e.target.id === 'fp-fb-story' || e.target.id === 'fp-ig-story') {
      const fb = e.target.id === 'fp-fb-story';
      post[fb ? 'fbStory' : 'igStory'] = e.target.checked;
      localStorage.setItem(fb ? 'pfFbStory' : 'pfIgStory', e.target.checked ? '1' : '0');
      counts();
    } else if (e.target.name === 'fp-ig-cap') {
      read();
      post.igCap = e.target.value;
      if (post.igCap === 'own' && !post.igCaption.trim()) post.igCaption = post.caption; // start from Facebook's
      paint($('#fp-ig'), igPane());
      if (post.igCap === 'own') $('#fp-ig-caption')?.focus();
      counts();
    } else if (e.target.name === 'fp-ig-time') {
      read();
      post.igTime = e.target.value;
      paint($('#fp-ig'), igPane());
      counts();
    } else if (e.target.id === 'fp-ig-at') {
      read();
      post.igAt = e.target.value ? new Date(e.target.value).toISOString() : '';
      paint($('#fp-ig'), igPane());
      counts();
    } else if (e.target.id === 'fp-at') {
      read();
      post.at = e.target.value ? new Date(e.target.value).toISOString() : '';
      paint($('#fp-when'), whenPane());
      paintOptions();
      counts();
    } else if (e.target.id === 'fp-page') {
      read();
      post.page = post.pages.find((a) => a.id === Number(e.target.value)) || post.page;
      post.slots = null;
      render();
      if (post.when === 'scheduled') loadSlots();
    }
  });
  dlg.addEventListener('loadedmetadata', (e) => {
    if (e.target.matches('[data-fp-player]') && post.file && !(post.file.duration && post.file.width) && e.target.duration) {
      Object.assign(post.file, { duration: e.target.duration, width: e.target.videoWidth, height: e.target.videoHeight });
      paintVideo();
    }
  }, true);
  dlg.addEventListener('submit', (e) => { e.preventDefault(); go(); });
  dlg.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); go(); } });
  dlg.addEventListener('cancel', () => read());
  document.addEventListener('click', (e) => {
    const t = e.target.closest('button[data-fp-act]');
    if (t) act(t);
  });
}
