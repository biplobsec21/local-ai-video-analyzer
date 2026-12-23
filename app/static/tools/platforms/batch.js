/* Several videos in one go, in YouTube's upload panel (platforms.js opens it).

   One picked video keeps the usual form. Two or more become a list: each row has its own title, description, tags and
   time, filled in from its reel or the text next to it; the channel, audience, visibility and category are shared.
   "Upload" adds them to the queue one by one, in the list's order, and the app sends them to YouTube one at a time.
   A row that couldn't be added stays in the list with the reason; one that was added leaves it, so nothing is sent
   twice. */
import { esc } from '../../shared/html.js';
import { bookedTimes, upcomingSlots } from './plan.js';
import { $, API, api, bytes, icon, plural, secs, send, when } from './util.js';

const SOON = 15 * 60000; // YouTube needs a little time before a scheduled video goes public
const NEAR = 20 * 60000; // as in the planner: another video this close to a time counts as already there
const DAY_LIMIT = 100; // uploads a day a Google project gets by default
const LOOKUPS = 3; // videos looked up at the same time

let deps = {};
const b = {
  rows: [],
  next: 1, // the next row's id
  mode: localStorage.getItem('pfBatchTimes') === 'gap' ? 'gap' : 'slots', // where the times come from
  start: '', // with 'gap': the first video's time (ISO)
  gap: Number(localStorage.getItem('pfBatchGap')) || 4, // and the hours between two
  slots: { account: null, items: null, booked: [] }, // the channel's free planned times, and what is scheduled already
  recent: { account: null, n: 0 }, // uploads this channel got in the last 24 hours
  sending: null, // { n, total } while the videos are being added to the queue
};

export const batchOn = () => b.rows.length > 0;
export const batchBusy = () => Boolean(b.sending);
export const batchCount = () => b.rows.length;
export const inBatch = (path) => b.rows.some((r) => r.file.path === path);
const scheduled = () => deps.form().privacy === 'scheduled';
const rowOf = (el) => b.rows.find((r) => String(r.id) === el?.closest('[data-bt]')?.dataset.bt);
const rowEl = (r) => $(`[data-bt="${r.id}"]`);
const splitTags = (text) => {
  const seen = new Set();
  return text.split(/[,\n]/).map((t) => t.trim().replace(/^#+/, '').trim())
    .filter((t) => t && !seen.has(t.toLowerCase()) && seen.add(t.toLowerCase()));
};
// YouTube counts a tag with a space as if it were quoted, plus a comma between tags
const tagsLength = (tags) => tags.reduce((s, x) => s + x.length + (x.includes(' ') ? 2 : 0), 0) + Math.max(0, tags.length - 1);

/* ---------- the rows ---------- */
/* Add picked videos; one that is in the list already is skipped. keep: the single form's draft, when its video is one
   of them, so what was typed isn't lost. */
export function addVideos(files, keep = null) {
  const fresh = files.filter((f, i) => !inBatch(f.path) && files.findIndex((x) => x.path === f.path) === i);
  if (!batchOn()) {
    const at = deps.form().publish_at;
    b.start = at || '';
    if (at) b.mode = 'gap';
  }
  for (const file of fresh) {
    const mine = keep?.path === file.path ? keep : null;
    b.rows.push({
      id: b.next++, file, looking: true, open: false, error: '', lost: null,
      title: mine?.title || file.title || file.name.replace(/\.[^.]+$/, ''),
      description: mine?.description || file.text || '', tags: (mine?.tags || []).join(', '),
      touched: { title: Boolean(mine), description: Boolean(mine), tags: Boolean(mine) }, // typed here: the look-up leaves it
      sendThumb: mine ? mine.sendThumb : true, at: '', ownTime: false,
    });
  }
  assignTimes();
  lookUpAll();
  return fresh.length;
}

export function clearBatch() {
  b.rows = [];
  b.start = '';
  b.sending = null;
}

/* The planner's "schedule for this time" with a list open: the first video goes then. */
export function startAt(iso) {
  b.mode = 'gap';
  b.start = iso;
  assignTimes();
}

let looking = 0;
function lookUpAll() {
  while (looking < LOOKUPS) {
    const r = b.rows.find((x) => x.looking === true);
    if (!r) return;
    r.looking = 'now';
    looking += 1;
    deps.lookUp(r.file).catch(() => { /* nothing known about it: the file name is the title */ }).finally(() => {
      looking -= 1;
      r.looking = false;
      const seo = r.file.seo;
      if (seo) {
        if (!r.touched.title && seo.title) r.title = seo.title;
        if (!r.touched.description && seo.description) r.description = seo.description;
        if (!r.touched.tags && seo.tags?.length) r.tags = seo.tags.join(', ');
      }
      if (b.rows.includes(r)) { fillRow(r); batchCounts(); }
      lookUpAll();
    });
  }
}

/* ---------- times ---------- */
/* Give every row whose time wasn't set by hand its time, in the list's order. */
function assignTimes() {
  if (!scheduled()) return;
  const own = b.rows.filter((r) => r.ownTime && r.at).map((r) => Date.parse(r.at));
  const free = (b.slots.items || []).filter((s) => {
    const t = Date.parse(s.at);
    return !s.booked && t > Date.now() + SOON && !own.some((x) => Math.abs(x - t) <= NEAR);
  });
  const start = Date.parse(b.start);
  let n = 0;
  b.rows.forEach((r, i) => {
    if (r.ownTime) return;
    if (b.mode === 'slots') { r.at = free[n] ? new Date(free[n].at).toISOString() : ''; n += 1; }
    else r.at = start ? new Date(start + i * b.gap * 3600000).toISOString() : '';
  });
}

async function loadSlots() {
  const to = deps.target();
  if (!to || !scheduled() || b.slots.account === to.id) return;
  b.slots = { account: to.id, items: null, booked: [] };
  let items = [];
  let booked = [];
  try { [items, booked] = await Promise.all([upcomingSlots(to), bookedTimes(to)]); } catch { /* times by hand still work */ }
  if (b.slots.account !== to.id) return; // another channel was picked meanwhile
  b.slots = { account: to.id, items, booked };
  assignTimes();
  drawTimes();
}

const nextHour = () => { const d = new Date(Date.now() + 2 * 3600000); d.setMinutes(0, 0, 0); return d.toISOString(); };

/* The shared part of "Scheduled", under Visibility. */
export function batchWhen() {
  if (!scheduled()) return '';
  const free = (b.slots.items || []).filter((s) => !s.booked && Date.parse(s.at) > Date.now() + SOON).length;
  const auto = b.rows.filter((r) => !r.ownTime).length;
  const own = b.rows.length - auto;
  const mode = (v, name, text) => `<label class="opt-card"><input type="radio" name="bt-mode" value="${v}" ${b.mode === v ? 'checked' : ''}>
    <span><b>${name}</b><small>${text}</small></span></label>`;
  return `<div class="field when">
    <span>When they go public <span class="opt">YouTube keeps them private until then</span></span>
    <div class="opts two">${mode('slots', 'Planned times', 'The next free times from Best times')}${mode('gap', 'A fixed gap', 'One every few hours')}</div>
    ${b.mode === 'gap' ? `<div class="bt-gap">
        <label><span>First video</span><input id="bt-start" type="datetime-local" value="${b.start ? deps.localInput(b.start) : ''}" min="${deps.localInput(new Date(Date.now() + SOON).toISOString())}"></label>
        <label><span>Hours between</span><input id="bt-gap" type="number" min="0.25" max="168" step="0.25" value="${b.gap}"></label></div>`
      : b.slots.items === null ? '<p class="muted small">Loading your planned times…</p>'
        : free < auto ? `<p class="fp-warn">${free ? `Only ${plural(free, 'planned time is', 'planned times are')} free in the next 7 days` : 'No planned time is free in the next 7 days'}. Set the other times in the list, or use a fixed gap.</p>` : ''}
    ${own ? `<p class="muted small">${plural(own, 'time was', 'times were')} set by hand. <button type="button" class="link" data-bt-act="retime">Set them all again</button></p>` : ''}
    <p class="muted small">Each video’s time is in the list, where you can change it. The videos upload one after another, so leave
      time for that before the first one.</p>
  </div>`;
}

export function renderBatchWhen() {
  if (scheduled() && !b.start) b.start = nextHour();
  assignTimes();
  drawTimes();
  loadSlots();
}

function drawTimes() {
  const el = $('#f-when');
  if (el && !el.contains(document.activeElement)) el.innerHTML = batchWhen();
  b.rows.forEach(fillRow);
  batchCounts();
}

/* ---------- checks ---------- */
/* What stops a row from being uploaded. */
function problems(r) {
  const out = [];
  const title = r.title.replace(/\s+/g, ' ').trim();
  const size = new TextEncoder().encode(r.description.trim()).length;
  const tags = tagsLength(splitTags(r.tags));
  if (!title) out.push('Give it a title.');
  if (title.length > 100) out.push(`The title is ${title.length} characters; YouTube allows 100.`);
  if (/[<>]/.test(title + r.description)) out.push('YouTube doesn’t allow < or > in the title or description.');
  if (size > 5000) out.push(`The description is ${size} bytes; YouTube allows 5000.`);
  if (tags > 500) out.push(`The tags are ${tags} characters together; YouTube allows 500.`);
  if (scheduled()) {
    const t = Date.parse(r.at);
    if (!t) out.push('Pick a time to go public.');
    else if (t < Date.now() + SOON) out.push('The time must be at least 15 minutes from now.');
    else if (b.rows.some((x) => x !== r && Date.parse(x.at) === t)) out.push('Another video in this list has the same time.');
  }
  return out;
}

/* What is worth a look, but doesn't stop it. */
function notes(r) {
  const out = [];
  if (scheduled() && r.at) {
    const t = Date.parse(r.at);
    const near = b.slots.booked.find((u) => Math.abs(u.publish_at * 1000 - t) <= NEAR);
    if (near) out.push(`“${near.title || 'Another video'}” is already scheduled on this channel about then.`);
  }
  const same = r.title.trim().toLowerCase();
  if (same && b.rows.some((x) => x !== r && x.title.trim().toLowerCase() === same)) out.push('Another video in this list has the same title.');
  for (const c of r.file.written?.check || []) out.push([c.name, c.text].filter(Boolean).join(': '));
  return out;
}

const line = (cls, text) => `<p class="${cls}">${icon('warn')}<span>${esc(text)}</span></p>`;

/* ---------- drawing ---------- */
export function batchRows() {
  return `<ol class="bt-list" id="bt-list">${b.rows.map(rowHtml).join('')}</ol>
    <button id="bt-add" class="pick" type="button">${icon('folder')}<span><b>Add more videos</b><small class="muted">Tick several in a folder, or all of them</small></span></button>`;
}

function rowHtml(r) {
  const n = b.rows.indexOf(r) + 1;
  return `<li class="bt-row" data-bt="${r.id}">
    <span class="bt-pic"></span>
    <div class="bt-main">
      <div class="bt-top">
        <input class="bt-title" data-bf="title" type="text" value="${esc(r.title)}" aria-label="Title of video ${n}" autocomplete="off">
        <button type="button" class="icon-btn" data-bt-act="remove" title="Take it off the list. The file stays." aria-label="Take video ${n} off the list">${icon('x')}</button>
      </div>
      <p class="bt-meta muted"></p>
      <label class="bt-at" hidden><span>Goes public</span><input data-bf="at" type="datetime-local"></label>
      <div class="bt-notes"></div>
      <details class="bt-more" ${r.open ? 'open' : ''}><summary>Description, tags and thumbnail</summary>
        <label class="field"><span>Description <span class="count" data-c="description"></span></span>
          <textarea data-bf="description" rows="5">${esc(r.description)}</textarea></label>
        <label class="field"><span>Tags <span class="opt">separated by commas</span><span class="count" data-c="tags"></span></span>
          <textarea data-bf="tags" rows="2">${esc(r.tags)}</textarea></label>
        <div class="bt-thumb"></div>
      </details>
    </div>
  </li>`;
}

const put = (el, html) => { if (el && el.dataset.html !== html) { el.dataset.html = html; el.innerHTML = html; } };

/* Bring a row on screen up to date without redrawing what is being typed in. */
function fillRow(r) {
  const el = rowEl(r);
  if (!el) return;
  for (const k of ['title', 'description', 'tags']) {
    const f = $(`[data-bf="${k}"]`, el);
    if (f !== document.activeElement && f.value !== r[k]) f.value = r[k];
  }
  const at = $('[data-bf="at"]', el);
  const time = r.at ? deps.localInput(r.at) : '';
  if (at !== document.activeElement && at.value !== time) at.value = time;
  $('.bt-at', el).hidden = !scheduled();
  const th = r.file.thumb;
  const pic = $('.bt-pic', el);
  if (th) put(pic, `<img src="${esc(th.url)}" alt="" loading="lazy">`);
  else if (!r.looking) {
    put(pic, `<video data-src="${API}/preview?path=${encodeURIComponent(r.file.path)}#t=1" preload="metadata" muted playsinline tabindex="-1"></video>`);
    const v = $('video', pic);
    if (!v.src) seen.observe(v);
  }
  $('.bt-meta', el).textContent = [r.file.name, bytes(r.file.size), secs(r.file.duration),
    r.looking ? 'looking for its title and tags…' : th ? (r.sendThumb ? 'own thumbnail' : 'thumbnail not sent') : 'no thumbnail'].filter(Boolean).join(' · ');
  $('.bt-meta', el).title = r.file.path;
  put($('.bt-thumb', el), th ? `<label class="thumb-send"><input type="checkbox" data-bf="sendThumb" ${r.sendThumb ? 'checked' : ''}> Send its thumbnail${th.file ? ` <span class="muted">(${esc(th.file)})</span>` : ''}</label>`
    : r.looking ? '' : '<p class="muted small">No custom thumbnail: YouTube will pick a frame. To send your own, put it next to the video, named like it with -thumbnail.jpg at the end.</p>');
  check(r, el);
}

function check(r, el = rowEl(r)) {
  if (!el) return;
  const bad = r.looking ? [] : problems(r);
  el.classList.toggle('bad', Boolean(bad.length || r.error));
  put($('.bt-notes', el), [...(r.error ? [`Not added: ${r.error}`] : []), ...bad].map((t) => line('bt-bad', t)).join('')
    + notes(r).map((t) => line('bt-warn', t)).join('') + (r.looking ? '' : deps.where(r.file)));
  const c = (k, n, max) => { const x = $(`[data-c="${k}"]`, el); x.textContent = `${n}/${max}`; x.classList.toggle('over', n > max); };
  c('description', new TextEncoder().encode(r.description.trim()).length, 5000);
  c('tags', tagsLength(splitTags(r.tags)), 500);
}

// a frame of each video without a thumbnail, loaded once its row is in sight
const seen = new IntersectionObserver((list) => {
  for (const { isIntersecting, target: v } of list) {
    if (isIntersecting && v.dataset.src) { v.src = v.dataset.src; seen.unobserve(v); }
  }
}, { rootMargin: '200px' });

/* After the panel was drawn with a list in it. */
export function batchDrawn() {
  b.rows.forEach(fillRow);
  $('#bt-all').disabled = batchBusy();
  loadRecent();
}

/* "Already uploaded" depends on the map, which loads on its own. */
export function batchRefresh() { b.rows.forEach((r) => check(r)); }

/* ---------- YouTube's daily limits ---------- */
async function loadRecent() {
  const to = deps.target();
  if (!to || b.recent.account === to.id) return;
  b.recent = { account: to.id, n: 0 };
  try {
    const since = Date.now() / 1000 - 86400;
    const n = (await api(`/uploads?account_id=${to.id}&limit=200`)).items.filter((u) => u.status === 'done' && u.finished_at > since).length;
    if (b.recent.account === to.id) b.recent.n = n;
  } catch { b.recent.account = null; return; }
  put($('#bt-limit'), batchLimit());
}

export function batchLimit() {
  const to = deps.target();
  const n = b.recent.account === to?.id ? b.recent.n : 0;
  const over = n + b.rows.length > DAY_LIMIT;
  return `<p class="note">${icon(over ? 'warn' : 'clock')}<span>${n ? `<b>${plural(n, 'upload', 'uploads')}</b> went to this channel from here in the last 24 hours. ` : ''}YouTube
    takes about ${DAY_LIMIT} uploads a day from this app, and each channel has its own daily limit too: a new one can stop at about 10.
    ${over ? `<b>These ${b.rows.length} would go over that.</b> ` : ''}A video over the limit shows as failed in your videos; press Try again on it the next day.</span></p>`;
}

/* ---------- the footer ---------- */
/* The rows' checks, and what is still missing, next to the Upload button. */
export function batchCounts() {
  const go = $('#f-go');
  if (!go || !batchOn()) return;
  b.rows.forEach((r) => check(r));
  const f = deps.form();
  const n = b.rows.length;
  const bad = b.rows.filter((r) => problems(r).length).length;
  const wait = b.rows.filter((r) => r.looking).length;
  const up = b.rows.filter((r) => deps.where(r.file)).length;
  const kids = $('input[name=kids]:checked');
  const ready = !bad && !wait && kids && !b.sending;
  $('#upload-title').textContent = `Upload ${plural(n, 'video')}`;
  $('#f-ready').innerHTML = b.sending ? `<span class="todo">Adding ${b.sending.n} of ${b.sending.total} to the queue…</span>`
    : wait ? `<span class="todo">Reading the titles and tags of ${plural(wait, 'video')}…</span>`
      : bad ? `<span class="warn">${icon('warn')} ${bad === 1 ? '1 video needs' : `${bad} videos need`} a change first</span>`
        : !kids ? '<span class="todo">Still needed: the “made for kids” answer</span>'
          : `<span class="ok">${icon('check')} Ready to upload to <b>${esc(deps.target()?.title || 'YouTube')}</b></span>${up ? ` <span class="bt-warn">${plural(up, 'video')} already uploaded: see the list</span>` : ''}`;
  $('#f-go-label').textContent = f.privacy === 'scheduled' ? `Upload and schedule ${n}` : `Upload ${n} as ${f.privacy}`;
  go.setAttribute('aria-disabled', String(!ready));
  go.classList.toggle('off', !ready);
  $('#f-clear').hidden = false;
  put($('#bt-limit'), batchLimit());
}

/* ---------- sending ---------- */
/* Whether a video whose answer never came was added after all. */
const wasAdded = async (r) => (await api(`/uploads?account_id=${r.lost.account}&limit=200`)).items
  .some((u) => u.file_path === r.file.path && u.created_at >= r.lost.since);

/* Add one row to the queue. An answer that never came, or the server failing halfway, doesn't say whether the video was
   added, so the list of uploads is asked, now or before the next try. */
async function sendRow(r, to, f) {
  if (r.lost && await wasAdded(r)) return;
  r.lost = null;
  const since = Date.now() / 1000 - 1;
  try {
    await send(`/youtube/accounts/${to.id}/uploads`, 'POST', {
      file_path: r.file.path, title: r.title, description: r.description, tags: splitTags(r.tags),
      privacy: f.privacy === 'scheduled' ? 'private' : f.privacy, publish_at: f.privacy === 'scheduled' ? r.at : null,
      category_id: f.category_id, made_for_kids: f.made_for_kids, ai_label: f.ai_label, reel_export_id: r.file.reel_export_id || null,
      project_id: r.file.match?.project_id || null, thumbnail: Boolean(r.file.thumb && r.sendThumb),
    });
  } catch (err) {
    if (err.status && err.status < 500) throw err; // refused: it wasn't added
    r.lost = { account: to.id, since };
    if (await wasAdded(r).catch(() => false)) return;
    throw err;
  }
}

export async function sendBatch() {
  if (b.sending) return;
  const f = { ...deps.form() };
  const to = deps.target();
  batchCounts();
  if ($('#f-go').classList.contains('off')) {
    deps.message(f.made_for_kids === null ? 'Say whether the videos are made for kids: YouTube requires an answer.' : 'Fix what’s marked in the list first.');
    const first = b.rows.find((r) => problems(r).length);
    if (first) rowEl(first)?.scrollIntoView({ block: 'center' });
    else if (f.made_for_kids === null) $('input[name=kids]')?.focus();
    return;
  }
  deps.message('');
  localStorage.setItem('pfKids', f.made_for_kids ? '1' : '0');
  localStorage.setItem('pfAi', f.ai_label ? '1' : '0');
  localStorage.setItem('pfCategory', f.category_id);
  const rows = [...b.rows];
  const total = rows.length;
  let sent = 0;
  let stopped = false;
  b.sending = { n: 0, total };
  lock(true);
  for (const r of rows) {
    b.sending.n += 1;
    r.error = '';
    batchCounts();
    try {
      await sendRow(r, to, f);
      sent += 1;
      rowEl(r)?.remove();
      b.rows = b.rows.filter((x) => x !== r);
    } catch (err) {
      r.error = err.message;
      // signed out, or the app isn't answering: the rest would fail the same way
      if (!err.status || err.status === 401 || err.status === 409) { stopped = true; break; }
    }
  }
  b.sending = null;
  // the ones left keep their times: the videos that went have the others
  b.rows.forEach((r) => { if (r.at) r.ownTime = true; });
  b.recent.account = null;
  b.slots.account = null;
  lock(false);
  const left = b.rows.length;
  if (left) {
    deps.message(`${sent ? `${plural(sent, 'video is', 'videos are')} in the queue. ` : ''}${stopped ? `${plural(left, 'video was', 'videos were')} not added.` : `${plural(left, 'video', 'videos')} couldn’t be added: see why in the list.`} You can try again; nothing is sent twice.`);
    if (scheduled()) renderBatchWhen(); else drawTimes();
    loadRecent();
  }
  deps.onSent({ to, sent, left, scheduled: f.privacy === 'scheduled' });
}

const lock = (on) => { const el = $('#bt-all'); if (el) el.disabled = on; const c = $('#f-clear'); if (c) c.disabled = on; const a = $('#f-account'); if (a) a.disabled = on; };

/* ---------- events ---------- */
/* form(): the shared answers; target(): the channel; lookUp(file); where(file): "Already uploaded"; localInput(iso);
   message(text); redraw(): the whole panel; add(): the file picker; onSent({ to, sent, left, scheduled }). */
export function bindBatch(d) {
  deps = d;
  const form = $('#yt-form');
  form.addEventListener('click', (e) => {
    const t = e.target.closest('button');
    if (!t || !batchOn() || b.sending) return;
    if (t.id === 'bt-add') deps.add();
    if (t.dataset.btAct === 'retime') {
      b.rows.forEach((r) => { r.ownTime = false; });
      t.blur();
      renderBatchWhen();
    }
    if (t.dataset.btAct === 'remove') {
      const r = rowOf(t);
      const i = b.rows.indexOf(r);
      b.rows.splice(i, 1);
      if (!batchOn()) { deps.redraw(); return; }
      rowEl(r).remove();
      assignTimes();
      drawTimes();
      $('.bt-title', rowEl(b.rows[Math.min(i, b.rows.length - 1)]))?.focus();
    }
  });
  form.addEventListener('input', (e) => {
    const k = e.target.dataset.bf;
    const r = ['title', 'description', 'tags'].includes(k) && rowOf(e.target);
    if (!r) return; // platforms.js counts after every key
    r[k] = e.target.value;
    r.touched[k] = true;
    r.error = '';
  });
  form.addEventListener('change', (e) => {
    const t = e.target;
    if (!batchOn()) return;
    if (!b.sending) deps.message(''); // it was about the answers as they were
    if (t.dataset.bf === 'sendThumb') { const r = rowOf(t); r.sendThumb = t.checked; fillRow(r); }
    if (t.dataset.bf === 'at') {
      const r = rowOf(t);
      r.at = t.value ? new Date(t.value).toISOString() : '';
      r.ownTime = true;
      r.error = '';
      assignTimes();
      drawTimes();
    }
    if (t.name === 'bt-mode') { b.mode = t.value; localStorage.setItem('pfBatchTimes', b.mode); }
    if (t.id === 'bt-start') b.start = t.value ? new Date(t.value).toISOString() : '';
    if (t.id === 'bt-gap') {
      b.gap = Math.min(168, Math.max(0.25, Number(t.value) || 4));
      t.value = b.gap;
      localStorage.setItem('pfBatchGap', String(b.gap));
    }
    if (['bt-start', 'bt-gap'].includes(t.id)) { assignTimes(); drawTimes(); }
    if (t.name === 'bt-mode') { assignTimes(); t.blur(); drawTimes(); $(`input[name=bt-mode][value=${b.mode}]`)?.focus(); }
  });
  form.addEventListener('toggle', (e) => { const r = rowOf(e.target); if (r) r.open = e.target.open; }, true);
  // Return in a row's title would send the whole form, and with it every video
  form.addEventListener('keydown', (e) => {
    if (batchOn() && e.key === 'Enter' && !e.metaKey && !e.ctrlKey && e.target.matches('input')) e.preventDefault();
  });
}
