/* Platforms → Facebook → "Post a reel": a panel from the right like YouTube's upload panel. The video on the left (your
   latest reels from the Reel Generator, or any file on this Mac), the caption and when on the right: now, at a time
   (Best times' free slots are one click), or as a draft. The upload queue (app/platforms/worker.py) sends it and Facebook
   publishes it; the reels on their way show in a card above the list, with Cancel and Try again.
   Controls use data-fp-* and fp- names, apart from YouTube's form. */
import { esc } from '../../shared/html.js';
import { $, API, ago, api, bytes, glyph, icon, paint, plural, secs, send, toast, when } from './util.js';
import { upcomingSlots } from './plan.js';

const MIN = 3;
const MAX = 90; // seconds: what Meta takes as a reel through the API
const AHEAD_MIN = 15 * 60 * 1000;
const AHEAD_MAX = 29 * 86400 * 1000; // Meta: within 29 days
const WHEN = [
  ['now', 'Post now', 'Goes on the Page as soon as it’s sent'],
  ['scheduled', 'Schedule', 'Facebook posts it at a time you pick'],
  ['draft', 'Save as draft', 'Kept in Meta Business Suite, not posted'],
];
const BUSY = { queued: ['Waiting', ''], uploading: ['Sending', 'info'], failed: ['Failed', 'bad'], canceled: ['Canceled', ''] };

const post = {
  page: null, // the Page it goes to
  pages: [],
  reels: null, // Reel Generator exports, null = not read yet
  file: null, // { path, name, size, duration, reel_export_id, project_id, seo, looking }
  caption: '',
  title: '',
  when: 'now',
  at: '', // ISO, for "scheduled"
  slots: null, // { page, items }
  sending: false,
  uploads: [], // this Page's uploads from here
  timer: 0,
};
let deps = { pickFile: () => {}, onDone: () => {}, pages: () => [], page: () => null };

const localInput = (iso) => {
  const d = new Date(iso);
  const z = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${z(d.getMonth() + 1)}-${z(d.getDate())}T${z(d.getHours())}:${z(d.getMinutes())}`;
};
const base = (p) => p.split('/').pop();
const okLength = (d) => !d || (d >= MIN && d <= MAX + 0.5);

/* ---------- the panel ---------- */
export async function openPost({ at = '', file = null, page = null } = {}) {
  const d = $('#fb-post');
  if (!d) return;
  post.pages = deps.pages().filter((a) => a.status === 'connected');
  post.page = post.pages.find((a) => a.id === (page ?? deps.page()?.id)) || post.page || post.pages[0] || null;
  if (!post.page) { toast('Connect a Page in Settings first.', true); return; }
  if (at) { post.when = 'scheduled'; post.at = at; }
  render();
  if (!d.open) d.showModal();
  if (file) await useFile(file);
  if (post.reels === null) loadReels();
  if (post.when === 'scheduled') loadSlots();
}

function close() {
  const d = $('#fb-post');
  if (d?.open) { read(); d.close(); }
}

const hasDraft = () => Boolean(post.file || post.caption.trim() || post.title.trim());

function render() {
  const el = $('#fp-form');
  if (!el) return;
  el.innerHTML = `
    <header class="dr-head">
      <div class="dr-title">
        <h2 id="fp-title-h">Post a reel</h2>
        <label class="to">${post.page?.thumbnail ? `<img class="to-pic" src="${esc(post.page.thumbnail)}" alt="" referrerpolicy="no-referrer">` : `<span class="to-pic mark" data-site="facebook">${glyph('facebook')}</span>`}<span class="sr">Post to</span>
          <select id="fp-page" aria-label="Page to post to">${post.pages.map((a) => `<option value="${a.id}" ${a.id === post.page?.id ? 'selected' : ''}>${esc(a.title || a.handle)}</option>`).join('')}</select>
        </label>
      </div>
      <button id="fp-close" class="icon-btn" type="button" title="Close (Esc). Your draft is kept." aria-label="Close">${icon('x')}</button>
    </header>
    <div class="dr-body">
      <section class="dr-video" aria-labelledby="fp-h-video">
        <h3 id="fp-h-video" class="sec"><span class="num">1</span>Reel</h3>
        <div id="fp-video">${videoPane()}</div>
      </section>
      <section class="dr-details" aria-labelledby="fp-h-details">
        <h3 id="fp-h-details" class="sec"><span class="num">2</span>Caption</h3>
        <div id="fp-seo">${seoBits()}</div>
        <label class="field"><span>Caption <span class="opt">Shown under the reel. #Hashtags go here.</span><span class="count" id="fp-c-cap"></span></span>
          <textarea id="fp-caption" rows="7" maxlength="10000" placeholder="What is this reel about? A first line that makes people stop, then #hashtags.">${esc(post.caption)}</textarea></label>
        <label class="field"><span>Title <span class="opt">Optional: Facebook shows it in some places</span><span class="count" id="fp-c-title"></span></span>
          <input id="fp-title" type="text" maxlength="255" value="${esc(post.title)}" placeholder="Left empty: the caption’s first line" autocomplete="off"></label>

        <h3 class="sec"><span class="num">3</span>When</h3>
        <fieldset class="field"><legend class="sr">When it goes on the Page</legend>
          <div class="opts three">${WHEN.map(([v, n, d]) => `<label class="opt-card"><input type="radio" name="fp-when" value="${v}" ${post.when === v ? 'checked' : ''}>
            <span><b>${n}</b><small>${d}</small></span></label>`).join('')}</div>
        </fieldset>
        <div id="fp-when">${whenPane()}</div>
        <p class="note">${icon('lock')}<span>Reels go up <b>public</b> on the Page; Facebook doesn’t take other audiences for Page reels.
          It picks the cover from the video. A Page can get ${30} reels a day from apps.</span></p>
      </section>
    </div>
    <footer class="dr-foot">
      <div id="fp-ready" class="ready" aria-live="polite"></div>
      <p id="fp-msg" class="msg" role="alert" hidden></p>
      <div class="dr-acts">
        <button id="fp-clear" class="btn ghost" type="button" ${hasDraft() ? '' : 'hidden'}>Discard draft</button>
        <button id="fp-later" class="btn" type="button">Close</button>
        <button id="fp-go" class="btn primary" type="submit" title="Post (⌘ Return)">${icon('up')} <span id="fp-go-label"></span></button>
      </div>
    </footer>`;
  counts();
}

function videoPane() {
  const f = post.file;
  if (f) {
    const bad = f.duration && !okLength(f.duration);
    return `<div class="player"><video src="${API}/preview?path=${encodeURIComponent(f.path)}" preload="metadata" playsinline controls data-fp-player></video></div>
      <div class="file-row">${icon('file')}<div class="grow"><b title="${esc(f.path)}">${esc(f.name)}</b>
        <small class="muted">${[f.reel_export_id ? 'From Reel Generator' : '', f.size ? bytes(f.size) : '', f.duration ? secs(f.duration) : ''].filter(Boolean).join(' · ')}</small></div>
        <button id="fp-change" class="btn small" type="button">Change</button></div>
      ${bad ? `<p class="callout bad">${icon('warn')}<span>This video is ${secs(f.duration)} long. Facebook takes reels of ${MIN} to ${MAX} seconds from apps: post it in Meta Business Suite, or pick a shorter one.</span></p>` : ''}
      ${f.looking ? '<p class="seo-note muted">Looking for this video’s reel and its SEO…</p>' : f.seoFrom ? `<p class="seo-note ok">${icon('check')}<span>Caption from the SEO of the reel <b>${esc(f.seoFrom)}</b>.</span></p>` : ''}
      ${whereRow(f)}`;
  }
  const reels = (post.reels || []).slice(0, 8);
  return `${post.reels === null ? '<p class="hint">Loading your latest reels…</p>' : reels.length ? `<p class="hint">Your latest reels from the Reel Generator</p>
    <div class="reels">${reels.map((r) => `<button type="button" class="reel" data-fp-reel="${r.id}" ${okLength(r.duration) ? '' : `title="${secs(r.duration)}: longer than Facebook takes from apps"`}>
      <span class="rthumb"><video src="${API}/preview?path=${encodeURIComponent(r.file_path)}#t=1" preload="metadata" muted playsinline tabindex="-1"></video>${r.duration ? `<i>${secs(r.duration)}</i>` : ''}</span>
      <span class="rtext"><b>${esc(r.project_name || r.file_name)}</b><small class="muted">${[bytes(r.size_bytes), ago(r.created_at)].filter(Boolean).join(' · ')}</small></span>
    </button>`).join('')}</div>` : '<p class="hint">Reels you export in the Reel Generator show up here.</p>'}
    <button id="fp-pick" class="pick" type="button">${icon('folder')}<span><b>Choose a video on this Mac</b><small class="muted">Vertical, ${MIN} to ${MAX} seconds</small></span></button>`;
}

/* Where this reel already is (from the map of where each reel is): so it isn't posted twice by mistake. */
function whereRow(f) {
  const on = (f.where || []).filter((u) => u.status !== 'failed');
  if (!on.length) return '';
  return `<div class="where-row">${icon('map')}<div><b>Already up</b>${on.map((u) => `<span>${glyph(u.platform)} ${esc(u.account || '')} · ${u.status === 'done' ? ago(u.at) : 'on its way'}${u.url ? ` · <a href="${esc(u.url)}" data-ext>Watch</a>` : ''}</span>`).join('')}</div></div>`;
}

function seoBits() {
  const s = post.file?.seo;
  const alts = (s?.descriptions || []).filter((d) => d && d !== post.caption).slice(0, 3);
  if (!alts.length) return '';
  return `<details class="seo-alts"><summary>${plural(alts.length, 'other caption')} from the reel’s SEO</summary>
    ${alts.map((d, i) => `<button type="button" class="alt" data-fp-alt="${i}">${esc(d.slice(0, 220))}${d.length > 220 ? '…' : ''}</button>`).join('')}</details>`;
}

function whenPane() {
  if (post.when !== 'scheduled') return '';
  const items = post.slots?.page === post.page?.id ? post.slots.items : null;
  const free = (items || []).filter((s) => !s.booked && Date.parse(s.at) < Date.now() + AHEAD_MAX).slice(0, 12);
  return `<div class="field when"><span>Posts at <b class="req" aria-hidden="true">*</b> <span class="opt">This Page’s best times, from Best times</span></span>
    ${items === null ? '<p class="muted small">Loading the best times…</p>' : free.length ? `<div class="when-slots" role="group" aria-label="Best times">
      ${free.map((s) => `<button type="button" class="when-slot ${post.at && Date.parse(post.at) === Date.parse(s.at) ? 'on' : ''}" data-fp-when="${esc(s.at)}" title="${esc(s.idea ? `Idea: ${s.idea}` : '')}">
        <small>${esc(s.day)}${s.rank === 1 ? ' · ★ Best' : ''}</small><b>${esc(s.time)}</b><small>${esc(s.group)}</small></button>`).join('')}</div>`
    : '<p class="muted small">No free best time in the next 7 days: pick one below.</p>'}
    <label class="when-any"><span class="muted small">Or any time:</span>
      <input id="fp-at" type="datetime-local" value="${post.at ? localInput(post.at) : ''}" min="${localInput(new Date(Date.now() + AHEAD_MIN).toISOString())}" max="${localInput(new Date(Date.now() + AHEAD_MAX).toISOString())}"></label>
    ${post.at ? `<p class="when-pick">${icon('clock')} Posts <b>${esc(when(post.at))}</b></p>` : ''}
    <p class="muted small">The reel is sent now and Facebook posts it at this time (15 minutes to 29 days ahead).</p></div>`;
}

async function loadSlots() {
  const page = post.page;
  if (!page || post.slots?.page === page.id) { paint($('#fp-when'), whenPane()); return; }
  paint($('#fp-when'), whenPane());
  let items = [];
  try { items = await upcomingSlots(page); } catch { /* any time is still there */ }
  post.slots = { page: page.id, items };
  paint($('#fp-when'), whenPane());
  counts();
}

function read() {
  if (!$('#fp-caption')) return;
  post.caption = $('#fp-caption').value;
  post.title = $('#fp-title').value;
}

/* What is still missing, and the button's words. */
function missing() {
  const f = post.file;
  const out = [];
  if (!f) out.push('a video');
  else if (f.duration && !okLength(f.duration)) out.push(`a video of ${MIN} to ${MAX} seconds`);
  if (!post.caption.trim()) out.push('a caption');
  if (post.when === 'scheduled') {
    const t = Date.parse(post.at);
    if (!t) out.push('a time');
    else if (t < Date.now() + AHEAD_MIN) out.push('a time at least 15 minutes ahead');
    else if (t > Date.now() + AHEAD_MAX) out.push('a time within 29 days');
  }
  return out;
}

function counts() {
  read();
  const c = $('#fp-c-cap');
  if (!c) return;
  c.textContent = post.caption.length ? `${post.caption.length}` : '';
  $('#fp-c-title').textContent = post.title.length ? `${post.title.length}/255` : '';
  const m = missing();
  paint($('#fp-ready'), m.length ? `<span class="muted">Still needed: ${esc(m.join(', '))}</span>`
    : `<span class="ok-line">${icon('check')} Ready${post.when === 'scheduled' ? `: posts ${esc(when(post.at))}` : post.when === 'draft' ? ': saved as a draft' : ''}</span>`);
  $('#fp-go-label').textContent = post.sending ? 'Adding…' : post.when === 'scheduled' ? 'Schedule reel' : post.when === 'draft' ? 'Save draft' : 'Post reel';
  $('#fp-go').disabled = post.sending || m.length > 0;
  $('#fp-clear').hidden = !hasDraft();
}

/* ---------- choosing the video ---------- */
async function loadReels() {
  try { post.reels = (await api('/reels')).items; } catch { post.reels = []; }
  if (!post.file && $('#fp-video')) paint($('#fp-video'), videoPane());
}

async function useReel(id) {
  const r = (post.reels || []).find((x) => x.id === id);
  if (!r) return;
  await useFile({ path: r.file_path, name: r.file_name, size: r.size_bytes, duration: r.duration, reel_export_id: r.id,
    project_id: r.project_id, seo: r.seo || null, seoFrom: r.seo ? r.project_name : '' });
}

/* A file picked or handed over (Exported Items, a reel): fill the caption from its reel's SEO when it is empty. */
export async function useFile(file) {
  read();
  post.file = { ...file, name: file.name || base(file.path), looking: !file.seo };
  if (file.seo) fill(file.seo);
  paintVideo();
  const [seo, map] = await Promise.all([
    file.seo ? null : api(`/reel-seo?path=${encodeURIComponent(file.path)}`).catch(() => null),
    api('/map').catch(() => null)]);
  if (post.file?.path !== file.path) return;
  if (seo) {
    post.file.project_id = post.file.project_id || seo.match?.project_id || null;
    if (seo.seo) { post.file.seo = seo.seo; post.file.seoFrom = seo.match?.name || seo.written?.name || ''; fill(seo.seo); }
  }
  const pid = post.file.project_id;
  post.file.where = pid ? (map?.reels.find((r) => r.project_id === pid)?.uploads || []) : [];
  post.file.looking = false;
  paintVideo();
}

function fill(seo) {
  if (!post.caption.trim()) post.caption = seo.description || seo.title || '';
  if (!post.title.trim()) post.title = seo.title || '';
  if ($('#fp-caption')) { $('#fp-caption').value = post.caption; $('#fp-title').value = post.title; }
}

function paintVideo() {
  paint($('#fp-video'), videoPane());
  paint($('#fp-seo'), seoBits());
  counts();
}

/* ---------- sending ---------- */
async function go() {
  read();
  if (missing().length || post.sending) return;
  post.sending = true;
  counts();
  const msg = $('#fp-msg');
  msg.hidden = true;
  try {
    const f = post.file;
    const u = await send(`/facebook/accounts/${post.page.id}/uploads`, 'POST', {
      file_path: f.path, description: post.caption.trim(), title: post.title.trim(), when: post.when,
      publish_at: post.when === 'scheduled' ? new Date(post.at).toISOString() : null,
      reel_export_id: f.reel_export_id || null, project_id: f.project_id || null });
    toast(post.when === 'scheduled' ? `Sending “${u.title}”: Facebook posts it ${when(u.publish_at * 1000)}`
      : post.when === 'draft' ? `Sending “${u.title}” as a draft` : `Sending “${u.title}” to ${post.page.title}`);
    // a fresh panel for the next reel (it keeps the Page and the "when")
    Object.assign(post, { file: null, caption: '', title: '', at: '', slots: null, sending: false });
    $('#fb-post').close();
    render();
    loadUploads(true);
  } catch (err) {
    post.sending = false;
    counts();
    msg.textContent = err.message;
    msg.hidden = false;
  }
}

/* ---------- the reels on their way ---------- */
export function uploadsCard() {
  return '<div id="fp-busy"></div>';
}

export async function loadUploads(soon = false) {
  clearTimeout(post.timer);
  const page = deps.page();
  if (!page) return;
  try {
    const d = await api(`/uploads?account_id=${page.id}&limit=50`);
    if (deps.page()?.id !== page.id) return;
    const was = new Map(post.uploads.map((u) => [u.id, u]));
    post.uploads = d.items;
    let done = false;
    for (const u of d.items) {
      const w = was.get(u.id);
      if (!w || w.status === u.status) continue;
      if (u.status === 'done') {
        done = true;
        toast(u.publish_at ? `“${u.title}” is on Facebook: it posts ${when(u.publish_at * 1000)}` : u.privacy === 'draft' ? `“${u.title}” is saved as a draft` : `Posted “${u.title}”`);
      }
      if (u.status === 'failed') toast(`Not posted: ${u.error}`, true);
    }
    renderBusy();
    if (done) deps.onDone();
  } catch { /* next look */ }
  const busy = post.uploads.some((u) => u.status === 'queued' || u.status === 'uploading');
  if (busy || soon) post.timer = setTimeout(loadUploads, busy ? 1500 : 4000);
}

export function stopUploads() { clearTimeout(post.timer); post.uploads = []; }

function renderBusy() {
  const list = post.uploads.filter((u) => BUSY[u.status]);
  paint($('#fp-busy'), !list.length ? '' : `<section class="card busy" aria-labelledby="fp-busy-h"><h3 id="fp-busy-h">Reels on their way</h3>
    ${list.map((u) => {
    const [label, tone] = BUSY[u.status];
    const pct = u.file_size ? Math.min(100, Math.round((u.bytes_sent / u.file_size) * 100)) : 0;
    const going = u.status === 'uploading' || u.status === 'queued';
    const plan = u.publish_at ? `posts ${esc(when(u.publish_at * 1000))}` : u.privacy === 'draft' ? 'as a draft' : 'posts when sent';
    return `<article class="up" data-fp-id="${u.id}">
      <div class="up-text"><b title="${esc(u.file_path)}">${esc(u.title)}</b>
        <small class="muted tnum">${u.status === 'uploading' ? `${pct}% · ${bytes(u.bytes_sent)} of ${bytes(u.file_size)}`
    : u.status === 'queued' ? (u.bytes_sent ? `Paused at ${pct}%` : 'Starts after the one before it') : `${bytes(u.file_size)} · ${ago(u.finished_at || u.created_at)}`} · ${plan}</small>
        ${going ? `<div class="bar" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100" aria-label="Sending ${esc(u.title)}"><span style="width:${pct}%"></span></div>` : ''}
        ${u.error ? `<p class="up-err">${esc(u.error)}</p>` : ''}</div>
      <span class="pill ${tone}">${label}</span>
      <div class="up-acts">${going ? `<button class="btn small" data-fp-act="cancel" data-k="fpc-${u.id}" type="button">Cancel</button>`
    : `<button class="btn small" data-fp-act="retry" data-k="fpr-${u.id}" type="button">Try again</button>
        <button class="icon-btn" data-fp-act="remove" data-k="fpx-${u.id}" type="button" title="Remove from this list" aria-label="Remove ${esc(u.title)} from this list">${icon('x')}</button>`}</div>
    </article>`;
  }).join('')}</section>`);
}

async function act(btn) {
  const id = btn.closest('[data-fp-id]').dataset.fpId;
  try {
    if (btn.dataset.fpAct === 'cancel') await send(`/uploads/${id}/cancel`, 'POST');
    else if (btn.dataset.fpAct === 'retry') await send(`/uploads/${id}/retry`, 'POST');
    else { await api(`/uploads/${id}`, { method: 'DELETE' }); toast('Removed from the list'); }
  } catch (err) { toast(err.message, true); }
  loadUploads(true);
}

/* ---------- events ---------- */
export function bindPost(d) {
  deps = { ...deps, ...d };
  const dlg = $('#fb-post');
  dlg.addEventListener('click', (e) => {
    if (e.target === dlg) { close(); return; }
    const t = e.target.closest('button');
    if (!t) return;
    if (t.id === 'fp-close' || t.id === 'fp-later') close();
    else if (t.id === 'fp-clear') { Object.assign(post, { file: null, caption: '', title: '', at: '' }); render(); }
    else if (t.id === 'fp-pick' || t.id === 'fp-change') { read(); deps.pickFile((f) => useFile(f)); }
    else if (t.dataset.fpReel) useReel(Number(t.dataset.fpReel));
    else if (t.dataset.fpWhen) { post.at = t.dataset.fpWhen; paint($('#fp-when'), whenPane()); counts(); }
    else if (t.dataset.fpAlt !== undefined) {
      const alts = (post.file?.seo?.descriptions || []).filter((x) => x && x !== post.caption);
      const pick = alts[Number(t.dataset.fpAlt)];
      if (pick) { $('#fp-caption').value = pick; counts(); paint($('#fp-seo'), seoBits()); }
    }
  });
  dlg.addEventListener('input', (e) => {
    if (e.target.id === 'fp-caption' || e.target.id === 'fp-title') counts();
  });
  dlg.addEventListener('change', (e) => {
    if (e.target.name === 'fp-when') {
      post.when = e.target.value;
      if (post.when === 'scheduled') loadSlots(); else paint($('#fp-when'), '');
      counts();
    } else if (e.target.id === 'fp-at') {
      post.at = e.target.value ? new Date(e.target.value).toISOString() : '';
      paint($('#fp-when'), whenPane());
      counts();
    } else if (e.target.id === 'fp-page') {
      read();
      post.page = post.pages.find((a) => a.id === Number(e.target.value)) || post.page;
      post.slots = null;
      render();
      if (post.when === 'scheduled') loadSlots();
    }
  });
  dlg.addEventListener('loadedmetadata', (e) => {
    if (e.target.matches('[data-fp-player]') && post.file && !post.file.duration && e.target.duration) {
      post.file.duration = e.target.duration;
      paintVideo();
    }
  }, true);
  dlg.addEventListener('submit', (e) => { e.preventDefault(); go(); });
  dlg.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); go(); } });
  dlg.addEventListener('cancel', () => read());
  document.addEventListener('click', (e) => {
    const t = e.target.closest('button[data-fp-act]');
    if (t) act(t);
  });
}
