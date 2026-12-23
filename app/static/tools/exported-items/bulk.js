/* Several videos to several channels: the ticks in the list, the bar that says what is ticked, and the panel that
   uploads them (app/platforms/bulk.py). Every video and channel is one upload in the usual queue. */
import { esc } from '../../shared/html.js';
import { $, api, bytes, glyph, icon, paint, plural, secs, send, toast, when } from '../platforms/util.js';

const CATEGORIES = [['22', 'People & Blogs'], ['27', 'Education'], ['24', 'Entertainment'], ['29', 'Nonprofits & Activism'],
  ['26', 'Howto & Style'], ['25', 'News & Politics'], ['1', 'Film & Animation'], ['10', 'Music'], ['19', 'Travel & Events']];
const WHEN = [
  ['scheduled', 'Schedule', 'Spread over each channel’s best free times'],
  ['now', 'Publish now', 'Public as soon as each one is uploaded'],
  ['private', 'Keep private', 'Private on YouTube, a draft on Facebook'],
];
const LEAD = 15 * 60000; // YouTube and Facebook want a time at least this far ahead
const FB_AHEAD = 29 * 86400000;
const REEL = [3, 90.5]; // seconds: what Facebook takes from an app
const IG_CAP = 2200;
const IG_TAGS = 30;

/* What the page gives: items(), item(checksum), order() (the checksums in the list on screen, in order), channels(),
   channel() (the one the list is filtered by, or 0), planned(checksum) (its time in a series, epoch s), title(checksum),
   isThere(upload), state(upload) (its pill), reload(). */
let deps = null;

const picked = new Set(); // checksums, in the order they were ticked
let last = null; // the last tick, for Shift-click

const form = {
  open: false,
  sending: false,
  videos: [], // { sum, path, name, size, duration, title, description, caption (Facebook’s own, or null), tags, project_id, thumb, note, looking, open }
  to: new Set(), // channel ids
  ig: new Set(), // Pages whose Instagram gets it too
  pages: {}, // Page id -> its Instagram account
  when: 'scheduled',
  perDay: Math.min(Number(localStorage.getItem('pfPerDay')) || 4, 6),
  source: 'plan', // plan: a series' own times where it has them | best
  kids: localStorage.getItem('pfKids'), // null | '0' | '1'
  ai: localStorage.getItem('pfAi') === '1', // made or changed with AI, for every video and channel
  category: localStorage.getItem('pfCategory') || '22',
  thumbs: true,
  off: new Set(), // "checksum:channel" left out by hand
  at: new Map(), // "checksum:channel" -> a time set by hand (ISO)
  times: new Map(), // channel -> { key, items: [ISO] | null }
};
let batch = null; // the last one sent: { results, rows }

const key = (v, c) => `${v.sum}:${c.id}`;
const name = (c) => c.title || c.handle || 'a channel';
const chans = () => deps.channels().filter((c) => c.status === 'connected').sort((a, b) => (b.platform === 'youtube') - (a.platform === 'youtube'));
const chosen = () => chans().filter((c) => form.to.has(c.id));
const hasYt = () => chosen().some((c) => c.platform === 'youtube');
const hasFb = () => chosen().some((c) => c.platform === 'facebook');
const localInput = (iso) => {
  const d = new Date(iso);
  const z = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${z(d.getMonth() + 1)}-${z(d.getDate())}T${z(d.getHours())}:${z(d.getMinutes())}`;
};
// how Best times on Platforms picks them: each day's best, the same ones every day, or your own
const timesMode = () => localStorage.getItem('pfTimesMode') || (localStorage.getItem('pfSameTimes') === '1' ? 'same' : 'day');
const ownTimes = () => (timesMode() === 'mine' ? localStorage.getItem('pfMyTimes') || '' : '');
const face = (c) => `<span class="bface" data-site="${c.platform}">${c.thumbnail ? `<img src="${esc(c.thumbnail)}" alt="" referrerpolicy="no-referrer">` : ''}${glyph(c.platform)}</span>`;

/* ---------- the ticks ---------- */
const canPick = (it) => it && !it.gone;
export const tickBox = (it, label) => (canPick(it)
  ? `<label class="xpick"><input type="checkbox" data-pick="${esc(it.checksum)}" data-k="pk-${esc(it.checksum)}" aria-label="Select ${esc(label)}"><span aria-hidden="true">${icon('check')}</span></label>`
  : '<span class="xpick"></span>');

/* The ticks are set on what is drawn, so ticking one doesn't redraw the list. */
export function renderPicks() {
  for (const sum of picked) if (!canPick(deps.item(sum))) picked.delete(sum);
  for (const box of document.querySelectorAll('[data-pick]')) {
    box.checked = picked.has(box.dataset.pick);
    box.closest('li').classList.toggle('picked', box.checked);
  }
  const order = deps.order().filter((s) => canPick(deps.item(s)));
  const on = order.filter((s) => picked.has(s)).length;
  const head = $('#pick-all');
  head.hidden = !order.length;
  paint(head, `<label class="xpick"><input type="checkbox" id="pick-every" data-k="pick-every"><span aria-hidden="true">${icon('check')}</span><b></b></label>
    <small class="muted">Tick videos to upload several at once. Shift-click ticks everything in between.</small>`);
  const box = $('#pick-every');
  box.checked = Boolean(on) && on === order.length;
  box.indeterminate = on > 0 && on < order.length;
  $('b', head).textContent = on ? `${on} of ${order.length} selected` : `Select all ${order.length}`;

  const n = picked.size;
  const size = [...picked].reduce((s, x) => s + (deps.item(x)?.size || 0), 0);
  const hidden = n - on;
  const bar = $('#pick-bar');
  document.body.classList.toggle('picking', n > 0);
  bar.inert = !n;
  if (n) {
    paint(bar, `<span class="grow"><b>${n} selected</b><small>${bytes(size)}${hidden ? ` · ${hidden} not in this list` : ''}</small></span>
      <button type="button" class="btn" id="pick-clear" data-k="pick-clear">Clear</button>
      <button type="button" class="btn primary" id="pick-go" data-k="pick-go">${icon('up')} Upload<span class="wide"> to channels</span></button>`);
  }
  $('#pick-live').textContent = n ? `${plural(n, 'video')} selected` : '';
}

function tick(sum, on, range) {
  const order = deps.order();
  const [a, b] = [order.indexOf(last), order.indexOf(sum)];
  const sums = range && a >= 0 && b >= 0 ? order.slice(Math.min(a, b), Math.max(a, b) + 1) : [sum];
  for (const s of sums) if (canPick(deps.item(s))) { if (on) picked.add(s); else picked.delete(s); }
  last = sum;
  renderPicks();
}

/* ---------- what goes where ---------- */
const igText = (v) => v.caption?.trim() || v.description.trim() || v.title.trim();
/* One video on one channel: { state: go | off | there | cant, why, at, ig }. at: ISO, '' (still needed) or null. */
function cell(v, c) {
  const it = deps.item(v.sum);
  if (it?.uploads.some((u) => u.account_id === c.id && deps.isThere(u))) return { state: 'there', why: 'Already there' };
  if (c.platform === 'facebook' && v.duration && (v.duration < REEL[0] || v.duration > REEL[1])) return { state: 'cant', why: `Reels are 3 to 90 s; this is ${secs(v.duration)}` };
  if (form.off.has(key(v, c))) return { state: 'off', why: 'Left out' };
  return { state: 'go' };
}
function igCell(v, c) {
  const ig = form.pages[c.id];
  if (!ig?.can_post || !form.ig.has(c.id) || form.when === 'private') return null;
  if (deps.item(v.sum)?.uploads.some((u) => u.account_id === ig.id && deps.isThere(u))) return { ok: false, why: 'Already on Instagram' };
  const t = igText(v);
  if (t.length > IG_CAP) return { ok: false, why: `Caption too long for Instagram (${t.length} of ${IG_CAP})` };
  if ((t.match(/#/g) || []).length > IG_TAGS) return { ok: false, why: `More than ${IG_TAGS} hashtags for Instagram` };
  return { ok: true };
}
const plannedAt = (v) => {
  const at = form.source === 'plan' ? deps.planned(v.sum) : null;
  return at && at * 1000 > Date.now() + LEAD ? new Date(at * 1000).toISOString() : null;
};

/* Every video and channel, with its time: set by hand, from the series, or the channel's next free one. */
function grid() {
  const out = new Map();
  for (const c of chosen()) {
    const cells = form.videos.map((v) => ({ v, c, ...cell(v, c), ig: igCell(v, c) }));
    if (form.when === 'scheduled') {
      const go = cells.filter((x) => x.state === 'go');
      const set = (x) => form.at.get(key(x.v, c)) || plannedAt(x.v);
      const taken = go.map(set).filter(Boolean).map((t) => Date.parse(t));
      const free = (form.times.get(c.id)?.items || []).filter((t) => taken.every((x) => Math.abs(x - Date.parse(t)) > 20 * 60000));
      for (const x of go) x.at = set(x) || free.shift() || '';
    }
    for (const x of cells) out.set(key(x.v, c), x);
  }
  return out;
}
const going = (g) => [...g.values()].filter((x) => x.state === 'go');
const loadingTimes = () => form.when === 'scheduled' && chosen().some((c) => !form.times.get(c.id)?.items);

function badTime(x) {
  if (form.when !== 'scheduled') return '';
  if (!x.at) return form.times.get(x.c.id)?.items ? 'Pick a time' : ''; // still being worked out: not wrong yet
  const ms = Date.parse(x.at);
  if (ms < Date.now() + LEAD) return 'At least 15 minutes ahead';
  if (x.c.platform === 'facebook' && ms > Date.now() + FB_AHEAD) return 'Facebook: within 29 days';
  return '';
}
function badText(v) {
  if (v.looking) return '';
  if (!v.title.trim()) return 'Give it a title';
  if (/[<>]/.test(v.title + v.description) && hasYt()) return 'YouTube doesn’t allow < or > in the text';
  return '';
}

/* The text names one of your channels, and it goes to another one ("Subscribe to @...", on the wrong channel). */
function wrongName(v, cells) {
  const text = `${v.title} ${v.description}`.toLowerCase();
  const named = deps.channels().filter((c) => c.handle?.startsWith('@') && new RegExp(`${c.handle.toLowerCase().replace(/[^@\w]/g, '\\$&')}(?![\\w.-]*\\w)`).test(text));
  if (!named.length) return '';
  const other = cells.filter((x) => x.state === 'go' && x.c.platform === 'youtube' && !named.some((c) => c.id === x.c.id));
  return other.length ? `Its text names ${[...new Set(named.map((c) => c.handle))].join(', ')}, and it also goes to ${other.map((x) => name(x.c)).join(', ')}` : '';
}

/* What is still missing before it can go. */
function missing(g) {
  const out = [];
  if (!form.to.size) out.push('a channel');
  if (form.videos.some((v) => v.looking)) out.push('the titles (reading them)');
  if (hasYt() && form.kids === null) out.push('the “made for kids” answer');
  const go = going(g);
  if (loadingTimes()) out.push('the free times (working them out)');
  else {
    const n = go.filter(badTime).length;
    if (n) out.push(`a time for ${plural(n, 'upload')}`);
  }
  const t = new Set(go.map((x) => x.v).filter(badText)).size;
  if (t) out.push(`a title or text fix on ${plural(t, 'video')}`);
  return out;
}

/* ---------- the panel ---------- */
const radio = (group, v, on, label, small) => `<label class="opt-card"><input type="radio" name="${group}" value="${v}" ${on ? 'checked' : ''}><span><b>${label}</b>${small ? `<small>${small}</small>` : ''}</span></label>`;

function channelsPane() {
  const list = chans();
  if (!list.length) return '<p class="muted">No channel is connected. <a href="/settings">Connect one in Settings</a>.</p>';
  return `<ul class="bchs">${list.map((c) => {
    const there = form.videos.filter((v) => cell(v, c).state === 'there').length;
    const on = form.to.has(c.id);
    const ig = form.pages[c.id];
    return `<li class="${on ? 'on' : ''}"><label class="bch"><input type="checkbox" data-to="${c.id}" data-k="to-${c.id}" ${on ? 'checked' : ''}>
        <span class="fp-box" aria-hidden="true">${icon('check')}</span>${face(c)}
        <span class="grow"><b>${esc(name(c))}</b><small class="muted">${c.platform === 'facebook' ? 'Facebook Page' : esc(c.handle || 'YouTube')}${there ? ` · ${there === form.videos.length ? 'has all of these' : `has ${there} of these`}` : ''}</small></span></label>
      ${on && ig?.can_post ? `<label class="bch bch-ig ${form.when === 'private' ? 'dis' : ''}"><input type="checkbox" data-ig="${c.id}" data-k="ig-${c.id}" ${form.ig.has(c.id) && form.when !== 'private' ? 'checked' : ''} ${form.when === 'private' ? 'disabled' : ''}>
        <span class="fp-box" aria-hidden="true">${icon('check')}</span>${face({ ...ig, platform: 'instagram' })}
        <span class="grow"><b>Instagram too</b><small class="muted">${form.when === 'private' ? 'Instagram has no drafts from apps' : esc(ig.handle || ig.title || '')}</small></span></label>` : ''}</li>`;
  }).join('')}</ul>`;
}

function whenPane() {
  const planned = form.videos.filter((v) => { const at = deps.planned(v.sum); return at && at * 1000 > Date.now() + LEAD; }).length;
  const igNote = form.when === 'scheduled' && chosen().some((c) => form.ig.has(c.id) && form.pages[c.id]?.can_post);
  const yt = form.videos.length * chosen().filter((c) => c.platform === 'youtube').length;
  return `<div class="opts bwhen">${WHEN.map(([v, n, d]) => radio('b-when', v, form.when === v, n, d)).join('')}</div>
    ${form.when !== 'scheduled' ? '' : `<div class="bspread">
      ${planned ? `<div class="seg" role="radiogroup" aria-label="Which times">${[['plan', `Series’ own times (${planned})`], ['best', 'Best free times']].map(([v, n]) => `<label><input type="radio" name="b-source" value="${v}" ${form.source === v ? 'checked' : ''}><span>${n}</span></label>`).join('')}</div>` : ''}
      ${ownTimes() ? `<p class="muted small">At your own times from Best times (${esc(ownTimes().split(',').join(', '))}), around what is already scheduled.</p>` : `<label class="bper"><select id="b-per" data-k="b-per" aria-label="Uploads a day on each channel">${[1, 2, 3, 4, 5, 6].map((n) => `<option ${n === form.perDay ? 'selected' : ''}>${n}</option>`).join('')}</select> a day on each channel, around what is already scheduled there</label>`}</div>
      ${igNote ? '<p class="muted small">Instagram can’t schedule from apps: this Mac posts it at that time, so leave the app running then.</p>' : ''}`}
    ${form.when === 'now' && form.videos.length > 3 ? `<p class="callout warn">${icon('warn')}<span>${plural(form.videos.length, 'video')} at once compete with each other for viewers. Scheduling spreads them out.</span></p>` : ''}
    ${yt > 90 ? `<p class="callout warn">${icon('warn')}<span>YouTube takes about 100 uploads a day from one app. The ones over that fail and can be tried again the next day.</span></p>` : ''}`;
}

function audiencePane() {
  if (!hasYt() && !hasFb()) return '';
  const thumbs = form.videos.filter((v) => v.thumb).length;
  const own = thumbs ? `<label class="fp-check"><input type="checkbox" id="b-thumbs" data-k="b-thumbs" ${form.thumbs ? 'checked' : ''}><span class="fp-box" aria-hidden="true">${icon('check')}</span>
      <span><b>Send their own ${hasYt() ? 'thumbnails' : 'covers'}</b><small>${thumbs === form.videos.length ? `Every video has one${hasYt() && hasFb() ? ', for YouTube and Facebook' : ''}.` : `${thumbs} of ${form.videos.length} have one; ${hasYt() && hasFb() ? 'YouTube and Facebook pick' : hasYt() ? 'YouTube picks' : 'Facebook picks'} a frame for the rest.`}</small></span></label>` : '';
  const ai = `<label class="fp-check"><input type="checkbox" id="b-ai" data-k="b-ai" ${form.ai ? 'checked' : ''}><span class="fp-box" aria-hidden="true">${icon('check')}</span>
      <span><b>Made or changed with AI</b><small>For every video here: each platform shows viewers its AI label. They ask for this when realistic people, places, events or voices were made or changed with AI.</small></span></label>`;
  if (!hasYt()) return `<h3 class="sec"><span class="num">3</span>For Facebook</h3>${ai}${own}`;
  return `<h3 class="sec"><span class="num">3</span>For YouTube</h3>
    <fieldset class="field"><legend>Made for kids? <b class="req" aria-hidden="true">*</b> <span class="opt">the same answer for every video</span></legend>
      <div class="seg" role="radiogroup">${[['0', 'No'], ['1', 'Yes']].map(([v, n]) => `<label><input type="radio" name="b-kids" value="${v}" ${form.kids === v ? 'checked' : ''}><span>${n}</span></label>`).join('')}</div></fieldset>
    <label class="field cat"><span>Category</span><select id="b-cat" data-k="b-cat">${CATEGORIES.map(([id, n]) => `<option value="${id}" ${form.category === id ? 'selected' : ''}>${n}</option>`).join('')}</select></label>
    ${ai}${own}`;
}

const picOf = (v) => `<img src="/api/exported-items/${v.sum}/picture.jpg" alt="" loading="lazy">`;

function chip(x) {
  const { v, c } = x;
  const fixed = x.state === 'there' || x.state === 'cant';
  const bad = x.state === 'go' && badTime(x);
  const text = x.state !== 'go' ? x.why : form.when === 'private' ? (c.platform === 'facebook' ? 'Draft' : 'Private') : form.when === 'now' ? 'Now'
    : !form.times.get(c.id)?.items && !x.at ? 'Finding a time…' : bad || when(x.at);
  const ig = x.state === 'go' && x.ig ? `<i class="big ${x.ig.ok ? '' : 'no'}" title="${esc(x.ig.ok ? 'Instagram too' : x.ig.why)}">${glyph('instagram')}<span class="sr">${esc(x.ig.ok ? 'Instagram too' : x.ig.why)}</span></i>` : '';
  const inner = `${face(c)}<span class="bchip-t"><b>${esc(name(c))}</b><small>${esc(text)}</small></span>${ig}`;
  return fixed ? `<span class="bchip ${x.state}">${inner}</span>`
    : `<button type="button" class="bchip ${x.state} ${bad ? 'bad' : ''}" data-cell="${esc(key(v, c))}" data-k="ce-${esc(key(v, c))}" aria-pressed="${x.state === 'go'}"
        title="${x.state === 'go' ? 'Leave this one out' : 'Put it back'}">${inner}</button>`;
}

function videoRow(v, g) {
  const cells = chosen().map((c) => g.get(key(v, c)));
  const bad = badText(v);
  const go = cells.filter((x) => x.state === 'go');
  const wrong = wrongName(v, cells);
  return `<span class="ppic">${picOf(v)}</span>
    <div class="bv-main">
      <div class="bv-top"><input type="text" data-title="${v.sum}" data-k="bt-${v.sum}" maxlength="100" value="${esc(v.title)}" aria-label="Title of ${esc(v.name)}" placeholder="${v.looking ? 'Reading its title…' : 'Title'}" class="${bad ? 'bad' : ''}" autocomplete="off">
        <button type="button" class="icon-btn ${v.open ? 'open' : ''}" data-more="${v.sum}" data-k="bm-${v.sum}" aria-expanded="${v.open}" aria-label="Text and times of ${esc(v.name)}" title="Text and times">${icon('down')}</button>
        <button type="button" class="icon-btn" data-drop="${v.sum}" aria-label="Take ${esc(v.name)} off" title="Take it off">${icon('x')}</button></div>
      <small class="muted bv-sub">${[esc(v.name), v.duration ? secs(v.duration) : '', bytes(v.size)].filter(Boolean).join(' · ')}</small>
      ${v.note && !v.looking ? `<small class="warn-text">${icon('warn')}${esc(v.note)}</small>` : ''}
      ${wrong ? `<small class="warn-text">${icon('warn')}${esc(wrong)}</small>` : ''}
      ${bad && !v.looking ? `<small class="bad-text">${esc(bad)}</small>` : ''}
      ${cells.length ? `<div class="bchips">${cells.map(chip).join('')}</div>` : ''}
      ${v.open ? `<div class="bv-more">
        <label class="field"><span>Description <span class="opt">${v.caption === null ? 'also the caption on Facebook and Instagram' : 'for YouTube'}</span></span>
          <textarea rows="5" data-desc="${v.sum}" data-k="bd-${v.sum}">${esc(v.description)}</textarea></label>
        ${v.caption === null ? '' : `<label class="field"><span>Facebook caption <span class="opt">also on Instagram; left empty: the description</span></span>
          <textarea rows="5" maxlength="10000" data-caption="${v.sum}" data-k="bc-${v.sum}">${esc(v.caption)}</textarea></label>`}
        <label class="field"><span>Tags <span class="opt">for YouTube, with commas</span></span><input type="text" data-tags="${v.sum}" data-k="bg-${v.sum}" value="${esc(v.tags.join(', '))}" autocomplete="off"></label>
        ${form.when === 'scheduled' && go.length ? `<div class="btimes">${go.map((x) => `<label><span>${esc(name(x.c))}</span>
          <input type="datetime-local" data-at="${esc(key(v, x.c))}" data-k="ba-${esc(key(v, x.c))}" value="${x.at ? localInput(x.at) : ''}" min="${localInput(new Date(Date.now() + LEAD).toISOString())}"></label>`).join('')}</div>` : ''}</div>` : ''}
    </div>`;
}

function shell() {
  $('#bulk').innerHTML = `<div class="dr">
    <header class="dr-head"><div class="dr-title"><h2 id="bulk-title"></h2></div>
      <button class="icon-btn" type="button" data-bulk="close" title="Close (Esc)" aria-label="Close">${icon('x')}</button></header>
    <div class="dr-body">
      <section class="dr-video bset" aria-label="Where and when">
        <h3 class="sec"><span class="num">1</span>Channels</h3><div id="b-to"></div>
        <h3 class="sec"><span class="num">2</span>When</h3><div id="b-time"></div>
        <div id="b-yt"></div>
      </section>
      <section class="dr-details" aria-labelledby="b-list-h"><h3 id="b-list-h" class="sec">Videos</h3><ul id="b-list" class="blist"></ul></section>
    </div>
    <footer class="dr-foot"><div id="b-ready" class="ready" aria-live="polite"></div><p id="b-msg" class="msg" role="alert" hidden></p>
      <div class="dr-acts"><button class="btn" type="button" data-bulk="close">Close</button>
        <button id="b-go" class="btn primary" type="button" data-bulk="go">${icon('up')} <span></span></button></div></footer></div>`;
}

const typing = (el) => el.contains(document.activeElement) && document.activeElement.matches('input[type=text], textarea, input[type=datetime-local]');
/* rows: draw the videos too (not under someone typing in one). */
function render() {
  if (!form.open) return;
  const g = grid();
  $('#bulk-title').textContent = `Upload ${plural(form.videos.length, 'video')}`;
  paint($('#b-to'), channelsPane());
  paint($('#b-time'), whenPane());
  paint($('#b-yt'), audiencePane());
  const ul = $('#b-list');
  const have = [...ul.children].map((li) => li.dataset.v).join();
  if (have !== form.videos.map((v) => v.sum).join()) ul.innerHTML = form.videos.map((v) => `<li class="bv" data-v="${v.sum}"></li>`).join('');
  form.videos.forEach((v, i) => { if (!typing(ul.children[i])) paint(ul.children[i], videoRow(v, g)); });
  renderFoot(g);
}

const VERB = { scheduled: 'Schedule', now: 'Publish' };
function renderFoot(g = grid()) {
  const go = going(g);
  const m = missing(g);
  const ig = go.filter((x) => x.ig?.ok).length;
  const n = go.length + ig;
  const there = [...g.values()].filter((x) => x.state === 'there').length;
  const nv = new Set(go.map((x) => x.v)).size;
  const nc = new Set(go.map((x) => x.c)).size;
  paint($('#b-ready'), m.length ? `<span class="todo">Still needed: ${esc(m.join(', '))}</span>`
    : !go.length ? `<span class="todo">${there ? 'These channels already have every video' : 'Nothing to upload: every video is left out'}</span>`
      : `<span class="ok">${icon('check')} ${plural(nv, 'video')} to ${plural(nc, 'channel')}${ig ? ' and Instagram' : ''}${there ? ` · ${there} already there, left out` : ''}</span>`);
  $('#b-go span').textContent = form.sending ? 'Adding…' : form.when === 'private' ? `Upload ${n || ''} as private`.replace('  ', ' ')
    : `${VERB[form.when]} ${n ? plural(n, 'upload') : ''}${form.when === 'now' ? ' now' : ''}`.replace('  ', ' ').trim();
  $('#b-go').disabled = form.sending || m.length > 0 || !n;
}

/* ---------- opening it ---------- */
export async function openBulk() {
  if (!picked.size) return;
  const order = deps.order();
  const at = (s) => deps.planned(s) ?? Infinity;
  const rank = (s) => { const i = order.indexOf(s); return i < 0 ? order.length : i; };
  // closing the panel keeps what was filled in, until it is sent
  const old = new Map(form.videos.map((v) => [v.sum, v]));
  const sums = [...picked].sort((a, b) => (at(a) === at(b) ? 0 : at(a) - at(b)) || rank(a) - rank(b));
  if (!old.size) {
    Object.assign(form, { to: new Set(), ig: new Set(), off: new Set(), at: new Map(), when: 'scheduled', source: 'plan', thumbs: true,
      kids: localStorage.getItem('pfKids'), ai: localStorage.getItem('pfAi') === '1', category: localStorage.getItem('pfCategory') || '22' });
    const one = deps.channel(); // the list is on one channel: that one is meant
    if (one && chans().some((c) => c.id === one)) form.to.add(one);
  }
  Object.assign(form, { open: true, times: new Map(),
    videos: sums.map((sum) => {
      if (old.has(sum)) return old.get(sum);
      const it = deps.item(sum);
      return { sum, path: it.files[0].path, name: it.files[0].name, size: it.size, duration: it.duration, title: '', description: '', caption: null, tags: [],
        project_id: it.reel?.id || null, thumb: null, note: '', looking: true, open: false };
    }) });
  shell();
  render();
  const d = $('#bulk');
  if (!d.open) d.showModal();
  loadTimes();
  loadPages();
  // their titles, a few at a time
  const todo = form.videos.filter((v) => v.looking);
  await Promise.all([0, 1, 2, 3].map(async () => { while (todo.length && form.open) await lookUp(todo.shift()); }));
}

async function loadPages() {
  try {
    const d = await api('');
    form.pages = Object.fromEntries((d.platforms.find((p) => p.id === 'facebook')?.accounts || []).map((a) => [a.id, a.instagram]));
    render();
  } catch { /* the Pages still work, without Instagram */ }
}

async function lookUp(v) {
  let r = null;
  try { r = await api(`/reel-seo?path=${encodeURIComponent(v.path)}`); } catch { /* the file name is its title */ }
  const seo = r?.seo;
  // what was typed meanwhile stays
  v.title = v.title || (seo?.title || deps.title(v.sum)).slice(0, 100);
  v.description = v.description || (seo?.description || '').slice(0, 4500);
  v.caption = v.caption ?? (r?.facebook?.caption || null);
  if (!v.tags.length) v.tags = seo?.tags ? [...seo.tags] : [];
  v.project_id = r?.match?.project_id || v.project_id;
  v.thumb = r?.thumbnail || null;
  v.note = !seo?.title ? 'No title was written for it: this is its name. Change it before it goes up.'
    : r.written?.check?.length ? `Its text file has notes to check: ${r.written.check.map((n) => n.name).join(', ')}` : '';
  v.looking = false;
  render();
}

async function loadTimes() {
  if (form.when !== 'scheduled') return;
  const own = ownTimes();
  const want = `${form.perDay}:${own}`;
  await Promise.all(chosen().filter((c) => form.times.get(c.id)?.key !== want).map(async (c) => {
    const slot = { key: want, items: null };
    form.times.set(c.id, slot);
    render();
    const q = new URLSearchParams({ account: c.id, count: form.videos.length * 2, per_day: form.perDay, tz: Intl.DateTimeFormat().resolvedOptions().timeZone,
      audience: localStorage.getItem(`pfAudience:${c.id}`) || 'global', same: timesMode() === 'same', mine: own });
    // twice as many: the ones next to a series’ own times are skipped
    try { slot.items = (await api(`/bulk/times?${q}`)).times; } catch (err) { slot.items = []; toast(err.message, true); }
    render();
  }));
}

function close() {
  form.open = false;
  if ($('#bulk').open) $('#bulk').close();
}

/* ---------- sending ---------- */
async function go() {
  const g = grid();
  if (form.sending || missing(g).length || !going(g).length) return;
  form.sending = true;
  renderFoot(g);
  $('#b-msg').hidden = true;
  const videos = form.videos.map((v) => ({
    file_path: v.path, title: v.title.trim(), description: v.description.trim(), caption: v.caption?.trim() || '', tags: v.tags, project_id: v.project_id,
    to: going(g).filter((x) => x.v === v).map((x) => ({ account_id: x.c.id, publish_at: x.at ? new Date(x.at).toISOString() : null, instagram: Boolean(x.ig?.ok) })),
  })).filter((v) => v.to.length);
  try {
    const r = await send('/bulk/uploads', 'POST', { videos, when: form.when, made_for_kids: form.kids === null ? null : form.kids === '1',
      ai_label: form.ai, category_id: form.category, thumbnails: form.thumbs });
    localStorage.setItem('pfAi', form.ai ? '1' : '0');
    if (form.kids !== null) localStorage.setItem('pfKids', form.kids);
    localStorage.setItem('pfCategory', form.category);
    batch = { results: r.results, videos: form.videos.map((v) => ({ sum: v.sum, path: v.path, title: v.title })) };
    Object.assign(form, { open: false, videos: [] });
    picked.clear();
    await deps.reload();
    renderBatch(true);
  } catch (err) {
    $('#b-msg').textContent = err.message;
    $('#b-msg').hidden = false;
  }
  form.sending = false;
  if (form.open) renderFoot();
}

/* ---------- the uploads on their way ---------- */
function stand() {
  const all = new Map(deps.items().flatMap((it) => it.uploads.map((u) => [u.id, u])));
  const jobs = batch.results.flatMap((r) => (r.state === 'added' ? r.upload_ids.map((id) => ({ ...r, id, up: all.get(id) })) : [{ ...r, id: null, up: null }]));
  const sent = jobs.filter((j) => j.up && j.up.status !== 'canceled');
  return { jobs, sent, waiting: sent.filter((j) => j.up?.status === 'queued'), done: sent.filter((j) => j.up?.status === 'done'),
    bad: jobs.filter((j) => j.state === 'failed' || j.up?.status === 'failed'), moving: sent.some((j) => ['queued', 'uploading'].includes(j.up?.status)) };
}
const jobs = (s) => s.jobs.some((j) => j.id);
export function batchLine() {
  if (!batch) return '';
  const s = stand();
  if (!s.moving && !s.bad.length) return '';
  return `<span>${s.moving ? '<span class="spin"></span> ' : ''}${s.done.length} of ${plural(s.sent.length, 'upload')} done${s.bad.length ? `, <b class="bad-text">${s.bad.length} failed</b>` : ''} · <button type="button" class="link" data-bulk="batch">Show</button></span>`;
}

export function renderBatch(open = false) {
  const d = $('#bulk');
  if (!batch || form.open || (!open && !d.open)) return;
  const s = stand();
  if (open) d.innerHTML = '<div class="dr bdone"><header class="dr-head"></header><div class="side-body"></div><footer class="dr-foot"></footer></div>';
  const who = new Map(deps.channels().map((c) => [c.id, c]));
  const igs = new Map(Object.values(form.pages).filter(Boolean).map((a) => [a.id, { ...a, platform: 'instagram' }]));
  const line = (j) => {
    const c = igs.get(j.up?.account_id) || who.get(j.account_id) || { platform: 'youtube' };
    const err = j.error || (j.up?.status === 'failed' ? j.up.error : '');
    return `<li>${face(c)}<span class="grow"><b>${esc(name(c))}</b>${err ? `<small class="bad-text">${esc(err)}</small>`
      : j.up?.publish_at ? `<small class="muted">Goes public ${esc(when(j.up.publish_at * 1000))}</small>` : ''}</span>
      ${j.state === 'already' ? `<span class="pill">${icon('check')}Already there</span>` : j.state === 'failed' ? `<span class="pill bad">${icon('warn')}Not added</span>` : j.up ? deps.state(j.up) : '<span class="pill">Canceled</span>'}
      ${j.up?.status === 'failed' ? `<button type="button" class="btn small" data-retry="${j.id}" data-k="re-${j.id}">Try again</button>` : ''}</li>`;
  };
  paint($('.dr-head', d), `<div class="dr-title"><h2 id="bulk-title">${s.moving ? `Uploading: ${s.done.length} of ${s.sent.length} done` : s.bad.length ? `${s.done.length} uploaded, ${s.bad.length} failed` : s.sent.length ? `${plural(s.done.length, 'upload')} done` : jobs(s) ? 'Uploads canceled' : 'Nothing was added'}</h2></div>
    <button class="icon-btn" type="button" data-bulk="close" title="Close (Esc)" aria-label="Close">${icon('x')}</button>`);
  paint($('.side-body', d), `${s.moving ? '<p class="muted small">You can close this and keep working: they go up one after another while the app runs.</p>' : ''}
    <ul class="blist">${batch.videos.map((v) => {
    const mine = s.jobs.filter((j) => j.file_path === v.path);
    return mine.length ? `<li class="bv"><span class="ppic">${picOf(v)}</span><div class="bv-main"><b>${esc(v.title)}</b><ul class="bstand">${mine.map(line).join('')}</ul></div></li>` : '';
  }).join('')}</ul>`);
  paint($('.dr-foot', d), `<div class="ready"></div><div class="dr-acts">${s.waiting.length ? `<button type="button" class="btn" data-bulk="stop" data-k="b-stop">Cancel the ${s.waiting.length} waiting</button>` : ''}
    <button type="button" class="btn primary" data-bulk="close" data-k="b-done">Done</button></div>`);
  if (open && !d.open) d.showModal();
}

async function stopWaiting() {
  const r = await Promise.allSettled(stand().waiting.map((j) => send(`/uploads/${j.id}/cancel`, 'POST')));
  toast(`${plural(r.filter((x) => x.status === 'fulfilled').length, 'upload')} canceled`);
  await deps.reload();
}

/* ---------- events ---------- */
export function bindBulk(d) {
  deps = d;
  document.addEventListener('click', (e) => {
    const box = e.target.closest?.('[data-pick]');
    if (box) { tick(box.dataset.pick, box.checked, e.shiftKey); return; }
    const t = e.target.closest?.('button');
    if (t?.id === 'pick-clear') { picked.clear(); renderPicks(); } else if (t?.id === 'pick-go') openBulk();
    else if (t?.dataset.bulk === 'batch') renderBatch(true);
  });
  // Shift-click would select the text in between
  document.addEventListener('mousedown', (e) => { if (e.shiftKey && e.target.closest?.('.xpick')) e.preventDefault(); });
  document.addEventListener('change', (e) => {
    if (e.target.id !== 'pick-every') return;
    for (const s of deps.order()) if (canPick(deps.item(s))) { if (e.target.checked) picked.add(s); else picked.delete(s); }
    renderPicks();
  });

  const el = $('#bulk');
  el.addEventListener('close', () => { form.open = false; });
  el.addEventListener('click', async (e) => {
    if (e.target === el) { close(); return; }
    const t = e.target.closest('button');
    if (!t) return;
    const b = t.dataset;
    const video = (s) => form.videos.find((v) => v.sum === s);
    if (b.bulk === 'close') close();
    else if (b.bulk === 'go') go();
    else if (b.bulk === 'stop') { t.disabled = true; await stopWaiting(); } else if (b.retry) {
      try { await send(`/uploads/${b.retry}/retry`, 'POST'); await deps.reload(); } catch (err) { toast(err.message, true); }
    } else if (b.cell) { if (form.off.has(b.cell)) form.off.delete(b.cell); else form.off.add(b.cell); render(); } else if (b.more) { const v = video(b.more); v.open = !v.open; render(); } else if (b.drop) {
      picked.delete(b.drop);
      form.videos = form.videos.filter((v) => v.sum !== b.drop);
      renderPicks();
      if (!form.videos.length) close(); else { render(); loadTimes(); }
    }
  });
  el.addEventListener('input', (e) => {
    const b = e.target.dataset;
    const v = form.videos.find((x) => x.sum === (b.title || b.desc || b.caption || b.tags));
    if (!v) return;
    if (b.title) { v.title = e.target.value; v.note = ''; } else if (b.desc) v.description = e.target.value; else if (b.caption) v.caption = e.target.value;
    else v.tags = e.target.value.split(',').map((x) => x.trim().replace(/^#/, '')).filter(Boolean);
    renderFoot();
  });
  el.addEventListener('change', (e) => {
    const t = e.target;
    const b = t.dataset;
    const flip = (set, id) => { if (t.checked) set.add(id); else set.delete(id); };
    if (b.to) {
      flip(form.to, Number(b.to));
      if (t.checked && localStorage.getItem('pfFbIg') !== '0') form.ig.add(Number(b.to));
    } else if (b.ig) flip(form.ig, Number(b.ig));
    else if (b.at) { if (t.value) form.at.set(b.at, new Date(t.value).toISOString()); else form.at.delete(b.at); } else if (t.name === 'b-when') form.when = t.value;
    else if (t.name === 'b-source') form.source = t.value;
    else if (t.name === 'b-kids') form.kids = t.value;
    else if (t.id === 'b-per') form.perDay = Number(t.value);
    else if (t.id === 'b-cat') form.category = t.value;
    else if (t.id === 'b-thumbs') form.thumbs = t.checked;
    else if (t.id === 'b-ai') form.ai = t.checked;
    render();
    loadTimes();
  });
  // a row left as it was while typing in it is brought up to date
  // (after the click that took the focus away, or its button would be redrawn under it)
  let down = false;
  document.addEventListener('pointerdown', () => { down = true; }, true);
  for (const ev of ['pointerup', 'pointercancel']) document.addEventListener(ev, () => { down = false; setTimeout(render); }, true);
  el.addEventListener('focusout', () => { if (!down) setTimeout(render); });
}
