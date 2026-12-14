/* Small helpers shared by the Reel Generator's views. */
export { esc } from '../../shared/html.js';

export const API = '/api/reel-generator';
export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

export class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

export async function api(path, opts = {}) {
  const res = await fetch(path.startsWith('/api/') ? path : API + path, opts);
  let data = null;
  try { data = await res.json(); } catch { /* empty body */ }
  if (!res.ok) throw new ApiError((data && typeof data.detail === 'string' && data.detail) || `${res.status} ${res.statusText}`, res.status);
  return data;
}

export const send = (path, method, body) => api(path, {
  method, headers: { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body),
});

export function toast(text, { bad = false, action = null } = {}) {
  const t = $('#toast');
  t.textContent = text;
  if (action) {
    const b = document.createElement('button');
    b.className = 'toast-btn';
    b.textContent = action.label;
    b.addEventListener('click', () => { action.run(); t.classList.remove('show'); });
    t.append(b);
  }
  t.classList.toggle('bad', bad);
  t.classList.toggle('has-action', !!action);
  t.classList.add('show');
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.remove('show'), bad || action ? 7000 : 3500);
}

export function confirmBox(title, text, yes) {
  return new Promise((resolve) => {
    const dlg = $('#ask');
    $('#ask-title').textContent = title;
    $('#ask-text').textContent = text;
    $('#ask-yes').textContent = yes;
    const done = (v) => { dlg.close(); cleanup(); resolve(v); };
    const onYes = () => done(true);
    const onNo = () => done(false);
    const onCancel = (e) => { e.preventDefault(); done(false); };
    function cleanup() {
      $('#ask-yes').removeEventListener('click', onYes);
      $('#ask-no').removeEventListener('click', onNo);
      dlg.removeEventListener('cancel', onCancel);
    }
    $('#ask-yes').addEventListener('click', onYes);
    $('#ask-no').addEventListener('click', onNo);
    dlg.addEventListener('cancel', onCancel);
    dlg.showModal();
  });
}

/* 0:07.4 style for the editor; 1:05 for lists */
export function clock(t, tenths = true) {
  t = Math.max(0, t || 0);
  const m = Math.floor(t / 60);
  const s = t - m * 60;
  return tenths ? `${m}:${s.toFixed(1).padStart(4, '0')}` : `${m}:${String(Math.floor(s)).padStart(2, '0')}`;
}

/* "under a minute left" / "about 3 min left" for an export's ETA in seconds. */
export function timeLeft(eta) {
  if (!eta) return '';
  return eta < 60 ? 'under a minute left' : `about ${Math.round(eta / 60)} min left`;
}

export function ago(ts) {
  const s = Date.now() / 1000 - ts;
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(ts * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
}

/* Clip video 0 is a reel's own video (a reel that keeps its picture instead of library footage): the editor says
   which reel is open, so thumb(0) and stream(0) point at that reel's file. */
let ownReel = null;
export const setOwnReel = (id) => { ownReel = id; };
export const ownStill = (id) => `${API}/projects/${id}/original.jpg`;
export const thumb = (id) => (Number(id) === 0 && ownReel ? ownStill(ownReel) : `/api/videos/${id}/thumb`);
export const stream = (id) => (Number(id) === 0 && ownReel ? `${API}/projects/${ownReel}/audio` : `/api/videos/${id}/stream`);

/* Folder picker over /api/browse (the same places as the rest of the app). Resolves to a path or null. */
export function pickFolder(start = '') {
  return new Promise((resolve) => {
    const dlg = $('#picker');
    let here = '';
    let parent = null;
    async function go(path) {
      try {
        const d = await api(`/api/browse?path=${encodeURIComponent(path)}`);
        here = d.path; parent = d.parent;
        $('#pk-path').value = here;
        $('#pk-up').disabled = !here;
        $('#pk-list').innerHTML = d.dirs.length
          ? d.dirs.map((x) => `<button class="pk-item" type="button" data-path="${escAttr(x.path)}"><span class="pk-ic">📁</span>${escAttr(x.name)}</button>`).join('')
          : '<p class="pk-empty muted">No folders inside.</p>';
      } catch (e) { toast(e.message, { bad: true }); }
    }
    const onList = (e) => { const b = e.target.closest('[data-path]'); if (b) go(b.dataset.path); };
    const onUp = () => go(parent || '');
    const onKey = (e) => { if (e.key === 'Enter') { e.preventDefault(); go($('#pk-path').value.trim()); } };
    const finish = (v) => {
      dlg.close();
      $('#pk-list').removeEventListener('click', onList);
      $('#pk-up').removeEventListener('click', onUp);
      $('#pk-path').removeEventListener('keydown', onKey);
      $('#pk-ok').onclick = null; $('#pk-cancel').onclick = null;
      resolve(v);
    };
    $('#pk-list').addEventListener('click', onList);
    $('#pk-up').addEventListener('click', onUp);
    $('#pk-path').addEventListener('keydown', onKey);
    $('#pk-ok').onclick = () => finish(here || null);
    $('#pk-cancel').onclick = () => finish(null);
    dlg.oncancel = (e) => { e.preventDefault(); finish(null); };
    dlg.showModal();
    go(start);
  });
}

function escAttr(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
}

/* Export dialog: name + folder. Resolves to {name, folder} or null. */
/* The export's file name: the reel's name, plus the [number] of the download it was made from, so the reel (and
   its SEO) is found from the file wherever it is saved. */
export function exportName(p) {
  const id = (p.source_name || '').match(/\[([A-Za-z0-9_-]{5,64})\]/)?.[0];
  return id && !p.name.includes(id) ? `${p.name} ${id}` : p.name;
}

export function askExport(name, folder) {
  return new Promise((resolve) => {
    const dlg = $('#exp');
    $('#exp-name').value = name;
    $('#exp-folder').value = folder;
    const finish = (v) => { dlg.close(); $('#exp-form').onsubmit = null; resolve(v); };
    $('#exp-browse').onclick = async () => {
      const p = await pickFolder($('#exp-folder').value);
      if (p) $('#exp-folder').value = p;
    };
    $('#exp-cancel').onclick = () => finish(null);
    dlg.oncancel = (e) => { e.preventDefault(); finish(null); };
    $('#exp-form').onsubmit = (e) => {
      e.preventDefault();
      finish({ name: $('#exp-name').value.trim(), folder: $('#exp-folder').value.trim() });
    };
    dlg.showModal();
  });
}

export const STAGES = {
  waiting: { label: 'Waiting to transcribe', tone: 'wait' },
  transcribing: { label: 'Transcribing', tone: 'busy' },
  transcribed: { label: 'Transcribed', tone: 'busy' },
  suggesting: { label: 'Finding footage', tone: 'busy' },
  ready: { label: 'Ready to edit', tone: 'ok' },
  exporting: { label: 'Exporting', tone: 'busy' },
  exported: { label: 'Exported', tone: 'done' },
  failed: { label: 'Failed', tone: 'bad' },
};
