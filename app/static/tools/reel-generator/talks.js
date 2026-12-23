/* Scholars on the reel list: a pill for each, and the picked ones' talks in place of the reels, each ready to become a
   reel. A talk that was made into a reel stays where it is and shows how far it got. */
import { $, STAGES, clock, esc, send, toast } from './common.js';

const API = '/api/scholars';
const PAGE = 30;
const MOST = 500; // drafts made at once
const EVERY = 30000; // ms between two looks at the scholars
const SHORT = 180; // seconds: a longer reel is no YouTube Short
const saved = (key, or) => localStorage.getItem(key) ?? or;

const st = {
  scholars: [], reels: {}, at: 0, // reel id -> scholar id
  picked: new Set(), side: 'talks', // talks | reels
  q: '', topic: '', length: '', sort: 'newest',
  rows: null, total: 0, topics: [], error: '', loading: false,
  ticked: new Map(), busy: new Set(), // talks being handed over
  best: saved('rgTalkBest', '1') === '1', original: saved('rgTalkOriginal', '1') === '1',
};
let cards = new Map(); // talk id -> its HTML as drawn
let deps = null;
let last = [[], () => '']; // what the page gave draw()

const num = (n) => Number(n).toLocaleString('en-US');
const plural = (n, one) => `${num(n)} ${one}${n === 1 ? '' : 's'}`;
const words = (s) => String(s || '').replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());
const initials = (name) => { const w = name.replace(/\.\w+$/, '').split(/\s+/).filter((x) => !/^(dr|sheikh|shaykh|mufti|imam)\.?$/i.test(x)); return ((w[0]?.[0] || '') + (w[1]?.[0] || '')).toUpperCase(); };
// Most talks have words on the picture already; library footage has none
const subtitles = () => saved(st.original ? 'rgTalkSubsOwn' : 'rgTalkSubsFootage', st.original ? '0' : '1') === '1';
const bestOf = (t) => (st.best ? t.best : null);
const secondsOf = (t) => bestOf(t)?.seconds || t.duration_sec || 0;
const icon = (d) => `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
const SPARK = icon('<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5L18 18M6 18l2.5-2.5M15.5 8.5L18 6"/>');

export const isPicked = () => st.picked.size > 0;
export const isOpen = () => isPicked() && st.side === 'talks';
export const fits = (id) => !isPicked() || st.picked.has(st.reels[id]);
export const pickNone = () => { st.picked.clear(); st.ticked.clear(); };

async function get(path) {
  const r = await fetch(API + path);
  const d = await r.json().catch(() => null);
  if (!r.ok) throw new Error((typeof d?.detail === 'string' && d.detail) || `${r.status} ${r.statusText}`);
  return d;
}

export async function loadScholars(now = false) {
  if (!now && Date.now() - st.at < EVERY) return;
  st.at = Date.now();
  try {
    const d = await get('/speakers');
    st.scholars = d.scholars;
    st.reels = d.reels;
    for (const id of st.picked) if (!st.scholars.some((s) => s.id === id)) st.picked.delete(id);
  } catch { /* no Scholars, or the app wasn't restarted since this was added: no pills */ }
}

let run = 0;
async function load(more = false) {
  const mine = ++run;
  if (!more) { st.rows = null; st.error = ''; }
  st.loading = true;
  draw();
  const p = new URLSearchParams([...st.picked].map((id) => ['scholar', id]));
  for (const k of ['q', 'topic', 'length', 'sort']) if (st[k]) p.set(k, st[k]);
  p.set('size', PAGE);
  p.set('offset', more ? st.rows.filter((t) => !t.reel_id).length : 0); // the ones made meanwhile are no longer counted
  try {
    const d = await get(`/for-reels?${p}`);
    if (mine !== run) return;
    const had = new Set((more ? st.rows : []).map((t) => t.id));
    st.rows = [...(more ? st.rows : []), ...d.talks.filter((t) => !had.has(t.id))];
    st.total = d.total;
    st.topics = d.topics;
  } catch (e) {
    if (mine !== run) return;
    if (more) toast(e.message, { bad: true }); else { st.rows = []; st.error = e.message; }
  }
  st.loading = false;
  draw();
}

/* ---------- drawing ---------- */
const setHTML = (el, html) => { if (el.dataset.was !== html) { el.innerHTML = html; el.dataset.was = html; return true; } return false; };

function pillsHTML(projects) {
  const made = (id) => projects.filter((p) => st.reels[p.id] === id).length;
  return `<span class="tk-label" id="tk-label">Scholars</span>
    ${st.scholars.map((s) => { const n = made(s.id); return `<button type="button" class="tk-pill" data-scholar="${s.id}" aria-pressed="${st.picked.has(s.id)}"
      title="${esc(s.name)}: ${plural(s.talks, 'talk')}${n ? `, ${plural(n, 'reel')} made` : ''}"><i aria-hidden="true">${esc(initials(s.name))}</i>${esc(s.name)} <small>${num(s.talks)}</small></button>`; }).join('')}
    ${isPicked() ? '<button type="button" class="lb-clear" data-tk="none">Clear</button>' : ''}`;
}

function sideHTML(projects) {
  const n = projects.filter((p) => fits(p.id)).length;
  const b = (side, text, count) => `<button type="button" data-tk-side="${side}" aria-pressed="${st.side === side}">${text}${count}</button>`;
  return `<div class="lb-switch">${b('talks', 'Talks to make reels of', '')}${b('reels', 'Reels made', ` <small>${num(n)}</small>`)}</div>`;
}

const option = (value, text, on) => `<option value="${esc(value)}" ${on ? 'selected' : ''}>${esc(text)}</option>`;
function toolsHTML() {
  const topics = st.topics.some((t) => t.id === st.topic) || !st.topic ? st.topics : [{ id: st.topic, count: 0 }, ...st.topics];
  const seg = (key, on, a, b) => `<div class="lb-switch tk-seg"><button type="button" data-tk-set="${key}" data-v="1" aria-pressed="${on}" title="${a[1]}">${a[0]}</button>
    <button type="button" data-tk-set="${key}" data-v="0" aria-pressed="${!on}" title="${b[1]}">${b[0]}</button></div>`;
  return `<select data-tk-f="topic" aria-label="Topic" class="${st.topic ? 'on' : ''}">${option('', 'All topics', !st.topic)}${topics.map((t) => option(t.id, `${words(t.id)} (${num(t.count)})`, t.id === st.topic)).join('')}</select>
    <select data-tk-f="length" aria-label="Length" class="${st.length ? 'on' : ''}">${[['', 'Any length'], ['short', 'Under 1½ min'], ['medium', '1½ to 10 min'], ['long', 'Over 10 min']].map(([v, t]) => option(v, t, v === st.length)).join('')}</select>
    <select data-tk-f="sort" aria-label="Order">${[['newest', 'Newest first'], ['shortest', 'Shortest first'], ['longest', 'Longest first']].map(([v, t]) => option(v, t, v === st.sort)).join('')}</select>
    <div class="tk-how" role="group" aria-label="How each reel is made"><span class="tk-label">Each reel</span>
      ${seg('best', st.best, ['Best part', 'Opens with the strongest line of the talk. A talk that is too long for a Short is cut to the part around that line'], ['Whole talk', 'The talk from start to end, as it is'])}
      ${seg('original', st.original, ['Scholar’s video', 'Keeps the video of the talk'], ['Library footage', 'Only the voice is used, with footage from your library that fits what is said'])}
      <label class="tk-check"><input type="checkbox" data-tk="subs" ${subtitles() ? 'checked' : ''}> Subtitles</label>
      ${st.original && subtitles() ? '<small class="muted">Many of these videos have words on them already</small>' : ''}</div>`;
}

function card(t, projects, jobLine) {
  const p = t.reel_id && projects.find((x) => x.id === t.reel_id);
  const best = bestOf(t);
  const length = secondsOf(t);
  const busy = st.busy.has(t.id);
  const stage = p && (STAGES[p.stage] || STAGES.waiting);
  const meta = [`${clock(t.duration_sec, false)} talk`, esc(t.scholar), esc(words(t.topic))].filter(Boolean).join('<i aria-hidden="true">·</i>');
  const link = `/scholars?talk=${t.id}`;
  const what = t.reel_id
    ? `<div class="lb-where">${stage ? `<span class="badge ${stage.tone}">${['busy', 'wait'].includes(stage.tone) ? '<span class="dot"></span>' : ''}${stage.label}</span>` : '<span class="badge wait">In line</span>'}${p?.note ? `<span class="note">${esc(p.note)}</span>` : ''}</div>${p ? jobLine(p) : ''}`
    : `<p class="tk-hook" dir="auto">${best ? `<b>Opens with</b> “${esc(best.text)}”` : `<span class="muted">${st.best && !t.best ? 'No separate opening line, so it plays as it is' : 'Plays from start to end'}</span>`}</p>`;
  const action = t.reel_id
    ? (p && (p.segments || p.stage === 'ready' || p.stage === 'exported') ? `<a class="btn small lb-next" href="#/p/${t.reel_id}">Open reel</a>` : '')
    : `<span class="tk-len ${length > SHORT ? 'long' : ''}" title="${length > SHORT ? 'Longer than 3 minutes: not a YouTube Short' : 'How long the reel will be'}">${clock(length, false)} reel</span>
      <button type="button" class="btn small lb-next" data-tk-make="${t.id}" ${busy || !t.found ? 'disabled' : ''} ${t.found ? '' : 'title="The video file was not found. Is the drive connected?"'}>${busy ? 'Adding…' : 'Generate reel'}</button>`;
  return `<article class="proj tk-card ${st.ticked.has(t.id) ? 'on' : ''}" data-talk="${t.id}">
    <label class="proj-art tk-art"><img src="${API}/talks/${t.id}/thumb" alt="" loading="lazy">
      ${t.reel_id ? '' : `<input type="checkbox" data-tk-tick="${t.id}" ${st.ticked.has(t.id) ? 'checked' : ''} ${t.found ? '' : 'disabled'} aria-label="Select ${esc(t.title)}">`}</label>
    <div class="proj-main"><h3 class="proj-name"><a href="${link}" title="Listen to it in Scholars">${esc(t.title)}</a></h3><p class="meta">${meta}</p>${what}</div>
    <div class="proj-actions">${action}</div></article>`;
}

function drawCards(list, projects, jobLine) {
  if (!st.rows || !st.rows.length) {
    cards = new Map();
    const none = st.error ? `<b>The talks could not be read</b><span>${esc(st.error)}</span>`
      : st.q || st.topic || st.length ? '<b>No talk matches</b><button type="button" class="btn small" data-tk="reset">Show all talks</button>' : '<b>Every talk here is a reel already</b>';
    setHTML(list, st.rows ? `<div class="lb-none">${none}</div>` : Array.from({ length: 5 }, () => '<div class="proj tk-skel"><span class="proj-art"></span><span class="tk-line"></span></div>').join(''));
    return;
  }
  delete list.dataset.was;
  const next = new Map(st.rows.map((t) => [t.id, card(t, projects, jobLine)]));
  const same = cards.size && [...cards.keys()].every((id, i) => st.rows[i]?.id === id); // only longer: keep what is there
  if (!same) { list.innerHTML = ''; cards = new Map(); }
  for (const [id, html] of next) {
    if (cards.get(id) === html) continue;
    const tpl = document.createElement('template');
    tpl.innerHTML = html;
    const el = list.querySelector(`[data-talk="${id}"]`);
    const at = el?.contains(document.activeElement) && document.activeElement.matches('input') ? 'input' : null;
    if (el) el.replaceWith(tpl.content.firstElementChild); else list.append(tpl.content.firstElementChild);
    if (at) list.querySelector(`[data-talk="${id}"] ${at}`)?.focus();
  }
  cards = next;
}

export function draw(projects = last[0], jobLine = last[1]) {
  last = [projects, jobLine];
  const pills = $('#scholars');
  pills.hidden = !st.scholars.length;
  if (!pills.dataset.built) { pills.innerHTML = '<div class="tk-pills" role="group" aria-labelledby="tk-label"></div><div class="tk-side"></div>'; pills.dataset.built = '1'; }
  const focus = document.activeElement?.closest?.('#scholars button');
  const again = focus && ['scholar', 'tkSide'].filter((k) => focus.dataset[k]).map((k) => `[data-${k === 'scholar' ? k : 'tk-side'}="${focus.dataset[k]}"]`)[0];
  setHTML(pills.firstElementChild, pillsHTML(projects));
  setHTML(pills.lastElementChild, isPicked() ? sideHTML(projects) : '');
  if (again && !pills.contains(document.activeElement)) $(again, pills)?.focus();

  const box = $('#talks');
  box.hidden = !isOpen();
  if (box.hidden) return;
  if (!box.dataset.built) {
    box.innerHTML = `<div class="lb-tools" role="search"><label class="lb-find">${icon('<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/>')}
        <input id="tk-find" type="search" placeholder="Search what is said in the talks" aria-label="Search the talks" autocomplete="off" spellcheck="false"><kbd aria-hidden="true">/</kbd></label>
        <div id="tk-tools"></div></div>
      <div id="tk-head"></div><div id="tk-list" class="projects"></div><div id="tk-more"></div><div id="tk-bar" role="region" aria-label="Selected talks"></div>`;
    box.dataset.built = '1';
  }
  if (document.activeElement !== $('#tk-find')) $('#tk-find').value = st.q;
  const on = document.activeElement?.closest?.('#tk-tools [data-tk-set], #tk-tools [data-tk]');
  if (setHTML($('#tk-tools'), toolsHTML()) && on) {
    $(on.dataset.tkSet ? `#tk-tools [data-tk-set="${on.dataset.tkSet}"][data-v="${on.dataset.v}"]` : '#tk-tools [data-tk="subs"]')?.focus();
  }
  const open = (st.rows || []).filter((t) => !t.reel_id && t.found);
  const all = open.length > 0 && open.every((t) => st.ticked.has(t.id));
  const left = st.total - (st.rows || []).filter((t) => t.reel_id).length;
  setHTML($('#tk-head'), st.rows?.length ? `<label class="tk-check"><input type="checkbox" data-tk="all" ${all ? 'checked' : ''} ${open.length ? '' : 'disabled'}> Select the ${num(open.length)} shown</label>
    <span class="muted">${plural(Math.max(0, left), 'talk')} without a reel</span>` : '');
  drawCards($('#tk-list'), projects, jobLine);
  const more = st.rows && open.length < left && !st.error;
  setHTML($('#tk-more'), more ? `<button type="button" class="btn" data-tk="more" ${st.loading ? 'disabled' : ''}>${st.loading ? 'Loading…' : 'Show more talks'}</button>` : '');
  const n = st.ticked.size;
  const sum = [...st.ticked.values()].reduce((s, t) => s + secondsOf(t), 0);
  setHTML($('#tk-bar'), n ? `<span><b>${plural(n, 'talk')} selected</b> <span class="muted">${clock(sum, false)} of reels</span></span>
    <button type="button" class="btn" data-tk="clear">Clear</button>
    <button type="button" class="btn primary" data-tk="make" ${st.busy.size ? 'disabled' : ''}>${SPARK} ${st.busy.size ? 'Adding…' : `Generate ${plural(n, 'reel')}`}</button>` : '');
}

/* ---------- making the reels ---------- */
async function make(list) {
  if (!list.length) return;
  if (list.length > MOST) { toast(`Up to ${MOST} reels at once. Unselect some.`, { bad: true }); return; }
  list.forEach((t) => st.busy.add(t.id));
  draw();
  const names = [...new Set(list.map((t) => t.scholar))];
  try {
    const r = await send('/bulk', 'POST', {
      name: names.length === 1 ? names[0] : 'Scholars', source_kind: 'scholars', batch: list.length > 1, original: st.original,
      settings: { subtitles: { show: subtitles() }, ...(st.original ? { dim: 0 } : {}) },
      items: list.map((t) => ({ path: t.file_path, title: t.title, language: t.language, parts: bestOf(t)?.parts || null })),
    });
    const { made } = await send('/sources/made', 'POST', { paths: list.map((t) => t.file_path) });
    for (const t of list) {
      if (!made[t.file_path]) continue;
      for (const x of st.rows || []) if (x.id === t.id) x.reel_id = made[t.file_path];
      st.ticked.delete(t.id);
    }
    const why = [...new Set(r.skipped.map((s) => s.reason.toLowerCase()))].join(', ');
    if (r.created.length) toast(`Generating ${plural(r.created.length, 'reel')}${r.skipped.length ? `. ${r.skipped.length} left out: ${why}` : ''}`);
    else toast(`No reel was made: ${why || 'nothing to do'}`, { bad: true });
    await loadScholars(true);
  } catch (e) {
    toast(e.message, { bad: true });
  }
  list.forEach((t) => st.busy.delete(t.id));
  deps.refresh();
}

/* ---------- events ---------- */
export function bind(d) {
  deps = d;
  $('#scholars').addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.scholar) {
      const id = Number(b.dataset.scholar);
      if (!isPicked()) st.side = 'talks';
      if (!st.picked.delete(id)) st.picked.add(id);
      st.topic = '';
      for (const [k, t] of st.ticked) if (!st.picked.has(t.scholar_id)) st.ticked.delete(k);
      if (isPicked()) load();
    } else if (b.dataset.tk === 'none') pickNone();
    else if (b.dataset.tkSide) st.side = b.dataset.tkSide;
    deps.redraw();
  });
  const box = $('#talks');
  let typing = 0;
  box.addEventListener('input', (e) => {
    if (e.target.id !== 'tk-find') return;
    st.q = e.target.value.trim();
    clearTimeout(typing);
    typing = setTimeout(load, 250);
  });
  box.addEventListener('change', (e) => {
    const d_ = e.target.dataset;
    if (d_.tkF) { st[d_.tkF] = e.target.value; load(); return; }
    if (d_.tkTick) {
      const id = Number(d_.tkTick);
      if (e.target.checked) st.ticked.set(id, st.rows.find((t) => t.id === id)); else st.ticked.delete(id);
    } else if (d_.tk === 'all') {
      for (const t of st.rows) if (!t.reel_id && t.found) { if (e.target.checked) st.ticked.set(t.id, t); else st.ticked.delete(t.id); }
    } else if (d_.tk === 'subs') localStorage.setItem(st.original ? 'rgTalkSubsOwn' : 'rgTalkSubsFootage', e.target.checked ? '1' : '0');
    else return;
    draw();
  });
  box.addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.tkMake) make(st.rows.filter((t) => t.id === Number(b.dataset.tkMake)));
    else if (b.dataset.tkSet) {
      st[b.dataset.tkSet] = b.dataset.v === '1';
      localStorage.setItem(b.dataset.tkSet === 'best' ? 'rgTalkBest' : 'rgTalkOriginal', b.dataset.v);
      draw();
    } else if (b.dataset.tk === 'more') load(true);
    else if (b.dataset.tk === 'clear') { st.ticked.clear(); draw(); }
    else if (b.dataset.tk === 'make') make([...st.ticked.values()]);
    else if (b.dataset.tk === 'reset') { Object.assign(st, { q: '', topic: '', length: '' }); $('#tk-find').value = ''; load(); }
  });
}
