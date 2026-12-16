/* Footage focus: library categories and topic words ("flower", "mosque") that a reel's footage suggestions
   favour, or with "only" are limited to. The same picker is in the bulk panel and in the editor's Footage tab.
   The value is settings.footage = { categories: [...], topics: [...], only: bool }. */
import { api, esc, send } from './common.js';

export const EMPTY = { categories: [], topics: [], only: false, original: false };
const words = (s) => String(s).replace(/_/g, ' ');
const title = (s) => { const w = words(s); return w[0].toUpperCase() + w.slice(1); };

export const FAVOURITES = 'favourites'; // the videos marked with the heart in Footage Analyzer, chosen like a category
let options = null; // { favourites: count, custom: [{id, name, count}] (made by hand), categories: [{id, count}], topics: [{id, count}], total }
const isCustom = (id) => id.startsWith('custom:');
const catTitle = (id) => (isCustom(id) ? options?.custom?.find((c) => c.id === id)?.name || (options ? 'Deleted category' : 'My category') : title(id));
export async function loadOptions() {
  if (!options) {
    try { options = await api('/footage-focus'); } catch { options = { custom: [], categories: [], topics: [], total: 0 }; }
  }
  return options;
}
/* A video was marked or unmarked here: keep the picker's number right without asking again. */
export function bumpFavourites(by) { if (options) options.favourites = Math.max(0, (options.favourites || 0) + by); }

export const isSet = (f) => !!(f && (f.categories?.length || f.topics?.length));

export function summary(f) {
  if (!isSet(f)) return 'Follows the transcript';
  const liked = f.categories.includes(FAVOURITES); // first, as their footage is
  const parts = [...(liked ? ['♥ Favourites'] : []), ...f.categories.filter((c) => c !== FAVOURITES).map(catTitle), ...f.topics];
  return `${parts.slice(0, 3).join(', ')}${parts.length > 3 ? ` +${parts.length - 3}` : ''}${f.only ? ' · only these' : ''}`;
}

/* How many analyzed videos the focus covers; asked of the server, a moment after the last change. */
let countTimer = null;
export function countLater(f, done) {
  clearTimeout(countTimer);
  if (!isSet(f)) { done(null); return; }
  countTimer = setTimeout(async () => {
    try { done((await send('/footage-focus/count', 'POST', { footage: f })).count); } catch { done(null); }
  }, 250);
}

export function focusHtml(f, count = null) {
  f = f || EMPTY;
  const o = options || { categories: [], topics: [] };
  const cats = o.categories.filter((c) => c.count || f.categories.includes(c.id));
  const custom = o.custom || [];
  // one that was deleted since still shows while chosen, so it can be switched off
  const mine = [...custom, ...f.categories.filter((id) => isCustom(id) && !custom.some((c) => c.id === id)).map((id) => ({ id, count: 0 }))];
  const known = new Set(o.topics.map((t) => t.id));
  const topics = [...o.topics, ...f.topics.filter((t) => !known.has(t)).map((id) => ({ id, count: null }))];
  const chip = (attr, id, label, n, on) => `<button type="button" class="fc-chip ${on ? 'on' : ''}" ${attr}="${esc(id)}" aria-pressed="${on}">
      ${esc(label)}${n != null ? `<em>${n}</em>` : ''}</button>`;
  const set = isSet(f);
  const liked = f.categories.includes(FAVOURITES);
  return `
    <p class="fc-label">Favourites <span class="muted">${o.favourites ? 'footage you marked with the heart: used first where it fits what is said' : 'press the heart on footage you like, then choose it here'}</span></p>
    <div class="fc-chips">${o.favourites || liked ? chip('data-fcat', FAVOURITES, '♥ Favourites', o.favourites || 0, liked)
      : '<span class="muted small">None yet.</span>'}</div>
    ${mine.length ? `<p class="fc-label">My categories</p>
    <div class="fc-chips">${mine.map((c) => chip('data-fcat', c.id, catTitle(c.id), c.count, f.categories.includes(c.id))).join('')}</div>` : ''}
    <p class="fc-label">Categories</p>
    <div class="fc-chips">${cats.length ? cats.map((c) => chip('data-fcat', c.id, title(c.id), c.count, f.categories.includes(c.id))).join('')
      : '<span class="muted small">No analyzed footage yet.</span>'}</div>
    <p class="fc-label">Topics <span class="muted">found in your footage, or type your own</span></p>
    <div class="fc-chips">${topics.map((t) => chip('data-ftopic', t.id, words(t.id), t.count, f.topics.includes(t.id))).join('')}
      <input class="fc-add" data-fadd type="text" maxlength="30" placeholder="+ topic, then Return" aria-label="Add a topic"></div>
    <label class="fc-only"><input type="checkbox" data-fonly ${f.only ? 'checked' : ''} ${set ? '' : 'disabled'}>
      <span>Only use this footage <small class="muted">otherwise it's just preferred, and other matches still show up</small></span></label>
    <p class="fc-sum muted small">${set ? `${count == null ? '…' : count} analyzed video${count === 1 ? '' : 's'} in this focus.
      <button type="button" class="link" data-fclear>Clear</button>` : 'Nothing chosen: footage is matched to what is said, as before.'}</p>`;
}

/* The focus after a click, key or change in the picker; null when the event wasn't for it. */
export function focusEvent(e, f) {
  f = { ...EMPTY, ...(f || {}) };
  const t = e.target;
  const toggle = (list, v) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);
  let next = null;
  if (e.type === 'click') {
    const cat = t.closest('[data-fcat]');
    const topic = t.closest('[data-ftopic]');
    if (cat) next = { ...f, categories: toggle(f.categories, cat.dataset.fcat) };
    else if (topic) next = { ...f, topics: toggle(f.topics, topic.dataset.ftopic) };
    else if (t.closest('[data-fclear]')) next = { ...EMPTY };
  } else if (e.type === 'keydown' && t.matches('[data-fadd]') && (e.key === 'Enter' || e.key === ',')) {
    e.preventDefault();
    const v = t.value.toLowerCase().replace(/[_,]/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 30);
    if (v.length >= 2 && !f.topics.includes(v)) next = { ...f, topics: [...f.topics, v].slice(0, 12) };
    t.value = '';
  } else if (e.type === 'change' && t.matches('[data-fonly]')) {
    next = { ...f, only: t.checked };
  }
  if (next && !isSet(next)) next.only = false;
  return next;
}
