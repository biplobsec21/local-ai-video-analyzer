/* Topic Search: type a topic, see what every database has for it. The server understands and ranks; this only shows. */
import { esc } from '/static/shared/html.js';
import { loadTrends, trendsBox, trendsClick, trendsPick } from './trends.js';

const $ = (s) => document.querySelector(s);
const KINDS = [ // in the order they are shown
  ['talks', 'Talks', 'talk'],
  ['moments', 'Quotes and hooks', 'quote'],
  ['footage', 'Footage', 'clip'],
  ['posts', 'Downloads', 'download'],
  ['mine', 'My videos', 'video'],
];
const LEVEL = { strong: 'Strong match', good: 'Good match', some: 'Related' };
const USED = { uploaded: 'Uploaded', scheduled: 'Scheduled', reel: 'In a reel', marked: 'Used' };
const PAGE = 30;
const RECENT = 'topics.recent';

const state = {
  q: '', topic: '', scholar: 0, kind: '', fresh: false, length: '', language: '', hooks: false, sort: '', without: [], also: [],
  collection: 0, list: null, browse: null, plan: null, year: false, ear: null, res: null, items: new Map(), page: 1, asked: 0, thinking: '', note: '',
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
async function api(path, body, method) {
  let r;
  try {
    r = await fetch(`/api/topics${path}`, method ? { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) } : body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : undefined);
  } catch { throw new Error('The app is not running.'); }
  const d = await r.json().catch(() => null);
  if (r.status === 404 && d?.detail === 'Not Found') throw new Error('Restart the app to use Topic Search: the one that is running is older than this page.');
  if (!r.ok) throw new Error(typeof d?.detail === 'string' ? d.detail : `Error ${r.status}`);
  if (path.startsWith('?') && !d.collections) throw new Error('Restart the app to use the new Topic Search: the one that is running is older than this page.');
  return d;
}

/* ---------- what is searched, kept in the address so Back works ---------- */
const searching = () => Boolean(state.q.trim() || state.topic);
function address() {
  const p = new URLSearchParams();
  if (state.collection) return `${location.pathname}?collection=${state.collection}`;
  if (state.q.trim()) p.set('q', state.q.trim());
  if (state.topic) p.set('topic', state.topic);
  if (state.scholar) p.set('scholar', state.scholar);
  if (state.kind) p.set('kind', state.kind);
  if (state.fresh) p.set('new', '1');
  if (state.hooks) p.set('hooks', '1');
  for (const k of ['length', 'language', 'sort']) if (state[k]) p.set(k, state[k]);
  return `${location.pathname}${p.size ? `?${p}` : ''}`;
}
function readAddress() {
  const p = new URLSearchParams(location.search);
  Object.assign(state, { collection: Number(p.get('collection')) || 0, q: p.get('q') || '', topic: p.get('topic') || '', scholar: Number(p.get('scholar')) || 0,
    kind: KINDS.some(([k]) => k === p.get('kind')) ? p.get('kind') : '', fresh: p.has('new'), hooks: p.has('hooks'), length: p.get('length') || '',
    language: p.get('language') || '', sort: p.get('sort') || '', without: [], also: [], note: '' });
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
  return new URLSearchParams({ q: state.q.trim(), topic: state.topic, scholar: state.scholar, kind: state.kind, new: state.fresh, hooks: state.hooks, length: state.length,
    language: state.language, sort: state.sort, without: state.without.join(','), also: state.also.join(','), size: PAGE, ...extra });
}

async function run({ step = false, quiet = false } = {}) {
  const mine = ++state.asked;
  $('#clear').hidden = !$('#q').value;
  keep(step);
  if (state.collection) { await loadCollection(mine); return; }
  state.list = null;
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
  Object.assign(state, { collection: 0, q: topic ? '' : q, topic, kind: '', without: [], also: [], note: '', thinking: '' });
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
  ${x.play ? `<span class="go">${I.play}</span>` : ''}${x.seconds ? `<span class="len">${clock(x.seconds)}</span>` : ''}${x.used ? `<span class="was ${x.used.state}">${USED[x.used.state]}</span>` : ''}</button>`;
const make = (x) => (x.make ? `<a class="btn small" href="${esc(x.make)}" title="Make a reel that opens with ${x.kind === 'moments' ? 'this' : 'the best hook of this talk'}">Make reel</a>` : '');
const save = (x) => `<button type="button" class="btn small save" data-keep="${put(x)}" aria-pressed="${x.kept.length > 0}" title="Keep it in a collection">${x.kept.length ? 'Saved' : 'Save'}</button>`;
const heard = (x) => (x.said ? `<button type="button" class="said" data-open="${put(x)}" data-at="${x.said.start}" title="Play from here">
  <span class="at">${clock(x.said.start)}</span><span>“${esc(short(x.said.text, 190))}”</span></button>` : '');

const seen = (x) => (x.views ? ` · ${new Intl.NumberFormat('en', { notation: 'compact' }).format(x.views)} views` : '');

const CARD = {
  talks: (x) => `<article class="row">${pic(x)}<div class="txt">
    <h3><button type="button" data-open="${put(x)}">${esc(x.title)}</button></h3>
    <p class="by">${esc(x.scholar)}${seen(x)}${x.read ? '' : ' · not analyzed yet'}</p>
    ${x.text ? `<p class="sum">${esc(short(x.text, 200))}</p>` : ''}${heard(x)}
    <p class="foot">${badge(x)}${why(x)}</p></div><div class="side">${make(x)}${save(x)}</div></article>`,
  moments: (x) => `<article class="quote"><button type="button" class="words" data-open="${put(x)}" data-at="${x.start}" title="Play from here">
      <span class="at">${I.play}${clock(x.start)}</span><span>“${esc(short(x.title, 260))}”</span></button>
    <p class="by">${x.hook ? `<span class="tag">Hook · ${esc(x.hook)}</span>` : '<span class="tag">Quote</span>'}${x.used ? ` <span class="tag was ${x.used.state}">Talk: ${USED[x.used.state].toLowerCase()}</span>` : ''} ${esc(x.scholar)}${x.talk_title ? ` · ${esc(x.talk_title)}` : ''}${state.sort === 'views' ? seen(x) : ''}</p>
    <p class="foot">${badge(x)}${why(x)}</p><div class="side">${make(x)}${save(x)}</div></article>`,
  footage: (x) => `<article class="tile-card">${pic(x, 'tall')}<h3>${esc(x.title)}</h3><p class="foot">${why(x)}</p><div class="side">${save(x)}</div></article>`,
  posts: (x) => `<article class="tile-card">${pic(x, 'tall')}<h3 title="${esc(x.title)}">${esc(short(x.title, 90))}</h3>
    ${x.scholar || x.views ? `<p class="by">${esc(x.scholar || '')}${x.scholar ? seen(x) : seen(x).slice(3)}</p>` : ''}${x.said ? `<button type="button" class="hear" data-open="${put(x)}" data-at="${x.said.start}" title="Play from here"><span class="at">${clock(x.said.start)}</span> “${esc(short(x.said.text, 70))}”</button>` : ''}<p class="foot">${badge(x)}</p><div class="side">${save(x)}</div></article>`,
  mine: (x) => `<article class="row">${pic(x, 'wide')}<div class="txt">
    <h3><button type="button" data-open="${put(x)}">${esc(x.title)}</button></h3>
    <p class="by">${x.channel ? `On ${esc(x.channel)}${x.privacy ? ` · ${esc(x.privacy)}` : ''}${x.views != null ? ` · ${num(x.views)} views` : ''}` : 'Reel Generator, not on a channel'}</p>
    <p class="foot">${badge(x)}${why(x)}</p></div></article>`,
};
const NOTE = { footage: 'Clips whose picture suits the topic.', posts: 'Saved videos that are not in Scholars or your footage yet.', mine: 'What you already made about this.' };

const FILTERS = {
  length: [['', 'Any length'], ['short', 'Under 1 minute'], ['medium', '1 to 3 minutes'], ['long', 'Over 3 minutes']],
  sort: [['', 'Best match first'], ['date', 'Newest first'], ['views', 'Most viewed first']],
};
const filtered = () => Boolean(state.fresh || state.hooks || state.length || state.language);
function filtersHTML() {
  const select = (key, label, options) => `<select data-filter="${key}" aria-label="${label}" class="${state[key] ? 'on' : ''}">${options.map(([v, name]) => `<option value="${esc(v)}" ${state[key] === v ? 'selected' : ''}>${esc(name)}</option>`).join('')}</select>`;
  const toggle = (key, name) => `<button type="button" class="toggle" data-toggle="${key}" aria-pressed="${state[key]}">${name}</button>`;
  const spoken = (state.browse?.languages || []).map((l) => [l.id, `${l.name} (${num(l.videos)})`]);
  return `<div class="filters">${toggle('fresh', 'Not used yet')}${toggle('hooks', 'Hooks only')}${select('length', 'Length of the video', FILTERS.length)}
    ${spoken.length > 1 ? select('language', 'Spoken language', [['', 'Any language'], ...spoken]) : ''}${select('sort', 'Order', FILTERS.sort)}
    ${filtered() ? '<button type="button" class="link" data-unfilter>Clear filters</button>' : ''}
    ${state.sort ? '<span class="muted small">Only good and strong matches.</span>' : ''}</div>`;
}

const list = (kind, items) => `<div class="${kind === 'footage' || kind === 'posts' ? 'tiles' : kind === 'moments' ? 'quotes' : 'rows'}" data-list="${kind}">${items.map(CARD[kind]).join('')}</div>`;

function bestHTML(x) {
  return `<section class="best" aria-label="Best match">${pic(x, 'big')}<div class="txt">
    <span class="eyebrow">Best match</span>
    <h2><button type="button" data-open="${put(x)}">${esc(short(x.title, 140))}</button></h2>
    ${x.scholar ? `<p class="by">${esc(x.scholar)}</p>` : ''}
    ${x.text && x.text !== x.title ? `<p class="sum">${esc(short(x.text, 260))}</p>` : ''}${heard(x)}
    <p class="foot">${badge(x)}${why(x)}</p>
    <div class="acts"><button type="button" class="btn primary" data-open="${put(x)}">Play</button>
      ${x.make ? `<a class="btn" href="${esc(x.make)}">Make reel</a>` : ''}${save(x).replace('btn small', 'btn')}
      ${x.open ? `<a class="btn" href="${esc(x.open)}">Open in Scholars</a>` : ''}</div></div></section>`;
}

function render() {
  renderMeant();
  const r = state.res;
  const all = Object.values(r.totals).reduce((a, b) => a + b, 0);
  if (!all) {
    $('#view').innerHTML = `${filtered() ? filtersHTML() : ''}<div class="blank"><b>Nothing suits this yet</b>
      <p>${filtered() ? '<button type="button" class="link" data-unfilter>Clear the filters</button>, or try ' : state.scholar ? 'Try it with all scholars, or ' : 'Try '}another word for it, or pick a topic below.</p></div>${browseHTML()}`;
    return;
  }
  const tab = (k, name, n) => `<button type="button" data-kind="${k}" aria-pressed="${state.kind === k}">${name} <em>${num(n)}</em></button>`;
  const strip = `<div class="tabs" role="group" aria-label="Show">${tab('', 'Best of all', all)}${KINDS.filter(([k]) => r.totals[k]).map(([k, n]) => tab(k, n, r.totals[k])).join('')}</div>`;
  const asked = r.understood.topics.filter((t) => !t.suggested).map((t) => t.name).join(' and ');
  const thin = r.thin && asked ? `<p class="thin"><b>Nothing ${filtered() || state.scholar ? 'found here' : 'in your library'} is really about ${esc(asked)} yet.</b> What you see below only mentions it or suits it as background.</p>` : '';
  const tabs = `${strip}${filtersHTML()}${thin}`;
  if (state.kind) {
    const items = r.items[state.kind];
    $('#view').innerHTML = `${tabs}${NOTE[state.kind] ? `<p class="muted note">${NOTE[state.kind]}</p>` : ''}${state.kind === 'posts' ? `<div data-ear-box>${earHTML()}</div>` : ''}
      ${items.length ? list(state.kind, items) : '<p class="blank">None of these suit it.</p>'}<div id="more">${moreHTML()}</div>`;
    if (state.kind === 'posts') loadEar();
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
  for (let i = 0; i < 356; i += 1) {
    const d = new Date(start);
    d.setDate(d.getDate() + i);
    const part = Object.fromEntries(islamic.formatToParts(d).map((p) => [p.type, p.value]));
    for (const k of [d.getDay() === 5 ? 'friday' : '', `${part.month}-${part.day}`]) {
      if (want.has(k)) { out.push({ t: want.get(k), d, days: i }); want.delete(k); }
    }
  }
  return out;
}
const READY = { ready: 'Ready', few: 'A few', none: 'Nothing yet' };
const pill = (p) => (p ? `<span class="ready ${p.state}">${READY[p.state]}</span>` : '');
const count = (n, one, more = `${one}s`) => `${num(n)} ${n === 1 ? one : more}`;
function planHTML(soon) {
  const plans = state.plan || {};
  if (!state.year) {
    return `<div class="soon">${soon.slice(0, 5).map(({ t, d, days }) => {
      const p = plans[t.id];
      return `<button type="button" class="day" data-topic="${t.id}"><small>${inDays(days)} · ${d.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' })}</small>
        <b>${esc(t.name)}</b><span>${p ? `${count(p.talks + p.posts, 'video')} not used yet` : '&nbsp;'}</span>${pill(p)}</button>`;
    }).join('')}</div>`;
  }
  const row = ({ t, d, days }) => {
    const p = plans[t.id];
    const have = p && [p.talks && count(p.talks, 'talk'), p.posts && count(p.posts, 'download'), p.hooks && count(p.hooks, 'hook')].filter(Boolean).join(', ');
    return `<li class="plan"><span class="plan-day"><b>${d.toLocaleDateString([], { day: 'numeric', month: 'short' })}</b><small>${inDays(days)}</small></span>
      <span class="plan-what"><b>${esc(t.name)}</b><small>${!p ? 'Counting…' : have ? `Not used yet: ${have}` : 'No talk or download is about this yet'}${p && p.footage ? ` · ${count(p.footage, 'footage clip')}` : ''}${p && p.made ? ` · you made ${count(p.made, 'video')}` : ''}</small></span>
      ${pill(p)}${p && p.state === 'none' ? '<a class="btn small" href="/scholars?add">Add talks</a>' : `<button type="button" class="btn small" data-topic="${t.id}" data-ready>See them</button>`}</li>`;
  };
  return `<ol class="plans">${soon.map(row).join('')}</ol>`;
}
async function loadPlan(mine) {
  const ids = comingUp(state.browse.groups.flatMap((g) => g.topics)).map((x) => x.t.id);
  try { state.plan = (await api(`/plan?topics=${ids.join(',')}`)).topics; } catch { return; } // the dates are there without it
  if (mine === state.asked && !state.res) drawPlan();
}
function drawPlan() {
  const el = $('#plan');
  if (el) el.innerHTML = planHTML(comingUp(state.browse.groups.flatMap((g) => g.topics)));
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
    <section class="sec"><div class="sec-head"><h2>Coming up</h2><span class="muted">Islamic dates are worked out; the moon can move them by a day.</span>
      <button type="button" class="link" data-year>${state.year ? 'Show less' : 'Plan the whole year'}</button></div>
      <div id="plan">${planHTML(soon)}</div></section>
    ${trendsBox()}
    ${b.collections.length ? `<section class="sec"><div class="sec-head"><h2>Your collections</h2></div><div class="pills">${b.collections.map((c) => `<button type="button" class="pill col" data-collection="${c.id}">${esc(c.name)} <em>${num(c.items)}</em></button>`).join('')}</div></section>` : ''}
    <div data-ear-box>${earHTML()}</div>${meaningHTML(b.meaning)}
    ${b.groups.map((g) => `<section class="group"><h2>${esc(g.name)}</h2><div class="pills">${g.topics.map((t) => `<button type="button" class="pill ${t.talks ? '' : 'none'}" data-topic="${t.id}" title="${talks(t.talks)} with this in the title or key points">${esc(t.name)}${t.talks ? ` <em>${num(t.talks)}</em>` : ''}</button>`).join('')}</div></section>`).join('')}`;
}

async function loadBrowse(mine) {
  try {
    const b = await api(`?scholar=${state.scholar}`);
    if (mine !== state.asked) return;
    state.browse = b;
    fillScholars();
    $('#view').innerHTML = browseHTML();
    loadPlan(mine);
    loadEar();
    loadTrends();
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

/* ---------- search by meaning ---------- */
function meaningHTML(m) {
  if (!m || (m.ready && !m.error)) return '';
  return `<p class="muted note">${m.error ? `Search by meaning is off, searching by words works. ${esc(m.error)}` : `Getting search by meaning ready: ${num(m.all - m.left)} of ${num(m.all)} done.`}</p>`;
}

/* ---------- listening to the downloads ---------- */
const takes = (sec) => (sec < 90 ? 'a minute' : sec < 5400 ? `${Math.round(sec / 60)} minutes` : `${Math.round(sec / 3600)} hours`);
function earHTML() {
  const e = state.ear;
  if (!e || (!e.left && !e.reason)) return '';
  const all = e.done + e.left;
  const bar = e.done ? `<progress max="${all}" value="${e.done}" aria-label="Downloads listened to"></progress>` : '';
  const text = e.on
    ? `<b>Listening to your downloads</b><span>${num(e.done)} of ${num(all)} heard, about ${takes(e.seconds_left)} left${e.resting ? ', resting a moment' : ''}. It takes turns with Scholars and reels, so it can take longer.</span>`
    : `<b>${e.done ? `${count(e.left, 'download')} left to listen to` : `${count(e.left, 'download')} ${e.left === 1 ? 'is' : 'are'} found by title only`}</b>
      <span>${e.reason ? `Paused: ${esc(e.reason)} ` : ''}This Mac can listen to ${e.left === 1 ? 'it' : 'them'}, so that what is said is searched too. About ${takes(e.seconds_left)} of work; you can pause at any time.</span>`;
  return `<div class="ear"><div class="ear-text">${text}${bar}</div>
    <button type="button" class="btn ${e.on ? '' : 'primary'}" data-ear="${e.on ? '' : 'on'}">${e.on ? 'Pause' : e.done ? 'Go on' : 'Start listening'}</button></div>`;
}
function drawEar() { for (const el of document.querySelectorAll('[data-ear-box]')) el.innerHTML = earHTML(); }
let earTimer = 0;
async function loadEar() {
  clearTimeout(earTimer);
  if (!$('[data-ear-box]')) return;
  if (!document.hidden) { try { state.ear = await api('/listen'); } catch { return; } drawEar(); }
  if (state.ear?.on) earTimer = setTimeout(loadEar, 6000);
}
document.addEventListener('visibilitychange', () => { if (!document.hidden && state.ear?.on) loadEar(); });

/* ---------- collections ---------- */
const SORTS = KINDS.map(([k]) => k);
async function loadCollection(mine) {
  state.res = null;
  renderMeant();
  try {
    const c = await api(`/collections/${state.collection}`);
    if (mine !== state.asked) return;
    state.list = c;
    state.items = new Map();
    renderCollection();
  } catch (e) {
    if (mine === state.asked) $('#view').innerHTML = `<p class="blank">${esc(e.message)}<br><button type="button" class="link" data-home>Back to the topics</button></p>`;
  } finally {
    if (mine === state.asked) $('#view').setAttribute('aria-busy', 'false');
  }
}
function renderCollection() {
  const c = state.list;
  const videos = c.items.some((x) => ['talks', 'moments', 'posts'].includes(x.kind));
  $('#view').innerHTML = `<div class="col-head"><button type="button" class="link" data-home>All topics</button>
      <form id="col-name"><input type="text" value="${esc(c.name)}" maxlength="80" aria-label="Name of the collection"></form>
      <div class="acts">${videos ? '<button type="button" class="btn primary" data-bucket title="To make reels of them all at once in Reel Generator">Put videos in the bucket</button>' : ''}
        <button type="button" class="btn danger" data-drop>Delete collection</button></div></div>
    ${c.items.length ? '' : '<div class="blank"><b>This collection is empty</b><p>Search for a topic and press <b>Save</b> on what you want to keep.</p></div>'}
    ${SORTS.map((k) => [k, c.items.filter((x) => x.kind === k)]).filter(([, items]) => items.length)
    .map(([k, items]) => `<section class="sec"><div class="sec-head"><h2>${KINDS.find((x) => x[0] === k)[1]}</h2></div>${list(k, items)}</section>`).join('')}
    ${c.missing.length ? `<section class="sec"><div class="sec-head"><h2>Not in your library any more</h2><button type="button" class="link" data-tidy>Take them out</button></div>
      <ul class="gone">${c.missing.map((m) => `<li>${esc(short(m.title || 'Untitled', 120))}</li>`).join('')}</ul></section>` : ''}`;
}

// Where to keep one thing: a tick for each collection, and a name for a new one
let keeping = null;
function drawKeep() {
  const all = state.browse?.collections || [];
  $('#k-title').textContent = short(keeping.title, 90);
  $('#k-list').innerHTML = all.length ? all.map((c) => `<label><input type="checkbox" value="${c.id}" ${keeping.kept.includes(c.id) ? 'checked' : ''}><span>${esc(c.name)}</span><em>${num(c.items)}</em></label>`).join('')
    : '<p class="muted">You have no collection yet. Name your first one, such as “Ramadan 2027”.</p>';
}
async function openKeep(x) {
  keeping = x;
  if (!state.browse) state.browse = await post('');
  $('#k-new').value = '';
  drawKeep();
  $('#keep').showModal();
  if (!state.browse?.collections.length) $('#k-new').focus();
}
async function keepIn(cid, on) {
  const r = await post(`/collections/${cid}/items`, { kind: keeping.kind, id: keeping.id, on });
  if (!r) { drawKeep(); return; }
  keeping.kept = r.kept;
  state.browse.collections = r.collections;
  drawKeep();
  for (const b of document.querySelectorAll('[data-keep]')) {
    if (b.dataset.keep === key(keeping)) { b.textContent = r.kept.length ? 'Saved' : 'Save'; b.setAttribute('aria-pressed', String(r.kept.length > 0)); }
  }
}
$('#k-list').addEventListener('change', (e) => keepIn(Number(e.target.value), e.target.checked));
$('#k-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const name = $('#k-new').value.trim();
  if (!name) return;
  const r = await post('/collections', { name });
  if (!r) return;
  $('#k-new').value = '';
  await keepIn(r.id, true);
});
$('#keep').addEventListener('click', (e) => { if (e.target === e.currentTarget || e.target.closest('[data-close]')) $('#keep').close(); });
$('#keep').addEventListener('close', () => { if (state.collection) run({ quiet: true }); });

async function collectionAct(b) {
  const c = state.list;
  if ('home' in b.dataset) { search(''); return; }
  if ('tidy' in b.dataset) { const r = await post(`/collections/${c.id}/tidy`, {}); if (r) { state.list = r; renderCollection(); } return; }
  if ('bucket' in b.dataset) {
    b.disabled = true;
    const r = await post(`/collections/${c.id}/bucket`, {});
    b.disabled = false;
    if (r) b.outerHTML = `<a class="btn primary" href="/reel-generator#bucket">${count(r.added, 'video')} in the bucket. Open it</a>`;
    return;
  }
  if (!('sure' in b.dataset)) { b.dataset.sure = ''; b.textContent = 'Delete it? The videos stay'; return; }
  if (await post(`/collections/${c.id}`, null, 'DELETE')) { toast(`“${c.name}” deleted`); search(''); }
}
$('#view').addEventListener('submit', async (e) => {
  if (e.target.id !== 'col-name') return;
  e.preventDefault();
  const name = e.target.querySelector('input').value.trim();
  if (name && name !== state.list.name && await post(`/collections/${state.list.id}`, { name }, 'PATCH')) { state.list.name = name; toast('Renamed'); }
  e.target.querySelector('input').blur();
});

/* ---------- one video ---------- */
const usedHTML = (x) => {
  const u = x.used;
  if (!u) return '';
  const link = (href, text, out) => `<a href="${esc(href)}"${out ? ' target="_blank" rel="noopener"' : ''}>${esc(short(text || 'Untitled', 70))}</a>`;
  return `<div class="used"><b>Used already</b>${u.videos.map((v) => `<span>${v.at && v.at * 1000 > Date.now() ? `Goes out ${new Date(v.at * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}` : 'On YouTube'}${v.channel ? `, ${esc(v.channel)}` : ''}: ${link(v.url, v.title, true)}</span>`).join('')}
    ${u.reels.map((r) => `<span>Reel${r.exported ? ', exported' : ''}: ${link(`/reel-generator#/p/${r.id}`, r.name)}</span>`).join('')}${u.by_hand ? '<span>Marked by you</span>' : ''}</div>`;
};

async function post(path, body, method) {
  try { return await api(path, body, method); } catch (e) { toast(e.message); return null; }
}
async function markUsed(x, on) {
  const r = await post('/mark', { kind: x.kind, id: x.id, on });
  if (!r) return;
  x.used = r.used;
  open(x, undefined, true);
  run({ quiet: true });
}
async function makeReel(x, own, again = false) {
  const r = await post('/reel', { id: x.id, own, again });
  if (!r) return;
  if (r.made) location.href = `/reel-generator#/p/${r.reel}`;
  else $('#w-make').innerHTML = `<span>There is a reel of this already.</span><a class="btn small primary" href="/reel-generator#/p/${r.reel}">Open it</a>
    <button type="button" class="btn small" data-make="${own ? 'own' : 'footage'}" data-again>Make another</button>`;
}

function open(x, at, again) {
  if (!x.play) { // a reel or a video on a channel
    if (x.url) window.open(x.url, '_blank', 'noopener');
    else if (x.open) location.href = x.open;
    return;
  }
  const from = at ?? (x.kind === 'moments' ? x.start : 0);
  if (!again) $('#w-video').innerHTML = `<video controls autoplay playsinline ${x.picture ? `poster="${esc(x.picture)}"` : ''} src="${esc(x.play)}${from ? `#t=${from}` : ''}"></video>`;
  if (!again) $('#w-video video').addEventListener('error', () => {
    $('#w-video').innerHTML = '<p>This video can’t be played. Is the drive it is on connected?</p>';
  });
  $('#w-kind').textContent = KINDS.find(([k]) => k === x.kind)[1];
  const moment = x.kind === 'moments';
  $('#w-title').textContent = moment ? x.talk_title || x.scholar : x.title;
  $('#w-info').innerHTML = `${x.scholar ? `<p class="by">${esc(x.scholar)}</p>` : ''}
    ${moment ? `<p class="sum">“${esc(x.title)}”</p>` : x.text ? `<p class="sum">${esc(x.text)}</p>` : ''}
    ${x.said ? `<button type="button" class="said" data-jump="${x.said.start}"><span class="at">${clock(x.said.start)}</span><span>“${esc(x.said.text)}”</span></button>` : ''}
    <p class="foot">${badge(x)}${why(x)}</p>${usedHTML(x)}<p class="muted small file">${esc(x.file || '')}</p>`;
  const number = (x.file || '').match(/\[([^\]]+)\]/)?.[1] || x.file;
  const start = moment ? `&at=${x.start}` : '';
  $('#w-make').innerHTML = '';
  const reel = x.make ? `<a class="btn primary" href="${esc(x.make)}">Make reel</a>` : x.kind === 'posts' ? '<button type="button" class="btn primary" data-make="">Make reel</button>' : '';
  const hand = x.kind !== 'mine' && (!x.used || x.used.by_hand) ? `<button type="button" class="btn" data-mark="${x.used ? '' : 'on'}">${x.used ? 'Not used after all' : 'Mark as used'}</button>` : '';
  $('#w-acts').innerHTML = `${reel}${save(x).replace('btn small', 'btn')}${x.open ? `<a class="btn" href="${esc(x.open + start)}">Open in Scholars</a>` : ''}
    ${moment ? '<button type="button" class="btn" data-copy="quote">Copy the quote</button>' : ''}
    ${number ? '<button type="button" class="btn" data-copy="file">Copy file number</button>' : ''}
    ${x.kind === 'posts' && x.url ? `<a class="btn" href="${esc(x.url)}" target="_blank" rel="noopener">Open the post</a>` : ''}${hand}`;
  $('#w-acts').onclick = async (e) => {
    if (e.target.closest('[data-keep]')) { openKeep(x); return; }
    const m = e.target.closest('[data-mark]');
    if (m) { markUsed(x, m.dataset.mark === 'on'); return; }
    if (e.target.closest('[data-make]')) {
      $('#w-make').innerHTML = `<span>Which picture?</span><button type="button" class="btn small" data-make="own">Keep this video</button>
        <button type="button" class="btn small" data-make="footage">Use my footage</button>`;
      return;
    }
    const what = e.target.closest('[data-copy]')?.dataset.copy;
    if (!what) return;
    try { await navigator.clipboard.writeText(what === 'quote' ? x.title : number); toast(what === 'quote' ? 'Quote copied' : 'File number copied'); } catch { toast('This browser did not allow copying'); }
  };
  $('#w-make').onclick = (e) => {
    const b = e.target.closest('[data-make]');
    if (!b) return;
    b.disabled = true;
    makeReel(x, b.dataset.make === 'own', 'again' in b.dataset).finally(() => { b.disabled = false; });
  };
  if (!$('#watch').open) $('#watch').showModal();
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
  state.collection = 0;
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
  if (trendsClick(e)) return;
  if ((b = on('[data-keep]'))) { remember(); openKeep(state.items.get(b.dataset.keep)); }
  else if ((b = on('[data-home], [data-bucket], [data-drop], [data-tidy]'))) collectionAct(b);
  else if ((b = on('[data-collection]'))) { state.collection = Number(b.dataset.collection); $('#q').value = ''; run({ step: true }); }
  else if ((b = on('[data-open]'))) { remember(); open(state.items.get(b.dataset.open), b.dataset.at === undefined ? undefined : Number(b.dataset.at)); }
  else if ((b = on('[data-toggle]'))) {
    const key = b.dataset.toggle;
    state[key] = !state[key];
    if (key === 'hooks') state.kind = state.hooks ? 'moments' : '';
    run({ step: true, quiet: true });
  } else if (on('[data-unfilter]')) { Object.assign(state, { fresh: false, hooks: false, length: '', language: '' }); run({ step: true, quiet: true }); }
  else if ((b = on('[data-kind]'))) { state.kind = b.dataset.kind; run({ step: true }); window.scrollTo({ top: 0 }); }
  else if ((b = on('[data-ear]'))) {
    b.disabled = true;
    post('/listen', { on: Boolean(b.dataset.ear) }).then((r) => { if (r) { state.ear = r; drawEar(); loadEar(); } else b.disabled = false; });
  } else if (on('[data-year]')) { state.year = !state.year; drawPlan(); on('[data-year]').textContent = state.year ? 'Show less' : 'Plan the whole year'; }
  else if ((b = on('[data-topic]'))) { if ('ready' in b.dataset) state.fresh = true; search('', { topic: b.dataset.topic }); }
  else if ((b = on('[data-q]'))) search(b.dataset.q);
  else if (on('[data-all-talks]')) { state.kind = 'talks'; run({ step: true }); }
  else if ((b = on('[data-more]'))) more(b);
});
$('#view').addEventListener('change', (e) => {
  if (trendsPick(e)) return;
  const key = e.target.dataset.filter;
  if (key) { state[key] = e.target.value; run({ step: true, quiet: true }); }
});
document.addEventListener('error', (e) => { if (e.target.matches?.('.pic img')) e.target.remove(); }, true); // no picture: the plain tile stays
document.addEventListener('keydown', (e) => {
  if (e.key === '/' && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) && !$('dialog[open]')) { e.preventDefault(); $('#q').focus(); $('#q').select(); }
});
window.addEventListener('popstate', () => { readAddress(); if (state.browse) $('#scholar').value = String(state.scholar); run(); });

(async function start() {
  readAddress();
  if (searching() || state.kind || state.collection) { // the topics' names and the scholars are needed first
    try { state.browse = await api(`?scholar=${state.scholar}`); fillScholars(); readAddress(); } catch { /* the search says what is wrong */ }
  }
  run();
  if (!matchMedia('(pointer: coarse)').matches) $('#q').focus();
}());
