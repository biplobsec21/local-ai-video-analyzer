/* Footage focus: library categories and topic words ("flower", "mosque") that a reel's footage suggestions
   favour, or with "only" are limited to. The same picker is in the bulk panel and in the editor's Footage tab.
   The value is settings.footage = { categories: [...], topics: [...], only: bool }. */
import { api, esc, send } from './common.js';

export const EMPTY = { categories: [], topics: [], only: false, original: false };
const words = (s) => String(s).replace(/_/g, ' ');
const title = (s) => { const w = words(s); return w[0].toUpperCase() + w.slice(1); };

let options = null; // { categories: [{id, count}], topics: [{id, count}], total }
export async function loadOptions() {
  if (!options) {
    try { options = await api('/footage-focus'); } catch { options = { categories: [], topics: [], total: 0 }; }
  }
  return options;
}

export const isSet = (f) => !!(f && (f.categories?.length || f.topics?.length));

export function summary(f) {
  if (!isSet(f)) return 'Follows the transcript';
  const parts = [...f.categories.map(title), ...f.topics];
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
  const known = new Set(o.topics.map((t) => t.id));
  const topics = [...o.topics, ...f.topics.filter((t) => !known.has(t)).map((id) => ({ id, count: null }))];
  const chip = (attr, id, label, n, on) => `<button type="button" class="fc-chip ${on ? 'on' : ''}" ${attr}="${esc(id)}" aria-pressed="${on}">
      ${esc(label)}${n != null ? `<em>${n}</em>` : ''}</button>`;
  const set = isSet(f);
  return `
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
