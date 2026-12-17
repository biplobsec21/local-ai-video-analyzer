/* Scholars: talks filed by what is said, with their quotes and hooks. Clicking a quote plays the video from that moment;
   a hook (or a quote) can open a reel, which is put together here and handed to the Reel Generator. */
import { esc } from '../../shared/html.js';

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const API = '/api/scholars';

const FILTERS = ['scholar', 'topic', 'language', 'length', 'status', 'sort'];
const state = {
  view: 'talks', // talks | quotes | hooks | saved
  q: '',
  f: { scholar: '', topic: '', language: '', length: '', status: '', sort: 'newest' },
  page: 1,
  rows: [],
  total: 0,
  sum: null,
  options: null, // topics and languages
  open: null, // the talk in the panel
  maker: null, // the reel being put together from it
  seen: null, // last change the list was drawn from
};

/* ---------- helpers ---------- */
async function api(path, method = 'GET', body) {
  const res = await fetch(path.startsWith('/api/') ? path : API + path, body === undefined ? { method } : {
    method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  let data = null;
  try { data = await res.json(); } catch { /* empty body */ }
  if (!res.ok) throw new Error((data && typeof data.detail === 'string' && data.detail) || `${res.status} ${res.statusText}`);
  return data;
}
const num = (n) => Number(n || 0).toLocaleString('en-US');
const plural = (n, one) => `${num(n)} ${one}${n === 1 ? '' : 's'}`;
const words = (s) => String(s || '').replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());
function clock(sec) {
  const s = Math.max(0, Math.floor(sec || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor(s / 60) % 60;
  return `${h ? `${h}:${String(m).padStart(2, '0')}` : m}:${String(s % 60).padStart(2, '0')}`;
}
function takes(sec) {
  if (sec < 90) return 'about a minute';
  if (sec < 5400) return `about ${Math.round(sec / 60)} minutes`;
  return `about ${num(Math.round(sec / 3600))} hours`;
}
function marked(text, q) {
  const safe = esc(text);
  if (!q) return safe;
  const pattern = esc(q.trim()).replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/\s+/g, '\\s+');
  return safe.replace(new RegExp(pattern, 'gi'), (m) => `<mark>${m}</mark>`);
}
function toast(text, bad = false) {
  const t = $('#toast');
  t.textContent = text;
  t.className = `toast show${bad ? ' bad' : ''}`;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.remove('show'), bad ? 6000 : 3500);
}
function confirmBox(title, text, yes) {
  return new Promise((resolve) => {
    const dlg = $('#ask');
    $('#ask-title').textContent = title;
    $('#ask-text').textContent = text;
    $('#ask-yes').textContent = yes;
    const done = (v) => { dlg.onclose = null; if (dlg.open) dlg.close(); resolve(v); };
    $('#ask-yes').onclick = () => done(true);
    $('#ask-no').onclick = () => done(false);
    dlg.onclose = () => done(false);
    dlg.showModal();
  });
}
const tryIt = (fn) => async (...args) => { try { return await fn(...args); } catch (e) { toast(e.message, true); return undefined; } };
const titleOf = (t) => t.title || (t.origin && t.origin.title) || t.file_name;

/* ---------- summary: counts, filters, what's running ---------- */
async function refresh() {
  let s;
  try { s = await api('/summary'); } catch { return; }
  const first = !state.sum;
  state.sum = s;
  $('#empty').hidden = s.total > 0;
  $('#browse').hidden = s.total === 0;
  $('#add-btn').hidden = s.total === 0;
  $('#n-talks').textContent = num(s.total);
  $('#n-quotes').textContent = num(s.quotes);
  $('#n-hooks').textContent = num(s.hooks);
  $('[data-view="hooks"]').hidden = s.hooks === undefined; // the app was not restarted yet
  $('#n-saved').textContent = num(s.saved);
  renderNow(s);
  renderFilters(s);
  if (first || s.last_change !== state.seen) {
    state.seen = s.last_change;
    if (s.total) await load(true);
    const o = state.open;
    if (o && ['queued', 'analyzing', 'pending'].includes(o.status)) {
      const t = await api(`/talks/${o.id}`).catch(() => null);
      if (t && !state.maker && state.open && state.open.id === t.id && (t.status !== o.status || t.stage !== o.stage)) { state.open = t; renderTalk(); }
    }
  }
}

// The talks "Analyze" would queue: everything not analyzed, of the chosen scholar if there is one
function waitingTalks() {
  const people = state.sum.scholars.filter((x) => !state.f.scholar || String(x.id) === state.f.scholar);
  return people.reduce((a, x) => ({ n: a.n + x.pending, takes: a.takes + x.takes }), { n: 0, takes: 0 });
}

function renderNow(s) {
  const busy = s.counts.queued + s.counts.analyzing;
  const old = s.without_hooks; // read before hooks were looked for
  const box = $('#now');
  box.hidden = !busy && !old;
  if (box.hidden) return;
  box.classList.toggle('paused', !!s.paused);
  $('#now-spin').hidden = !!s.paused && !s.current;
  const c = s.current;
  if (s.paused && !c) {
    $('#now-title').textContent = 'Paused';
    $('#now-sub').textContent = s.paused.reason || `${plural(busy || old, 'talk')} waiting`;
  } else {
    const part = c && c.parts > 1 ? `, part ${c.part} of ${c.parts}` : '';
    $('#now-title').textContent = c ? `${c.stage === 'hooks' ? 'Finding the hook' : c.stage === 'reading' ? `Finding the main points${part}` : 'Listening'}: ${c.name}`
      : s.cooling ? 'Resting before the next talk' : 'Starting the next talk';
    $('#now-sub').textContent = s.paused ? 'Pauses after this talk' : busy ? `${plural(busy, 'talk')} left, ${takes(s.waiting.left)}`
      : `${plural(old, 'talk')} left`;
  }
  $('#now-toggle').textContent = s.paused ? 'Resume' : 'Pause';
  $('#now-cancel').hidden = !s.counts.queued;
}

function fill(sel, first, options) {
  const el = $(sel);
  const html = `<option value="">${esc(first)}</option>${options.map(([v, text]) => `<option value="${esc(v)}">${esc(text)}</option>`).join('')}`;
  if (el.dataset.html !== html) { el.innerHTML = html; el.dataset.html = html; }
}

function renderFilters(s) {
  fill('#f-scholar', 'All scholars', s.scholars.map((x) => [x.id, `${x.name} (${num(x.talks)})`]));
  fill('#f-topic', 'All topics', s.topics.map((x) => [x.id, `${words(x.id)} (${num(x.count)})`]));
  fill('#f-language', 'All languages', s.languages.map((x) => [x.id, `${x.name || x.id} (${num(x.count)})`]));
  const c = s.counts;
  fill('#f-status', 'Any state', [['done', 'Analyzed', c.done], ['active', 'In line', c.queued + c.analyzing], ['pending', 'Not analyzed', c.pending],
    ['failed', 'Failed', c.failed], ['silent', 'Nothing said', s.silent], ['copy', 'Copies', c.copy]]
    .filter((x) => x[2] || x[0] === state.f.status).map(([v, t, n]) => [v, `${t} (${num(n)})`]));
  $('#names').innerHTML = s.scholars.map((x) => `<option value="${esc(x.name)}">`).join('');
  syncControls();
}

function syncControls() {
  FILTERS.forEach((k) => {
    const el = $(`#f-${k}`);
    el.value = state.f[k];
    el.classList.toggle('on', k !== 'sort' && !!state.f[k]);
  });
  const quotes = state.view !== 'talks';
  $('#f-status').hidden = quotes;
  $('#f-sort').hidden = quotes;
  $('#f-clear').hidden = !state.q && !FILTERS.some((k) => k !== 'sort' && !(quotes && k === 'status') && state.f[k]);
  $('#edit-scholar').hidden = !state.f.scholar;
  const { n } = waitingTalks();
  $('#analyze-all').hidden = !n;
  $('#analyze-all').textContent = `Analyze ${plural(n, 'talk')}`;
  $$('[data-view]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.view === state.view)));
  $('#q').placeholder = state.view === 'hooks' ? 'Search the hooks or a file number' : quotes ? 'Search the quotes or a file number' : 'Search what was said or a file number';
}

/* ---------- the list ---------- */
let loading = 0;
async function load(keep = false) {
  const run = ++loading;
  const quotes = state.view !== 'talks';
  const size = quotes ? 40 : 30;
  if (!keep) state.page = 1;
  const p = new URLSearchParams();
  Object.entries(state.f).forEach(([k, v]) => { if (v && !(quotes && (k === 'status' || k === 'sort'))) p.set(k, v); });
  if (state.q) p.set('q', state.q);
  if (state.view === 'saved') p.set('saved', 'true');
  if (state.view === 'hooks') p.set('hooks', 'true');
  p.set('size', size);
  let rows = [];
  let total = 0;
  try {
    for (let n = 1; n <= state.page; n++) {
      p.set('page', n);
      const d = await api(`/${quotes ? 'quotes' : 'talks'}?${p}`);
      rows = rows.concat(d.quotes || d.talks);
      total = d.total;
    }
  } catch (e) { toast(e.message, true); return; }
  if (run !== loading) return; // a newer search is on its way
  state.rows = rows;
  state.total = total;
  renderList();
}

function renderList() {
  const quotes = state.view !== 'talks';
  const filtered = !$('#f-clear').hidden;
  $('#result').textContent = state.total ? `${plural(state.total, state.view === 'hooks' ? 'hook' : quotes ? 'quote' : 'talk')}${filtered ? ' found' : ''}` : '';
  const none = filtered ? 'Nothing matches. Try other words or clear the filters.'
    : state.view === 'saved' ? 'Nothing saved yet. Press Save on a quote or a hook to keep it here.'
      : state.view === 'hooks' ? 'Hooks appear here once talks are analyzed.'
        : quotes ? 'Quotes appear here once talks are analyzed.' : 'No talks here.';
  const html = !state.rows.length ? `<p class="none">${none}</p>`
    : quotes ? `<div class="quotes">${state.rows.map((q) => quoteHTML(q, true)).join('')}</div>`
      : `<div class="talks">${state.rows.map(talkHTML).join('')}</div>`;
  const box = $('#list');
  if (box.dataset.html !== html) { box.innerHTML = html; box.dataset.html = html; }
  $('#more').hidden = state.rows.length >= state.total;
}

function stateText(t) {
  if (t.status === 'failed') return `Failed: ${t.error || 'unknown problem'}`;
  if (t.status === 'queued') return 'Waiting in line';
  if (t.status === 'analyzing') return t.stage === 'reading' ? 'Finding the main points…' : 'Listening…';
  if (t.status === 'pending') return 'Not analyzed yet';
  if (t.status === 'copy') return 'The same video as another talk';
  if (!t.title) return t.speech === 'no_audio' ? 'This video has no sound' : 'Too little clear speech to summarize';
  return '';
}

function talkHTML(t) {
  const meta = [t.scholar, t.topic && words(t.topic), t.language_name, t.origin && t.origin.views ? `${num(t.origin.views)} views` : '']
    .filter(Boolean).join(' · ');
  const said = t.found || (t.quote && { start: t.quote.start_sec, text: t.quote.text });
  const note = stateText(t);
  return `<article class="talk">
    <button class="pic" type="button" data-talk="${t.id}" tabindex="-1" aria-hidden="true">
      <img loading="lazy" alt="" src="${API}/talks/${t.id}/thumb" onerror="this.remove()"><span>${clock(t.duration_sec)}</span></button>
    <div class="talk-text">
      <h3 dir="auto"><button type="button" data-talk="${t.id}">${marked(titleOf(t), state.q)}</button></h3>
      <p class="meta">${esc(meta)}</p>
      ${note ? `<p class="state${t.status === 'failed' ? ' bad' : ''}">${esc(note)}</p>` : `<p class="sum">${marked(t.summary || '', state.q)}</p>`}
      ${said ? `<button class="said" type="button" data-talk="${t.id}" data-at="${said.start}" title="Play from here">
        <span class="at">${clock(said.start)}</span><span dir="auto">${marked(said.text, state.q)}</span></button>` : ''}
    </div>
  </article>`;
}

const OPENING = 1.5; // seconds; a hook that starts before this opens the talk already
function quoteHTML(q, from = false) {
  const length = Math.round(q.end_sec - q.start_sec);
  return `<article class="quote" data-quote="${q.id}">
    ${q.hook ? `<p class="kind"><b>${esc(words(q.hook))}</b> · ${length} seconds${q.start_sec < OPENING ? ' · opens the talk already' : ''}</p>` : ''}
    <p dir="auto">${marked(q.text, from ? state.q : '')}</p>
    ${q.point ? `<p class="point">${esc(q.point)}</p>` : ''}
    <footer>
      ${from ? `<button class="from" type="button" data-talk="${q.talk_id}">${esc(q.scholar)} · ${esc(words(q.topic))}</button>` : '<span class="from"></span>'}
      <button class="btn small" type="button" data-talk="${q.talk_id}" data-at="${q.start_sec}">Play ${clock(q.start_sec)}</button>
      ${'hook' in q ? `<button class="btn small${q.hook ? ' primary' : ''}" type="button" data-make="${q.id}" data-in="${q.talk_id}" title="Make a reel that opens with this">Make reel</button>` : ''}
      <button class="btn small" type="button" data-copy>Copy</button>
      <button class="btn small save" type="button" data-save="${q.id}" aria-pressed="${!!q.saved_at}">${q.saved_at ? 'Saved' : 'Save'}</button>
    </footer>
  </article>`;
}

/* ---------- one talk ---------- */
const player = $('#player');
const openTalk = tryIt(async (id, at) => {
  if (!state.open || state.open.id !== id) {
    const t = await api(`/talks/${id}`);
    state.open = t;
    state.maker = null;
    renderTalk();
    player.hidden = !t.found;
    if (t.found) { player.poster = `${API}/talks/${id}/thumb`; player.src = `${API}/talks/${id}/stream`; } else player.removeAttribute('src');
    if (!$('#talk').open) $('#talk').showModal();
    $('#talk-body').scrollTop = 0;
  }
  if (at !== undefined) playFrom(at);
});

function playFrom(sec) {
  preview.stop();
  if (player.hidden) { toast('The video file was not found. Is the drive connected?', true); return; }
  const go = () => { player.currentTime = sec; player.play().catch(() => {}); };
  if (player.readyState) go(); else player.addEventListener('loadedmetadata', go, { once: true });
}

function renderTalk() {
  const t = state.open;
  $('#talk-title').textContent = titleOf(t);
  const o = t.origin || {};
  const meta = [t.scholar, t.topic && words(t.topic), t.language_name, clock(t.duration_sec), o.views ? `${num(o.views)} views` : ''].filter(Boolean).join(' · ');
  const note = stateText(t);
  const section = (title, html) => (html ? `<section><h3>${title}</h3>${html}</section>` : '');
  const busy = ['queued', 'analyzing'].includes(t.status);
  const url = /^https?:/.test(o.url || '') ? o.url : '';
  $('#talk-body').innerHTML = `
    <div id="maker"></div>
    <div><p class="meta">${esc(meta)}${url ? ` · <a href="${esc(url)}" target="_blank" rel="noopener noreferrer">Open the post</a>` : ''}</p>
      ${t.found ? '' : '<p class="state bad">The video file was not found. Is the drive connected?</p>'}
      ${note ? `<p class="state${t.status === 'failed' ? ' bad' : ''}">${esc(note)}</p>` : ''}
      ${t.summary ? `<p>${esc(t.summary)}</p>` : ''}</div>
    ${section('Key points', t.points.length ? `<ul>${t.points.map((p) => `<li>${esc(p)}</li>`).join('')}</ul>` : '')}
    ${section('Reels made from this talk', (t.reels || []).length ? `<div class="made">${t.reels.map((r) => `<a href="${reelURL(r.id)}">${esc(r.name)}
      <small>${esc(new Date(r.created_at * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }))}</small></a>`).join('')}</div>` : '')}
    ${section('Hooks', (t.hooks || []).map((q) => quoteHTML(q)).join(''))}
    ${section('Quotes', t.quotes.map((q) => quoteHTML(q)).join(''))}
    ${section('Parts', t.parts.length ? `<div class="rows">${t.parts.map((p) => `<button class="line" type="button" data-seek="${p.start}">
      <span class="at">${clock(p.start)}</span><span>${esc(p.title)}<small>${esc(p.summary)}</small></span></button>`).join('')}</div>` : '')}
    ${section('What was said', t.segments.length ? `<div class="rows" id="lines">${t.segments.map((s) => `<button class="line" type="button" data-seek="${s.start}">
      <span class="at">${clock(s.start)}</span><span dir="auto">${esc(s.text)}</span></button>`).join('')}</div>` : '')}
    <div class="acts">
      ${busy || t.status === 'copy' ? '' : `<button class="btn small" type="button" data-act="again">${t.status === 'done' ? 'Find quotes and hooks again' : 'Analyze'}</button>`}
      ${t.segments.length && !busy ? '<button class="btn small" type="button" data-act="listen">Listen again</button>' : ''}
      <button class="btn small" type="button" data-act="footage">Move to footage</button>
      <button class="btn small danger" type="button" data-act="remove">Remove</button>
    </div>`;
  mark = -1;
  renderMaker();
}

/* ---------- a reel that opens with the hook ---------- */
const reelURL = (id) => `/reel-generator#/p/${id}`;
const passages = () => (state.open ? [...(state.open.hooks || []), ...state.open.quotes] : []);
const stamp = (sec) => { // 1:05.3, as the time fields show it
  const tenths = Math.round(Math.max(0, sec) * 10);
  return `${clock(Math.floor(tenths / 10))}.${tenths % 10}`;
};
function seconds(text) { // "1:05.3" or "65.3"; NaN when it isn't a time
  const parts = String(text).trim().split(':');
  if (parts.length > 3 || parts.some((p, i) => !(i === parts.length - 1 ? /^\d+([.,]\d+)?$/ : /^\d+$/).test(p))) return NaN;
  return parts.reduce((sum, p) => sum * 60 + Number(p.replace(',', '.')), 0);
}

// A part of a long talk around a passage, from the start of a sentence to the end of one
function partAround(q) {
  const t = state.open;
  const [before, after] = state.options.reel.part;
  const ends = (s) => /[.!?؟۔।…]["'”’)]*$/.test(s.text);
  const near = t.segments.filter((s, i) => s.start >= q.start_sec - before && s.start <= q.start_sec && (!i || ends(t.segments[i - 1])));
  const last = t.segments.filter((s) => s.end <= q.end_sec + after && s.end >= q.end_sec && ends(s)).pop();
  return [near.length ? near[0].start : q.start_sec, last ? last.end : Math.min(t.duration_sec, q.end_sec + after)];
}

const makeFrom = tryIt(async (id, talkId) => {
  await openTalk(talkId);
  const t = state.open;
  const q = passages().find((x) => x.id === id);
  if (!t || !q) return;
  if (!t.found) { toast('The video file was not found. Is the drive connected?', true); return; }
  player.pause();
  const length = t.duration_sec || 0;
  const { long, most } = state.options.reel;
  state.maker = {
    q,
    hook: [q.start_sec, q.end_sec],
    whole: length <= long,
    canWhole: length > 0 && length + (q.end_sec - q.start_sec) <= most,
    part: q.part_end ? [q.part_start, q.part_end] : partAround(q),
    subtitles: localStorage.getItem('scholars.subtitles') === 'on', // these videos mostly have their own
    busy: false,
    made: 0,
  };
  // Right after itself the same line would only sound like a mistake
  state.maker.repeat = q.start_sec - (state.maker.whole ? 0 : state.maker.part[0]) > 3;
  renderMaker();
  $('#talk-body').scrollTop = 0;
  if ($('#mk-title')) $('#mk-title').focus();
});

// The stretches to play, in order (the server does the same: reel.plan)
function makerPlan(m = state.maker) {
  const body = m.whole ? [0, state.open.duration_sec] : m.part;
  const [a, b] = m.hook;
  if (m.repeat || b <= body[0] || a >= body[1]) return [m.hook, body];
  return [m.hook, [body[0], a], [b, body[1]]].filter(([x, y]) => y - x >= 0.3);
}

function makerProblem(m) {
  const [a, b] = m.hook;
  if (![a, b, ...(m.whole ? [] : m.part)].every(Number.isFinite)) return 'Write times like 1:05 or 1:05.3.';
  if (b - a < 0.5 || b - a > 30) return 'A hook is half a second to 30 seconds long.';
  if (!m.whole && m.part[1] - m.part[0] < 1) return 'The part has to end after it starts.';
  if (b > state.open.duration_sec + 0.1 || (!m.whole && m.part[1] > state.open.duration_sec + 0.1)) return `The talk ends at ${clock(state.open.duration_sec)}.`;
  if (makerLength(m) > state.options.reel.most) return `A reel can be up to ${state.options.reel.most / 60} minutes. Choose a shorter part.`;
  return '';
}
const makerLength = (m) => makerPlan(m).reduce((sum, [a, b]) => sum + b - a, 0);

function renderMaker() {
  const box = $('#maker');
  const m = state.maker;
  if (!box) return;
  if (!m) { box.innerHTML = ''; box.hidden = true; return; }
  box.hidden = false;
  if (m.made) {
    box.innerHTML = `<div class="maker"><h3 id="mk-title" tabindex="-1">The reel is in Reel Generator</h3>
      <p class="muted">It is being transcribed now. Check it there, then export it.</p>
      <div class="mk-foot"><button class="btn" type="button" data-mk="close">Done</button>
        <a class="btn primary" href="${reelURL(m.made)}">Open the reel</a></div></div>`;
    return;
  }
  const time = (key, i, label) => `<label>${label} <input type="text" inputmode="decimal" data-time="${key}.${i}" value="${stamp(m[key][i])}" spellcheck="false" autocomplete="off"></label>`;
  box.innerHTML = `<div class="maker">
    <h3 id="mk-title" tabindex="-1">Make a reel that opens with this</h3>
    <p class="mk-hook" dir="auto">${esc(m.q.text)}</p>
    <div class="mk-times">${time('hook', 0, 'Hook from')}${time('hook', 1, 'to')}</div>
    <fieldset><legend>Then play</legend>
      <label class="check"><input type="radio" name="mk-body" value="whole" ${m.whole ? 'checked' : ''} ${m.canWhole ? '' : 'disabled'}>
        The whole talk, from the start (${clock(state.open.duration_sec)}${m.canWhole ? '' : ', too long for a reel'})</label>
      <label class="check"><input type="radio" name="mk-body" value="part" ${m.whole ? '' : 'checked'}> A part of it</label>
      <div id="mk-part" class="mk-times" ${m.whole ? 'hidden' : ''}>${time('part', 0, 'From')}${time('part', 1, 'to')}</div>
    </fieldset>
    <label class="check"><input type="checkbox" id="mk-repeat" ${m.repeat ? 'checked' : ''}> Play the hook again where it belongs in the talk</label>
    <label class="check"><input type="checkbox" id="mk-subs" ${m.subtitles ? 'checked' : ''}> Add subtitles (leave off when the video has its own)</label>
    <p class="mk-note">Check that the hook means the same on its own as it does in the talk.</p>
    <div class="mk-foot"><span id="mk-msg" role="status"></span>
      <button class="btn" type="button" data-mk="close">Cancel</button>
      <button class="btn" type="button" data-mk="preview">Preview</button>
      <button class="btn primary" type="button" data-mk="make">Make reel</button></div>
  </div>`;
  updateMaker();
}

function updateMaker() {
  const m = state.maker;
  if (!m || m.made || !$('#mk-msg')) return;
  const problem = makerProblem(m);
  const length = problem ? 0 : makerLength(m);
  $('#mk-msg').textContent = m.busy ? 'Cutting the video…' : problem || `${clock(length)} long${length > 180 ? '. YouTube Shorts end at 3:00' : ''}`;
  $('#mk-msg').classList.toggle('bad', !!problem && !m.busy);
  $$('[data-mk="make"], [data-mk="preview"]').forEach((b) => { b.disabled = !!problem || m.busy; });
  $('#mk-part').hidden = m.whole;
}

// Plays stretches of the talk one after the other, as the reel will
const preview = {
  parts: [],
  run(parts) {
    preview.stop();
    preview.parts = parts.slice();
    preview.next();
  },
  next() {
    const [from] = preview.parts[0];
    const go = () => { player.currentTime = from; player.play().catch(() => {}); preview.frame = requestAnimationFrame(preview.watch); };
    if (player.readyState) go(); else player.addEventListener('loadedmetadata', go, { once: true });
  },
  watch() {
    if (!preview.parts.length) return;
    if (!player.seeking && player.currentTime >= preview.parts[0][1]) {
      preview.parts.shift();
      if (preview.parts.length) preview.next(); else player.pause();
      return;
    }
    preview.frame = requestAnimationFrame(preview.watch);
  },
  stop() { cancelAnimationFrame(preview.frame); preview.parts = []; },
};

const makerAct = tryIt(async (what) => {
  const m = state.maker;
  if (what === 'close') { preview.stop(); player.pause(); state.maker = null; renderMaker(); return; }
  if (what === 'preview') { preview.run(makerPlan(m)); return; }
  const talk = state.open.id;
  preview.stop();
  player.pause();
  m.busy = true;
  updateMaker();
  try {
    const { reel } = await api(`/talks/${talk}/reel`, 'POST', {
      hook_start: m.hook[0], hook_end: m.hook[1], start: m.whole ? null : m.part[0], end: m.whole ? null : m.part[1],
      repeat: m.repeat, subtitles: m.subtitles,
    });
    m.made = reel;
    const t = await api(`/talks/${talk}`);
    if (state.open && state.open.id === talk) {
      state.open = t;
      renderTalk();
      if (state.maker === m) { $('#talk-body').scrollTop = 0; $('#mk-title').focus(); }
    } else toast('The reel is in Reel Generator');
  } finally {
    m.busy = false;
    updateMaker();
  }
});

$('#talk-body').addEventListener('input', (e) => {
  const m = state.maker;
  if (!m || !e.target.closest('#maker')) return;
  const { target } = e;
  if (target.dataset.time) { const [key, i] = target.dataset.time.split('.'); m[key][i] = seconds(target.value); }
  else if (target.name === 'mk-body') m.whole = target.value === 'whole';
  else if (target.id === 'mk-repeat') m.repeat = target.checked;
  else if (target.id === 'mk-subs') { m.subtitles = target.checked; localStorage.setItem('scholars.subtitles', target.checked ? 'on' : 'off'); }
  preview.stop();
  updateMaker();
});

let mark = -1;
player.addEventListener('timeupdate', () => {
  const segs = state.open ? state.open.segments : [];
  const now = player.currentTime;
  let i = -1;
  for (let n = 0; n < segs.length && segs[n].start <= now + 0.05; n++) i = n;
  if (i === mark) return;
  const lines = $$('#lines .line');
  if (lines[mark]) lines[mark].classList.remove('on');
  if (lines[i]) lines[i].classList.add('on');
  mark = i;
});

$('#talk').addEventListener('close', () => {
  preview.stop();
  player.pause();
  player.removeAttribute('src');
  player.load();
  state.open = null;
  state.maker = null;
});

const act = tryIt(async (what) => {
  const t = state.open;
  if (what === 'again' || what === 'listen') {
    await api('/queue', 'POST', { ids: [t.id], listen: what === 'listen' });
    state.open = await api(`/talks/${t.id}`);
    renderTalk();
  } else {
    const footage = what === 'footage';
    if (!(await confirmBox(footage ? 'Move to footage?' : 'Remove this talk?', `${footage
      ? 'It goes to All videos in Footage Analyzer, not analyzed yet.' : 'It leaves Scholars.'} Its summary, saved quotes and transcript here are lost. The video file stays where it is.`,
    footage ? 'Move' : 'Remove'))) return;
    await api('/talks/remove', 'POST', { ids: [t.id], to_footage: footage });
    $('#talk').close();
    toast(footage ? 'Moved to Footage Analyzer' : 'Removed');
    state.seen = null;
  }
  await refresh();
});

const saveQuote = tryIt(async (btn) => {
  const on = btn.getAttribute('aria-pressed') !== 'true';
  const id = Number(btn.dataset.save);
  await api(`/quotes/${id}/save`, 'POST', { on });
  // The quote can show in the list and in the open talk at once
  $$(`[data-save="${id}"]`).forEach((b) => { b.setAttribute('aria-pressed', String(on)); b.textContent = on ? 'Saved' : 'Save'; });
  const at = on ? Date.now() / 1000 : null;
  state.rows.forEach((r) => { if (r.id === id && state.view !== 'talks') r.saved_at = at; });
  passages().forEach((q) => { if (q.id === id) q.saved_at = at; });
  state.sum.saved += on ? 1 : -1;
  $('#n-saved').textContent = num(state.sum.saved);
  $('#list').dataset.html = '';
});

const copyQuote = tryIt(async (btn) => {
  const id = Number(btn.closest('[data-quote]').dataset.quote);
  const q = passages().find((x) => x.id === id) || state.rows.find((x) => x.id === id);
  await navigator.clipboard.writeText(`“${q.text}”\n— ${q.scholar || state.open.scholar}`);
  toast('Quote copied');
});

/* ---------- editing ---------- */
let onSave = null;
function openEdit(title, html, save) {
  $('#edit-title').textContent = title;
  $('#edit-body').innerHTML = html;
  $('#edit-msg').textContent = '';
  onSave = save;
  $('#edit').showModal();
}
const languageOptions = (value) => `<option value="">Work it out for each video</option>${Object.entries(state.options.languages)
  .sort((a, b) => a[1].localeCompare(b[1])).map(([k, v]) => `<option value="${k}" ${k === value ? 'selected' : ''}>${esc(v)}</option>`).join('')}`;

function editTalk() {
  const t = state.open;
  openEdit('Edit talk', `
    <label class="field">Title <input id="e-title" type="text" maxlength="200" value="${esc(t.title || '')}" ${t.title ? 'required' : ''}></label>
    <label class="field">Scholar <input id="e-scholar" type="text" maxlength="120" list="names" autocomplete="off" required value="${esc(t.scholar)}"></label>
    ${t.topic ? `<label class="field">Topic <select id="e-topic">${state.options.topics.map((k) => `<option value="${k}" ${k === t.topic ? 'selected' : ''}>${esc(words(k))}</option>`).join('')}</select></label>` : ''}`,
  async () => {
    const topic = $('#e-topic');
    state.open = await api(`/talks/${t.id}`, 'PATCH', { title: $('#e-title').value.trim() || null, scholar: $('#e-scholar').value, topic: topic ? topic.value : null });
    renderTalk();
  });
}

function editScholar() {
  const s = state.sum.scholars.find((x) => String(x.id) === String(state.f.scholar));
  if (!s) return;
  openEdit('Edit scholar', `
    <label class="field">Name <input id="e-name" type="text" maxlength="120" required value="${esc(s.name)}"></label>
    <label class="field">Language they usually speak <select id="e-language">${languageOptions(s.language)}</select></label>
    <p class="muted">Used when a talk's language isn't clear, for talks analyzed from now on.</p>`,
  async () => {
    await api(`/people/${s.id}`, 'PATCH', { name: $('#e-name').value, language: $('#e-language').value || null });
    state.seen = null;
  });
}

/* ---------- adding ---------- */
const adding = {
  from: 'lists', // lists | folder
  lists: [],
  folder: null,
  chosen: new Map(), // list id -> Set of file ids, when only some of its videos are wanted
  one: null, // the list whose videos are shown: {id, name, videos}
  named: false, // the scholar's name was typed, so choosing an account leaves it alone
};
const listOf = (id) => adding.lists.find((b) => b.id === id);
const nameBox = (id) => $(`[data-name="${id}"]`);

const openAdd = tryIt(async () => {
  Object.assign(adding, { one: null, chosen: new Map(), lists: [] });
  say('');
  $('#add-cancel').textContent = 'Cancel';
  $('#add-language').innerHTML = languageOptions('');
  $('#add-lists').innerHTML = '<p class="muted">Reading your downloads…</p>';
  setFrom(adding.from);
  $('#add').showModal();
  await loadLists();
});

async function loadLists() {
  const names = new Map(adding.lists.map((b) => [b.id, nameBox(b.id)?.value])); // names typed so far stay
  adding.lists = (await api('/sources')).lists;
  for (const b of adding.lists) b.scholar = names.get(b.id) || b.scholar;
  renderLists();
}

function renderLists() {
  $('#add-lists').innerHTML = adding.lists.length ? adding.lists.map((b) => {
    const left = [b.already && `${num(b.already)} already here`, b.in_footage && `${num(b.in_footage)} in your footage`].filter(Boolean).join(', ');
    return `<div class="pick${b.new ? '' : ' off'}"><label><input type="checkbox" data-list="${b.id}" ${b.new ? '' : 'disabled'}>
      <span><b>${esc(b.name)}</b><small>${esc(words(b.platform))} · <span data-some="${b.id}"></span>${left ? ` · ${left}` : ''}</small></span></label>
      <input type="text" maxlength="120" list="names" aria-label="Scholar in ${esc(b.name)}" data-name="${b.id}" value="${esc(b.scholar)}" ${b.new ? '' : 'disabled'}>
      <button class="btn small" type="button" data-choose="${b.id}" aria-label="Choose videos from ${esc(b.name)}" ${b.new ? '' : 'disabled'}>Choose videos</button></div>`;
  }).join('') : '<p class="muted">Nothing downloaded yet. Choose a folder instead.</p>';
  for (const b of adding.lists) markList(b, adding.chosen.has(b.id));
  updateAdd();
}

/* a list's tick and line: all of its videos, or the ones chosen */
function markList(b, on) {
  const some = adding.chosen.get(b.id);
  const box = $(`[data-list="${b.id}"]`);
  box.checked = on;
  box.indeterminate = Boolean(some);
  $(`[data-some="${b.id}"]`).textContent = some ? `${num(some.size)} of ${plural(b.new, 'video')} chosen`
    : b.new ? `${plural(b.new, 'video')}, ${clock(b.seconds)} in all` : 'nothing new';
}

function setFrom(from) {
  adding.from = from;
  $$('[data-from]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.from === from)));
  showPart();
  if (from === 'folder' && !adding.folder) browseFolder('');
}

/* the lists, one list's videos, or a folder */
function showPart() {
  const one = adding.from === 'lists' ? adding.one : null;
  $('#add').classList.toggle('choosing', Boolean(one));
  $('#add-title').textContent = one ? one.name : 'Add talks';
  $('#add-from').hidden = $('#add-intro').hidden = Boolean(one);
  $('#add-lists').hidden = adding.from !== 'lists' || Boolean(one);
  $('#add-videos').hidden = $('#pv-who').hidden = !one;
  $('#add-folder').hidden = adding.from !== 'folder';
  updateAdd();
}

/* ---------- choosing single videos of a list ---------- */
async function openVideos(id) {
  const b = listOf(id);
  say('');
  adding.one = { id, name: b.name, videos: null };
  adding.named = false;
  $('#pv-q').value = '';
  $('#pv-account').innerHTML = '';
  $('#pv-scholar').value = nameBox(id).value;
  renderVideos();
  showPart();
  $('#pv-back').focus();
  await loadVideos();
}

async function loadVideos() {
  const { id } = adding.one;
  try {
    const d = await api(`/sources/${id}`);
    if (adding.one?.id !== id) return; // another list was opened meanwhile
    d.videos.sort((x, y) => (y.state === 'new') - (x.state === 'new')); // what can be added comes first
    adding.one = d;
  } catch (e) {
    if (adding.one?.id !== id) return;
    adding.one.videos = [];
    say(e.message === 'Not Found' ? 'Restart the app to choose single videos: the one that is running is older than this page.' : e.message, true);
  }
  const keep = $('#pv-account').value;
  const per = new Map();
  for (const v of adding.one.videos) if (v.state === 'new' && v.account) per.set(v.account, (per.get(v.account) || 0) + 1);
  const sel = $('#pv-account');
  sel.innerHTML = `<option value="">All accounts</option>${[...per].sort((a, b) => b[1] - a[1]).map(([a, n]) => `<option value="${esc(a)}">${esc(a)} (${num(n)})</option>`).join('')}`;
  sel.value = per.has(keep) ? keep : '';
  sel.hidden = per.size < 2;
  renderVideos();
  updateAdd();
}

const WHY = { here: 'Already here', footage: 'In your footage', missing: 'File not found' };
function shownVideos() {
  const q = $('#pv-q').value.trim().toLowerCase();
  const account = $('#pv-account').value;
  return (adding.one.videos || []).filter((v) => (!account || v.account === account) && (!q || `${v.title} ${v.account || ''} ${v.file_name || ''}`.toLowerCase().includes(q)));
}

function renderVideos() {
  const some = adding.chosen.get(adding.one.id) || new Set();
  const list = shownVideos();
  $('#pv-list').innerHTML = !adding.one.videos ? '<p class="muted">Reading the videos…</p>'
    : list.length ? list.map((v) => `<div class="pv${v.state === 'new' ? '' : ' off'}">
        <label><span class="pv-pic">${v.cover ? `<img src="/api/download/files/${v.cover}" alt="" loading="lazy">` : ''}${v.seconds ? `<em>${clock(v.seconds)}</em>` : ''}</span>
          <span class="pv-text"><b title="${esc([v.title, v.file_name !== v.title && v.file_name].filter(Boolean).join('\n'))}">${esc(v.title)}</b><small>${v.state === 'new' ? esc(v.account || '') : WHY[v.state]}</small></span>
          <input type="checkbox" data-video="${v.file_id}" ${some.has(v.file_id) ? 'checked' : ''} ${v.state === 'new' ? '' : 'disabled'}></label>
        ${v.state === 'missing' ? '' : `<button class="pv-play" type="button" data-play="${v.file_id}" title="Play" aria-label="Play ${esc(v.title)}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.5v13l11-6.5z"/></svg></button>`}</div>`).join('')
      : `<p class="muted">${adding.one.videos.length ? 'No video matches.' : ''}</p>`;
  syncVideos();
}

/* the counts and "select all", without drawing the pictures again */
function syncVideos() {
  const some = adding.chosen.get(adding.one.id) || new Set();
  const can = shownVideos().filter((v) => v.state === 'new');
  const on = can.filter((v) => some.has(v.file_id)).length;
  const all = $('#pv-all');
  all.disabled = !can.length;
  all.checked = can.length > 0 && on === can.length;
  all.indeterminate = on > 0 && on < can.length;
  $('#pv-all-text').textContent = `Select all ${plural(can.length, 'video')}${$('#pv-q').value.trim() || $('#pv-account').value ? ' shown' : ''}`;
  const time = (adding.one.videos || []).filter((v) => some.has(v.file_id)).reduce((sum, v) => sum + (v.seconds || 0), 0);
  $('#pv-count').textContent = some.size ? `${num(some.size)} chosen, ${clock(time)} in all` : '';
}

function choose(ids, on) {
  const some = new Set(adding.chosen.get(adding.one.id));
  for (const id of ids) if (on) some.add(id); else some.delete(id);
  if (some.size) adding.chosen.set(adding.one.id, some); else adding.chosen.delete(adding.one.id);
  syncVideos();
}

function playVideo(btn) { // one at a time, in place of its picture
  $('#pv-list video')?.closest('.pv').querySelector('.pv-play').removeAttribute('hidden');
  $('#pv-list video')?.remove();
  const v = document.createElement('video');
  Object.assign(v, { src: `/api/from-downloads/play/${btn.dataset.play}`, controls: true, autoplay: true, playsInline: true });
  v.addEventListener('error', () => { if (v.isConnected) { v.remove(); btn.hidden = false; say('That video can’t be played here. Is its drive connected?', true); } });
  btn.hidden = true;
  btn.closest('.pv').append(v);
}

function backToLists() {
  const b = listOf(adding.one.id);
  nameBox(b.id).value = $('#pv-scholar').value;
  adding.one = null;
  $('#pv-list').innerHTML = ''; // stops a video that plays
  say('');
  markList(b, adding.chosen.has(b.id));
  showPart();
  $(`[data-choose="${b.id}"]`).focus();
}

async function browseFolder(path) {
  try {
    const d = await api(`/api/browse?path=${encodeURIComponent(path)}`);
    adding.folder = d;
    $('#fo-path').value = d.path;
    $('#fo-up').disabled = !d.path;
    $('#fo-list').innerHTML = `${d.path ? `<p class="muted">${plural(d.video_count, 'video')} in this folder${d.in_library ? `, ${num(d.in_library)} in your footage` : ''}</p>` : ''}
      ${d.dirs.map((x) => `<button class="dir" type="button" data-dir="${esc(x.path)}">${esc(x.name)}</button>`).join('')}`;
    say('');
  } catch (e) { say(e.message, true); }
  updateAdd();
}

/* what the button adds: the list on screen, or every ticked list */
function picked() {
  if (adding.one) return adding.chosen.has(adding.one.id) ? [listOf(adding.one.id)] : [];
  // not :checked, which leaves out a half-ticked box (a list with only some videos chosen)
  return $$('[data-list]').filter((x) => x.checked).map((x) => listOf(Number(x.dataset.list)));
}
const countOf = (b) => adding.chosen.get(b.id)?.size ?? b.new;
// a list's time is known for all of it; its chosen videos get their share
const takesOf = (b) => (b.new ? (b.takes * countOf(b)) / b.new : 0);
function say(text, bad = false) {
  $('#add-msg').textContent = text;
  $('#add-msg').classList.toggle('good', !bad);
}
function updateAdd() {
  const btn = $('#add-go');
  if (adding.from === 'folder') {
    btn.disabled = !(adding.folder && adding.folder.path && $('#fo-scholar').value.trim());
    btn.textContent = 'Add this folder';
    return;
  }
  const n = picked().reduce((sum, b) => sum + countOf(b), 0);
  btn.disabled = !n || Boolean(adding.one && !$('#pv-scholar').value.trim());
  btn.textContent = n ? `Add ${plural(n, 'talk')}` : 'Add talks';
}

async function submitAdd(e) {
  e.preventDefault();
  if ($('#add-go').disabled) return;
  const analyze = $('#add-analyze').checked;
  const body = { language: $('#add-language').value || null, analyze };
  const one = adding.from === 'lists' ? adding.one : null;
  if (adding.from === 'folder') Object.assign(body, { folder: adding.folder.path, recursive: $('#fo-deep').checked, scholar: $('#fo-scholar').value });
  else {
    const lists = picked();
    body.lists = lists.map((b) => ({
      batch_id: b.id, scholar: one ? $('#pv-scholar').value : nameBox(b.id).value,
      ...(adding.chosen.has(b.id) ? { file_ids: [...adding.chosen.get(b.id)] } : {}),
    }));
    const time = lists.reduce((sum, b) => sum + takesOf(b), 0);
    if (analyze && time > 3600 && !(await confirmBox('Analyze all of them now?',
      `This takes ${takes(time)} on this Mac. You can pause at any time, and it takes turns with your footage.`, 'Add and analyze'))) return;
  }
  const btn = $('#add-go');
  btn.disabled = true;
  try {
    const r = await api('/add', 'POST', body);
    const rest = [r.already && `${num(r.already)} already here`, r.in_footage && `${num(r.in_footage)} left in your footage`, r.missing && `${num(r.missing)} not found`].filter(Boolean);
    const done = `${plural(r.added, 'talk')} added${rest.length ? ` (${rest.join(', ')})` : ''}`;
    if (one) { // stay here, for the next speaker in the same list
      adding.chosen.delete(one.id);
      adding.named = false;
      $('#add-cancel').textContent = 'Done';
      await Promise.all([loadLists(), loadVideos()]);
      say(`${done}. You can choose more.`);
    } else {
      $('#add').close();
      adding.folder = null;
      toast(done);
    }
    await refresh();
  } catch (err) { say(err.message, true); }
  updateAdd();
}

/* ---------- events ---------- */
document.addEventListener('click', (e) => {
  const on = (sel) => e.target.closest(sel);
  let b;
  if ((b = on('[data-save]'))) saveQuote(b);
  else if ((b = on('[data-copy]'))) copyQuote(b);
  else if ((b = on('[data-make]'))) makeFrom(Number(b.dataset.make), Number(b.dataset.in));
  else if ((b = on('[data-mk]'))) makerAct(b.dataset.mk);
  else if ((b = on('[data-talk]'))) openTalk(Number(b.dataset.talk), b.dataset.at === undefined ? undefined : Number(b.dataset.at));
  else if ((b = on('[data-seek]'))) playFrom(Number(b.dataset.seek));
  else if ((b = on('[data-act]'))) act(b.dataset.act);
  else if ((b = on('[data-view]'))) { state.view = b.dataset.view; syncControls(); load(); }
  else if ((b = on('[data-from]'))) setFrom(b.dataset.from);
  else if ((b = on('[data-dir]'))) browseFolder(b.dataset.dir);
  else if ((b = on('[data-choose]'))) openVideos(Number(b.dataset.choose));
  else if ((b = on('[data-play]'))) playVideo(b);
  else if ((b = on('[data-close]'))) b.closest('dialog').close();
  else if (e.target.matches('dialog')) e.target.close(); // the backdrop
});

FILTERS.forEach((k) => $(`#f-${k}`).addEventListener('change', (e) => { state.f[k] = e.target.value; syncControls(); load(); }));
let typing;
$('#q').addEventListener('input', (e) => {
  clearTimeout(typing);
  typing = setTimeout(() => { state.q = e.target.value.trim(); syncControls(); load(); }, 250);
});
$('#f-clear').addEventListener('click', () => {
  FILTERS.forEach((k) => { if (k !== 'sort') state.f[k] = ''; });
  state.q = '';
  $('#q').value = '';
  syncControls();
  load();
});
$('#more').addEventListener('click', () => { state.page++; load(true); });
$('#edit-scholar').addEventListener('click', editScholar);
$('#talk-edit').addEventListener('click', editTalk);
$('#talk-close').addEventListener('click', () => $('#talk').close());
$('#add-btn').addEventListener('click', openAdd);
$('#empty-add').addEventListener('click', openAdd);
$('#add-form').addEventListener('submit', submitAdd);
$('#add').addEventListener('input', (e) => {
  const t = e.target;
  if (t.dataset.list) { // the whole list, or none of it
    adding.chosen.delete(Number(t.dataset.list));
    markList(listOf(Number(t.dataset.list)), t.checked);
  } else if (t.dataset.video) choose([Number(t.dataset.video)], t.checked);
  else if (t.id === 'pv-all') {
    choose(shownVideos().filter((v) => v.state === 'new').map((v) => v.file_id), t.checked);
    renderVideos();
  } else if (t.id === 'pv-q') renderVideos();
  else if (t.id === 'pv-account') {
    if (t.value && !adding.named) $('#pv-scholar').value = t.value;
    renderVideos();
  } else if (t.id === 'pv-scholar') adding.named = true;
  updateAdd();
});
$('#add').addEventListener('close', () => { $('#pv-list').innerHTML = ''; }); // stops a video that plays
$('#pv-back').addEventListener('click', backToLists);
$('#pv-q').addEventListener('keydown', (e) => { if (e.key === 'Enter') e.preventDefault(); });
$('#fo-up').addEventListener('click', () => browseFolder((adding.folder && adding.folder.parent) || ''));
$('#fo-places').addEventListener('click', () => browseFolder(''));
$('#fo-path').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); browseFolder(e.target.value.trim()); } });
$('#edit-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  try { await onSave(); $('#edit').close(); await refresh(); } catch (err) { $('#edit-msg').textContent = err.message; }
});
$('#analyze-all').addEventListener('click', tryIt(async () => {
  const { n, takes: time } = waitingTalks();
  if (time > 3600 && !(await confirmBox(`Analyze ${plural(n, 'talk')}?`,
    `This takes ${takes(time)} on this Mac. You can pause at any time, and it takes turns with your footage.`, 'Analyze'))) return;
  await api('/queue', 'POST', { status: 'pending', scholar: Number(state.f.scholar) || 0 });
  await refresh();
}));
$('#now-toggle').addEventListener('click', tryIt(async () => { await api(`/queue/${state.sum.paused ? 'resume' : 'pause'}`, 'POST'); await refresh(); }));
$('#now-cancel').addEventListener('click', tryIt(async () => {
  if (!(await confirmBox('Clear the queue?', 'Waiting talks stay in Scholars, not analyzed. The one running now finishes.', 'Clear queue'))) return;
  await api('/queue/cancel', 'POST');
  await refresh();
}));
document.addEventListener('keydown', (e) => {
  if (e.key === '/' && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) && !$('dialog[open]')) { e.preventDefault(); $('#q').focus(); }
});

(async function start() {
  try { state.options = await api('/options'); } catch (e) { toast(e.message, true); return; }
  await refresh();
  const ask = new URLSearchParams(location.search);
  if (ask.has('add')) { history.replaceState(null, '', location.pathname); openAdd(); }
  if (Number(ask.get('talk'))) { // a link from Topic Search
    history.replaceState(null, '', location.pathname);
    const make = ask.get('make'); // a quote's number, or "best": the talk's first hook
    if (make) {
      await openTalk(Number(ask.get('talk')));
      const q = passages().find((x) => x.id === Number(make)) || passages()[0];
      if (q) makeFrom(q.id, state.open.id);
      else if (state.open) toast('No hook or quote was found in this talk, so there is nothing to open a reel with.', true);
    } else openTalk(Number(ask.get('talk')), ask.has('at') ? Number(ask.get('at')) : undefined);
  }
  (function tick() {
    const busy = state.sum && !state.sum.paused && state.sum.counts.queued + state.sum.counts.analyzing + (state.sum.without_hooks || 0);
    setTimeout(async () => { if (!document.hidden) await refresh(); tick(); }, busy ? 3000 : 12000);
  }());
}());
