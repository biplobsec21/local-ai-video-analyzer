/* The reel editor: preview, timeline (narration, footage, subtitles) and the Footage / Transcript / Look panels.
   Every change is saved by itself (debounced) and can be undone. While the app is finding footage for this reel,
   editing waits so the two don't overwrite each other. */
import {
  $, $$, API, ApiError, api, askExport, clock, confirmBox, esc, send, stream, thumb, timeLeft, toast,
} from './common.js';
import { Preview, playback } from './preview.js';

const MIN_CLIP = 0.1;
const LABEL_W = 86;
const MAX_CANVAS = 30000;

let catalog = null;
let preview = null;

const ed = {
  id: null, open: false, project: null, version: 0, duration: 0,
  transcript: { segments: [] }, clips: [], settings: null, layout: null,
  videos: {}, suggestions: {}, keywords: [],
  sel: -1, seg: -1, tab: 'footage',
  undo: [], redo: [], seq: 0, savedSeq: 0, saveTimer: 0, layoutTimer: 0, saving: false, conflict: false,
  peaks: null, pps: 10, zoom: 0, locked: false, jobs: [], pollTimer: 0, exportJob: null,
  search: { q: '', category: '', items: [], total: 0, loading: false, done: false },
  typing: false,
};

/* ---------- local copies of the server's rules (timeline.normalize, transcript spread) ---------- */
function normClips(clips, duration) {
  const good = clips.filter((c) => c && c.video_id).map((c) => ({ ...c, start: Math.max(0, c.start), end: Math.min(c.end, duration) }))
    .sort((a, b) => a.start - b.start);
  const out = [];
  for (const c of good) {
    if (out.length) {
      const prev = out[out.length - 1];
      if (c.start > prev.end) prev.end = c.start; else c.start = prev.end;
    }
    if (c.end - c.start < MIN_CLIP) continue;
    out.push(c);
  }
  if (!out.length) return [];
  out[0].start = 0;
  for (let i = 0; i + 1 < out.length; i++) out[i].end = out[i + 1].start;
  out[out.length - 1].end = duration;
  return out;
}

function spread(text, start, end) {
  const tokens = text.split(/\s+/).filter(Boolean);
  if (!tokens.length) return [];
  const total = tokens.reduce((n, t) => n + t.length + 1, 0);
  const span = Math.max(end - start, 0.05 * tokens.length);
  let t = start;
  return tokens.map((tok) => {
    const d = (span * (tok.length + 1)) / total;
    const w = { start: t, end: t + d, text: tok };
    t += d;
    return w;
  });
}

function wordsFor(seg) {
  const tokens = seg.text.split(/\s+/).filter(Boolean);
  const words = seg.words || [];
  if (words.length === tokens.length) return words.map((w, i) => ({ ...w, text: tokens[i] }));
  return spread(seg.text, seg.start, seg.end);
}

const segments = () => ed.transcript?.segments || [];
const segAt = (t) => segments().findIndex((s, i, all) => t >= (i ? s.start : 0) && t < (all[i + 1]?.start ?? Infinity));
const clipAt = (t) => ed.clips.findIndex((c) => t >= c.start && t < c.end);

/* ---------- open / close ---------- */
export async function openEditor(id) {
  if (ed.open && ed.id === id) return;
  closeEditor();
  Object.assign(ed, {
    id, open: true, undo: [], redo: [], seq: 0, savedSeq: 0, sel: -1, seg: -1, conflict: false, locked: false,
    peaks: null, layout: null, exportJob: null, jobs: [], zoom: 0,
    search: { q: '', category: '', items: [], total: 0, loading: false, done: false },
  });
  $('#zoom').value = 0;
  $('#ed-saved').textContent = ''; // not the state of the reel open before
  if (!preview) setupPreview();
  if (!catalog) catalog = await api('/catalog');
  try {
    await loadProject();
  } catch (e) {
    toast(e.message, { bad: true });
    location.hash = '#/';
    return;
  }
  preview.setSource(`${API}/projects/${id}/audio`);
  api(`/projects/${id}/peaks`).then((p) => { ed.peaks = p; drawWave(); }).catch(() => {});
  setTab(ed.tab);
  renderAll();
  requestLayout(0);
  poll();
}

export function closeEditor() {
  if (!ed.open) return;
  if (ed.seq !== ed.savedSeq) save(); // last changes
  ed.open = false;
  clearTimeout(ed.pollTimer);
  preview?.pause();
  document.title = 'Reel Generator';
}

async function loadProject() {
  const p = await api(`/projects/${ed.id}`);
  ed.project = p;
  ed.version = p.version;
  ed.duration = p.duration;
  ed.transcript = p.transcript || { status: 'no_speech', segments: [] };
  ed.clips = normClips(p.timeline || [], p.duration);
  ed.settings = p.settings;
  ed.keywords = p.keywords || [];
  ed.videos = p.videos || {};
  ed.suggestions = p.suggestions || {};
  ed.locked = ['waiting', 'transcribing', 'transcribed', 'suggesting'].includes(p.stage) && !segments().length
    ? true : ['transcribed', 'suggesting'].includes(p.stage) && hasActive(p.jobs);
  $('#ed-name').value = p.name;
  document.title = `${p.name} · Reel Generator`;
}

const hasActive = (jobs) => Object.values(jobs || {}).some((j) => j && j.kind !== 'export' && ['queued', 'running'].includes(j.status));

function setupPreview() {
  preview = new Preview({
    screen: $('#screen'), va: $('#va'), vb: $('#vb'), backdrop: $('#backdrop'), subs: $('#subs'),
    audio: $('#narration'), nofootage: $('#nofootage'),
    fxBlur: $('#fx-blur'), fxShade: $('#fx-shade'), fxVignette: $('#fx-vignette'),
  }, () => ({
    clips: ed.clips, settings: ed.settings, layout: ed.layout, catalog, duration: ed.duration,
    videos: Object.fromEntries(Object.entries(ed.videos).map(([k, v]) => [k, v])),
  }));
  preview.onTime = (t) => { movePlayhead(t); };
  preview.onPlayState = (on) => {
    $('#play-glyph').setAttribute('d', on ? 'M7 5h3.5v14H7zM13.5 5H17v14h-3.5z' : 'M8 5.5v13l10-6.5z');
    $('#play').setAttribute('aria-label', on ? 'Pause' : 'Play');
  };
}

/* ---------- changes, undo, saving ---------- */
const snapshot = () => JSON.stringify({ t: ed.transcript, c: ed.clips, s: ed.settings });

function restore(snap) {
  const d = JSON.parse(snap);
  ed.transcript = d.t; ed.clips = d.c; ed.settings = d.s;
}

function change(mutate, { transcript = false, settings = false } = {}) {
  if (ed.locked) { toast('Wait until the footage suggestions are done', { bad: true }); return; }
  ed.undo.push(snapshot());
  if (ed.undo.length > 150) ed.undo.shift();
  ed.redo = [];
  mutate();
  afterChange({ transcript, settings });
}

function afterChange({ transcript = true, settings = true } = {}) {
  ed.clips = normClips(ed.clips, ed.duration);
  if (ed.sel >= ed.clips.length) ed.sel = ed.clips.length - 1;
  ed.seq++;
  if (transcript || settings) requestLayout();
  scheduleSave();
  renderAll();
  preview.draw(true);
}

function undo() {
  if (!ed.undo.length || ed.locked) return;
  ed.redo.push(snapshot());
  restore(ed.undo.pop());
  afterChange();
}

function redo() {
  if (!ed.redo.length || ed.locked) return;
  ed.undo.push(snapshot());
  restore(ed.redo.pop());
  afterChange();
}

function scheduleSave() {
  clearTimeout(ed.saveTimer);
  $('#ed-saved').textContent = 'Unsaved changes';
  ed.saveTimer = setTimeout(save, 700);
}

async function save() {
  if (ed.saving || ed.conflict || ed.seq === ed.savedSeq) return;
  ed.saving = true;
  const seq = ed.seq;
  const id = ed.id;
  $('#ed-saved').textContent = 'Saving…';
  try {
    const r = await send(`/projects/${id}`, 'PUT', {
      version: ed.version, transcript: ed.transcript, timeline: ed.clips, settings: ed.settings,
    });
    if (id !== ed.id) return;
    ed.version = r.version;
    ed.savedSeq = seq;
    if (ed.seq === seq) { // nothing changed meanwhile: take the server's tidy copy
      ed.transcript = r.transcript;
      ed.clips = r.timeline;
      renderTimeline();
      if (ed.tab === 'text' && !ed.typing) renderText();
    }
    $('#ed-saved').textContent = 'Saved';
  } catch (e) {
    if (e instanceof ApiError && e.status === 409) {
      ed.conflict = true;
      $('#ed-saved').textContent = 'Not saved';
      showNote();
    } else {
      $('#ed-saved').textContent = 'Not saved';
      toast(`Could not save: ${e.message}`, { bad: true });
    }
  } finally {
    ed.saving = false;
    if (ed.open && ed.seq !== ed.savedSeq && !ed.conflict) scheduleSave();
  }
}

function requestLayout(delay = 200) {
  clearTimeout(ed.layoutTimer);
  ed.layoutTimer = setTimeout(async () => {
    try {
      const r = await send('/subtitle-layout', 'POST', { transcript: ed.transcript, settings: ed.settings, duration: ed.duration });
      ed.layout = r.layout;
      preview.draw();
      renderSegs();
    } catch { /* keep the old layout */ }
  }, delay);
}

/* ---------- job polling (suggestions, exports) ---------- */
async function poll() {
  clearTimeout(ed.pollTimer);
  if (!ed.open) return;
  const id = ed.id;
  let busy = false;
  try {
    const { active } = await api('/jobs');
    if (id !== ed.id) return;
    const mine = active.filter((j) => j.project_id === id);
    const working = mine.some((j) => j.kind !== 'export');
    const exp = mine.find((j) => j.kind === 'export');
    if (ed.locked && !working) {
      // suggestions (or transcription) finished: load the new version
      ed.locked = false;
      await loadProject();
      ed.undo = []; ed.redo = []; ed.seq = 0; ed.savedSeq = 0;
      renderAll();
      requestLayout(0);
      toast('Footage suggestions are ready');
    } else if (working && !ed.locked) {
      ed.locked = true;
    }
    ed.jobs = mine;
    if (ed.exportJob && !exp) finishedExport(ed.exportJob);
    ed.exportJob = exp || null;
    busy = working || !!exp;
    renderJob();
    showNote();
  } catch { /* try again */ }
  ed.pollTimer = setTimeout(poll, busy ? 1200 : 5000);
}

async function finishedExport(job) {
  try {
    const p = await api(`/projects/${ed.id}`);
    const last = p.jobs?.export;
    if (last?.id !== job.id) return;
    if (last.status === 'done') {
      toast(`Exported ${last.output_path.split('/').pop()}`, {
        action: { label: 'Show in Finder', run: () => send('/reveal', 'POST', { path: last.output_path }) },
      });
    } else if (last.status === 'failed') {
      toast(`Export failed: ${last.error}`, { bad: true });
    }
  } catch { /* the list shows it too */ }
}

function renderJob() {
  const box = $('#ed-job');
  const j = ed.exportJob;
  box.hidden = !j;
  $('#export').hidden = !!j;
  if (!j) return;
  const pct = Math.round((j.progress || 0) * 100);
  box.innerHTML = j.status === 'queued'
    ? `<span class="muted small">In line to export</span><button class="btn small ghost" data-job="${j.id}">Cancel</button>`
    : `<div class="bar"><span style="width:${pct}%"></span></div><span class="small">${pct}%${j.eta ? ` · ${timeLeft(j.eta)}` : ''}</span>
       <button class="btn small ghost" data-job="${j.id}">Cancel</button>`;
}
$('#ed-job').addEventListener('click', async (e) => {
  const b = e.target.closest('[data-job]');
  if (!b) return;
  try { await send(`/jobs/${b.dataset.job}/cancel`, 'POST'); toast('Export canceled'); poll(); } catch (err) { toast(err.message, { bad: true }); }
});

function showNote() {
  const box = $('#ed-note');
  let html = '';
  if (ed.conflict) {
    html = '<b>This reel was changed elsewhere.</b> <span>Reload to see the latest version (your last change was not saved).</span> <button class="btn small" data-note="reload">Reload</button>';
  } else if (ed.locked) {
    const st = ed.project?.stage;
    const waiting = ed.jobs.find((j) => j.kind === 'suggest' && j.status === 'queued' && j.error);
    html = `<span class="spin"></span> <b>${st === 'transcribing' || st === 'waiting' ? 'Transcribing…' : 'Finding footage in your library…'}</b>
      <span>${waiting ? esc(waiting.error) : 'Editing is paused until it is done.'}</span>`;
  } else if (ed.project?.note) {
    html = `<span>${esc(ed.project.note)}</span>`;
  }
  box.hidden = !html;
  box.classList.toggle('busy', ed.locked);
  box.innerHTML = html;
}
$('#ed-note').addEventListener('click', async (e) => {
  if (e.target.closest('[data-note="reload"]')) {
    ed.conflict = false;
    await loadProject();
    ed.undo = []; ed.redo = []; ed.seq = 0; ed.savedSeq = 0;
    $('#ed-saved').textContent = '';
    renderAll();
    requestLayout(0);
  }
});

/* ---------- rendering ---------- */
function renderAll() {
  if (!ed.open) return;
  const asp = catalog.aspects[ed.settings.aspect];
  $('#screen').style.aspectRatio = `${asp.width} / ${asp.height}`;
  $('#screen').style.setProperty('--ar', asp.width / asp.height);
  $('#undo').disabled = !ed.undo.length;
  $('#redo').disabled = !ed.redo.length;
  showNote();
  renderJob();
  renderTimeline();
  renderTab();
  $('#clock').textContent = `${clock(preview.time)} / ${clock(ed.duration)}`;
}

function setTab(tab) {
  ed.tab = tab;
  $$('.tabs [role="tab"]').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.tab === tab)));
  for (const t of ['footage', 'text', 'look']) $(`#tab-${t}`).hidden = t !== tab;
  renderTab();
}
$('.tabs').addEventListener('click', (e) => { const b = e.target.closest('[data-tab]'); if (b) setTab(b.dataset.tab); });

function renderTab() {
  if (ed.tab === 'footage') renderFootage();
  else if (ed.tab === 'text') { if (!ed.typing) renderText(); } else renderLook();
}

/* ---------- timeline ---------- */
function fitPps() {
  const w = $('#tl-scroll').clientWidth - LABEL_W - 16;
  return Math.max(2, w / Math.max(1, ed.duration));
}

function renderTimeline() {
  const fit = fitPps();
  ed.pps = Math.min(fit * 2 ** ((ed.zoom / 100) * 5), MAX_CANVAS / Math.max(1, ed.duration));
  const width = ed.duration * ed.pps;
  $('#tl-inner').style.width = `${LABEL_W + width + 16}px`;
  $('#tl-inner').style.setProperty('--lw', `${LABEL_W}px`);
  // ruler
  const steps = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300];
  const step = steps.find((s) => s * ed.pps >= 64) || 600;
  let ticks = '';
  for (let t = 0; t <= ed.duration; t += step) ticks += `<span class="tick" style="left:${LABEL_W + t * ed.pps}px">${clock(t, step < 1)}</span>`;
  $('#ruler').innerHTML = ticks;
  // footage
  $('#clips').innerHTML = ed.clips.length ? ed.clips.map((c, i) => {
    const v = ed.videos[c.video_id] || {};
    const missing = v.exists === false;
    const pb = playback(c, v.duration);
    const flag = pb.loop ? 'loops' : pb.speed < 0.999 ? `${Math.round(pb.speed * 100)}% speed` : '';
    return `<div class="clip ${i === ed.sel ? 'sel' : ''} ${missing ? 'missing' : ''} ${c.manual ? 'manual' : ''}" data-i="${i}"
      style="left:${c.start * ed.pps}px;width:${(c.end - c.start) * ed.pps}px" title="${esc(v.file_name || `video #${c.video_id}`)}${missing ? ' (file missing)' : ''}">
      <span class="clip-img" style="background-image:url('${thumb(c.video_id)}')"></span>
      <span class="clip-name">${esc(v.file_name || '')}</span>${flag ? `<span class="clip-flag">${flag}</span>` : ''}
      ${i < ed.clips.length - 1 ? `<span class="handle" data-h="${i}" title="Drag to move the cut"></span>` : ''}
    </div>`;
  }).join('') : '<div class="track-empty">No footage yet: pick clips in the Footage panel</div>';
  renderSegs();
  drawWave();
  movePlayhead(preview.time);
  const c = ed.clips[ed.sel];
  $('#tl-sel').textContent = c ? `Clip ${ed.sel + 1} of ${ed.clips.length} · ${clock(c.start)}–${clock(c.end)} · drag the clip sideways to choose which part plays` : '';
}

function renderSegs() {
  const segs = segments();
  $('#segs').innerHTML = segs.length ? segs.map((s, i) => `<div class="seg ${i === ed.seg ? 'sel' : ''}" data-s="${i}"
    style="left:${s.start * ed.pps}px;width:${Math.max(2, (s.end - s.start) * ed.pps)}px" title="${esc(s.text)}"><span dir="auto">${esc(s.text)}</span></div>`).join('')
    : '<div class="track-empty">No transcript</div>';
}

function drawWave() {
  const canvas = $('#wave');
  const width = Math.max(1, Math.round(ed.duration * ed.pps));
  const height = 44;
  const ratio = window.devicePixelRatio || 1;
  canvas.style.width = `${width}px`;
  canvas.width = Math.min(width * ratio, 32000);
  canvas.height = height * ratio;
  const ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  if (!ed.peaks) return;
  const { peaks, per_second: per } = ed.peaks;
  ctx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim() || '#2f7d5b';
  ctx.globalAlpha = 0.75;
  const cols = canvas.width;
  const mid = canvas.height / 2;
  for (let x = 0; x < cols; x++) {
    const a = Math.floor(((x / cols) * ed.duration) * per);
    const b = Math.max(a + 1, Math.floor((((x + 1) / cols) * ed.duration) * per));
    let m = 0;
    for (let k = a; k < b && k < peaks.length; k++) m = Math.max(m, peaks[k]);
    const h = Math.max(1, m * (canvas.height - 4));
    ctx.fillRect(x, mid - h / 2, 1, h);
  }
}

function movePlayhead(t) {
  $('#playhead').style.left = `${LABEL_W + t * ed.pps}px`;
  $('#clock').textContent = `${clock(t)} / ${clock(ed.duration)}`;
  // keep the playhead in view while playing
  if (preview?.playing) {
    const sc = $('#tl-scroll');
    const x = LABEL_W + t * ed.pps;
    if (x > sc.scrollLeft + sc.clientWidth - 40 || x < sc.scrollLeft + LABEL_W) sc.scrollLeft = x - LABEL_W - 40;
  }
}

$('#zoom').addEventListener('input', (e) => {
  const sc = $('#tl-scroll');
  const centerT = (sc.scrollLeft + sc.clientWidth / 2 - LABEL_W) / ed.pps;
  ed.zoom = Number(e.target.value);
  renderTimeline();
  sc.scrollLeft = LABEL_W + centerT * ed.pps - sc.clientWidth / 2;
});
function relayout() { if (ed.open) { renderTimeline(); preview.groupKey = null; preview.draw(); } }
window.addEventListener('resize', relayout);

/* ---------- resizing: preview | panel, and the timeline's height (kept in this browser) ---------- */
const SIDE_DEFAULT = 0.7; // the panel's share of the width
const store = {
  get(k) { try { return JSON.parse(localStorage.getItem(`reelgen.${k}`)); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(`reelgen.${k}`, JSON.stringify(v)); } catch { /* private window */ } },
};
function setSide(share) {
  const main = $('.ed-main');
  const w = main.clientWidth || window.innerWidth;
  const min = 300 / w;
  const max = 1 - 200 / w;
  share = Math.min(Math.max(share, min), Math.max(min, max));
  main.style.setProperty('--side-w', `${(share * 100).toFixed(2)}%`);
  $('#split-v').setAttribute('aria-valuenow', Math.round(share * 100));
  return share;
}
function setTimeline(px) {
  const tl = $('.tl');
  if (px == null) {
    tl.style.removeProperty('--tl-h');
    tl.classList.remove('sized');
    return null;
  }
  px = Math.round(Math.min(Math.max(px, 120), window.innerHeight * 0.7));
  tl.style.setProperty('--tl-h', `${px}px`);
  tl.classList.add('sized');
  return px;
}
function dragSplit(handle, axis, onMove, onDone) {
  handle.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    handle.setPointerCapture(e.pointerId);
    handle.classList.add('dragging');
    document.body.classList.add('resizing', `resizing-${axis}`);
    const move = (ev) => { onMove(ev); relayout(); };
    const up = () => {
      handle.removeEventListener('pointermove', move);
      handle.removeEventListener('pointerup', up);
      handle.removeEventListener('pointercancel', up);
      handle.classList.remove('dragging');
      document.body.classList.remove('resizing', `resizing-${axis}`);
      onDone();
    };
    handle.addEventListener('pointermove', move);
    handle.addEventListener('pointerup', up);
    handle.addEventListener('pointercancel', up);
  });
}
let sideShare = setSide(store.get('side') ?? SIDE_DEFAULT);
let tlHeight = setTimeline(store.get('timeline'));
dragSplit($('#split-v'), 'v', (e) => {
  const r = $('.ed-main').getBoundingClientRect();
  sideShare = setSide((r.right - e.clientX) / r.width);
}, () => store.set('side', sideShare));
dragSplit($('#split-h'), 'h', (e) => {
  tlHeight = setTimeline($('.ed').getBoundingClientRect().bottom - e.clientY);
}, () => store.set('timeline', tlHeight));
$('#split-v').addEventListener('dblclick', () => { sideShare = setSide(SIDE_DEFAULT); store.set('side', sideShare); relayout(); });
$('#split-h').addEventListener('dblclick', () => { tlHeight = setTimeline(null); store.set('timeline', null); relayout(); });
$('#split-v').addEventListener('keydown', (e) => {
  const step = e.key === 'ArrowLeft' ? 0.02 : e.key === 'ArrowRight' ? -0.02 : 0;
  if (!step) return;
  e.preventDefault();
  sideShare = setSide(sideShare + step);
  store.set('side', sideShare);
  relayout();
});
$('#split-h').addEventListener('keydown', (e) => {
  const step = e.key === 'ArrowUp' ? 20 : e.key === 'ArrowDown' ? -20 : 0;
  if (!step) return;
  e.preventDefault();
  tlHeight = setTimeline((tlHeight ?? $('.tl').offsetHeight) + step);
  store.set('timeline', tlHeight);
  relayout();
});

/* timeline pointer work: seek, select, move cuts, slip a clip's in-point */
function timeAtX(clientX) {
  const r = $('#tl-inner').getBoundingClientRect();
  return Math.min(Math.max(0, (clientX - r.left - LABEL_W) / ed.pps), ed.duration);
}

$('#tl-inner').addEventListener('pointerdown', (e) => {
  if (e.button !== 0) return;
  const handle = e.target.closest('.handle');
  const clipEl = e.target.closest('.clip');
  const segEl = e.target.closest('.seg');
  const startX = e.clientX;
  const el = e.currentTarget;
  el.setPointerCapture(e.pointerId);
  let moved = false;
  let before = null;

  if (handle && !ed.locked) {
    const i = Number(handle.dataset.h);
    before = snapshot();
    const onMove = (ev) => {
      moved = true;
      const t = timeAtX(ev.clientX);
      const a = ed.clips[i];
      const b = ed.clips[i + 1];
      const cut = Math.min(Math.max(t, a.start + MIN_CLIP), b.end - MIN_CLIP);
      a.end = cut; b.start = cut;
      renderTimeline();
      preview.seek(cut);
    };
    drag(el, onMove, () => { if (moved) commitDrag(before); });
    return;
  }
  if (clipEl) {
    const i = Number(clipEl.dataset.i);
    const c = ed.clips[i];
    const v = ed.videos[c.video_id] || {};
    const orig = c.in_point;
    const onMove = (ev) => {
      const dx = ev.clientX - startX;
      if (!moved && Math.abs(dx) < 5) return;
      if (ed.locked) return;
      if (!moved) { before = snapshot(); moved = true; ed.sel = i; }
      const max = Math.max(0, (v.duration || orig + 60) - MIN_CLIP);
      c.in_point = Math.round(Math.min(Math.max(0, orig - dx / ed.pps), max) * 10) / 10;
      $('#tl-sel').textContent = `Plays from ${c.in_point.toFixed(1)} s into the clip`;
      preview.seek(Math.max(preview.time, c.start) < c.end ? Math.max(preview.time, c.start) : c.start);
    };
    drag(el, onMove, () => {
      if (moved) { commitDrag(before); return; }
      ed.sel = i;
      const seg = c.segment ?? segAt(c.start);
      if (seg >= 0) ed.seg = seg;
      const t = timeAtX(startX);
      preview.seek(t);
      renderTimeline();
      if (ed.tab !== 'footage') setTab('footage'); else renderFootage();
    });
    return;
  }
  if (segEl) {
    drag(el, () => {}, () => {
      ed.seg = Number(segEl.dataset.s);
      const s = segments()[ed.seg];
      preview.seek(s.start);
      ed.sel = clipAt(s.start);
      renderTimeline();
      renderTab();
      if (ed.tab === 'text') $(`.seg-row[data-i="${ed.seg}"]`)?.scrollIntoView({ block: 'nearest' });
    });
    return;
  }
  // ruler, waveform, empty track: seek and scrub
  preview.seek(timeAtX(e.clientX));
  drag(el, (ev) => preview.seek(timeAtX(ev.clientX)), () => {});
});

function drag(el, onMove, onUp) {
  const up = (ev) => {
    el.removeEventListener('pointermove', onMove);
    el.removeEventListener('pointerup', up);
    el.removeEventListener('pointercancel', up);
    onUp(ev);
  };
  el.addEventListener('pointermove', onMove);
  el.addEventListener('pointerup', up);
  el.addEventListener('pointercancel', up);
}

function commitDrag(before) {
  ed.undo.push(before);
  ed.redo = [];
  afterChange({ transcript: false, settings: false });
}

/* ---------- clip actions ---------- */
function currentClipIndex() {
  return ed.sel >= 0 ? ed.sel : clipAt(preview.time);
}

function useVideo(videoId, card) {
  if (card) ed.videos[videoId] = card;
  change(() => {
    const i = currentClipIndex();
    if (!ed.clips.length) {
      ed.clips = [{ video_id: videoId, start: 0, end: ed.duration, in_point: 0, segment: segAt(0) >= 0 ? 0 : null, manual: true }];
      ed.sel = 0;
      return;
    }
    const c = ed.clips[i >= 0 ? i : 0];
    Object.assign(c, { video_id: videoId, in_point: 0, manual: true });
  });
}

function addAtPlayhead(videoId, card) {
  if (card) ed.videos[videoId] = card;
  const t = preview.time;
  change(() => {
    if (!ed.clips.length) {
      ed.clips = [{ video_id: videoId, start: 0, end: ed.duration, in_point: 0, segment: null, manual: true }];
      ed.sel = 0;
      return;
    }
    const i = clipAt(t);
    const c = ed.clips[i];
    if (t - c.start < MIN_CLIP * 2) { Object.assign(c, { video_id: videoId, in_point: 0, manual: true }); ed.sel = i; return; }
    const added = { video_id: videoId, start: t, end: c.end, in_point: 0, segment: segAt(t) >= 0 ? segAt(t) : null, manual: true };
    c.end = t;
    ed.clips.splice(i + 1, 0, added);
    ed.sel = i + 1;
  });
}

function splitClip() {
  const i = currentClipIndex();
  const c = ed.clips[i];
  const t = preview.time;
  if (!c || t - c.start < MIN_CLIP || c.end - t < MIN_CLIP) { toast('Put the playhead inside a clip to split it', { bad: true }); return; }
  change(() => {
    const second = { ...c, start: t, in_point: c.in_point + (t - c.start), manual: true };
    c.end = t;
    ed.clips.splice(i + 1, 0, second);
    ed.sel = i + 1;
  });
}

function removeClip() {
  const i = currentClipIndex();
  if (i < 0) return;
  change(() => { ed.clips.splice(i, 1); ed.sel = Math.min(i, ed.clips.length - 1); });
  const c = ed.clips[ed.sel];
  if (c) { const seg = c.segment ?? segAt(c.start); if (seg >= 0) { ed.seg = seg; renderTab(); } }
}

function moveClip(dir) {
  const i = currentClipIndex();
  const j = i + dir;
  if (i < 0 || j < 0 || j >= ed.clips.length) return;
  change(() => {
    const a = ed.clips[i];
    const b = ed.clips[j];
    for (const k of ['video_id', 'in_point']) [a[k], b[k]] = [b[k], a[k]];
    a.manual = true; b.manual = true;
    ed.sel = j;
  });
}

/* ---------- Footage panel ---------- */
function videoCard(v, actions, extra = '') {
  return `<div class="vcard" data-v="${v.id}">
    <div class="vthumb" data-preview="${v.id}"><img src="${thumb(v.id)}" alt="" loading="lazy">
      ${v.duration ? `<span class="dur">${clock(v.duration, false)}</span>` : ''}</div>
    <div class="vinfo"><b title="${esc(v.file_name || '')}">${esc(v.file_name || `video #${v.id}`)}</b>
      <span class="muted small">${esc([v.category, v.subcategory].filter(Boolean).join(' · '))}</span>${extra}
      <span class="vact">${actions}</span></div>
  </div>`;
}

function renderFootage() {
  const box = $('#tab-footage');
  const i = currentClipIndex();
  const c = ed.clips[i];
  const segIdx = ed.seg >= 0 ? ed.seg : c?.segment ?? segAt(preview.time);
  const seg = segments()[segIdx];
  const kw = ed.keywords?.[segIdx];
  let html = '';
  if (c) {
    const v = ed.videos[c.video_id] || { id: c.video_id };
    const max = Math.max(0, (v.duration || c.in_point + 10) - MIN_CLIP);
    const pb = playback(c, v.duration);
    html += `<section class="insp">
      <h3>Clip ${i + 1} <span class="muted small">${clock(c.start)}–${clock(c.end)}${c.manual ? ' · picked by you' : ''}</span></h3>
      ${videoCard({ ...v, id: c.video_id }, '', v.exists === false ? '<span class="bad small">File missing: is the drive connected?</span>' : '')}
      <label class="inpoint">Plays from <b>${c.in_point.toFixed(1)} s</b> into the clip
        <input type="range" id="inpoint" min="0" max="${max.toFixed(1)}" step="0.1" value="${c.in_point}"></label>
      ${pb.loop ? '<p class="muted small">The clip is shorter than its time on screen, so it loops.</p>'
    : pb.speed < 0.999 ? `<p class="muted small">Slowed to ${Math.round(pb.speed * 100)}% to fill its time.</p>` : ''}
      <div class="btnrow">
        <button class="btn small" data-a="split" title="Split at the playhead (S)">Split</button>
        <button class="btn small" data-a="left" ${i <= 0 ? 'disabled' : ''} title="Swap with the clip before">◀ Move</button>
        <button class="btn small" data-a="right" ${i >= ed.clips.length - 1 ? 'disabled' : ''} title="Swap with the clip after">Move ▶</button>
        <button class="btn small danger" data-a="remove" title="Remove (Delete)">Remove</button>
      </div>
    </section>`;
  } else {
    html += '<section class="insp"><p class="muted">Select a clip on the timeline, or pick one below to fill the reel.</p></section>';
  }
  if (seg) {
    const list = (ed.suggestions[segIdx] || []).map((s) => ({ ...s, video: ed.videos[s.video_id] })).filter((s) => s.video);
    html += `<section class="sugg"><div class="sec-head"><h3>Suggested for segment ${segIdx + 1}</h3>
      <button class="btn small ghost" data-a="refresh" title="Ask the AI again for this segment">Refresh</button></div>
      <p class="seg-text" dir="auto">“${esc(seg.text)}”</p>
      ${kw?.keywords?.length ? `<p class="chips">${kw.keywords.map((k) => `<span class="chip">${esc(k)}</span>`).join('')}</p>` : ''}
      <div class="vgrid">${list.length ? list.map((s) => videoCard(s.video,
    `<button class="btn small" data-use="${s.video_id}">Use</button><button class="btn small ghost" data-add="${s.video_id}" title="Add at the playhead">Add</button>`,
    `<span class="matched small">${s.matched.map(esc).join(', ')}</span>`)).join('')
    : '<p class="muted small">No library footage matched this segment. Search below.</p>'}</div>
    </section>`;
  }
  html += `<section class="search"><div class="sec-head"><h3>Search the library</h3>
      <button class="btn small ghost" data-a="refresh-all" title="Suggest footage again for every segment (your own picks stay)">Refresh all</button></div>
    <form id="lib-form" class="lib-form">
      <input id="lib-q" type="search" placeholder="Search tags, scenes, descriptions…" value="${esc(ed.search.q)}" aria-label="Search the library">
      <select id="lib-cat" aria-label="Category"><option value="">All categories</option>
        ${catalog.categories.map((k) => `<option value="${k}" ${k === ed.search.category ? 'selected' : ''}>${k.replace(/_/g, ' ')}</option>`).join('')}</select>
    </form>
    <div id="lib-results" class="vgrid"></div>
    <button id="lib-more" class="btn small block" type="button" hidden>Show more</button>
  </section>`;
  const keep = $('#lib-q') === document.activeElement;
  box.innerHTML = html;
  renderResults();
  if (keep) { const q = $('#lib-q'); q.focus(); q.setSelectionRange(q.value.length, q.value.length); }
  if (!ed.search.done && !ed.search.loading) runSearch();
}

function renderResults() {
  const box = $('#lib-results');
  if (!box) return;
  const items = ed.search.items;
  box.innerHTML = items.length ? items.map((v) => videoCard(v,
    `<button class="btn small" data-use="${v.id}">Use</button><button class="btn small ghost" data-add="${v.id}" title="Add at the playhead">Add</button>`,
    v.tags?.length ? `<span class="matched small">${v.tags.slice(0, 4).map(esc).join(', ')}</span>` : '')).join('')
    : `<p class="muted small">${ed.search.loading ? 'Searching…' : 'No analyzed videos match.'}</p>`;
  $('#lib-more').hidden = ed.search.items.length >= ed.search.total || !items.length;
}

async function runSearch(more = false) {
  ed.search.loading = true;
  const offset = more ? ed.search.items.length : 0;
  try {
    const r = await api(`/library?q=${encodeURIComponent(ed.search.q)}&category=${encodeURIComponent(ed.search.category)}&offset=${offset}&limit=24`);
    ed.search.items = more ? [...ed.search.items, ...r.items] : r.items;
    ed.search.total = r.total - (r.missing || 0);
    for (const v of r.items) ed.videos[v.id] = { ...ed.videos[v.id], ...v, exists: true };
  } catch (e) { toast(e.message, { bad: true }); }
  ed.search.loading = false;
  ed.search.done = true;
  renderResults();
}

$('#tab-footage').addEventListener('submit', (e) => { e.preventDefault(); });
$('#tab-footage').addEventListener('input', (e) => {
  if (e.target.id === 'lib-q') {
    ed.search.q = e.target.value;
    clearTimeout(runSearch.timer);
    runSearch.timer = setTimeout(() => runSearch(), 300);
  } else if (e.target.id === 'inpoint') {
    const c = ed.clips[currentClipIndex()];
    if (!c) return;
    if (!ed.inpointBefore) ed.inpointBefore = snapshot();
    c.in_point = Number(e.target.value);
    e.target.previousElementSibling.textContent = `${c.in_point.toFixed(1)} s`;
    preview.seek(Math.min(Math.max(preview.time, c.start), c.end - 0.05));
  }
});
$('#tab-footage').addEventListener('change', (e) => {
  if (e.target.id === 'lib-cat') { ed.search.category = e.target.value; runSearch(); }
  if (e.target.id === 'inpoint' && ed.inpointBefore) {
    const before = ed.inpointBefore;
    ed.inpointBefore = null;
    const c = ed.clips[currentClipIndex()];
    if (c) c.manual = true;
    commitDrag(before);
  }
});
$('#tab-footage').addEventListener('click', async (e) => {
  const use = e.target.closest('[data-use]');
  const add = e.target.closest('[data-add]');
  const a = e.target.closest('[data-a]');
  if (e.target.id === 'lib-more') { runSearch(true); return; }
  if (use) { const id = Number(use.dataset.use); useVideo(id, ed.videos[id]); return; }
  if (add) { const id = Number(add.dataset.add); addAtPlayhead(id, ed.videos[id]); return; }
  if (!a) return;
  const act = a.dataset.a;
  if (act === 'split') splitClip();
  else if (act === 'left') moveClip(-1);
  else if (act === 'right') moveClip(1);
  else if (act === 'remove') removeClip();
  else if (act === 'refresh' || act === 'refresh-all') {
    if (ed.seq !== ed.savedSeq) await save();
    const segIdx = ed.seg >= 0 ? ed.seg : segAt(preview.time);
    try {
      await send(`/projects/${ed.id}/suggest`, 'POST', act === 'refresh' ? { segment: segIdx } : {});
      ed.locked = true;
      showNote();
      poll();
    } catch (err) { toast(err.message, { bad: true }); }
  }
});

/* hover a thumbnail: play the clip muted, in place */
$('.side').addEventListener('pointerover', (e) => {
  const t = e.target.closest('[data-preview]');
  if (!t || t.querySelector('video')) return;
  const v = document.createElement('video');
  v.muted = true; v.autoplay = true; v.loop = true; v.playsInline = true;
  v.src = stream(t.dataset.preview);
  t.append(v);
  t.addEventListener('pointerleave', () => v.remove(), { once: true });
});

/* ---------- Transcript panel ---------- */
function renderText() {
  const box = $('#tab-text');
  const segs = segments();
  const edited = segs.some((s) => s.edited);
  box.innerHTML = `<div class="text-tools">
      <a class="btn small" href="${API}/projects/${ed.id}/transcript.srt" download>SRT</a>
      <a class="btn small" href="${API}/projects/${ed.id}/transcript.words.srt" download>Word SRT</a>
      <a class="btn small" href="${API}/projects/${ed.id}/transcript.txt" download>TXT</a>
      <span class="spacer"></span>
      <button class="btn small" data-t="add">Add text at playhead</button>
      <button class="btn small ghost" data-t="again" title="Run speech recognition again">Transcribe again</button>
    </div>
    ${ed.transcript.language_name ? `<p class="muted small">${esc(ed.transcript.language_name)} · ${segs.length} segments${edited ? ' · has your corrections' : ''}</p>` : ''}
    <div class="seg-list">${segs.map((s, i) => `<div class="seg-row ${i === ed.seg ? 'sel' : ''} ${s.edited ? 'edited' : ''}" data-i="${i}">
      <div class="seg-meta">
        <button class="seg-go" data-t="go" title="Play from here">${i + 1}</button>
        <input class="tnum" type="number" step="0.1" min="0" value="${s.start.toFixed(2)}" data-f="start" aria-label="Start (s)">
        <span class="muted">–</span>
        <input class="tnum" type="number" step="0.1" min="0" value="${s.end.toFixed(2)}" data-f="end" aria-label="End (s)">
        <span class="spacer"></span>
        <button class="icon-btn" data-t="split" title="Split at the cursor">✂︎</button>
        <button class="icon-btn" data-t="merge" title="Merge with the next segment" ${i === segs.length - 1 ? 'disabled' : ''}>⤓</button>
        <button class="icon-btn danger" data-t="del" title="Delete this segment">✕</button>
      </div>
      <textarea dir="auto" rows="2" spellcheck="true">${esc(s.text)}</textarea>
    </div>`).join('') || '<p class="muted">No speech was found. Use “Add text at playhead” to write subtitles yourself.</p>'}</div>`;
}

$('#tab-text').addEventListener('focusin', (e) => {
  if (e.target.tagName === 'TEXTAREA') {
    ed.typing = true;
    const i = Number(e.target.closest('.seg-row').dataset.i);
    if (ed.seg !== i) { ed.seg = i; renderSegs(); }
  }
});
$('#tab-text').addEventListener('focusout', (e) => {
  if (e.target.tagName === 'TEXTAREA') { ed.typing = false; ed.textBurst = false; }
});
$('#tab-text').addEventListener('input', (e) => {
  if (e.target.tagName !== 'TEXTAREA' || ed.locked) return;
  const i = Number(e.target.closest('.seg-row').dataset.i);
  if (!ed.textBurst) { ed.undo.push(snapshot()); ed.redo = []; ed.textBurst = true; }
  const seg = segments()[i];
  seg.text = e.target.value.replace(/\s+/g, ' ').trim();
  seg.words = wordsFor(seg);
  seg.edited = true;
  ed.seq++;
  requestLayout();
  scheduleSave();
  renderSegs();
  $('#undo').disabled = false;
});
$('#tab-text').addEventListener('change', (e) => {
  if (!e.target.classList.contains('tnum')) return;
  const i = Number(e.target.closest('.seg-row').dataset.i);
  const v = Math.max(0, Math.min(Number(e.target.value), ed.duration));
  change(() => {
    const s = segments()[i];
    s[e.target.dataset.f] = v;
    if (s.end <= s.start) s.end = Math.min(ed.duration, s.start + 0.2);
    s.words = spread(s.text, s.start, s.end);
    s.edited = true;
  }, { transcript: true });
});
$('#tab-text').addEventListener('click', async (e) => {
  const b = e.target.closest('[data-t]');
  if (!b) return;
  const row = b.closest('.seg-row');
  const i = row ? Number(row.dataset.i) : -1;
  const segs = segments();
  const act = b.dataset.t;
  if (act === 'go') { ed.seg = i; preview.seek(segs[i].start); ed.sel = clipAt(segs[i].start); renderTimeline(); return; }
  if (act === 'split') {
    const ta = row.querySelector('textarea');
    const before = ta.value.slice(0, ta.selectionStart).trim().split(/\s+/).filter(Boolean).length;
    const s = segs[i];
    const words = wordsFor(s);
    if (before <= 0 || before >= words.length) { toast('Put the cursor between two words to split there', { bad: true }); return; }
    change(() => {
      const a = words.slice(0, before);
      const bw = words.slice(before);
      const cut = bw[0].start;
      segs.splice(i, 1,
        { start: s.start, end: cut, text: a.map((w) => w.text).join(' '), words: a, edited: true },
        { start: cut, end: s.end, text: bw.map((w) => w.text).join(' '), words: bw, edited: true });
      for (const c of ed.clips) if (c.segment != null && c.segment > i) c.segment += 1;
      shiftKeyed(i, +1);
    }, { transcript: true });
  } else if (act === 'merge' && i < segs.length - 1) {
    change(() => {
      const a = segs[i];
      const bb = segs[i + 1];
      const words = [...wordsFor(a), ...wordsFor(bb)];
      segs.splice(i, 2, { start: a.start, end: bb.end, text: `${a.text} ${bb.text}`, words, edited: true });
      for (const c of ed.clips) if (c.segment != null && c.segment > i) c.segment -= 1;
      shiftKeyed(i + 1, -1);
    }, { transcript: true });
  } else if (act === 'del') {
    change(() => {
      segs.splice(i, 1);
      for (const c of ed.clips) if (c.segment != null && c.segment > i) c.segment -= 1; else if (c.segment === i) c.segment = null;
      shiftKeyed(i + 1, -1);
    }, { transcript: true });
  } else if (act === 'add') {
    const t = preview.time;
    const next = segs.find((s) => s.start > t);
    const end = Math.min(ed.duration, next ? next.start : t + 2, t + 3);
    if (end - t < 0.3) { toast('There is no room for new text here: move the playhead', { bad: true }); return; }
    change(() => {
      const s = { start: t, end, text: 'New text', words: spread('New text', t, end), edited: true };
      segs.push(s);
      segs.sort((x, y) => x.start - y.start);
      ed.transcript.status = 'speech';
      ed.seg = segs.indexOf(s);
    }, { transcript: true });
    setTimeout(() => { const ta = $(`.seg-row[data-i="${ed.seg}"] textarea`); ta?.focus(); ta?.select(); }, 0);
  } else if (act === 'again') {
    const edited = segs.some((s) => s.edited);
    if (edited && !(await confirmBox('Transcribe again?', 'Your corrections to this transcript will be replaced by a new transcription.', 'Transcribe again'))) return;
    try {
      await send(`/projects/${ed.id}/transcribe`, 'POST', { replace: true });
      ed.locked = true;
      toast('Transcribing again');
      showNote();
      poll();
    } catch (err) { toast(err.message, { bad: true }); }
  }
});

/* keywords and suggestions are kept per segment number: move them along when segments are split or merged */
function shiftKeyed(from, by) {
  const keys = Object.keys(ed.suggestions).map(Number).sort((a, b) => (by > 0 ? b - a : a - b));
  const out = {};
  for (const k of keys) out[k >= from ? k + by : k] = ed.suggestions[k];
  ed.suggestions = out;
  if (Array.isArray(ed.keywords)) {
    if (by > 0) ed.keywords.splice(from, 0, null); else ed.keywords.splice(from, 1);
  }
}

/* ---------- Look panel ---------- */
function segmented(name, options, value, path) {
  return `<div class="segctl" role="radiogroup" aria-label="${esc(name)}">${Object.entries(options).map(([k, o]) =>
    `<button type="button" role="radio" aria-checked="${k === value}" data-set="${path}" data-val="${k}">${esc(o.label || o)}</button>`).join('')}</div>`;
}

function renderLook() {
  const s = ed.settings;
  const sub = s.subtitles;
  const c0 = ed.clips[0];
  const colorDots = (path, value) => `<div class="dots">${Object.entries(catalog.colors).map(([k, hex]) =>
    `<button type="button" class="dot-btn" style="--c:${hex}" aria-label="${k}" title="${k}" aria-pressed="${k === value}" data-set="${path}" data-val="${k}"></button>`).join('')}</div>`;
  $('#tab-look').innerHTML = `
    <section class="look-sec"><h3>Frame</h3>
      <label class="lbl">Size</label>${segmented('Size', Object.fromEntries(Object.entries(catalog.aspects).map(([k, v]) => [k, v.label])), s.aspect, 'aspect')}
      <label class="lbl">Clips</label>${segmented('Fit', Object.fromEntries(Object.entries(catalog.fits).map(([k, v]) => [k, k === 'fill' ? 'Fill (crop)' : 'Fit + blur'])), s.fit, 'fit')}
    </section>
    <section class="look-sec"><h3>Colour look</h3>
      <div class="looks">${Object.entries(catalog.looks).map(([k, l]) => `<button type="button" class="look ${k === s.look ? 'on' : ''}" data-set="look" data-val="${k}">
        <span class="look-img" style="filter:${l.css};${c0 ? `background-image:url('${thumb(c0.video_id)}')` : ''}"></span>${esc(l.label)}</button>`).join('')}</div>
    </section>
    <section class="look-sec"><h3>Motion and transitions</h3>
      <label class="lbl">Motion</label>${segmented('Motion', { none: 'None', zoom: 'Gentle zoom' }, s.motion, 'motion')}
      <label class="lbl">Between clips</label>${segmented('Transition', { cut: 'Cut', crossfade: 'Crossfade' }, s.transition, 'transition')}
      ${s.transition === 'crossfade' ? `<label class="range">Crossfade <b>${s.transition_seconds.toFixed(1)} s</b>
        <input type="range" min="0.1" max="1.5" step="0.1" value="${s.transition_seconds}" data-num="transition_seconds"></label>` : ''}
    </section>
    <section class="look-sec"><h3>Subtitles <label class="switch-l"><input type="checkbox" data-bool="subtitles.show" ${sub.show ? 'checked' : ''}> Show</label></h3>
      <label class="lbl" for="font-pick">Font</label>
      <select id="font-pick" data-sel="subtitles.font">${fontOptions(sub.font)}</select>
      <p class="font-sample" style="font-family:${esc(fontCss(sub.font))}">${esc(fontSample())}</p>
      <label class="lbl">Text colour</label>${colorDots('subtitles.color', sub.color)}
      <label class="lbl">Spoken word</label>${colorDots('subtitles.highlight', sub.highlight)}
      <label class="lbl">Position</label>${segmented('Position', { top: 'Top', middle: 'Middle', bottom: 'Bottom' }, sub.position, 'subtitles.position')}
      <label class="range">Size <b>${sub.size}%</b><input type="range" min="3" max="16" step="0.5" value="${sub.size}" data-num="subtitles.size"></label>
      <label class="range">Distance from edge <b>${sub.margin}%</b><input type="range" min="2" max="45" step="1" value="${sub.margin}" data-num="subtitles.margin"></label>
      <label class="range">Outline <b>${sub.outline}</b><input type="range" min="0" max="12" step="0.5" value="${sub.outline}" data-num="subtitles.outline"></label>
      <label class="range">Words at once <b>${sub.words}</b><input type="range" min="1" max="6" step="1" value="${sub.words}" data-num="subtitles.words"></label>
      <label class="check"><input type="checkbox" data-bool="subtitles.pop" ${sub.pop ? 'checked' : ''}> The spoken word pops</label>
    </section>
    <section class="look-sec"><h3>Make the text stand out</h3>
      ${pct('Vignette (darker edges)', 'vignette', s.vignette)}
      ${pct('Shade behind the text', 'subtitles.backdrop', sub.backdrop)}
      ${pct('Blur behind the text', 'subtitles.backdrop_blur', sub.backdrop_blur)}
      <label class="lbl">Text background</label>${colorDots('subtitles.box', sub.box)}
      ${pct('Background opacity', 'subtitles.box_opacity', sub.box_opacity)}
    </section>
    <button class="btn small block" data-default type="button">Use these settings for new reels</button>`;
}

/* a 0-100 slider; 0 shows as "off" */
function pct(label, path, value) {
  return `<label class="range">${esc(label)} <b>${value ? `${value}%` : 'off'}</b>
    <input type="range" min="0" max="100" step="5" value="${value}" data-num="${path}" data-unit="pct"></label>`;
}

/* Fonts: the suggested ones first, then every font installed on this Mac. */
function fontCss(name) {
  const f = name === 'auto' ? (catalog.font_by_language[ed.project?.language] || catalog.default_font) : name;
  return `"${f}", -apple-system, sans-serif`;
}
function fontSample() {
  const seg = ed.transcript?.segments?.find((x) => x.text);
  return seg ? seg.text.split(/\s+/).slice(0, 5).join(' ') : 'The quick brown fox';
}
function fontOptions(current) {
  const opt = (f) => `<option value="${esc(f)}" ${f === current ? 'selected' : ''}>${f === 'auto' ? 'Automatic (by language)' : esc(f)}</option>`;
  const suggested = catalog.fonts;
  const rest = (catalog.system_fonts || []).filter((f) => !suggested.includes(f));
  const known = suggested.includes(current) || rest.includes(current);
  return `<optgroup label="Suggested">${suggested.map(opt).join('')}${known ? '' : opt(current)}</optgroup>`
    + (rest.length ? `<optgroup label="All fonts on this Mac (${rest.length})">${rest.map(opt).join('')}</optgroup>` : '');
}

function setPath(obj, path, value) {
  const keys = path.split('.');
  let o = obj;
  for (const k of keys.slice(0, -1)) o = o[k];
  o[keys[keys.length - 1]] = value;
}

$('#tab-look').addEventListener('click', async (e) => {
  if (e.target.closest('[data-default]')) {
    try { await send('/defaults', 'PUT', { settings: ed.settings }); toast('New reels will start with these settings'); } catch (err) { toast(err.message, { bad: true }); }
    return;
  }
  const b = e.target.closest('[data-set]');
  if (!b) return;
  const aspectChanged = b.dataset.set === 'aspect';
  change(() => setPath(ed.settings, b.dataset.set, b.dataset.val), { settings: true });
  if (aspectChanged) preview.groupKey = null;
});
$('#tab-look').addEventListener('input', (e) => {
  const el = e.target;
  if (!el.dataset.num) return;
  if (!ed.lookBefore) ed.lookBefore = snapshot();
  setPath(ed.settings, el.dataset.num, Number(el.value));
  el.previousElementSibling.textContent = el.dataset.unit === 'pct' ? (Number(el.value) ? `${el.value}%` : 'off')
    : el.dataset.num === 'transition_seconds' ? `${Number(el.value).toFixed(1)} s`
      : el.dataset.num.endsWith('size') || el.dataset.num.endsWith('margin') ? `${el.value}%` : el.value;
  requestLayout(60);
});
$('#tab-look').addEventListener('change', (e) => {
  const el = e.target;
  if (el.dataset.num && ed.lookBefore) {
    const before = ed.lookBefore;
    ed.lookBefore = null;
    commitDrag(before);
    requestLayout(0);
  } else if (el.dataset.bool) {
    change(() => setPath(ed.settings, el.dataset.bool, el.checked), { settings: true });
  } else if (el.dataset.sel) {
    change(() => setPath(ed.settings, el.dataset.sel, el.value), { settings: true });
  }
});

/* ---------- top bar ---------- */
$('#play').addEventListener('click', () => preview.toggle());
$('#undo').addEventListener('click', undo);
$('#redo').addEventListener('click', redo);
$('#ed-name').addEventListener('change', async (e) => {
  const name = e.target.value.trim();
  if (!name) { e.target.value = ed.project.name; return; }
  await save();
  try {
    const r = await send(`/projects/${ed.id}`, 'PUT', { version: ed.version, name });
    ed.version = r.version;
    ed.project.name = name;
    document.title = `${name} · Reel Generator`;
  } catch (err) { toast(err.message, { bad: true }); }
});
$('#ed-name').addEventListener('keydown', (e) => { if (e.key === 'Enter') e.target.blur(); });
$('#export').addEventListener('click', async () => {
  if (ed.seq !== ed.savedSeq) await save();
  const status = await api('/status');
  if (!status.ffmpeg) { toast(status.ffmpeg_hint, { bad: true }); return; }
  const answer = await askExport(ed.project.name, status.export_folder);
  if (!answer) return;
  try {
    const r = await send(`/projects/${ed.id}/export`, 'POST', answer);
    toast(`Exporting to ${r.folder}`);
    poll();
  } catch (err) { toast(err.message, { bad: true }); }
});

document.addEventListener('keydown', (e) => {
  if (!ed.open) return;
  const inField = e.target.closest('input, textarea, select, [contenteditable]');
  const mod = e.metaKey || e.ctrlKey;
  if (mod && e.key.toLowerCase() === 'z' && !inField) {
    e.preventDefault();
    if (e.shiftKey) redo(); else undo();
    return;
  }
  if (inField || mod || document.querySelector('dialog[open]')) return;
  if (e.key === ' ') { e.preventDefault(); preview.toggle(); } else if (e.key === 'Delete' || e.key === 'Backspace') { if (ed.sel >= 0) { e.preventDefault(); removeClip(); } } else if (e.key.toLowerCase() === 's') splitClip();
  else if (e.key === 'ArrowLeft') preview.seek(preview.time - (e.shiftKey ? 5 : 1));
  else if (e.key === 'ArrowRight') preview.seek(preview.time + (e.shiftKey ? 5 : 1));
});
window.addEventListener('beforeunload', () => { if (ed.open && ed.seq !== ed.savedSeq) save(); });
