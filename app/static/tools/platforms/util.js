/* Small helpers shared by Platforms (platforms.js, library.js) and Exported Items: icons, calls to the server, texts,
   the question box and the side panel. */
import { esc } from '../../shared/html.js';

export const $ = (sel, root = document) => root.querySelector(sel);
export const API = '/api/platforms';

/* ---------- icons ---------- */
export const svg = (d, cls = 'ic') => `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
const GLYPH = {
  youtube: '<rect x="3" y="6" width="18" height="12" rx="4"/><path d="M10.5 9.5l4 2.5-4 2.5z"/>',
  facebook: '<path d="M14.5 21v-7.5h2.6l.4-3.2h-3V8.4c0-.9.3-1.5 1.6-1.5h1.6V4.1A21 21 0 0015.4 4c-2.3 0-3.9 1.4-3.9 4v2.3H9v3.2h2.5V21"/>',
  tiktok: '<path d="M14 4v10.5a3.5 3.5 0 11-3.5-3.5M14 4c.5 2.5 2.2 4 5 4.2"/>',
  instagram: '<rect x="4" y="4" width="16" height="16" rx="5"/><circle cx="12" cy="12" r="3.6"/><circle cx="16.6" cy="7.4" r=".6"/>',
};
export const I = {
  ext: '<path d="M14 5h5v5M19 5l-8 8M17 14v4a1 1 0 01-1 1H6a1 1 0 01-1-1V8a1 1 0 011-1h4"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  warn: '<path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17h.01"/>',
  lock: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 018 0v3"/>',
  file: '<path d="M14 3H7a2 2 0 00-2 2v14a2 2 0 002 2h10a2 2 0 002-2V8z"/><path d="M14 3v5h5"/>',
  up: '<path d="M12 16V4m0 0l-4 4m4-4l4 4M4 16v2a2 2 0 002 2h12a2 2 0 002-2v-2"/>',
  refresh: '<path d="M20 11a8 8 0 00-14.6-4.5L4 8M4 4v4h4M4 13a8 8 0 0014.6 4.5L20 16m0 4v-4h-4"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  folder: '<path d="M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2z"/>',
  eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
  globe: '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5c2.6 2.5 3.8 5.3 3.8 8.5s-1.2 6-3.8 8.5c-2.6-2.5-3.8-5.3-3.8-8.5s1.2-6 3.8-8.5z"/>',
  link: '<path d="M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
  mail: '<rect x="3" y="5" width="18" height="14" rx="2.5"/><path d="M3.5 7l8.5 6 8.5-6"/>',
  spark: '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5L18 18M6 18l2.5-2.5M15.5 8.5L18 6"/>',
  img: '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="9" cy="10" r="1.8"/><path d="M21 16l-5-5-8 8"/>',
  map: '<path d="M9 4L3 6v14l6-2 6 2 6-2V4l-6 2z"/><path d="M9 4v14M15 6v14"/>',
  trash: '<path d="M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/>',
  gear: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2.2"/><circle cx="9" cy="17" r="2.2"/>',
  list: '<path d="M4 6h16M4 11h10M4 16h7"/><path d="M16 13.5l4.5 2.8-4.5 2.7z"/>',
  down: '<path d="M6 9l6 6 6-6"/>',
  next: '<path d="M9 6l6 6-6 6"/>',
  left: '<path d="M15 6l-6 6 6 6"/>',
  text: '<path d="M5 7h14M5 12h14M5 17h9"/>',
  pen: '<path d="M5 19l1-4L16 5l3 3L9 18z"/><path d="M14 7l3 3"/>',
};
export const icon = (n) => svg(I[n] || '');
export const glyph = (p) => svg(GLYPH[p] || '');

/* ---------- the server ---------- */
export async function api(path, opts = {}) {
  let res;
  try {
    res = await fetch(path.startsWith('/api/') ? path : API + path, opts);
  } catch {
    throw new Error('The app isn’t answering. Check that it is still running, then try again.');
  }
  let data = null;
  try { data = await res.json(); } catch { /* empty */ }
  if (!res.ok) {
    const err = new Error((data && typeof data.detail === 'string' && data.detail) || `${res.status} ${res.statusText}`);
    err.status = res.status;
    throw err;
  }
  return data;
}
export const send = (path, method, body) => api(path, {
  method, headers: { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body),
});

/* Web pages open in the system browser through the server: the desktop app's window can't open them itself. */
export function openExternal(url) {
  send('/open', 'POST', { url }).catch(() => window.open(url, '_blank', 'noopener'));
}
export const ext = (url, label, cls = 'btn small') => `<a class="${cls}" href="${esc(url)}" data-ext>${label} ${icon('ext')}</a>`;

/* ---------- texts ---------- */
const nf = new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 });
export const count = (n) => (n == null ? '—' : nf.format(n));
export const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
export function bytes(n) {
  if (n == null) return '';
  const u = ['B', 'KB', 'MB', 'GB'];
  let i = 0;
  while (n >= 1000 && i < u.length - 1) { n /= 1000; i += 1; }
  return `${n.toFixed(n >= 100 || i === 0 ? 0 : 1)} ${u[i]}`;
}
export function ago(at) {
  const t = typeof at === 'number' ? at * 1000 : Date.parse(at);
  if (!t) return '';
  const s = (Date.now() - t) / 1000;
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  if (s < 86400 * 30) return `${Math.floor(s / 86400)} d ago`;
  return new Date(t).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
}
export function secs(d) {
  if (!d) return '';
  const total = Math.round(d);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`;
}
export const when = (at) => new Date(at).toLocaleString(undefined, { weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit', hour12: true });

/* ---------- drawing ---------- */
/* Put html in el only when it changed, and keep the keyboard focus on the same control (by data-k or id): the page
   polls, and redrawing would otherwise drop the focus every few seconds. */
const drawn = new WeakMap();
export function paint(el, html) {
  if (!el || drawn.get(el) === html) return;
  const f = el.contains(document.activeElement) ? document.activeElement : null;
  const sel = f?.dataset.k ? `[data-k="${CSS.escape(f.dataset.k)}"]` : f?.id ? `#${CSS.escape(f.id)}` : '';
  el.innerHTML = html;
  drawn.set(el, html);
  if (sel) $(sel, el)?.focus({ preventScroll: true });
}

export function toast(text, bad = false) {
  const t = $('#toast');
  // a dialog covers everything under it, so the message is shown inside the one on top
  const top = [...document.querySelectorAll('dialog[open]')].pop();
  if (t.parentElement !== (top || document.body)) (top || document.body).append(t);
  t.textContent = text;
  t.classList.toggle('bad', bad);
  t.classList.add('show');
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { t.classList.remove('show'); document.body.append(t); }, bad ? 7000 : 3500);
}

export function ask(title, text, yes) {
  const d = $('#ask');
  $('#ask-title').textContent = title;
  $('#ask-text').textContent = text;
  $('#ask-yes').textContent = yes;
  d.showModal();
  return new Promise((resolve) => {
    const done = (v) => { d.close(); resolve(v); };
    $('#ask-yes').onclick = () => done(true);
    $('#ask-no').onclick = () => done(false);
    d.oncancel = () => resolve(false);
  });
}

/* ---------- the side panel ----------
   One <dialog> slides in from the right for a video, the last sync, or the channel's settings. Each kind is a function
   that returns { title, body } or null (nothing to show any more: the panel closes). */
const kinds = {};
const side = { kind: '', arg: null, from: null };
export const sideKind = (name, fn) => { kinds[name] = fn; };

export function openSide(kind, arg = null) {
  const d = $('#side');
  if (!d.open) side.from = document.activeElement;
  Object.assign(side, { kind, arg });
  renderSide();
  if (!side.kind) return;
  if (!d.open) d.showModal();
  $('.side-body', d).scrollTop = 0;
}

export function renderSide() {
  if (!side.kind) return;
  const d = $('#side');
  const view = kinds[side.kind](side.arg);
  if (!view) { closeSide(); return; }
  // don't redraw under someone typing
  if (d.open && d.contains(document.activeElement) && document.activeElement.matches('input, textarea')) return;
  $('#side-title').textContent = view.title;
  paint($('.side-body', d), view.body);
}

export function closeSide() {
  const d = $('#side');
  side.kind = '';
  if (d.open) d.close();
}

export function bindSide() {
  const d = $('#side');
  d.addEventListener('click', (e) => { if (e.target === d || e.target.closest('#side-close')) closeSide(); });
  d.addEventListener('close', () => {
    side.kind = '';
    // the control that opened it may have been redrawn meanwhile
    const k = side.from?.dataset?.k;
    if (k && !side.from.isConnected) $(`[data-k="${CSS.escape(k)}"]`)?.focus({ preventScroll: true });
    side.from = null;
  });
}
