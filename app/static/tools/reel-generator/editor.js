/* The reel editor: preview, timeline (narration, background audio, text & shapes, footage, subtitles) and its panels.
   Every change is saved by itself (debounced) and can be undone. While the app is finding footage for this reel,
   editing waits so the two don't overwrite each other. */
import {
  $, $$, API, ApiError, api, askExport, clock, exportName, confirmBox, esc, send, setOwnReel, stream, thumb, timeLeft, toast,
} from './common.js';
import { FRAME_DEFAULT, FRAME_KEYS, Preview, frameOf, isPlainFrame, playback } from './preview.js';
import { ClipStage, MAX_SCALE, MIN_SCALE, fitCropAspect, resetFrame } from './clipframe.js';
import { openSeo } from './seo-panel.js';
import { EMPTY as NO_FOCUS, FAVOURITES, bumpFavourites, countLater, focusEvent, focusHtml, loadOptions, summary } from './focus.js';
import { FONT_FACTOR, MAX_OVERLAYS, OverlayStage, label, newOverlay, uid, visibleAt } from './overlays.js';
import {
  ACCEPT, MAX_SOUNDS, MIN_SOUND, barHtml, drawBar, fmtSound, maxEnd, newSound, normSound, panelHtml, trimStart,
} from './sounds.js';

const MIN_CLIP = 0.1;
const LABEL_W = 96;
const MAX_CANVAS = 30000;
const OV_ROW = 24; // px per row of the timeline's text & shapes lane
const AU_ROW = 32; // the same for the audio lane

let catalog = null;
let preview = null;
let stage = null; // the text and shapes over the preview
let clipStage = null; // the selected clip's frame (move, zoom) and crop box over the preview

const ed = {
  id: null, open: false, project: null, version: 0, duration: 0,
  transcript: { segments: [] }, clips: [], settings: null, layout: null,
  videos: {}, suggestions: {}, keywords: [],
  sel: -1, seg: -1, tab: 'footage', ov: null, ovBefore: null,
  au: null, auBefore: null, auBusy: false, soundPeaks: {}, // background audio: the selected one, waveforms by file
  undo: [], redo: [], seq: 0, savedSeq: 0, saveTimer: 0, layoutTimer: 0, saving: false, conflict: false,
  peaks: null, pps: 10, zoom: 0, locked: false, jobs: [], pollTimer: 0, exportJob: null,
  search: { q: '', category: '', items: [], total: 0, loading: false, done: false },
  focus: { open: false, count: null, applied: null }, // footage focus box: open, its video count, the focus last suggested with
  typing: false,
  frameSel: false, // the selected clip shows its frame in the player (move, zoom)
  cropping: -1, cropAspect: 'free', // the clip whose crop box is open, and the shape it is locked to
  range: null, // a stretch of the timeline chosen with shift-drag: {a, b} seconds
};

/* ---------- local copies of the server's rules (timeline.normalize, transcript spread) ---------- */
function normClips(clips, duration) {
  const good = clips.filter((c) => c && c.video_id != null).map((c) => ({ ...c, start: Math.max(0, c.start), end: Math.min(c.end, duration) }))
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
const ovs = () => ed.settings?.overlays || [];
const curOv = () => ovs().find((o) => o.id === ed.ov) || null;
const sounds = () => ed.settings?.audio || [];
const curSound = () => sounds().find((a) => a.id === ed.au) || null;
const soundUrl = (src) => `${API}/projects/${ed.id}/sounds/${src}`;
const outSize = () => catalog.aspects[ed.settings.aspect];
const segAt = (t) => segments().findIndex((s, i, all) => t >= (i ? s.start : 0) && t < (all[i + 1]?.start ?? Infinity));
const clipAt = (t) => ed.clips.findIndex((c) => t >= c.start && t < c.end);

/* ---------- open / close ---------- */
export async function openEditor(id) {
  if (ed.open && ed.id === id) return;
  closeEditor();
  Object.assign(ed, {
    id, open: true, undo: [], redo: [], seq: 0, savedSeq: 0, sel: -1, seg: -1, ov: null, au: null, auBefore: null, soundPeaks: {}, conflict: false, locked: false,
    frameSel: false, cropping: -1, range: null,
    peaks: null, layout: null, exportJob: null, jobs: [], zoom: 0,
    search: { q: '', category: '', items: [], total: 0, loading: false, done: false },
    focus: { open: false, count: null, applied: null },
  });
  $('#zoom').value = 0;
  $('#ed-saved').textContent = ''; // not the state of the reel open before
  if (!preview) setupPreview();
  preview.cropping = -1;
  $('#screen').classList.remove('cropping');
  if (!catalog) catalog = await api('/catalog');
  setOwnReel(id); // clip video 0 is this reel's own video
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
  ed.settings.overlays ||= [];
  ed.settings.audio ||= [];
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
    sounds: sounds().map((a) => ({ ...a, url: soundUrl(a.src) })),
    videos: Object.fromEntries(Object.entries(ed.videos).map(([k, v]) => [k, v])),
  }));
  stage = new OverlayStage($('#ovl'), {
    state: () => ({ overlays: ovs(), width: outSize().width, height: outSize().height, selected: ed.ov }),
    font: (name) => fontCss(name),
    image: (src) => `${API}/projects/${ed.id}/images/${src}`,
    select: (id) => selectOverlay(id),
    begin: () => { if (ed.locked) return null; return snapshot(); },
    live: () => syncOverlayFields(),
    commit: (before) => { if (before) commitDrag(before); },
    edit: (id) => { selectOverlay(id); setTimeout(() => { const ta = $('#ov-text'); ta?.focus(); ta?.select(); }, 0); },
  });
  clipStage = new ClipStage($('#cfl'), {
    state: () => {
      const i = ed.cropping >= 0 ? ed.cropping : preview.clipIndexAt(preview.time);
      return {
        index: i, clip: ed.clips[i] || null, selected: ed.frameSel && ed.sel === i && i >= 0, cropping: ed.cropping >= 0 && ed.cropping === i,
        aspect: ed.cropAspect, out: outSize(),
      };
    },
    rect: (i) => (ed.clips[i] ? preview.screenRect(ed.clips[i], null, i) : null),
    select: (i) => selectClipFrame(i),
    begin: () => { if (ed.locked) { toast('Wait until the footage suggestions are done', { bad: true }); return null; } return snapshot(); },
    live: () => { preview.draw(); clipStage.draw(); syncFrameFields(); },
    commit: (before) => { const c = ed.clips[ed.cropping >= 0 ? ed.cropping : ed.sel]; if (c) c.manual = true; commitDrag(before); },
    dblclick: () => startCrop(preview.clipIndexAt(preview.time)),
    cropDone: () => endCrop(),
    cropAspect: (k) => setCropAspect(k),
  });
  preview.afterDraw = (t, force) => { clipStage.draw(force); stage.draw(t, force); paintWatermark(); paintFinish(t); };
  // a click on the video outside the text and shapes lets go of the selected one
  $('#screen').addEventListener('pointerdown', (e) => { if (ed.ov && !e.target.closest('[data-ov], .ov-h')) selectOverlay(null); });
  preview.onTime = (t) => {
    movePlayhead(t);
    if (ed.cropping >= 0 && preview.clipIndexAt(t) !== ed.cropping) endCrop(); // the playhead left the clip
  };
  preview.onPlayState = (on) => {
    if (on && ed.cropping >= 0) endCrop();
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
  if (ed.ov && !curOv()) ed.ov = null; // undone or deleted
  if (ed.au && !curSound()) ed.au = null;
  if (ed.cropping >= ed.clips.length) endCrop(false);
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
  // footage cards show how a clip will sit in this frame (tall frames get a 4:5 card, not a very long one)
  $('.side').style.setProperty('--thumb-ar', asp.width >= asp.height ? `${asp.width} / ${asp.height}` : '4 / 5');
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
  for (const t of ['footage', 'text', 'overlays', 'audio', 'look']) $(`#tab-${t}`).hidden = t !== tab;
  renderTab();
}
$('.tabs').addEventListener('click', (e) => { const b = e.target.closest('[data-tab]'); if (b) setTab(b.dataset.tab); });

function renderTab() {
  if (ed.tab === 'footage') renderFootage();
  else if (ed.tab === 'text') { if (!ed.typing) renderText(); } else if (ed.tab === 'overlays') renderOverlays();
  else if (ed.tab === 'audio') renderAudio();
  else renderLook();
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
      <span class="trim l" data-trim="l" data-i="${i}" title="${i ? 'Drag to trim the start of this clip (the clip before plays on)' : 'Drag to start later in the footage'}"></span>
      ${i < ed.clips.length - 1 ? `<span class="trim r" data-trim="r" data-i="${i}" title="Drag to trim the end of this clip (the next clip starts sooner or later)"></span>` : ''}
      ${isPlainFrame(c) ? '' : '<span class="clip-fr" title="Zoomed, moved or cropped">⤢</span>'}
    </div>`;
  }).join('') : '<div class="track-empty">No footage yet: pick clips in the Footage panel</div>';
  renderSegs();
  renderAudioLane();
  renderOvLane();
  drawWave();
  movePlayhead(preview.time);
  renderRange();
  const c = ed.clips[ed.sel];
  $('#tl-sel').textContent = ed.range ? `Selected ${clock(ed.range.a)}–${clock(ed.range.b)} (${(ed.range.b - ed.range.a).toFixed(1)} s)`
    : c ? `Clip ${ed.sel + 1} of ${ed.clips.length} · ${clock(c.start)}–${clock(c.end)} · ${playsText(c)} · drag its edges to trim, the clip to slide · shift-drag to select a stretch` : '';
}

/* which part of its footage a clip plays: in point to out point, in seconds of the source */
function playsText(c) {
  const v = ed.videos[c.video_id] || {};
  const pb = playback(c, v.duration);
  const out = pb.loop ? v.duration : c.in_point + (c.end - c.start) * pb.speed;
  return `plays ${c.in_point.toFixed(1)}–${out.toFixed(1)} s of its footage${pb.loop ? ' (loops)' : ''}`;
}

/* ---------- a stretch of the timeline (shift-drag): split it out, or cut its footage out ---------- */
function renderRange() {
  const box = $('#tl-range');
  const r = ed.range;
  box.hidden = !r;
  $('#range-tools').hidden = !r;
  if (!r) return;
  box.style.left = `${LABEL_W + r.a * ed.pps}px`;
  box.style.width = `${Math.max(1, (r.b - r.a) * ed.pps)}px`;
}

function clearRange() {
  if (!ed.range) return;
  ed.range = null;
  renderTimeline();
}

/* split the clips at both ends of the stretch, and select the piece that starts it */
function splitRange() {
  const r = ed.range;
  if (!r) return;
  change(() => {
    for (const t of [r.a, r.b]) {
      const i = clipAt(t);
      const c = ed.clips[i];
      if (!c || t - c.start < MIN_CLIP || c.end - t < MIN_CLIP) continue;
      ed.clips.splice(i + 1, 0, { ...c, start: t, in_point: c.in_point + (t - c.start), manual: true });
      c.end = t;
    }
    ed.sel = clipAt(r.a + 1e-3);
    ed.range = null;
  });
}

/* Cut the footage of the stretch out: the clip that plays at its end goes on from the same point of its footage but
   starts at the stretch's beginning; later clips keep their times (timeline.cut_range on the server). */
function cutRange() {
  const r = ed.range;
  if (!r) return;
  if (r.b >= ed.duration - MIN_CLIP) { toast('The footage has to run to the end of the narration: split the stretch and use other footage for it', { bad: true }); return; }
  change(() => {
    const tail = ed.clips.find((c) => c.start <= r.b && r.b < c.end);
    const out = [];
    for (const c of ed.clips) {
      if (c.end <= r.a || c.start >= r.b) { if (c !== tail) out.push(c); continue; }
      if (c.start < r.a) out.push({ ...c, end: r.a });
      if (c === tail) out.push({ ...c, start: r.a, in_point: Math.round((c.in_point + (r.b - c.start)) * 1000) / 1000, manual: true });
    }
    ed.clips = out;
    ed.sel = clipAt(r.a + 1e-3) >= 0 ? clipAt(r.a + 1e-3) : ed.sel;
    ed.range = null;
  });
  preview.seek(r.a);
}

function renderSegs() {
  const segs = segments();
  $('#segs').innerHTML = segs.length ? segs.map((s, i) => `<div class="seg ${i === ed.seg ? 'sel' : ''}" data-s="${i}"
    style="left:${s.start * ed.pps}px;width:${Math.max(2, (s.end - s.start) * ed.pps)}px" title="${esc(s.text)}"><span dir="auto">${esc(s.text)}</span></div>`).join('')
    : '<div class="track-empty">No transcript</div>';
}

/* bars packed into as few rows as their times allow: each one's row, and how many rows there are */
function packRows(list) {
  const row = [];
  const ends = [];
  for (const i of list.map((_, k) => k).sort((a, b) => list[a].start - list[b].start)) {
    let r = ends.findIndex((end) => end <= list[i].start + 1e-6);
    if (r < 0) { r = ends.length; ends.push(0); }
    ends[r] = list[i].end;
    row[i] = r;
  }
  return { row, rows: ends.length };
}

/* audio lane: a bar with its waveform per background audio */
function renderAudioLane() {
  const list = sounds();
  const { row, rows } = packRows(list);
  $('.au-lane').style.height = `${Math.max(34, rows * AU_ROW + 8)}px`;
  $('#au-add').disabled = ed.auBusy;
  $('#aus').innerHTML = list.length
    ? list.map((a, i) => barHtml(a, { pps: ed.pps, duration: ed.duration, top: 4 + row[i] * AU_ROW, selected: a.id === ed.au })).join('')
    : `<div class="track-empty ov-empty">${ed.auBusy ? 'Adding audio…' : 'Add background audio with +'}</div>`;
  for (const a of list) {
    const have = ed.soundPeaks[a.src];
    if (have) drawBar($(`[data-ab="${a.id}"] .ab-wave`), a, have, ed.duration);
    else if (have === undefined) {
      ed.soundPeaks[a.src] = null; // on its way
      const id = ed.id;
      api(`/projects/${id}/sounds/${a.src}/peaks`).then((p) => { if (id === ed.id) { ed.soundPeaks[a.src] = p; renderAudioLane(); } }).catch(() => {});
    }
  }
}

/* text & shapes lane: a bar per overlay */
function renderOvLane() {
  const list = ovs();
  const { row, rows } = packRows(list);
  $('.ov-lane').style.height = `${Math.max(34, rows * OV_ROW + 10)}px`;
  $('#ovs').innerHTML = list.length ? list.map((o, i) => {
    const end = Math.min(o.end, ed.duration);
    return `<div class="ob ${o.kind} ${o.id === ed.ov ? 'sel' : ''}" data-ob="${o.id}" title="${esc(label(o))} · ${clock(o.start)}–${clock(end)}"
      style="left:${o.start * ed.pps}px;width:${Math.max(6, (end - o.start) * ed.pps)}px;top:${5 + row[i] * OV_ROW}px;--sw:${o.fill || o.color}">
      <span class="ob-h l" data-edge="start"></span><span class="ob-ic">${o.kind === 'text' ? 'T' : o.kind === 'image' ? '▣' : o.kind === 'blur' ? '◌' : ''}</span>
      <span class="ob-t">${esc(label(o))}</span><span class="ob-h r" data-edge="end"></span></div>`;
  }).join('') : '<div class="track-empty ov-empty">Add text, a shape, an image or a blur in “Text &amp; shapes”</div>';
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

/* a time near the playhead or a sentence start snaps to it (within 6 px), so cuts line up with the narration */
function snapTime(t, ignore = []) {
  const near = 6 / ed.pps;
  let best = null;
  for (const p of [preview.time, ...segments().map((x) => x.start)]) {
    if (ignore.some((v) => Math.abs(v - p) < 1e-6)) continue;
    if (Math.abs(p - t) <= near && (best === null || Math.abs(p - t) < Math.abs(best - t))) best = p;
  }
  return best ?? t;
}

$('#tl-inner').addEventListener('pointerdown', (e) => {
  if (e.button !== 0 || e.target.closest('button')) return;
  const trim = e.target.closest('[data-trim]');
  const clipEl = e.target.closest('.clip');
  const segEl = e.target.closest('.seg');
  const startX = e.clientX;
  const el = e.currentTarget;
  el.setPointerCapture(e.pointerId);
  let moved = false;
  let before = null;

  // shift-drag: choose a stretch of the timeline (split it out or cut its footage out)
  if (e.shiftKey && !e.target.closest('.ob, .ab')) {
    const t0 = snapTime(timeAtX(e.clientX));
    ed.range = null;
    const onMove = (ev) => {
      const t1 = snapTime(timeAtX(ev.clientX));
      ed.range = Math.abs(t1 - t0) * ed.pps >= 3 ? { a: Math.min(t0, t1), b: Math.max(t0, t1) } : null;
      renderRange();
      if (ed.range) $('#tl-sel').textContent = `Selected ${clock(ed.range.a)}–${clock(ed.range.b)} (${(ed.range.b - ed.range.a).toFixed(1)} s)`;
    };
    drag(el, onMove, () => { if (!ed.range) preview.seek(t0); renderTimeline(); });
    return;
  }
  if (ed.range) { ed.range = null; renderRange(); }

  const soundBar = e.target.closest('.ab');
  if (soundBar) {
    // background audio: drag it along, or drag an end to trim it
    const a = sounds().find((x) => x.id === soundBar.dataset.ab);
    const edge = e.target.closest('.ob-h')?.dataset.edge;
    const was = { ...a, end: Math.min(a.end, ed.duration) };
    const onMove = (ev) => {
      if ((!moved && Math.abs(ev.clientX - startX) < 4) || ed.locked) return;
      if (!moved) { before = snapshot(); moved = true; ed.au = a.id; }
      const dt = (ev.clientX - startX) / ed.pps;
      if (edge === 'start') trimStart(a, was, snapTime(was.start + dt));
      else if (edge === 'end') a.end = Math.max(a.start + MIN_SOUND, Math.min(snapTime(was.end + dt), maxEnd(a, ed.duration)));
      else {
        const span = was.end - was.start;
        a.start = Math.min(Math.max(0, snapTime(was.start + dt)), Math.max(0, ed.duration - span));
        a.end = a.start + span;
      }
      renderAudioLane();
      $('#tl-sel').textContent = `${a.name} · ${clock(a.start)}–${clock(a.end)}`;
    };
    drag(el, onMove, () => {
      if (moved) { normSound(a, ed.duration); commitDrag(before); }
      selectSound(a.id);
    });
    return;
  }
  if (ed.au) { ed.au = null; renderAudioLane(); if (ed.tab === 'audio') renderAudio(true); }

  const bar = e.target.closest('.ob');
  if (bar) {
    // a text or shape: drag it along, or drag an end to change when it shows
    const o = ovs().find((x) => x.id === bar.dataset.ob);
    const edge = e.target.closest('.ob-h')?.dataset.edge;
    const s0 = o.start;
    const e0 = Math.min(o.end, ed.duration);
    const r2 = (v) => Math.round(v * 100) / 100;
    const onMove = (ev) => {
      if (!moved && Math.abs(ev.clientX - startX) < 4) return;
      if (ed.locked) return;
      if (!moved) { before = snapshot(); moved = true; ed.ov = o.id; }
      const dt = (ev.clientX - startX) / ed.pps;
      if (edge === 'start') o.start = r2(Math.min(Math.max(0, s0 + dt), o.end - 0.2));
      else if (edge === 'end') o.end = r2(Math.max(Math.min(ed.duration, e0 + dt), o.start + 0.2));
      else {
        const at = Math.min(Math.max(0, s0 + dt), Math.max(0, ed.duration - (e0 - s0)));
        o.start = r2(at);
        o.end = r2(at + (e0 - s0));
      }
      renderOvLane();
      preview.seek(edge === 'end' ? Math.max(o.start, o.end - 0.05) : o.start);
      $('#tl-sel').textContent = `${label(o)} · ${clock(o.start)}–${clock(o.end)}`;
    };
    drag(el, onMove, () => {
      if (moved) { commitDrag(before); return; }
      selectOverlay(o.id);
      if (!visibleAt(o, preview.time)) preview.seek(o.start);
    });
    return;
  }

  if (trim && !ed.locked) {
    // trim a clip's edge. Its start: the footage under the rest of the clip stays where it is (the in point moves
    // with the edge) and the clip before plays on or stops sooner; the first clip's start: it starts later or sooner
    // in its footage. Its end: the clip stops sooner or later, and the next one starts from the same point of its
    // footage.
    const i = Number(trim.dataset.i);
    const side = trim.dataset.trim;
    const c = ed.clips[i];
    const prev = ed.clips[i - 1];
    const next = ed.clips[i + 1];
    const v = ed.videos[c.video_id] || {};
    const { start: s0, end: e0, in_point: in0 } = c;
    before = snapshot();
    ed.sel = i;
    const onMove = (ev) => {
      if (!moved && Math.abs(ev.clientX - startX) < 2) return;
      moved = true;
      if (side === 'l' && !prev) {
        const max = Math.max(0, (v.duration || in0 + 60) - MIN_CLIP);
        c.in_point = Math.round(Math.min(Math.max(0, in0 + (ev.clientX - startX) / ed.pps), max) * 100) / 100;
        preview.seek(c.start);
      } else if (side === 'l') {
        const lo = Math.max(prev.start + MIN_CLIP, s0 - in0); // the in point can't go before the footage starts
        const t = Math.min(Math.max(snapTime(timeAtX(ev.clientX), [s0]), lo), c.end - MIN_CLIP);
        c.in_point = Math.round((in0 + (t - s0)) * 1000) / 1000;
        c.start = t; prev.end = t;
        preview.seek(t);
      } else {
        let hi = next.end - MIN_CLIP;
        const room = v.duration ? s0 + (v.duration - in0) : Infinity; // where its footage runs out
        if (room >= e0) hi = Math.min(hi, room);
        const t = Math.min(Math.max(snapTime(timeAtX(ev.clientX), [e0]), c.start + MIN_CLIP), hi);
        c.end = t; next.start = t;
        preview.seek(Math.max(c.start, t - 0.05));
      }
      c.manual = true;
      renderTimeline();
      $('#tl-sel').textContent = `Clip ${i + 1} · ${clock(c.start)}–${clock(c.end)} (${(c.end - c.start).toFixed(1)} s) · ${playsText(c)}`;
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
      ed.frameSel = true;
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

/* ---------- the clip in the player: select, crop ---------- */
function selectClipFrame(i) {
  ed.sel = i;
  ed.frameSel = true;
  ed.au = null;
  if (ed.ov) { ed.ov = null; renderOvLane(); stage.draw(preview.time, true); }
  const c = ed.clips[i];
  const seg = c?.segment ?? segAt(c?.start ?? 0);
  if (seg >= 0) ed.seg = seg;
  renderTimeline();
  if (ed.tab !== 'footage') setTab('footage'); else renderFootage();
  clipStage.draw(true);
}

function startCrop(i = currentClipIndex()) {
  const c = ed.clips[i];
  if (!c || ed.locked) return;
  preview.pause();
  ed.sel = i;
  ed.frameSel = true;
  ed.cropping = i;
  preview.cropping = i;
  if (!(preview.time >= c.start && preview.time < c.end)) preview.seek(c.start + Math.min(0.5, (c.end - c.start) / 2));
  $('#screen').classList.add('cropping');
  preview.draw(true);
  renderTimeline();
  if (ed.tab !== 'footage') setTab('footage'); else renderFootage();
}

function endCrop(render = true) {
  if (ed.cropping < 0) return;
  ed.cropping = -1;
  preview.cropping = -1;
  $('#screen').classList.remove('cropping');
  if (!render) return;
  preview.draw(true);
  if (ed.tab === 'footage') renderFootage();
}

function setCropAspect(k) {
  ed.cropAspect = k;
  const i = ed.cropping;
  const c = ed.clips[i];
  const r = c && preview.screenRect(c, null, i);
  const ratio = clipStage.aspectRatio({ aspect: k, out: outSize() });
  if (ratio && r) change(() => { fitCropAspect(ed.clips[i], ratio, r.size); ed.clips[i].manual = true; });
  else clipStage.draw(true);
}

function frameText(c) {
  const f = frameOf(c);
  const parts = [];
  if (f.crop_w < 0.999 || f.crop_h < 0.999) parts.push(`cropped to ${Math.round(f.crop_w * 100)}% × ${Math.round(f.crop_h * 100)}%`);
  if (Math.abs(f.pos_x) > 1e-4 || Math.abs(f.pos_y) > 1e-4) parts.push('moved');
  return parts.join(' · ');
}

/* the panel's zoom slider and labels follow a drag in the player without redrawing the panel */
function syncFrameFields() {
  const c = ed.clips[ed.cropping >= 0 ? ed.cropping : ed.sel];
  const z = $('#fzoom');
  if (!c || !z) return;
  const pct = Math.round(frameOf(c).scale * 100);
  if (document.activeElement !== z) z.value = pct;
  $('#fz-val').textContent = `${pct}%`;
  $('#fr-note').textContent = frameText(c);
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
    Object.assign(c, { video_id: videoId, in_point: 0, manual: true, ...FRAME_DEFAULT }); // a crop made for other footage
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
    if (t - c.start < MIN_CLIP * 2) { Object.assign(c, { video_id: videoId, in_point: 0, manual: true, ...FRAME_DEFAULT }); ed.sel = i; return; }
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
    for (const k of ['video_id', 'in_point', ...FRAME_KEYS]) [a[k], b[k]] = [b[k], a[k]];
    a.manual = true; b.manual = true;
    ed.sel = j;
  });
}

/* ---------- Footage panel ---------- */
/* The heart: a favourite in Footage Analyzer, to choose as a footage focus. Not for the reel's own video (id 0). */
const heart = (v) => `<button type="button" class="vheart" data-fav="${v.id}" aria-pressed="${Boolean(v.favourite)}"
  title="${v.favourite ? 'Remove from favourites' : 'Add to favourites'}" aria-label="Favourite"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 20s-7.5-4.6-7.5-10A4.3 4.3 0 0112 7.4 4.3 4.3 0 0119.5 10c0 5.4-7.5 10-7.5 10z"/></svg></button>`;

async function toggleFavourite(btn) {
  const id = Number(btn.dataset.fav);
  const on = btn.getAttribute('aria-pressed') !== 'true';
  try {
    const res = await fetch('/api/videos/favourite', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids: [id], on }),
    });
    if (!res.ok) throw new Error('Could not change the favourite. Try again.');
    const { changed } = await res.json();
    if (ed.videos[id]) ed.videos[id].favourite = on;
    for (const v of ed.search.items) if (v.id === id) v.favourite = on;
    document.querySelectorAll(`#tab-footage [data-fav="${id}"]`).forEach((b) => {
      b.setAttribute('aria-pressed', String(on));
      b.title = on ? 'Remove from favourites' : 'Add to favourites';
    });
    bumpFavourites(on ? changed : -changed);
    const body = $('#focus-box .focus-body');
    if (body) countLater(ed.settings.footage || NO_FOCUS, (n) => { ed.focus.count = n; if (ed.tab === 'footage') renderFootage(); });
  } catch (err) { toast(err.message, { bad: true }); }
}

/* A library video. In the panel's grids it is a card (thumbnail on top, in the reel's shape); `row` is the
   wide version used for the selected clip. Videos already in the reel are marked. */
function videoCard(v, actions, extra = '', cls = '') {
  const inReel = cls !== 'row' && ed.clips.some((c) => c.video_id === v.id);
  return `<div class="vcard ${cls} ${inReel ? 'used' : ''}" data-v="${v.id}">
    <div class="vthumb" data-preview="${v.id}"><img src="${thumb(v.id)}" alt="" loading="lazy">
      ${v.duration ? `<span class="dur">${clock(v.duration, false)}</span>` : ''}${inReel ? '<span class="vbadge">In reel</span>' : ''}${v.text ? '<span class="vbadge text" title="Text over the picture: never picked automatically. You can still use it.">Text</span>' : ''}${v.id ? heart(v) : ''}</div>
    <div class="vinfo"><b title="${esc(v.file_name || '')}">${esc(v.file_name || `video #${v.id}`)}</b>
      <span class="muted small">${esc([v.category, v.subcategory].filter(Boolean).join(' · ').replace(/_/g, ' '))}</span>${extra}
      ${actions ? `<span class="vact">${actions}</span>` : ''}</div>
  </div>`;
}
const cardActions = (id) => `<button class="btn small" data-use="${id}" title="Put this video in the selected clip">Use</button>
  <button class="btn small ghost" data-add="${id}" title="Add at the playhead">Add</button>`;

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
      <div class="insp-body">
        ${videoCard({ ...v, id: c.video_id }, '', v.exists === false ? '<span class="bad small">File missing: is the drive connected?</span>' : '', 'row')}
        <div class="insp-ctl">
          <label class="inpoint">Plays from <b>${c.in_point.toFixed(1)} s</b> into the clip
            <input type="range" id="inpoint" min="0" max="${max.toFixed(1)}" step="0.1" value="${c.in_point}"></label>
          <p class="muted small">${playsText(c).replace(/^p/, 'P')}.</p>
          ${pb.loop ? '<p class="muted small">The clip is shorter than its time on screen, so it loops.</p>'
    : pb.speed < 0.999 ? `<p class="muted small">Slowed to ${Math.round(pb.speed * 100)}% to fill its time.</p>` : ''}
          <div class="frame-ctl">
            <label class="inpoint">Zoom <b id="fz-val">${Math.round(frameOf(c).scale * 100)}%</b>
              <input type="range" id="fzoom" min="${MIN_SCALE * 100}" max="400" step="1" value="${Math.round(frameOf(c).scale * 100)}"
                title="Or select the clip in the player and scroll, pinch or drag a corner"></label>
            <div class="btnrow">
              <button class="btn small ${ed.cropping === i ? 'primary' : ''}" data-a="crop" title="Crop: pick the part of the picture to use (double-click the clip in the player)">${ed.cropping === i ? 'Done cropping' : 'Crop'}</button>
              <button class="btn small" data-a="fit" title="Back to filling the frame, in the middle (keeps the crop)">Fit</button>
              <button class="btn small ghost" data-a="frame-reset" ${isPlainFrame(c) ? 'disabled' : ''} title="No zoom, move or crop">Reset</button>
            </div>
            <p id="fr-note" class="muted small">${frameText(c)}</p>
            <p class="muted small hint">Click the clip in the player to move it, drag a corner or scroll to zoom.</p>
          </div>
          <div class="btnrow">
            <button class="btn small" data-a="split" title="Split at the playhead (S)">Split</button>
            <button class="btn small" data-a="left" ${i <= 0 ? 'disabled' : ''} title="Swap with the clip before">◀ Move</button>
            <button class="btn small" data-a="right" ${i >= ed.clips.length - 1 ? 'disabled' : ''} title="Swap with the clip after">Move ▶</button>
            <button class="btn small danger" data-a="remove" title="Remove (Delete)">Remove</button>
          </div>
        </div>
      </div>
    </section>`;
  } else {
    html += '<section class="insp"><p class="muted">Select a clip on the timeline, or pick one below to fill the reel.</p></section>';
  }
  html += ownBox();
  if (!ed.settings.footage?.original) html += focusBox();
  if (seg) {
    const list = (ed.suggestions[segIdx] || []).map((s) => ({ ...s, video: ed.videos[s.video_id] })).filter((s) => s.video);
    html += `<section class="sugg"><div class="sec-head"><h3>Suggested for segment ${segIdx + 1}</h3>
      <button class="btn small ghost" data-a="refresh" title="Ask the AI again for this segment">Refresh</button></div>
      <p class="seg-text" dir="auto">“${esc(seg.text)}”</p>
      ${kw?.keywords?.length || kw?.mood ? `<p class="chips">${kw.mood ? `<span class="chip mood" title="The feeling the AI read in this line${kw.tone && kw.tone !== kw.mood ? ` (the whole narration: ${esc(kw.tone)})` : ''}. Footage with that atmosphere is preferred.">${esc(kw.mood)} mood</span>` : ''}${(kw.keywords || []).map((k) => `<span class="chip">${esc(k)}</span>`).join('')}</p>` : ''}
      <div class="vgrid">${list.length ? list.map((s) => videoCard(s.video, cardActions(s.video_id),
    `<span class="matched small">${s.matched.map(esc).join(', ')}</span>`)).join('')
    : '<p class="muted small">No library footage matched this segment. Search below.</p>'}</div>
    </section>`;
  }
  html += `<section class="search"><div class="sec-head"><h3>Search the library</h3>
      <button class="btn small ghost" data-a="refresh-all" title="Suggest footage again for every segment (your own picks stay)">Refresh all</button></div>
    <form id="lib-form" class="lib-form">
      <input id="lib-q" type="search" placeholder="Search tags, scenes, descriptions…" value="${esc(ed.search.q)}" aria-label="Search the library">
      <select id="lib-cat" aria-label="Category"><option value="">All categories</option>
        <option value="${FAVOURITES}" ${ed.search.category === FAVOURITES ? 'selected' : ''}>♥ Favourites</option>
        ${catalog.custom_categories?.length ? `<optgroup label="My categories">${catalog.custom_categories.map((c) => `<option value="${c.key}" ${c.key === ed.search.category ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}</optgroup>` : ''}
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

/* Footage focus: categories and topics this reel's suggestions favour. Changing it saves with the reel;
   "Suggest again" re-scores every segment with it (the AI's keywords are kept, so it's quick). */
/* A reel that keeps its own video, or one that could (made from a video with a picture). */
function ownBox() {
  const own = Boolean(ed.settings.footage?.original);
  if (own) {
    return `<section class="own-box"><h3>This reel keeps its own video</h3>
      <p class="muted small">Its picture plays as it is, in step with its sound. Edit it here: split it, move a cut, remove a
        part, or put a library clip over a part with <b>Use</b>. Subtitles, <b>Text &amp; shapes</b> and your watermark go on top.</p>
      <button class="btn small" data-a="match" ${ed.locked ? 'disabled' : ''}
        title="Replace the video with library footage chosen for each sentence">Match library footage instead</button></section>`;
  }
  if (!ed.project?.has_picture) return '';
  return `<p class="own-line muted small">This reel was made from a video.
    <button class="btn small ghost" data-a="own" title="Use the video's own picture instead of library footage">Use the original video</button></p>`;
}

function focusBox() {
  const f = ed.settings.footage || NO_FOCUS;
  const changed = ed.focus.applied !== null && JSON.stringify(f) !== ed.focus.applied;
  return `<details class="focus-box" id="focus-box" ${ed.focus.open ? 'open' : ''}>
    <summary><span><b>Footage focus</b><small class="muted">${esc(summary(f))}</small></span>
      ${changed ? '<span class="focus-pending">Not applied yet</span>' : ''}</summary>
    <div class="focus-body">${focusHtml(f, ed.focus.count)}
      <div class="btnrow">
        <button class="btn small ${changed ? 'primary' : ''}" data-a="refocus" ${ed.locked ? 'disabled' : ''}
          title="Suggest footage again for every segment with this focus (clips you picked stay)">Suggest again with this focus</button>
        <button class="btn small" data-a="regen" ${ed.locked ? 'disabled' : ''}
          title="Make the reel's footage again from scratch with this focus: the AI reads the transcript again and every clip is replaced">Regenerate with this focus</button>
      </div>
      <p class="muted small">Suggest again keeps the clips you picked and is quick. Regenerate starts the footage over.</p>
    </div>
  </details>`;
}

function setFocus(next) {
  if (ed.focus.applied === null) ed.focus.applied = JSON.stringify(ed.settings.footage || NO_FOCUS);
  change(() => { ed.settings.footage = next; }, { settings: true });
  countLater(next, (n) => { ed.focus.count = n; if (ed.tab === 'footage') renderFootage(); });
}

function onFocusEvent(e) {
  if (!e.target.closest('#focus-box .focus-body')) return false;
  const next = focusEvent(e, ed.settings.footage);
  if (!next) return false;
  if (ed.locked) { e.preventDefault(); toast('Wait until the footage suggestions are done', { bad: true }); return true; }
  setFocus(next);
  if (e.type === 'keydown') $('#focus-box [data-fadd]')?.focus();
  return true;
}

function renderResults() {
  const box = $('#lib-results');
  if (!box) return;
  const items = ed.search.items;
  const first = items.findIndex((v) => v.similar); // after the exact matches: the same meaning in other words
  const heading = `<p class="lib-similar muted small">${first ? 'Similar meaning, in other words' : 'No exact match. These mean about the same'}</p>`;
  box.innerHTML = items.length ? items.map((v, i) => (i === first ? heading : '') + videoCard(v, cardActions(v.id),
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
  } else if (e.target.id === 'fzoom') {
    const c = ed.clips[currentClipIndex()];
    if (!c || ed.locked) return;
    if (!ed.zoomBefore) ed.zoomBefore = snapshot();
    c.scale = Math.min(MAX_SCALE, Math.max(MIN_SCALE, Number(e.target.value) / 100));
    ed.frameSel = true;
    if (!(preview.time >= c.start && preview.time < c.end)) preview.seek(c.start);
    preview.draw();
    clipStage.draw();
    syncFrameFields();
  } else if (e.target.id === 'inpoint') {
    const c = ed.clips[currentClipIndex()];
    if (!c) return;
    if (!ed.inpointBefore) ed.inpointBefore = snapshot();
    c.in_point = Number(e.target.value);
    e.target.previousElementSibling.textContent = `${c.in_point.toFixed(1)} s`;
    preview.seek(Math.min(Math.max(preview.time, c.start), c.end - 0.05));
  }
});
$('#tab-footage').addEventListener('toggle', (e) => {
  if (e.target.id !== 'focus-box' || e.target.open === ed.focus.open) return; // redrawing an open box fires it too
  ed.focus.open = e.target.open;
  if (ed.focus.open) {
    loadOptions().then(() => {
      if (ed.tab === 'footage') renderFootage();
      countLater(ed.settings.footage, (n) => { ed.focus.count = n; if (ed.tab === 'footage') renderFootage(); });
    });
  }
}, true);
$('#tab-footage').addEventListener('keydown', (e) => { onFocusEvent(e); });
$('#tab-footage').addEventListener('change', (e) => {
  if (onFocusEvent(e)) return;
  if (e.target.id === 'lib-cat') { ed.search.category = e.target.value; runSearch(); }
  if (e.target.id === 'fzoom' && ed.zoomBefore) {
    const before = ed.zoomBefore;
    ed.zoomBefore = null;
    const c = ed.clips[currentClipIndex()];
    if (c) c.manual = true;
    commitDrag(before);
  }
  if (e.target.id === 'inpoint' && ed.inpointBefore) {
    const before = ed.inpointBefore;
    ed.inpointBefore = null;
    const c = ed.clips[currentClipIndex()];
    if (c) c.manual = true;
    commitDrag(before);
  }
});
$('#tab-footage').addEventListener('click', async (e) => {
  if (onFocusEvent(e)) return;
  const fav = e.target.closest('[data-fav]');
  if (fav) { toggleFavourite(fav); return; }
  const use = e.target.closest('[data-use]');
  const add = e.target.closest('[data-add]');
  const a = e.target.closest('[data-a]');
  if (e.target.id === 'lib-more') { runSearch(true); return; }
  if (use) { const id = Number(use.dataset.use); useVideo(id, ed.videos[id]); return; }
  if (add) { const id = Number(add.dataset.add); addAtPlayhead(id, ed.videos[id]); return; }
  if (!a) return;
  const act = a.dataset.a;
  if (act === 'split') splitClip();
  else if (act === 'crop') { if (ed.cropping >= 0) endCrop(); else startCrop(); } else if (act === 'fit' || act === 'frame-reset') {
    const i = currentClipIndex();
    if (!ed.clips[i]) return;
    change(() => {
      const c = ed.clips[i];
      if (act === 'fit') Object.assign(c, { scale: 1, pos_x: 0, pos_y: 0 }); else resetFrame(c);
      c.manual = true;
    });
  } else if (act === 'left') moveClip(-1);
  else if (act === 'right') moveClip(1);
  else if (act === 'remove') removeClip();
  else if (act === 'own') {
    if (ed.clips.length && !(await confirmBox('Use the original video?',
      'The footage on the timeline is replaced by the video this reel was made from, as it is. Subtitles, text and the look stay.',
      'Use the original video'))) return;
    change(() => {
      ed.settings.footage = { ...(ed.settings.footage || NO_FOCUS), original: true };
      ed.clips = [{ video_id: 0, start: 0, end: ed.duration, in_point: 0, segment: null, manual: true }];
      ed.sel = 0;
    }, { settings: true });
  } else if (act === 'match') {
    if (!(await confirmBox('Match library footage instead?',
      'The AI reads the transcript and chooses library footage for each sentence. The original video leaves the timeline; '
      + 'your subtitles, text and look stay. You can switch back with “Use the original video”.', 'Match footage'))) return;
    change(() => { ed.settings.footage = { ...(ed.settings.footage || NO_FOCUS), original: false }; }, { settings: true });
    await save();
    try {
      await send(`/projects/${ed.id}/suggest`, 'POST', { rebuild: true, replace_manual: true });
      ed.locked = true;
      showNote();
      poll();
    } catch (err) { toast(err.message, { bad: true }); }
  } else if (act === 'refocus' || act === 'regen') {
    const regen = act === 'regen';
    if (regen && !(await confirmBox('Regenerate the footage?',
      'The AI reads the transcript again and every clip is chosen again with this focus, including clips you picked, '
      + 'trimmed or split by hand. Your text, subtitles and look stay.', 'Regenerate'))) return;
    if (ed.seq !== ed.savedSeq) await save();
    try {
      await send(`/projects/${ed.id}/suggest`, 'POST', regen ? { rebuild: true, replace_manual: true } : { rerank: true });
      ed.focus.applied = JSON.stringify(ed.settings.footage || NO_FOCUS);
      ed.locked = true;
      showNote();
      poll();
    } catch (err) { toast(err.message, { bad: true }); }
  } else if (act === 'refresh' || act === 'refresh-all') {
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

/* ---------- Text & shapes panel ---------- */
function selectOverlay(id) {
  ed.ov = id;
  if (id) ed.au = null;
  if (id) { ed.frameSel = false; if (ed.cropping >= 0) endCrop(false); clipStage.draw(true); }
  if (id && ed.tab !== 'overlays') setTab('overlays'); else if (ed.tab === 'overlays') renderOverlays(true);
  renderOvLane();
  stage.draw(preview.time, true);
}

function addOverlay(kind) {
  if (ovs().length >= MAX_OVERLAYS) { toast(`A reel can have ${MAX_OVERLAYS} texts and shapes`, { bad: true }); return; }
  const o = newOverlay(kind, { t: preview.time, duration: ed.duration, settings: ed.settings });
  change(() => { ed.settings.overlays = [...ovs(), o]; ed.ov = o.id; });
  if (ed.tab !== 'overlays') setTab('overlays');
  if (kind === 'text') setTimeout(() => { const ta = $('#ov-text'); ta?.focus(); ta?.select(); }, 0);
}

function overlayAction(act, id) {
  const list = ovs();
  const i = list.findIndex((o) => o.id === id);
  const o = list[i];
  if (!o) return;
  const t = Math.round(preview.time * 100) / 100;
  if (act === 'del') change(() => { list.splice(i, 1); ed.ov = null; });
  else if (act === 'dup') {
    if (list.length >= MAX_OVERLAYS) { toast(`A reel can have ${MAX_OVERLAYS} texts and shapes`, { bad: true }); return; }
    const copy = { ...o, id: uid(), x: o.x + 0.03, y: o.y + 0.03 };
    change(() => { list.splice(i + 1, 0, copy); ed.ov = copy.id; });
  } else if (act === 'up' && i < list.length - 1) change(() => { [list[i], list[i + 1]] = [list[i + 1], list[i]]; });
  else if (act === 'down' && i > 0) change(() => { [list[i], list[i - 1]] = [list[i - 1], list[i]]; });
  else if (act === 'front' && i < list.length - 1) change(() => { list.push(...list.splice(i, 1)); });
  else if (act === 'back' && i > 0) change(() => { list.unshift(...list.splice(i, 1)); });
  else if (act === 'show') preview.seek(o.start);
  else if (act === 'center-h') change(() => { o.x = o.kind !== 'text' ? (1 - o.w) / 2 : 0.5; if (o.kind === 'text') o.align = 'center'; });
  else if (act === 'center-v') change(() => { o.y = o.kind !== 'text' ? (1 - o.h) / 2 : 0.5; });
  else if (act === 'start-here') change(() => { o.start = Math.min(t, o.end - 0.2); });
  else if (act === 'end-here') change(() => { o.end = Math.max(t, o.start + 0.2); });
  else if (act === 'whole') change(() => { o.start = 0; o.end = ed.duration; });
}

function renderOverlays(force = false) {
  const box = $('#tab-overlays');
  // don't redraw under the cursor while typing a text or a number
  if (!force && box.contains(document.activeElement) && document.activeElement.matches('textarea, input[type="number"]')) return;
  const list = ovs();
  const o = curOv();
  const full = list.length >= MAX_OVERLAYS ? 'disabled' : '';
  box.innerHTML = `
    <div class="ov-add">
      <button class="ov-tile" type="button" data-o-act="add-text" ${full}><span class="ov-tile-ic">T</span>
        <b>Add text</b><span class="muted small">A title, a label or a call to action</span></button>
      <button class="ov-tile" type="button" data-o-act="add-rect" ${full}><span class="ov-tile-ic rect"></span>
        <b>Add rectangle</b><span class="muted small">A box, a bar or a frame behind text</span></button>
      <label class="ov-tile ${full ? 'off' : ''}"><span class="ov-tile-ic image"></span>
        <b>Add image</b><span class="muted small">A logo, a photo or a sticker (PNG, JPEG, WebP)</span>
        <input type="file" id="ov-image" accept="image/png,image/jpeg,image/webp" hidden ${full}></label>
      <button class="ov-tile" type="button" data-o-act="add-blur" ${full}><span class="ov-tile-ic blur"></span>
        <b>Add blur</b><span class="muted small">Hide a channel name, a logo or a face in the footage</span></button>
    </div>
    <div class="ov-cols">
      <section class="ov-layers"><h3>Layers <span class="muted small">${list.length ? `${list.length} · top one is in front` : ''}</span></h3>
        ${list.length ? `<ol class="ov-list">${list.map((x, k) => [x, k]).reverse().map(([x, k]) => `
          <li class="ov-row ${x.id === ed.ov ? 'sel' : ''}" data-o-id="${x.id}" draggable="true" title="Drag up or down to change the order">
            <span class="ov-sw ${x.kind}" style="--c:${x.fill || x.color || 'transparent'}">${x.kind === 'text' ? 'T' : x.kind === 'image' ? `<img src="${API}/projects/${ed.id}/images/${esc(x.src)}" alt="">` : ''}</span>
            <span class="ov-name"><span dir="auto">${esc(label(x))}</span><span class="muted small">${clock(x.start)}–${clock(Math.min(x.end, ed.duration))}</span></span>
            <button class="icon-btn" type="button" data-o-act="up" title="Bring forward" aria-label="Bring forward" ${k === list.length - 1 ? 'disabled' : ''}>↑</button>
            <button class="icon-btn" type="button" data-o-act="down" title="Send backward" aria-label="Send backward" ${k === 0 ? 'disabled' : ''}>↓</button>
            <button class="icon-btn" type="button" data-o-act="dup" title="Duplicate (⌘D)" aria-label="Duplicate">⧉</button>
            <button class="icon-btn danger" type="button" data-o-act="del" title="Delete (⌫)" aria-label="Delete">✕</button>
          </li>`).join('')}</ol>
          <p class="muted small">The top of the list is in front. Drag a layer up or down the list (or use ↑ ↓) to put it in
            front of or behind another. On the video, drag to move and pull the handles to resize (⇧ keeps the shape, ⌥ turns
            off snapping); arrow keys nudge, ⇧ by 10. Subtitles and your watermark always stay in front, and a blur always
            works on the footage, under every layer.</p>`
    : '<p class="muted small">Nothing yet. Add text, a rectangle, an image or a blur, then drag it into place on the video.</p>'}
      </section>
      ${o ? overlayInspector(o) : list.length ? '<section class="ov-insp"><p class="muted">Select a layer, or click it on the video, to change it.</p></section>' : ''}
    </div>`;
}

function overlayInspector(o) {
  const shown = visibleAt(o, preview.time);
  const swatches = (field, value) => `<div class="dots">${Object.entries(catalog.colors).map(([k, hex]) =>
    `<button type="button" class="dot-btn" style="--c:${hex}" title="${k}" aria-label="${k}" aria-pressed="${hex.toUpperCase() === value}" data-o-set="${field}" data-val="${hex.toUpperCase()}"></button>`).join('')}
    <label class="dot-btn custom" title="Any colour"><input type="color" value="${value.toLowerCase()}" data-o="${field}" aria-label="Any colour"></label></div>`;
  const range = (text, field, min, max, step, unit) => `<label class="range">${text} <b>${fmtOv(o[field], unit)}</b>
    <input type="range" min="${min}" max="${max}" step="${step}" value="${o[field]}" data-o="${field}" data-unit="${unit}"></label>`;
  const num = (text, field, scale = 100, step = 0.5) => `<label class="num">${text}<input type="number" step="${step}" value="${+(o[field] * scale).toFixed(2)}" data-o="${field}" data-scale="${scale}"></label>`;
  const seg = (field, options) => `<div class="segctl" role="radiogroup">${Object.entries(options).map(([k, l]) =>
    `<button type="button" role="radio" aria-checked="${String(o[field]) === k}" data-o-set="${field}" data-val="${k}">${l}</button>`).join('')}</div>`;
  const kindPart = o.kind === 'image' ? `
      <div class="ov-imgrow"><img src="${API}/projects/${ed.id}/images/${esc(o.src)}" alt="">
        <label class="btn small">Replace image<input type="file" id="ov-image-replace" accept="image/png,image/jpeg,image/webp" hidden></label></div>
      <p class="muted small">It keeps its shape when you resize it from a corner. A PNG keeps its transparent parts.</p>` : o.kind === 'blur' ? `
      <p class="muted small">Blurs the video under this box. Drag it over what you want hidden and pull its handles
        to fit. Subtitles, text and your watermark stay sharp on top.</p>
      ${range('Blur strength', 'strength', 5, 100, 5, 'pct')}` : o.kind === 'text' ? `
      <label class="lbl" for="ov-text">Text</label>
      <textarea id="ov-text" data-o="text" rows="3" dir="auto" spellcheck="true" placeholder="Type here (Return for a new line)">${esc(o.text)}</textarea>
      <label class="lbl" for="ov-font">Font</label>
      <select id="ov-font" data-o="font">${fontOptions(o.font)}</select>
      <div class="two">${seg('bold', { false: 'Regular', true: 'Bold' })}${seg('align', { left: 'Left', center: 'Centre', right: 'Right' })}</div>
      ${range('Size', 'size', 2, 30, 0.5, '%')}
      <label class="lbl">Colour</label>${swatches('color', o.color)}
      ${range('Outline', 'outline', 0, 12, 0.5, 'px')}
      ${o.outline ? `<label class="lbl">Outline colour</label>${swatches('outline_color', o.outline_color)}` : ''}`
    : `
      <label class="lbl">Colour</label>${swatches('fill', o.fill)}
      ${range('Rounded corners', 'radius', 0, 100, 1, '%')}
      ${range('Border', 'stroke', 0, 40, 1, 'px')}
      ${o.stroke ? `<label class="lbl">Border colour</label>${swatches('stroke_color', o.stroke_color)}` : ''}`;
  return `<section class="ov-insp" aria-label="Selected layer">
    <h3>${{ text: 'Text', blur: 'Blur', image: 'Image' }[o.kind] || 'Rectangle'} <span class="spacer"></span>
      ${o.kind === 'blur' ? '' : `<button class="btn small ghost" type="button" data-o-act="front" title="In front of every other layer" ${ovs().at(-1)?.id === o.id ? 'disabled' : ''}>To front</button>
      <button class="btn small ghost" type="button" data-o-act="back" title="Behind every other layer" ${ovs()[0]?.id === o.id ? 'disabled' : ''}>To back</button>`}
      <button class="btn small ghost" type="button" data-o-act="dup" title="Duplicate (⌘D)">Duplicate</button>
      <button class="btn small ghost danger" type="button" data-o-act="del" title="Delete (⌫)">Delete</button></h3>
    ${shown ? '' : `<p class="ov-hint">Not on screen at the playhead. <button class="btn small" type="button" data-o-act="show">Go to ${clock(o.start)}</button></p>`}
    <div class="ov-group">${kindPart}
      ${o.kind === 'blur' ? '' : `${range('Opacity', 'opacity', 0, 100, 5, 'pct')}
      <label class="check"><input type="checkbox" data-o="fade" ${o.fade ? 'checked' : ''}> Fade in and out</label>`}
    </div>
    <div class="ov-group"><span class="lbl">Position and size <span class="muted">(% of the frame)</span></span>
      <div class="num-row">${num(o.kind !== 'text' ? 'Left' : 'X', 'x')}${num(o.kind !== 'text' ? 'Top' : 'Y', 'y')}
        ${o.kind !== 'text' ? `${num('Width', 'w')}${num('Height', 'h')}` : ''}</div>
      <div class="btnrow"><button class="btn small" type="button" data-o-act="center-h">Centre across</button>
        <button class="btn small" type="button" data-o-act="center-v">Centre up and down</button></div>
    </div>
    <div class="ov-group"><span class="lbl">When it shows <span class="muted">(seconds)</span></span>
      <div class="num-row">${num('From', 'start', 1, 0.1)}${num('To', 'end', 1, 0.1)}</div>
      <div class="btnrow"><button class="btn small" type="button" data-o-act="start-here">Start at playhead</button>
        <button class="btn small" type="button" data-o-act="end-here">End at playhead</button>
        <button class="btn small ghost" type="button" data-o-act="whole">Whole reel</button></div>
    </div>
  </section>`;
}

function fmtOv(v, unit) {
  if (unit === 'pct') return `${v}%`;
  if (unit === 'px') return v ? `${v} px` : 'off';
  return unit === '%' ? `${v}%` : String(v);
}

/* while a layer is dragged on the video, keep its numbers in the panel up to date */
function syncOverlayFields() {
  const o = curOv();
  if (!o || ed.tab !== 'overlays') return;
  for (const el of $$('#tab-overlays [data-o]')) {
    const f = el.dataset.o;
    if (['x', 'y', 'w', 'h'].includes(f)) el.value = +(o[f] * 100).toFixed(2);
    if (f === 'size') { el.value = o.size; el.previousElementSibling.textContent = fmtOv(o.size, '%'); }
  }
}

function ovValue(el) {
  if (el.type === 'color') return el.value.toUpperCase();
  if (el.type === 'range' || el.type === 'number') return Number(el.value) / Number(el.dataset.scale || 1);
  return el.value;
}

$('#tab-overlays').addEventListener('click', (e) => {
  const act = e.target.closest('[data-o-act]');
  const set = e.target.closest('[data-o-set]');
  const id = e.target.closest('[data-o-id]')?.dataset.oId || ed.ov;
  if (act) {
    const a = act.dataset.oAct;
    if (a === 'add-text') addOverlay('text');
    else if (a === 'add-rect') addOverlay('rect');
    else if (a === 'add-blur') addOverlay('blur');
    else overlayAction(a, id);
    return;
  }
  if (set) {
    const o = curOv();
    if (!o) return;
    const v = set.dataset.val;
    change(() => { o[set.dataset.oSet] = v === 'true' ? true : v === 'false' ? false : v; });
    return;
  }
  const row = e.target.closest('[data-o-id]');
  if (row) {
    const o = ovs().find((x) => x.id === row.dataset.oId);
    selectOverlay(o.id);
    if (!visibleAt(o, preview.time)) preview.seek(o.start);
  }
});
$('#tab-overlays').addEventListener('input', (e) => {
  const el = e.target;
  const o = curOv();
  if (!el.dataset.o || el.type === 'checkbox' || !o || ed.locked) return;
  if (!ed.ovBefore) { ed.ovBefore = snapshot(); ed.redo = []; }
  const f = el.dataset.o;
  let v = ovValue(el);
  if (el.type === 'number' && !Number.isFinite(v)) return;
  if (f === 'text') v = v.replace(/\r/g, '').slice(0, 500);
  o[f] = v;
  if (o.kind === 'image' && (f === 'w' || f === 'h')) { // an image keeps its shape: the other side follows
    const { width: W, height: H } = outSize();
    if (f === 'w') o.h = Math.round(((o.w * W) / o.ar / H) * 10000) / 10000;
    else o.w = Math.round(((o.h * H * o.ar) / W) * 10000) / 10000;
    const other = $(`#tab-overlays input[type=number][data-o="${f === 'w' ? 'h' : 'w'}"]`);
    if (other) other.value = +((f === 'w' ? o.h : o.w) * 100).toFixed(2);
  }
  if (el.type === 'range') el.previousElementSibling.textContent = fmtOv(v, el.dataset.unit);
  ed.seq++;
  scheduleSave();
  $('#undo').disabled = false;
  stage.draw(preview.time, true);
  if (['text', 'start', 'end'].includes(f)) {
    renderOvLane();
    const name = $(`.ov-row[data-o-id="${o.id}"] .ov-name > span`);
    if (name && f === 'text') name.textContent = label(o);
  }
});
/* An image layer's picture: uploaded to the reel's folder, then the layer is added (or its picture replaced). */
async function uploadLayerImage(file) {
  if (!file) return null;
  if (file.size > 20 * 1024 * 1024) { toast('Use a picture under 20 MB', { bad: true }); return null; }
  const form = new FormData();
  form.append('image', file, file.name);
  try {
    const r = await fetch(`${API}/projects/${ed.id}/images`, { method: 'POST', body: form });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || `Error ${r.status}`);
    return data;
  } catch (err) { toast(err.message, { bad: true }); return null; }
}

$('#tab-overlays').addEventListener('change', async (e) => {
  const el = e.target;
  if (el.id === 'ov-image' || el.id === 'ov-image-replace') {
    const picture = await uploadLayerImage(el.files?.[0]);
    el.value = '';
    if (!picture) return;
    if (el.id === 'ov-image') {
      if (ovs().length >= MAX_OVERLAYS) { toast(`A reel can have ${MAX_OVERLAYS} layers`, { bad: true }); return; }
      const o = newOverlay('image', { t: preview.time, duration: ed.duration, settings: ed.settings, picture, ...outSize() });
      change(() => { ed.settings.overlays = [...ovs(), o]; ed.ov = o.id; });
    } else {
      const o = curOv();
      if (!o) return;
      const { width: W, height: H } = outSize();
      change(() => { // the new picture keeps the layer's width and place, with its own shape
        Object.assign(o, { src: picture.src, name: picture.name || o.name, ar: picture.width / picture.height });
        o.h = Math.round(((o.w * W) / o.ar / H) * 10000) / 10000;
      });
    }
    return;
  }
  const o = curOv();
  if (!el.dataset.o || !o) return;
  if (el.type === 'checkbox') { change(() => { o[el.dataset.o] = el.checked; }); return; }
  if (o.end > ed.duration) o.end = ed.duration;
  if (o.start > o.end - 0.2) o.start = Math.max(0, o.end - 0.2);
  if (ed.ovBefore) {
    const before = ed.ovBefore;
    ed.ovBefore = null;
    commitDrag(before);
  }
});
/* Drag a row of the Layers list onto another to put it there (the list shows the front layer on top). */
let ovDrag = null;
const clearDrop = () => { for (const x of $$('#tab-overlays .ov-row')) x.classList.toggle('drop-above', false), x.classList.toggle('drop-below', false); };
$('#tab-overlays').addEventListener('dragstart', (e) => {
  const row = e.target.closest?.('.ov-row');
  if (!row) return;
  ovDrag = row.dataset.oId;
  e.dataTransfer.effectAllowed = 'move';
  e.dataTransfer.setData('text/plain', ovDrag);
  row.classList.add('dragging');
});
$('#tab-overlays').addEventListener('dragover', (e) => {
  const row = e.target.closest?.('.ov-row');
  if (!ovDrag || !row) return;
  e.preventDefault();
  const r = row.getBoundingClientRect();
  clearDrop();
  if (row.dataset.oId !== ovDrag) row.classList.add(e.clientY < r.top + r.height / 2 ? 'drop-above' : 'drop-below');
});
$('#tab-overlays').addEventListener('drop', (e) => {
  const row = e.target.closest?.('.ov-row');
  const id = ovDrag;
  ovDrag = null;
  if (!id || !row || row.dataset.oId === id) { renderOverlays(true); return; }
  e.preventDefault();
  const r = row.getBoundingClientRect();
  const above = e.clientY < r.top + r.height / 2; // above in the list: in front of it
  change(() => {
    const list = ovs();
    const moved = list.splice(list.findIndex((o) => o.id === id), 1)[0];
    const at = list.findIndex((o) => o.id === row.dataset.oId);
    list.splice(above ? at + 1 : at, 0, moved);
    ed.ov = id;
  });
});
$('#tab-overlays').addEventListener('dragend', () => { ovDrag = null; renderOverlays(true); });
$('#tab-overlays').addEventListener('focusout', (e) => {
  // typing is one undo step: it ends when the field is left
  if (e.target.matches('textarea, input[type="number"]') && ed.ovBefore) {
    const before = ed.ovBefore;
    ed.ovBefore = null;
    commitDrag(before);
  }
});

/* ---------- Audio panel: background audio ---------- */
function selectSound(id) {
  ed.au = id;
  if (id) {
    ed.frameSel = false;
    if (ed.cropping >= 0) endCrop(false);
    if (ed.ov) { ed.ov = null; renderOvLane(); }
    preview.draw(true);
  }
  if (id && ed.tab !== 'audio') setTab('audio'); else if (ed.tab === 'audio') renderAudio(true);
  renderAudioLane();
}

function renderAudio(force = false) {
  const box = $('#tab-audio');
  // don't redraw under the cursor while typing a number
  if (!force && box.contains(document.activeElement) && document.activeElement.matches('input[type="number"]')) return;
  box.innerHTML = panelHtml(sounds(), curSound(), { duration: ed.duration, busy: ed.auBusy });
}

function pickSound() {
  if (ed.locked) { toast('Wait until the footage suggestions are done', { bad: true }); return; }
  if (sounds().length >= MAX_SOUNDS) { toast(`A reel can have ${MAX_SOUNDS} background audio files`, { bad: true }); return; }
  $('#au-file').click();
}

async function addSound(file) {
  if (!file || ed.auBusy) return;
  if (file.size > 200 * 1024 * 1024) { toast('Use a file under 200 MB', { bad: true }); return; }
  const id = ed.id;
  const form = new FormData();
  form.append('sound', file, file.name);
  const busy = (on) => { ed.auBusy = on; if (ed.open) { renderAudioLane(); if (ed.tab === 'audio') renderAudio(true); } };
  busy(true);
  try {
    const r = await fetch(`${API}/projects/${id}/sounds`, { method: 'POST', body: form });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) {
      // a server started before this was added doesn't know the address
      throw new Error(data.detail === 'Not Found' ? 'Restart the app to finish updating it, then add the audio again' : data.detail || `Error ${r.status}`);
    }
    if (!ed.open || id !== ed.id) return; // another reel was opened meanwhile
    const a = newSound(data, uid(), ed.duration);
    change(() => { ed.settings.audio = [...sounds(), a]; });
    if (curSound() !== a && sounds().includes(a)) selectSound(a.id);
  } catch (err) { toast(err.message, { bad: true }); } finally { busy(false); }
}

function soundAction(act, id) {
  const a = sounds().find((x) => x.id === id);
  if (act === 'add') { pickSound(); return; }
  if (!a) return;
  const t = preview.time;
  if (act === 'del') change(() => { ed.settings.audio = sounds().filter((x) => x !== a); });
  else if (act === 'start-here') change(() => { a.start = Math.min(t, a.end - MIN_SOUND); normSound(a, ed.duration); });
  else if (act === 'end-here') change(() => { a.end = t; normSound(a, ed.duration); });
  else if (act === 'whole') change(() => { a.start = 0; a.end = ed.duration; normSound(a, ed.duration); });
}

$('#au-file').accept = ACCEPT;
$('#au-file').addEventListener('change', (e) => { const f = e.target.files?.[0]; addSound(f).finally(() => { e.target.value = ''; }); });
$('#au-add').addEventListener('click', pickSound);
$('#tab-audio').addEventListener('click', (e) => {
  const id = e.target.closest('[data-a-id]')?.dataset.aId;
  const act = e.target.closest('[data-a-act]');
  if (act) soundAction(act.dataset.aAct, id || ed.au);
  else if (id) selectSound(id);
});
$('#tab-audio').addEventListener('input', (e) => {
  const el = e.target;
  const a = curSound();
  if (!el.dataset.a || el.type === 'checkbox' || !a || ed.locked) return;
  const v = Number(el.value);
  if (el.value === '' || !Number.isFinite(v)) return;
  if (!ed.auBefore) ed.auBefore = snapshot();
  if (el.type === 'range') { // heard at once; the numbers wait until you leave the box
    a[el.dataset.a] = v;
    el.previousElementSibling.textContent = fmtSound(el.dataset.a, v);
    renderAudioLane();
    preview.syncSounds();
  }
});
$('#tab-audio').addEventListener('change', (e) => {
  const el = e.target;
  const a = curSound();
  if (!el.dataset.a || !a) return;
  if (el.type === 'checkbox') { change(() => { a.loop = el.checked; normSound(a, ed.duration); }); return; }
  const before = ed.auBefore;
  ed.auBefore = null;
  if (before) {
    if (el.value !== '') a[el.dataset.a] = Number(el.value);
    normSound(a, ed.duration);
    commitDrag(before);
  }
  if (el.type === 'number') for (const x of $$('#tab-audio input[type="number"]')) x.value = +a[x.dataset.a].toFixed(2);
});

/* ---------- watermark: the channel name, faint, at the right middle (overlays.watermark_event on export) ---------- */
let wmKey = '';
function paintWatermark() {
  const el = $('#wm');
  const wm = ed.settings?.watermark;
  const text = (wm?.text || '').trim().replace(/\s+/g, ' ');
  const { width, height } = outSize();
  const scale = $('#screen').clientWidth / width;
  const key = `${text}|${wm?.opacity}|${wm?.size}|${scale.toFixed(4)}`;
  if (key === wmKey) return;
  wmKey = key;
  el.hidden = !text;
  if (!text) return;
  el.textContent = text;
  el.style.fontSize = `${Math.min(width, height) * (wm.size / 100) * FONT_FACTOR * scale}px`;
  el.style.opacity = wm.opacity / 100;
  el.style.setProperty('--wm-stroke', `${Math.max(1, Math.min(width, height) / 1080) * scale}px`);
}

/* ---------- vintage finish: the timeline border and where the subscribe button shows (finish.py) ----------
   The same sums as the export: "auto" picks by the reel's id; the button is a still here, animated in the export. */
const FIN = { frames: { classic: 138, row: 165, outline: 138 }, long: 27, lowest: 0.86, line: 1.18,
  inset: 26, radius: 44, width: 7, size: [820, 210] };
let finKey = '';
function finishPlan(fin, width, height, duration) {
  const id = ed.id || 0;
  const styles = Object.keys(catalog.subscribe_styles || {});
  const style = fin.subscribe === 'off' || !styles.length ? null : styles.includes(fin.subscribe) ? fin.subscribe : styles[id % styles.length];
  const colors = catalog.border_colors || ['#FFC42E'];
  const color = fin.border_color === 'auto' ? colors[id % colors.length] : fin.border_color;
  if (!style) return { color, style, starts: [] };
  const seconds = FIN.frames[style] / 30;
  const k = Math.min(width, height) / 1080;
  const bw = Math.round(FIN.size[0] * k / 2) * 2;
  const bh = Math.round(FIN.size[1] * k / 2) * 2;
  const st = ed.layout?.style;
  const lowest = height * FIN.lowest - bh;
  let y = height * 0.72;
  if (st?.show && ed.layout?.groups?.length && st.position === 'bottom') {
    const below = height - st.margin + 20 * k;
    y = below <= lowest ? below : height - st.margin - 2 * st.size * FIN.line - 24 * k - bh;
  }
  y = Math.round(Math.min(Math.max(y, height * 0.40), lowest));
  const starts = duration < seconds + 1 ? [] : [Math.max(0, duration - seconds - 0.4)];
  if (starts.length && duration >= FIN.long) starts.unshift(Math.min(Math.max(7, duration * 0.3), duration - 2 * seconds - 4));
  return { color, style, seconds, starts, x: (width - bw) / 2, y, w: bw, h: bh };
}
function paintFinish(t) {
  const svg = $('#fin-border');
  const img = $('#fin-sub');
  const fin = ed.settings?.finish;
  const { width, height } = outSize();
  const scale = $('#screen').clientWidth / width;
  const duration = ed.duration || 0;
  if (!fin || !duration) { svg.innerHTML = ''; img.hidden = true; finKey = ''; return; }
  const plan = finishPlan(fin, width, height, duration);
  const k = Math.min(width, height) / 1080;
  // the border: a path from the top centre, clockwise; the part drawn is the share of the reel played
  const key = `${fin.border}|${plan.color}|${width}x${height}|${scale.toFixed(4)}`;
  if (key !== finKey) {
    finKey = key;
    const i = FIN.inset * k;
    const r = FIN.radius * k;
    const x0 = i, y0 = i, x1 = width - i, y1 = height - i;
    const d = `M ${width / 2} ${y0} H ${x1 - r} A ${r} ${r} 0 0 1 ${x1} ${y0 + r} V ${y1 - r} A ${r} ${r} 0 0 1 ${x1 - r} ${y1} `
      + `H ${x0 + r} A ${r} ${r} 0 0 1 ${x0} ${y1 - r} V ${y0 + r} A ${r} ${r} 0 0 1 ${x0 + r} ${y0} Z`;
    svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
    svg.innerHTML = fin.border ? `<path d="${d}" fill="none" stroke="rgb(255 255 255 / 22%)" stroke-width="${(FIN.width * 0.45 * k).toFixed(1)}"/>`
      + `<path class="fin-line" d="${d}" pathLength="1" fill="none" stroke="${plan.color}" stroke-width="${(FIN.width * k).toFixed(1)}" stroke-linecap="round"/>` : '';
  }
  const line = svg.querySelector('.fin-line');
  if (line) line.setAttribute('stroke-dasharray', `${Math.min(1, Math.max(0, t / duration)).toFixed(4)} 1`);
  // the subscribe button while it shows
  const on = plan.starts.find((s) => t >= s && t < s + plan.seconds);
  img.hidden = on === undefined;
  if (on === undefined) return;
  const src = `/static/tools/reel-generator/finish/subscribe-${plan.style}.png`;
  if (!img.src.endsWith(src)) img.src = src;
  Object.assign(img.style, { left: `${plan.x * scale}px`, top: `${plan.y * scale}px`, width: `${plan.w * scale}px`, height: `${plan.h * scale}px` });
}

/* ---------- Look panel ---------- */
function segmented(name, options, value, path) {
  return `<div class="segctl" role="radiogroup" aria-label="${esc(name)}">${Object.entries(options).map(([k, o]) =>
    `<button type="button" role="radio" aria-checked="${k === value}" data-set="${path}" data-val="${k}">${esc(o.label || o)}</button>`).join('')}</div>`;
}

function renderLook() {
  const s = ed.settings;
  const sub = s.subtitles;
  const wm = s.watermark || { text: '', opacity: 15, size: 3 };
  const c0 = ed.clips[0];
  const colorDots = (path, value) => `<div class="dots">${Object.entries(catalog.colors).map(([k, hex]) =>
    `<button type="button" class="dot-btn" style="--c:${hex}" aria-label="${k}" title="${k}" aria-pressed="${k === value}" data-set="${path}" data-val="${k}"></button>`).join('')}</div>`;
  $('#tab-look').innerHTML = `<div class="look-cols">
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
    <section class="look-sec"><h3>Subtitles</h3>
      <label class="check sub-show"><input type="checkbox" data-bool="subtitles.show" ${sub.show ? 'checked' : ''}>
        <span>Show the transcript on the video <small class="muted">${sub.show ? 'as subtitles, set below' : 'off: no subtitles in the preview or the export'}</small></span></label>
      <div class="sub-opts ${sub.show ? '' : 'off'}">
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
      </div>
    </section>
    <section class="look-sec"><h3>Make the text stand out</h3>
      <label class="range">Dark overlay on the footage <b>${s.dim ? `${s.dim}%` : 'off'}</b>
        <input type="range" min="0" max="90" step="5" value="${s.dim || 0}" data-num="dim" data-unit="pct"></label>
      ${pct('Vignette (darker edges)', 'vignette', s.vignette)}
      ${pct('Shade behind the text', 'subtitles.backdrop', sub.backdrop)}
      ${pct('Blur behind the text', 'subtitles.backdrop_blur', sub.backdrop_blur)}
      <label class="lbl">Text background</label>${colorDots('subtitles.box', sub.box)}
      ${pct('Background opacity', 'subtitles.box_opacity', sub.box_opacity)}
    </section>
    ${s.finish ? finishSection(s.finish) : ''}
    <section class="look-sec"><h3>Watermark</h3>
      <label class="lbl" for="wm-text">Channel name</label>
      <input id="wm-text" class="wm-input" type="text" maxlength="40" spellcheck="false" autocomplete="off"
        placeholder="@yourchannel" value="${esc(wm.text)}" data-text="watermark.text">
      ${!wm.text && catalog.default_settings?.watermark?.text ? `<button type="button" class="btn small" data-wm-default>Use ${esc(catalog.default_settings.watermark.text)}</button>` : ''}
      <p class="muted small">Small, faint text at the right middle of the video, in every frame. Leave it empty for none.</p>
      <label class="range">Opacity <b>${wm.opacity}%</b><input type="range" min="5" max="60" step="1" value="${wm.opacity}" data-num="watermark.opacity" data-unit="pct"></label>
      <label class="range">Size <b>${wm.size}%</b><input type="range" min="1.5" max="6" step="0.1" value="${wm.size}" data-num="watermark.size"></label>
    </section></div>
    <button class="btn small block" data-default type="button" title="Text and shapes stay with this reel">Use these settings for new reels</button>`;
}

/* The vintage finish (finish.py): on for every new reel, set per reel here */
function finishSection(f) {
  const colors = catalog.border_colors || [];
  const styles = { off: 'Off', auto: 'Mixed', ...Object.fromEntries(Object.entries(catalog.subscribe_styles || {}).map(([k, v]) => [k, v.label])) };
  return `<section class="look-sec"><h3>Vintage finish</h3>
      ${pct('Vintage colour', 'finish.vintage', f.vintage)}
      ${pct('Film grain', 'finish.grain', f.grain)}
      ${pct('Flicker', 'finish.flicker', f.flicker)}
      ${pct('Lens flare', 'finish.flare', f.flare)}
      <label class="check"><input type="checkbox" data-bool="finish.border" ${f.border ? 'checked' : ''}>
        <span>Timeline border <small class="muted">a line round the edge that closes as the reel ends</small></span></label>
      ${f.border ? `<label class="lbl">Border colour</label><div class="dots">
        <button type="button" class="dot-btn auto" aria-label="A different colour for each reel" title="A different colour for each reel"
          aria-pressed="${f.border_color === 'auto'}" data-set="finish.border_color" data-val="auto"></button>
        ${colors.map((hex) => `<button type="button" class="dot-btn" style="--c:${hex}" aria-label="${hex}" title="${hex}"
          aria-pressed="${f.border_color === hex}" data-set="finish.border_color" data-val="${hex}"></button>`).join('')}</div>` : ''}
      <label class="lbl">Subscribe button</label>${segmented('Subscribe button', styles, f.subscribe, 'finish.subscribe')}
      <p class="muted small">Mixed: each reel gets one of the three buttons. It shows about a third of the way into a reel of 27 s or
        more, and again just before the end. Grain, flicker and the lens flare show only in the export.</p>
    </section>`;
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
  if (e.target.closest('[data-wm-default]')) {
    change(() => { ed.settings.watermark = { ...catalog.default_settings.watermark }; }, { settings: true });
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
  if (el.dataset.text) { // the channel name: shown as you type, saved (and undoable) when you leave the box
    if (!ed.lookBefore) ed.lookBefore = snapshot();
    ed.settings.watermark = { ...(ed.settings.watermark || { opacity: 15, size: 3 }), text: el.value };
    paintWatermark();
    return;
  }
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
  if ((el.dataset.num || el.dataset.text) && ed.lookBefore) {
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
$('#range-split').addEventListener('click', splitRange);
$('#range-cut').addEventListener('click', cutRange);
$('#range-clear').addEventListener('click', clearRange);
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
$('#seo-open').addEventListener('click', async () => {
  if (ed.seq !== ed.savedSeq) await save();
  openSeo({ id: ed.id, name: ed.project.name, exportPath: ed.project.last_export_path || null });
});

$('#export').addEventListener('click', async () => {
  if (ed.seq !== ed.savedSeq) await save();
  const status = await api('/status');
  if (!status.ffmpeg) { toast(status.ffmpeg_hint, { bad: true }); return; }
  const answer = await askExport(exportName(ed.project), status.export_folder);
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
  if (mod && e.key.toLowerCase() === 'z' && !inField && !document.querySelector('dialog[open]')) {
    e.preventDefault();
    if (e.shiftKey) redo(); else undo();
    return;
  }
  if (inField || document.querySelector('dialog[open]')) return;
  // the selected text or shape: delete, duplicate, nudge, let go
  const o = curOv();
  if (o && !ed.locked) {
    const k = e.key;
    if (mod && k.toLowerCase() === 'd') { e.preventDefault(); overlayAction('dup', o.id); return; }
    if (!mod && (k === 'Delete' || k === 'Backspace')) { e.preventDefault(); overlayAction('del', o.id); return; }
    if (!mod && k === 'Escape') { selectOverlay(null); return; }
    if (!mod && k.startsWith('Arrow')) {
      e.preventDefault();
      const px = e.shiftKey ? 10 : 1;
      const { width, height } = outSize();
      change(() => {
        if (k === 'ArrowLeft') o.x -= px / width;
        if (k === 'ArrowRight') o.x += px / width;
        if (k === 'ArrowUp') o.y -= px / height;
        if (k === 'ArrowDown') o.y += px / height;
        o.x = Math.round(o.x * 10000) / 10000;
        o.y = Math.round(o.y * 10000) / 10000;
      });
      return;
    }
  }
  if (mod) return;
  if (curSound()) {
    if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); soundAction('del', ed.au); return; }
    if (e.key === 'Escape') { selectSound(null); return; }
  }
  // a stretch of the timeline, the crop box, the clip's frame in the player
  if (ed.range && (e.key === 'Delete' || e.key === 'Backspace')) { e.preventDefault(); cutRange(); return; }
  if (ed.cropping >= 0 && (e.key === 'Enter' || e.key === 'Escape')) { e.preventDefault(); endCrop(); return; }
  if (e.key === 'Escape') {
    if (ed.range) { clearRange(); return; }
    if (ed.frameSel) { ed.frameSel = false; clipStage.draw(true); return; }
  }
  if (e.key === ' ') { e.preventDefault(); preview.toggle(); } else if (e.key === 'Delete' || e.key === 'Backspace') { if (ed.sel >= 0) { e.preventDefault(); removeClip(); } } else if (e.key.toLowerCase() === 's') splitClip();
  else if (e.key === 'ArrowLeft') preview.seek(preview.time - (e.shiftKey ? 5 : 1));
  else if (e.key === 'ArrowRight') preview.seek(preview.time + (e.shiftKey ? 5 : 1));
});
window.addEventListener('beforeunload', () => { if (ed.open && ed.seq !== ed.savedSeq) save(); });
