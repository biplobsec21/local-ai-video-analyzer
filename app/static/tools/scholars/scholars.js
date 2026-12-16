/* Scholars: talks filed by what is said, with their quotes. Clicking a quote plays the video from that moment. */
import { esc } from '../../shared/html.js';

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const API = '/api/scholars';

const FILTERS = ['scholar', 'topic', 'language', 'length', 'status', 'sort'];
const state = {
  view: 'talks', // talks | quotes | saved
  q: '',
  f: { scholar: '', topic: '', language: '', length: '', status: '', sort: 'newest' },
  page: 1,
  rows: [],
  total: 0,
  sum: null,
  options: null, // topics and languages
  open: null, // the talk in the panel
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
  $('#n-saved').textContent = num(s.saved);
  renderNow(s);
  renderFilters(s);
  if (first || s.last_change !== state.seen) {
    state.seen = s.last_change;
    if (s.total) await load(true);
    const o = state.open;
    if (o && ['queued', 'analyzing', 'pending'].includes(o.status)) {
      const t = await api(`/talks/${o.id}`).catch(() => null);
      if (t && state.open && state.open.id === t.id && (t.status !== o.status || t.stage !== o.stage)) { state.open = t; renderTalk(); }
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
  const box = $('#now');
  box.hidden = !busy;
  if (!busy) return;
  box.classList.toggle('paused', !!s.paused);
  $('#now-spin').hidden = !!s.paused && !s.current;
  const c = s.current;
  if (s.paused && !c) {
    $('#now-title').textContent = 'Paused';
    $('#now-sub').textContent = s.paused.reason || `${plural(busy, 'talk')} waiting`;
  } else {
    const part = c && c.parts > 1 ? `, part ${c.part} of ${c.parts}` : '';
    $('#now-title').textContent = c ? `${c.stage === 'reading' ? `Finding the main points${part}` : 'Listening'}: ${c.name}`
      : s.cooling ? 'Resting before the next talk' : 'Starting the next talk';
    $('#now-sub').textContent = s.paused ? 'Pauses after this talk' : `${plural(busy, 'talk')} left, ${takes(s.waiting.left)}`;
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
  $('#q').placeholder = quotes ? 'Search the quotes' : 'Search what was said';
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
  $('#result').textContent = state.total ? `${plural(state.total, quotes ? 'quote' : 'talk')}${filtered ? ' found' : ''}` : '';
  const none = filtered ? 'Nothing matches. Try other words or clear the filters.'
    : state.view === 'saved' ? 'No saved quotes yet. Press Save on a quote to keep it here.'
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

function quoteHTML(q, from = false) {
  return `<article class="quote" data-quote="${q.id}">
    <p dir="auto">${marked(q.text, from ? state.q : '')}</p>
    ${q.point ? `<p class="point">${esc(q.point)}</p>` : ''}
    <footer>
      ${from ? `<button class="from" type="button" data-talk="${q.talk_id}">${esc(q.scholar)} · ${esc(words(q.topic))}</button>` : '<span class="from"></span>'}
      <button class="btn small" type="button" data-talk="${q.talk_id}" data-at="${q.start_sec}">Play ${clock(q.start_sec)}</button>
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
    renderTalk();
    player.hidden = !t.found;
    if (t.found) { player.poster = `${API}/talks/${id}/thumb`; player.src = `${API}/talks/${id}/stream`; } else player.removeAttribute('src');
    if (!$('#talk').open) $('#talk').showModal();
    $('#talk-body').scrollTop = 0;
  }
  if (at !== undefined) playFrom(at);
});

function playFrom(sec) {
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
    <div><p class="meta">${esc(meta)}${url ? ` · <a href="${esc(url)}" target="_blank" rel="noopener noreferrer">Open the post</a>` : ''}</p>
      ${t.found ? '' : '<p class="state bad">The video file was not found. Is the drive connected?</p>'}
      ${note ? `<p class="state${t.status === 'failed' ? ' bad' : ''}">${esc(note)}</p>` : ''}
      ${t.summary ? `<p>${esc(t.summary)}</p>` : ''}</div>
    ${section('Key points', t.points.length ? `<ul>${t.points.map((p) => `<li>${esc(p)}</li>`).join('')}</ul>` : '')}
    ${section('Quotes', t.quotes.map((q) => quoteHTML(q)).join(''))}
    ${section('Parts', t.parts.length ? `<div class="rows">${t.parts.map((p) => `<button class="line" type="button" data-seek="${p.start}">
      <span class="at">${clock(p.start)}</span><span>${esc(p.title)}<small>${esc(p.summary)}</small></span></button>`).join('')}</div>` : '')}
    ${section('What was said', t.segments.length ? `<div class="rows" id="lines">${t.segments.map((s) => `<button class="line" type="button" data-seek="${s.start}">
      <span class="at">${clock(s.start)}</span><span dir="auto">${esc(s.text)}</span></button>`).join('')}</div>` : '')}
    <div class="acts">
      ${busy || t.status === 'copy' ? '' : `<button class="btn small" type="button" data-act="again">${t.status === 'done' ? 'Find quotes again' : 'Analyze'}</button>`}
      ${t.segments.length && !busy ? '<button class="btn small" type="button" data-act="listen">Listen again</button>' : ''}
      <button class="btn small" type="button" data-act="footage">Move to footage</button>
      <button class="btn small danger" type="button" data-act="remove">Remove</button>
    </div>`;
  mark = -1;
}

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
  player.pause();
  player.removeAttribute('src');
  player.load();
  state.open = null;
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
  if (state.open) state.open.quotes.forEach((q) => { if (q.id === id) q.saved_at = at; });
  state.sum.saved += on ? 1 : -1;
  $('#n-saved').textContent = num(state.sum.saved);
  $('#list').dataset.html = '';
});

const copyQuote = tryIt(async (btn) => {
  const id = Number(btn.closest('[data-quote]').dataset.quote);
  const q = (state.open ? state.open.quotes : []).find((x) => x.id === id) || state.rows.find((x) => x.id === id);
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
const adding = { from: 'lists', lists: [], folder: null };

const openAdd = tryIt(async () => {
  $('#add-msg').textContent = '';
  $('#add-language').innerHTML = languageOptions('');
  $('#add-lists').innerHTML = '<p class="muted">Reading your downloads…</p>';
  setFrom(adding.from);
  $('#add').showModal();
  adding.lists = (await api('/sources')).lists;
  $('#add-lists').innerHTML = adding.lists.length ? adding.lists.map((b) => {
    const left = [b.already && `${num(b.already)} already here`, b.in_footage && `${num(b.in_footage)} in your footage`].filter(Boolean).join(', ');
    return `<div class="pick${b.new ? '' : ' off'}"><label><input type="checkbox" data-list="${b.id}" ${b.new ? '' : 'disabled'}>
      <span><b>${esc(b.name)}</b><small>${esc(words(b.platform))} · ${b.new ? `${plural(b.new, 'video')}, ${clock(b.seconds)} in all` : 'nothing new'}${left ? ` · ${left}` : ''}</small></span></label>
      <input type="text" maxlength="120" list="names" aria-label="Scholar in ${esc(b.name)}" data-name="${b.id}" value="${esc(b.scholar)}" ${b.new ? '' : 'disabled'}></div>`;
  }).join('') : '<p class="muted">Nothing downloaded yet. Choose a folder instead.</p>';
  updateAdd();
});

function setFrom(from) {
  adding.from = from;
  $$('[data-from]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.from === from)));
  $('#add-lists').hidden = from !== 'lists';
  $('#add-folder').hidden = from !== 'folder';
  if (from === 'folder' && !adding.folder) browseFolder('');
  updateAdd();
}

async function browseFolder(path) {
  try {
    const d = await api(`/api/browse?path=${encodeURIComponent(path)}`);
    adding.folder = d;
    $('#fo-path').value = d.path;
    $('#fo-up').disabled = !d.path;
    $('#fo-list').innerHTML = `${d.path ? `<p class="muted">${plural(d.video_count, 'video')} in this folder${d.in_library ? `, ${num(d.in_library)} in your footage` : ''}</p>` : ''}
      ${d.dirs.map((x) => `<button class="dir" type="button" data-dir="${esc(x.path)}">${esc(x.name)}</button>`).join('')}`;
    $('#add-msg').textContent = '';
  } catch (e) { $('#add-msg').textContent = e.message; }
  updateAdd();
}

const picked = () => $$('[data-list]:checked').map((x) => adding.lists.find((b) => b.id === Number(x.dataset.list)));
function updateAdd() {
  const btn = $('#add-go');
  if (adding.from === 'folder') {
    btn.disabled = !(adding.folder && adding.folder.path && $('#fo-scholar').value.trim());
    btn.textContent = 'Add this folder';
    return;
  }
  const n = picked().reduce((sum, b) => sum + b.new, 0);
  btn.disabled = !n;
  btn.textContent = n ? `Add ${plural(n, 'talk')}` : 'Add talks';
}

async function submitAdd(e) {
  e.preventDefault();
  const analyze = $('#add-analyze').checked;
  const body = { language: $('#add-language').value || null, analyze };
  if (adding.from === 'folder') Object.assign(body, { folder: adding.folder.path, recursive: $('#fo-deep').checked, scholar: $('#fo-scholar').value });
  else {
    const lists = picked();
    body.lists = lists.map((b) => ({ batch_id: b.id, scholar: $(`[data-name="${b.id}"]`).value }));
    const time = lists.reduce((sum, b) => sum + b.takes, 0);
    if (analyze && time > 3600 && !(await confirmBox('Analyze all of them now?',
      `This takes ${takes(time)} on this Mac. You can pause at any time, and it takes turns with your footage.`, 'Add and analyze'))) return;
  }
  const btn = $('#add-go');
  btn.disabled = true;
  try {
    const r = await api('/add', 'POST', body);
    $('#add').close();
    adding.folder = null;
    const rest = [r.already && `${num(r.already)} already here`, r.in_footage && `${num(r.in_footage)} left in your footage`, r.missing && `${num(r.missing)} not found`].filter(Boolean);
    toast(`${plural(r.added, 'talk')} added${rest.length ? ` (${rest.join(', ')})` : ''}`);
    await refresh();
  } catch (err) { $('#add-msg').textContent = err.message; }
  updateAdd();
}

/* ---------- events ---------- */
document.addEventListener('click', (e) => {
  const on = (sel) => e.target.closest(sel);
  let b;
  if ((b = on('[data-save]'))) saveQuote(b);
  else if ((b = on('[data-copy]'))) copyQuote(b);
  else if ((b = on('[data-talk]'))) openTalk(Number(b.dataset.talk), b.dataset.at === undefined ? undefined : Number(b.dataset.at));
  else if ((b = on('[data-seek]'))) playFrom(Number(b.dataset.seek));
  else if ((b = on('[data-act]'))) act(b.dataset.act);
  else if ((b = on('[data-view]'))) { state.view = b.dataset.view; syncControls(); load(); }
  else if ((b = on('[data-from]'))) setFrom(b.dataset.from);
  else if ((b = on('[data-dir]'))) browseFolder(b.dataset.dir);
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
$('#add').addEventListener('input', updateAdd);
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
  if (new URLSearchParams(location.search).has('add')) { history.replaceState(null, '', location.pathname); openAdd(); }
  (function tick() {
    const busy = state.sum && !state.sum.paused && state.sum.counts.queued + state.sum.counts.analyzing;
    setTimeout(async () => { if (!document.hidden) await refresh(); tick(); }, busy ? 3000 : 12000);
  }());
}());
