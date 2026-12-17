/* Topic Search: type a topic, see what every database has for it. The server understands and ranks; this only shows. */
import { esc } from '/static/shared/html.js';

const $ = (s) => document.querySelector(s);
const KINDS = [ // in the order they are shown
  ['talks', 'Talks', 'talk'],
  ['moments', 'Quotes and hooks', 'quote'],
  ['footage', 'Footage', 'clip'],
  ['posts', 'Downloads', 'download'],
  ['mine', 'My videos', 'video'],
];
const LEVEL = { strong: 'Strong match', good: 'Good match', some: 'Related' };
const PAGE = 30;
const RECENT = 'topics.recent';

const state = {
  q: '', topic: '', scholar: 0, kind: '', without: [], also: [],
  browse: null, res: null, items: new Map(), page: 1, asked: 0, thinking: '', note: '',
};

const I = {
  play: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.5v13l11-6.5z"/></svg>',
  x: '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>',
};

/* ---------- small helpers ---------- */
const num = (n) => Number(n || 0).toLocaleString();
const clock = (sec) => {
  const s = Math.max(0, Math.round(sec || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return `${h ? `${h}:${String(m).padStart(2, '0')}` : m}:${String(s % 60).padStart(2, '0')}`;
};
const short = (t, n) => (t && t.length > n ? `${t.slice(0, n).replace(/\s+\S*$/, '')}…` : t || '');
let toastTimer = 0;
function toast(text) {
  $('#toast').textContent = text;
  $('#toast').classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $('#toast').classList.remove('show'), 2600);
}
async function api(path, body) {
  let r;
  try {
    r = await fetch(`/api/topics${path}`, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : undefined);
  } catch { throw new Error('The app is not running.'); }
  const d = await r.json().catch(() => null);
  if (r.status === 404 && d?.detail === 'Not Found') throw new Error('Restart the app to use Topic Search: the one that is running is older than this page.');
  if (!r.ok) throw new Error(typeof d?.detail === 'string' ? d.detail : `Error ${r.status}`);
  return d;
}

/* ---------- what is searched, kept in the address so Back works ---------- */
const searching = () => Boolean(state.q.trim() || state.topic);
function address() {
  const p = new URLSearchParams();
  if (state.q.trim()) p.set('q', state.q.trim());
  if (state.topic) p.set('topic', state.topic);
  if (state.scholar) p.set('scholar', state.scholar);
  if (state.kind) p.set('kind', state.kind);
  return `${location.pathname}${p.size ? `?${p}` : ''}`;
}
function readAddress() {
  const p = new URLSearchParams(location.search);
  Object.assign(state, { q: p.get('q') || '', topic: p.get('topic') || '', scholar: Number(p.get('scholar')) || 0,
    kind: KINDS.some(([k]) => k === p.get('kind')) ? p.get('kind') : '', without: [], also: [], note: '' });
  $('#q').value = state.q || topicName(state.topic);
}
function keep(step) {
  const to = address();
  if (to !== location.pathname + location.search) history[step ? 'pushState' : 'replaceState'](null, '', to);
}
const topicName = (id) => state.browse?.groups.flatMap((g) => g.topics).find((t) => t.id === id)?.name || '';

const recent = () => { try { return JSON.parse(localStorage.getItem(RECENT)) || []; } catch { return []; } };
function remember() {
  const q = state.q.trim();
  if (q.length > 2 && state.res && Object.values(state.res.totals).some(Boolean)) {
    localStorage.setItem(RECENT, JSON.stringify([q, ...recent().filter((x) => x.toLowerCase() !== q.toLowerCase())].slice(0, 8)));
  }
}

/* ---------- searching ---------- */
function params(extra = {}) {
  return new URLSearchParams({ q: state.q.trim(), topic: state.topic, scholar: state.scholar, kind: state.kind,
    without: state.without.join(','), also: state.also.join(','), size: PAGE, ...extra });
}

async function run({ step = false, quiet = false } = {}) {
  const mine = ++state.asked;
  $('#clear').hidden = !$('#q').value;
  keep(step);
  if (!searching() && !(state.scholar && state.kind === 'talks')) {
    state.res = null;
    state.thinking = '';
    renderMeant();
    await loadBrowse(mine);
    return;
  }
  if (!quiet) $('#view').setAttribute('aria-busy', 'true');
  try {
    const res = await api(`/search?${params()}`);
    if (mine !== state.asked) return; // typed on since
    state.res = res;
    state.page = 1;
    state.items = new Map();
    render();
    if (res.unsure && !state.also.length) think(mine);
  } catch (e) {
    if (mine !== state.asked) return;
    $('#meant').innerHTML = '';
    $('#view').innerHTML = `<p class="blank">${esc(e.message)}</p>`;
  } finally {
    if (mine === state.asked) $('#view').setAttribute('aria-busy', 'false');
  }
}

// Plain sentences: the words are searched at once, and the AI's topics are added when it has answered
async function think(mine) {
  state.thinking = 'Asking the AI on this Mac what this is about…';
  renderMeant();
  try {
    const { topics } = await api('/think', { q: state.q.trim() });
    if (mine !== state.asked) return;
    state.thinking = '';
    state.also = topics.map((t) => t.id);
    if (state.also.length) run({ quiet: true });
    else renderMeant();
  } catch (e) {
    if (mine !== state.asked) return;
    state.thinking = '';
    state.note = e.message;
    renderMeant();
  }
}

function search(q, { topic = '', step = true } = {}) {
  Object.assign(state, { q: topic ? '' : q, topic, kind: '', without: [], also: [], note: '', thinking: '' });
  $('#q').value = topic ? topicName(topic) : q;
  run({ step });
  if (step) window.scrollTo({ top: 0 });
}

/* ---------- what was understood ---------- */
function renderMeant() {
  const u = state.res?.understood;
  const el = $('#meant');
  if (!u) { el.innerHTML = ''; return; }
  const off = (id, name) => `<button type="button" data-off="${esc(id)}" aria-label="Leave out ${esc(name)}" title="Leave this out">${I.x}</button>`;
  const plain = (t) => t.name.toLowerCase().includes((t.from || '').toLowerCase());
  const chips = u.topics.map((t) => `<span class="chip ${t.suggested ? 'maybe' : ''}">${t.from && !plain(t) ? `<i>${esc(t.from)}</i> ` : ''}${esc(t.name)}${off(t.id, t.name)}</span>`);
  if (u.scholar) chips.push(`<span class="chip who">by ${esc(u.scholar.name)}</span>`);
  const words = u.words.length && !u.file ? `<span class="muted">${u.topics.length ? 'also the words' : 'the words'} ${u.words.map((w) => `“${esc(w)}”`).join(' ')}</span>` : '';
  const lead = u.file ? `File number ${esc(u.file)}` : chips.length ? 'Understood as' : '';
  const suggested = u.topics.some((t) => t.suggested) ? '<span class="muted small">Dashed ones were picked by the AI on this Mac.</span>' : '';
  el.innerHTML = [lead && `<span class="lead">${lead}</span>`, ...chips, words, suggested,
    state.thinking && `<span class="thinking"><span class="spin"></span>${esc(state.thinking)}</span>`,
    state.note && `<span class="muted small">${esc(state.note)}</span>`].filter(Boolean).join('');
}

/* ---------- results ---------- */
const key = (x) => `${x.kind}:${x.id}`;
const put = (x) => { state.items.set(key(x), x); return key(x); };
const badge = (x) => (x.match ? `<span class="lvl ${x.level}">${LEVEL[x.level]}</span>` : '');
const why = (x) => (x.why.length ? `<span class="why">${x.why.map(esc).join(' · ')}</span>` : '');
const pic = (x, cls = '') => `<button type="button" class="pic ${cls}" data-open="${put(x)}" aria-label="${x.play ? 'Play' : 'Open'} ${esc(short(x.title, 80))}">
  ${x.picture ? `<img src="${esc(x.picture)}" alt="" loading="lazy">` : ''}
  ${x.play ? `<span class="go">${I.play}</span>` : ''}${x.seconds ? `<span class="len">${clock(x.seconds)}</span>` : ''}</button>`;
const heard = (x) => (x.said ? `<button type="button" class="said" data-open="${put(x)}" data-at="${x.said.start}" title="Play from here">
  <span class="at">${clock(x.said.start)}</span><span>“${esc(short(x.said.text, 190))}”</span></button>` : '');

const CARD = {
  talks: (x) => `<article class="row">${pic(x)}<div class="txt">
    <h3><button type="button" data-open="${put(x)}">${esc(x.title)}</button></h3>
    <p class="by">${esc(x.scholar)}${x.read ? '' : ' · not analyzed yet'}</p>
    ${x.text ? `<p class="sum">${esc(short(x.text, 200))}</p>` : ''}${heard(x)}
    <p class="foot">${badge(x)}${why(x)}</p></div></article>`,
  moments: (x) => `<article class="quote"><button type="button" class="words" data-open="${put(x)}" data-at="${x.start}" title="Play from here">
      <span class="at">${I.play}${clock(x.start)}</span><span>“${esc(short(x.title, 260))}”</span></button>
    <p class="by">${x.hook ? `<span class="tag">Hook · ${esc(x.hook)}</span>` : '<span class="tag">Quote</span>'} ${esc(x.scholar)}${x.talk_title ? ` · ${esc(x.talk_title)}` : ''}</p>
    <p class="foot">${badge(x)}${why(x)}</p></article>`,
  footage: (x) => `<article class="tile-card">${pic(x, 'tall')}<h3>${esc(x.title)}</h3><p class="foot">${why(x)}</p></article>`,
  posts: (x) => `<article class="tile-card">${pic(x, 'tall')}<h3 title="${esc(x.title)}">${esc(short(x.title, 90))}</h3>
    ${x.scholar ? `<p class="by">${esc(x.scholar)}</p>` : ''}<p class="foot">${badge(x)}</p></article>`,
  mine: (x) => `<article class="row">${pic(x, 'wide')}<div class="txt">
    <h3><button type="button" data-open="${put(x)}">${esc(x.title)}</button></h3>
    <p class="by">${x.channel ? `On ${esc(x.channel)}${x.privacy ? ` · ${esc(x.privacy)}` : ''}${x.views != null ? ` · ${num(x.views)} views` : ''}` : 'Reel Generator, not on a channel'}</p>
    <p class="foot">${badge(x)}${why(x)}</p></div></article>`,
};
const NOTE = { footage: 'Clips whose picture suits the topic.', posts: 'Saved videos that are not in Scholars or your footage yet.', mine: 'What you already made about this.' };

const list = (kind, items) => `<div class="${kind === 'footage' || kind === 'posts' ? 'tiles' : kind === 'moments' ? 'quotes' : 'rows'}" data-list="${kind}">${items.map(CARD[kind]).join('')}</div>`;

function bestHTML(x) {
  return `<section class="best" aria-label="Best match">${pic(x, 'big')}<div class="txt">
    <span class="eyebrow">Best match</span>
    <h2><button type="button" data-open="${put(x)}">${esc(short(x.title, 140))}</button></h2>
    ${x.scholar ? `<p class="by">${esc(x.scholar)}</p>` : ''}
    ${x.text && x.text !== x.title ? `<p class="sum">${esc(short(x.text, 260))}</p>` : ''}${heard(x)}
    <p class="foot">${badge(x)}${why(x)}</p>
    <div class="acts"><button type="button" class="btn primary" data-open="${put(x)}">Play</button>
      ${x.open ? `<a class="btn" href="${esc(x.open)}">Open in Scholars</a>` : ''}</div></div></section>`;
}

function render() {
  renderMeant();
  const r = state.res;
  const all = Object.values(r.totals).reduce((a, b) => a + b, 0);
  if (!all) {
    $('#view').innerHTML = `<div class="blank"><b>Nothing suits this yet</b>
      <p>${state.scholar ? 'Try it with all scholars, or ' : 'Try '}another word for it, or pick a topic below.</p></div>${browseHTML()}`;
    return;
  }
  const tab = (k, name, n) => `<button type="button" data-kind="${k}" aria-pressed="${state.kind === k}">${name} <em>${num(n)}</em></button>`;
  const tabs = `<div class="tabs" role="group" aria-label="Show">${tab('', 'Best of all', all)}${KINDS.filter(([k]) => r.totals[k]).map(([k, n]) => tab(k, n, r.totals[k])).join('')}</div>`;
  if (state.kind) {
    const items = r.items[state.kind];
    $('#view').innerHTML = `${tabs}${NOTE[state.kind] ? `<p class="muted note">${NOTE[state.kind]}</p>` : ''}
      ${items.length ? list(state.kind, items) : '<p class="blank">None of these suit it.</p>'}<div id="more">${moreHTML()}</div>`;
    return;
  }
  const sections = KINDS.filter(([k]) => r.items[k].length)
    // what has a strong match comes first; otherwise the order stays
    .sort((a, b) => Boolean(r.strong[b[0]]) - Boolean(r.strong[a[0]]))
    .map(([k, name]) => {
      const items = r.items[k].filter((x) => !(r.best && key(x) === key(r.best)));
      if (!items.length) return '';
      return `<section class="sec"><div class="sec-head"><h2>${name}</h2>${NOTE[k] ? `<span class="muted">${NOTE[k]}</span>` : ''}
        ${r.totals[k] > r.items[k].length ? `<button type="button" class="link" data-kind="${k}">See all ${num(r.totals[k])}</button>` : ''}</div>${list(k, items)}</section>`;
    }).join('');
  $('#view').innerHTML = `${tabs}${r.best ? bestHTML(r.best) : ''}${sections}`;
}

const moreHTML = () => {
  const left = state.res.totals[state.kind] - state.page * PAGE;
  return left > 0 ? `<button type="button" class="btn" data-more>Show ${num(Math.min(left, PAGE))} more of ${num(left)}</button>` : '';
};
async function more(btn) {
  btn.disabled = true;
  const mine = state.asked;
  try {
    const r = await api(`/search?${params({ page: state.page + 1 })}`);
    if (mine !== state.asked) return;
    state.page += 1;
    $(`[data-list="${state.kind}"]`).insertAdjacentHTML('beforeend', r.items[state.kind].map(CARD[state.kind]).join(''));
    $('#more').innerHTML = moreHTML();
  } catch (e) { toast(e.message); btn.disabled = false; }
}

/* ---------- topics to browse ---------- */
// The Islamic date of a day, as Umm al-Qura counts it. A sighted moon can make it a day earlier or later.
const islamic = new Intl.DateTimeFormat('en-u-ca-islamic-umalqura-nu-latn', { month: 'numeric', day: 'numeric' });
function comingUp(topics) {
  const start = new Date();
  start.setHours(12, 0, 0, 0);
  const want = new Map(topics.filter((t) => t.when).map((t) => [t.when, t]));
  const out = [];
  for (let i = 0; i < 356 && out.length < 5; i += 1) {
    const d = new Date(start);
    d.setDate(d.getDate() + i);
    const part = Object.fromEntries(islamic.formatToParts(d).map((p) => [p.type, p.value]));
    for (const k of [d.getDay() === 5 ? 'friday' : '', `${part.month}-${part.day}`]) {
      if (want.has(k)) { out.push({ t: want.get(k), d, days: i }); want.delete(k); }
    }
  }
  return out;
}
const inDays = (n) => (n === 0 ? 'Today' : n === 1 ? 'Tomorrow' : n < 60 ? `In ${n} days` : `In ${Math.round(n / 30)} months`);

function browseHTML() {
  const b = state.browse;
  if (!b) return '';
  const who = b.scholars.find((s) => s.id === state.scholar);
  const soon = comingUp(b.groups.flatMap((g) => g.topics));
  const talks = (n) => (n ? `${num(n)} talk${n === 1 ? '' : 's'}` : 'No talks');
  const was = recent();
  return `${was.length && !state.res ? `<div class="recent"><span class="muted">Recent</span>${was.map((q) => `<button type="button" class="pill" data-q="${esc(q)}">${esc(q)}</button>`).join('')}</div>` : ''}
    ${who ? `<p class="scope">Topics in the talks of <b>${esc(who.name)}</b>. <button type="button" class="link" data-all-talks>See all ${num(who.talks)} talks</button></p>` : ''}
    <section class="sec"><div class="sec-head"><h2>Coming up</h2><span class="muted">Islamic dates are worked out; the moon can move them by a day.</span></div>
      <div class="soon">${soon.map(({ t, d, days }) => `<button type="button" class="day" data-topic="${t.id}"><small>${inDays(days)} · ${d.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' })}</small>
        <b>${esc(t.name)}</b><span>${talks(t.talks)}</span></button>`).join('')}</div></section>
    ${b.groups.map((g) => `<section class="group"><h2>${esc(g.name)}</h2><div class="pills">${g.topics.map((t) => `<button type="button" class="pill ${t.talks ? '' : 'none'}" data-topic="${t.id}" title="${talks(t.talks)} with this in the title or key points">${esc(t.name)}${t.talks ? ` <em>${num(t.talks)}</em>` : ''}</button>`).join('')}</div></section>`).join('')}`;
}

async function loadBrowse(mine) {
  try {
    const b = await api(`?scholar=${state.scholar}`);
    if (mine !== state.asked) return;
    state.browse = b;
    fillScholars();
    $('#view').innerHTML = browseHTML();
  } catch (e) {
    if (mine === state.asked) $('#view').innerHTML = `<p class="blank">${esc(e.message)}</p>`;
  } finally {
    if (mine === state.asked) $('#view').setAttribute('aria-busy', 'false');
  }
}
function fillScholars() {
  const el = $('#scholar');
  el.innerHTML = `<option value="0">All scholars</option>${state.browse.scholars.map((s) => `<option value="${s.id}">${esc(s.name)} (${num(s.talks)})</option>`).join('')}`;
  el.value = String(state.scholar);
  el.classList.toggle('on', Boolean(state.scholar));
}

/* ---------- one video ---------- */
function open(x, at) {
  if (!x.play) { // a reel or a video on a channel
    if (x.url) window.open(x.url, '_blank', 'noopener');
    else if (x.open) location.href = x.open;
    return;
  }
  const from = at ?? (x.kind === 'moments' ? x.start : 0);
  $('#w-video').innerHTML = `<video controls autoplay playsinline ${x.picture ? `poster="${esc(x.picture)}"` : ''} src="${esc(x.play)}${from ? `#t=${from}` : ''}"></video>`;
  $('#w-video video').addEventListener('error', () => {
    $('#w-video').innerHTML = '<p>This video can’t be played. Is the drive it is on connected?</p>';
  });
  $('#w-kind').textContent = KINDS.find(([k]) => k === x.kind)[1];
  const moment = x.kind === 'moments';
  $('#w-title').textContent = moment ? x.talk_title || x.scholar : x.title;
  $('#w-info').innerHTML = `${x.scholar ? `<p class="by">${esc(x.scholar)}</p>` : ''}
    ${moment ? `<p class="sum">“${esc(x.title)}”</p>` : x.text ? `<p class="sum">${esc(x.text)}</p>` : ''}
    ${x.said ? `<button type="button" class="said" data-jump="${x.said.start}"><span class="at">${clock(x.said.start)}</span><span>“${esc(x.said.text)}”</span></button>` : ''}
    <p class="foot">${badge(x)}${why(x)}</p><p class="muted small file">${esc(x.file || '')}</p>`;
  const number = (x.file || '').match(/\[([^\]]+)\]/)?.[1] || x.file;
  const start = moment ? `&at=${x.start}` : '';
  $('#w-acts').innerHTML = `${x.open ? `<a class="btn primary" href="${esc(x.open + start)}">Open in Scholars</a>` : ''}
    ${moment ? '<button type="button" class="btn" data-copy="quote">Copy the quote</button>' : ''}
    ${number ? '<button type="button" class="btn" data-copy="file">Copy file number</button>' : ''}
    ${x.kind === 'posts' && x.url ? `<a class="btn" href="${esc(x.url)}" target="_blank" rel="noopener">Open the post</a>` : ''}`;
  $('#w-acts').onclick = async (e) => {
    const what = e.target.closest('[data-copy]')?.dataset.copy;
    if (!what) return;
    try { await navigator.clipboard.writeText(what === 'quote' ? x.title : number); toast(what === 'quote' ? 'Quote copied' : 'File number copied'); } catch { toast('This browser did not allow copying'); }
  };
  $('#watch').showModal();
}
$('#watch').addEventListener('close', () => { $('#w-video').innerHTML = ''; });
$('#watch').addEventListener('click', (e) => {
  if (e.target === e.currentTarget || e.target.closest('#w-close')) { $('#watch').close(); return; }
  const j = e.target.closest('[data-jump]');
  const v = $('#w-video video');
  if (j && v) { v.currentTime = Number(j.dataset.jump); v.play(); }
});

/* ---------- events ---------- */
let typing = 0;
$('#q').addEventListener('input', (e) => {
  clearTimeout(typing);
  const q = e.target.value;
  $('#clear').hidden = !q;
  typing = setTimeout(() => search(q, { step: false }), 400);
});
$('#ask').addEventListener('submit', (e) => {
  e.preventDefault();
  clearTimeout(typing);
  if ($('#q').value.trim() !== state.q.trim() && $('#q').value !== topicName(state.topic)) search($('#q').value);
  else remember();
});
$('#q').addEventListener('blur', remember);
$('#clear').addEventListener('click', () => { remember(); search(''); $('#q').focus(); });
$('#scholar').addEventListener('change', (e) => {
  state.scholar = Number(e.target.value);
  e.target.classList.toggle('on', Boolean(state.scholar));
  state.kind = '';
  run({ step: true });
});
$('#meant').addEventListener('click', (e) => {
  const b = e.target.closest('[data-off]');
  if (!b) return;
  const id = b.dataset.off;
  if (id === state.topic) { search(''); return; }
  if (state.also.includes(id)) state.also = state.also.filter((x) => x !== id);
  state.without.push(id);
  run({ quiet: true });
});
$('#view').addEventListener('click', (e) => {
  const on = (s) => e.target.closest(s);
  let b;
  if ((b = on('[data-open]'))) { remember(); open(state.items.get(b.dataset.open), b.dataset.at === undefined ? undefined : Number(b.dataset.at)); }
  else if ((b = on('[data-kind]'))) { state.kind = b.dataset.kind; run({ step: true }); window.scrollTo({ top: 0 }); }
  else if ((b = on('[data-topic]'))) search('', { topic: b.dataset.topic });
  else if ((b = on('[data-q]'))) search(b.dataset.q);
  else if (on('[data-all-talks]')) { state.kind = 'talks'; run({ step: true }); }
  else if ((b = on('[data-more]'))) more(b);
});
document.addEventListener('error', (e) => { if (e.target.matches?.('.pic img')) e.target.remove(); }, true); // no picture: the plain tile stays
document.addEventListener('keydown', (e) => {
  if (e.key === '/' && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) && !$('dialog[open]')) { e.preventDefault(); $('#q').focus(); $('#q').select(); }
});
window.addEventListener('popstate', () => { readAddress(); if (state.browse) $('#scholar').value = String(state.scholar); run(); });

(async function start() {
  readAddress();
  if (searching() || state.kind) { // the topics' names and the scholars are needed first
    try { state.browse = await api(`?scholar=${state.scholar}`); fillScholars(); readAddress(); } catch { /* the search says what is wrong */ }
  }
  run();
  if (!matchMedia('(pointer: coarse)').matches) $('#q').focus();
}());
