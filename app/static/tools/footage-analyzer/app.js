'use strict';

/* =========================================================
   Helpers
   ========================================================= */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const words = (v) => String(v ?? '').replace(/_/g, ' ');
const human = (v) => { const s = words(v).trim(); return s ? s[0].toUpperCase() + s.slice(1) : s; };
const num = (n) => Number(n || 0).toLocaleString();
const plural = (n, w, many = `${w}s`) => `${num(n)} ${n === 1 ? w : many}`;
const icon = (name, cls = 'ic') => `<svg class="${cls}"><use href="#i-${name}"/></svg>`;
const baseName = (p) => String(p || '').split('/').filter(Boolean).pop() || p;

function fmtDur(s) {
  if (s == null) return '';
  s = Math.round(s);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}
function fmtSecs(ms) { return ms == null ? '—' : `${(ms / 1000).toFixed(1)} s`; }
function fmtEta(ms) {
  const s = ms / 1000;
  if (s < 60) return `${Math.max(1, Math.round(s))} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  if (s < 172800) return `${(s / 3600).toFixed(1)} hours`;
  return `${(s / 86400).toFixed(1)} days`;
}

const CAT_COLORS = {
  nature: '#2f9e6b', animals: '#d08a1e', people: '#e0703a', sports: '#3b7fd1', fitness: '#d9488f',
  travel: '#1597a6', city: '#6366d9', vehicles: '#64748b', technology: '#2b8bd6', food: '#e2732b',
  art: '#8b5cf6', music: '#c2418a', entertainment: '#e5484d', education: '#14918a', quotes_and_text: '#8a8f98',
  religion: '#a8741a', fashion: '#e05599', home: '#3fa45b', business: '#475569', other: '#9aa3ad',
};
const catColor = (c) => CAT_COLORS[c] || '#9aa3ad';
const catDot = (c) => `<span class="cat-dot" style="background:${catColor(c)}"></span>`;
const FOOTAGE = {
  real_footage: 'Real footage', cgi_or_ai_generated: 'CGI / AI-generated', animation: 'Animation',
  slideshow_or_photos: 'Photo slideshow', screen_recording: 'Screen recording', mixed: 'Mixed footage',
};
const footage = (f) => FOOTAGE[f] || human(f) || '—';
const LANG = {
  en: 'English', bn: 'Bangla', ar: 'Arabic', hi: 'Hindi', ur: 'Urdu', es: 'Spanish', fr: 'French', de: 'German',
  pt: 'Portuguese', ru: 'Russian', tr: 'Turkish', id: 'Indonesian', ms: 'Malay', fa: 'Persian', it: 'Italian',
  ja: 'Japanese', ko: 'Korean', zh: 'Chinese',
};

const FAVOURITES = 'favourites'; // the videos with a heart, wherever a category is a filter
/* Categories made by hand are "custom:<id>" wherever a category is a filter. */
const myCategories = () => (state.summary && state.summary.custom_categories) || [];
const myCategory = (key = state.category) => myCategories().find((x) => x.key === key) || null;
const catName = (key) => { const m = myCategory(key); return m ? m.name : human(key); };

const VIEW_TITLES = {
  all: 'All videos', pending: 'Not analyzed', active: 'In progress', done: 'Analyzed',
  failed: 'Needs attention', discarded: 'Discarded',
};
const STATUS = {
  pending: { label: 'Not analyzed', icon: 'clock' },
  queued: { label: 'Waiting', icon: 'clock' },
  analyzing: { label: 'Analyzing', icon: 'spark' },
  failed: { label: 'Failed', icon: 'alert' },
  discarded: { label: 'Discarded', icon: 'ban' },
};
const DISCARD = {
  duplicate: { label: 'Copy', icon: 'copies' },
  text: { label: 'Text', icon: 'text' },
};
const VIDEO_RE = /\.(mp4|mov|m4v|webm|mkv|avi)$/i;
const PER_PAGE = [30, 60, 120, 240];
const DELETE_CHUNK = 200; // ids per bulk-delete request
const BIG_RUN = 200; // ask before starting a run larger than this

const state = {
  page: 'library', // library | folders | downloads
  status: 'all',
  reason: '', // Discarded view: '' (all) | text | duplicate
  textCheck: null, // /api/text-check
  category: '',
  folder: '',
  q: '',
  sort: localStorage.getItem('sort') || 'newest',
  view: localStorage.getItem('view') || 'grid',
  videos: [],
  total: 0,
  pageNum: 1,
  perPage: PER_PAGE.includes(Number(localStorage.getItem('perPage'))) ? Number(localStorage.getItem('perPage')) : 60,
  selected: new Set(), // ids of selected videos (kept across pages, cleared when the filters change)
  picking: null, // the category made by hand ({id, key, name}) that footage is being chosen for
  lastPicked: null, // id of the last video ticked, for shift-click ranges
  folders: [],
  readyAll: false, // show a pill for every analyzed folder, not only the largest
  readyHTML: '', // the pills as last drawn
  summary: null,
  similar: { key: '', videos: [], loading: false }, // found by meaning, shown after the last page of a search
  listKey: '',
  seq: 0,
  open: null,
  wasRunning: false,
  importRunning: false,
  captionsRunning: false,
  exportRunning: false,
  capTab: localStorage.getItem('capTab') || 'instagram',
  editing: null, // id of the video whose transcript is being edited
  // Downloads page: videos saved with Download Any Content
  dl: { lists: null, totals: null, open: null, list: null, filter: 'all', picked: new Set(), newCount: 0, bucket: new Set(), playing: null },
};
const CAPTION_SECS = 6; // measured: ~6 s per video for captions

async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  let data = null;
  try { data = await res.json(); } catch { /* empty body */ }
  if (!res.ok) {
    const d = data && data.detail;
    throw new Error(typeof d === 'string' ? d : d ? JSON.stringify(d) : `${res.status} ${res.statusText}`);
  }
  return data;
}
const postJSON = (path, body = {}) =>
  api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

function toast(text) {
  const t = $('#toast');
  t.textContent = text;
  t.classList.add('show');
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.remove('show'), 3200);
}
async function copy(text, what) {
  try { await navigator.clipboard.writeText(text); toast(`${what} copied`); } catch { toast('Could not copy'); }
}

function displayTitle(v) {
  const captionTitle = v.caption_title || (v.captions && v.captions.title);
  if (v.status === 'done' && captionTitle) return captionTitle;
  if (v.origin && v.origin.title) return postTitle(v.origin.title);
  if (v.status === 'done' && v.scene && v.scene !== 'unknown') return human(v.scene);
  if (v.status === 'done' && v.subcategory) return human(v.subcategory);
  return v.file_name;
}

/* Ask before starting a run that will take hours or days. */
async function confirmRun(count) {
  if (count <= BIG_RUN) return true;
  const avg = (state.summary && state.summary.avg_ms) || 8600;
  return confirmBox(`Analyze ${num(count)} videos?`,
    `At about ${fmtSecs(avg)} each this takes roughly ${fmtEta(count * avg)} ` +
    '(copies of videos already in the library are set aside in a second).\n\nThe Mac is kept awake while it runs, and you can pause at any time.',
    'Start');
}

/* Yes/no question in the app's own dialog (window.confirm doesn't work in the desktop app). */
async function confirmBox(title, text, okLabel = 'Continue') {
  const answer = await ask({
    title,
    text: esc(text).replace(/\n/g, '<br>'),
    buttons: [{ label: 'Cancel', value: false }, { label: okLabel, value: true, kind: 'primary' }],
  });
  return answer === true;
}

/* =========================================================
   Status polling
   ========================================================= */
async function pollOnce() {
  try {
    const s = await api('/api/status');
    state.summary = s;
    renderSidebar(s);
    renderActivity(s);
    renderHeader();
    const key = JSON.stringify([s.counts, s.last_change, s.current && s.current.id, s.current && s.current.stage]);
    if (key !== state.listKey) {
      state.listKey = key;
      await Promise.all([loadVideos('refresh'), loadReady()]);
      await refreshOpen();
    }
  } catch {
    renderEngine({ ollama: false, error: 'The app server is not reachable' });
  }
}
async function pollLoop() {
  await pollOnce();
  setTimeout(pollLoop, 2000);
}

function renderEngine(e) {
  const el = $('#engine');
  el.classList.toggle('ok', !!(e.ollama && e.model_ready));
  el.classList.toggle('bad', !(e.ollama && e.model_ready));
  $('.engine-text', el).textContent = e.ollama && e.model_ready ? `${e.model} ready` : (e.error || 'Vision model unavailable');
}

function updateNav() {
  $$('.nav-item[data-status]').forEach((b) => b.classList.toggle(
    'on', state.page === 'library' && !state.category && b.dataset.status === state.status,
  ));
  $('.nav-item[data-page="folders"]').classList.toggle('on', state.page === 'folders');
  $('.nav-item[data-page="downloads"]').classList.toggle('on', state.page === 'downloads');
  $('#search').placeholder = state.page === 'downloads' ? 'Search downloads…' : 'Search videos…';
  $$('#fav-nav, #mine-nav .nav-item, #cat-nav .nav-item').forEach((b) => b.classList.toggle('on', state.page === 'library' && b.dataset.cat === state.category));
  renderReady();
}

function renderSpeechEngine(sp) {
  const el = $('#speech-engine');
  if (!sp) { el.hidden = true; return; }
  el.hidden = false;
  el.classList.toggle('ok', sp.ok);
  el.classList.toggle('bad', !sp.ok);
  $('.engine-text', el).textContent = sp.ok ? `Whisper ${sp.model} ready` : sp.reason;
}

const HEAT_TEXT = { normal: 'normal', warm: 'warm', hot: 'hot', 'very hot': 'very hot' };

function renderHeat(h) {
  const el = $('#heat-engine');
  if (!h || h.level === null || h.level === undefined) { el.hidden = true; return; }
  el.hidden = false;
  el.classList.toggle('ok', h.level === 0);
  el.classList.toggle('warm', h.level === 1);
  el.classList.toggle('hot', h.level >= 2);
  const pace = [h.guard ? '' : 'heat guard off', h.rest_seconds ? `${h.rest_seconds} s rest` : ''].filter(Boolean).join(', ');
  $('.engine-text', el).textContent = `Mac temperature: ${HEAT_TEXT[h.label] || h.label}${pace ? ` · ${pace}` : ''}`;
  if ($('#heat-dialog').open) $('#heat-now').textContent = h.label;
}

function heatCostText(rest) {
  if (!rest) return 'Videos run back to back.';
  const left = state.summary ? state.summary.counts.queued + state.summary.counts.analyzing : 0;
  const per100 = fmtEta(100 * rest * 1000);
  return `Adds ${rest} s per video: about ${per100} per 100 videos${left > 1 ? `, ${fmtEta(left * rest * 1000)} for the ${num(left)} waiting` : ''}.`;
}

function openHeat() {
  const h = (state.summary && state.summary.heat) || {};
  $('#heat-now').textContent = h.label || 'unknown';
  $('#heat-guard').checked = h.guard !== false;
  $('#heat-rest').value = String(h.rest_seconds || 0);
  $('#heat-cost').textContent = heatCostText(h.rest_seconds || 0);
  $('#heat-dialog').showModal();
}

async function saveHeat(changes) {
  try {
    const r = await postJSON('/api/settings', changes);
    if (state.summary) state.summary.heat = { ...state.summary.heat, guard: r.heat_guard, rest_seconds: r.rest_seconds };
    renderHeat(state.summary && state.summary.heat);
    $('#heat-cost').textContent = heatCostText(r.rest_seconds);
  } catch (e) { toast(e.message); }
}

function renderSidebar(s) {
  renderEngine(s.engine);
  renderSpeechEngine(s.speech);
  renderHeat(s.heat);
  const c = s.counts;
  const values = {
    total: c.total, pending: c.pending, active: c.queued + c.analyzing, done: c.done,
    failed: c.failed, discarded: c.discarded, folders: c.folders, favourites: s.favourites,
  };
  $$('[data-count]').forEach((el) => { el.textContent = num(values[el.dataset.count]); });
  $('.nav-item[data-status="failed"]').classList.toggle('has', c.failed > 0);

  const cats = s.categories || [];
  if (state.category && state.category !== FAVOURITES && !myCategory() && !cats.some((x) => x.name === state.category)) state.category = '';
  $('#mine-nav').innerHTML = myCategories().map((x) => `
    <button class="nav-item" data-cat="${x.key}" title="${esc(x.name)}">
      ${icon('mark')}<span>${esc(x.name)}</span><em>${num(x.count)}</em>
    </button>`).join('') || '<p class="mine-none">Group footage your own way: press + or select some videos.</p>';
  $('#cat-label').hidden = !cats.length;
  $('#cat-nav').innerHTML = cats.map((x) => `
    <button class="nav-item" data-cat="${esc(x.name)}">
      ${catDot(x.name)}<span>${esc(human(x.name))}</span><em>${num(x.count)}</em>
    </button>`).join('');
  updateNav();
}

function importMessage(imp) {
  if (imp.state === 'error') return `Import stopped: ${imp.error}`;
  if (!imp.added) {
    return imp.already ? `No new videos: all ${num(imp.already)} were already in the library` : 'No videos found in that folder';
  }
  const parts = [`Added ${plural(imp.added, 'video')}`];
  if (imp.already) parts.push(`${num(imp.already)} already in the library`);
  return `${parts.join(', ')}${imp.state === 'cancelled' ? ' (import stopped)' : ''}${imp.analyze ? ' — analyzing now' : ''}`;
}

function exportMessage(job) {
  if (job.state === 'error') return `Export stopped: ${job.errors[job.errors.length - 1] || 'unknown error'}`;
  const parts = [`Exported ${plural(job.done, 'video')}`];
  if (job.skipped) parts.push(`${num(job.skipped)} already there`);
  if (job.failed) parts.push(`${num(job.failed)} failed`);
  if (job.warnings) parts.push(`${num(job.warnings)} with warnings`);
  return `${parts.join(', ')}${job.state === 'cancelled' ? ' (stopped)' : ''}`;
}

function renderExport(s) {
  const job = s.export;
  const running = !!(job && job.state === 'running');
  if (state.exportRunning && !running && job) toast(exportMessage(job));
  state.exportRunning = running;
  $('#m-open-export').hidden = !job;
  const block = $('#act-export');
  block.hidden = !running;
  if (!running) return false;
  const finished = job.done + job.skipped + job.failed;
  $('#exp-title').textContent = `Exporting ${num(finished)} of ${plural(job.total, 'video')}`;
  $('#exp-eta').textContent = `${(job.bytes_done / 1e9).toFixed(1)} of ${(job.bytes_total / 1e9).toFixed(1)} GB`;
  $('#exp-bar').style.width = `${job.total ? Math.round((finished / job.total) * 100) : 0}%`;
  $('#exp-file').innerHTML = job.current ? `Copying <b>${esc(job.current)}</b> to ${esc(job.dest)}` : esc(job.dest);
  return true;
}

function renderActivity(s) {
  const c = s.counts;
  const cap = s.captions || { queued: 0, writing: 0 };
  const imp = s.import;
  const paused = s.paused;
  const importing = !!(imp && imp.state === 'running');
  const remaining = c.queued + c.analyzing;
  const capLeft = cap.queued + cap.writing;
  const tr = s.transcriptions || { queued: 0, running: 0 };
  const transLeft = tr.queued + tr.running;
  const box = $('#activity');

  if (state.importRunning && !importing && imp) toast(importMessage(imp));
  state.importRunning = importing;
  if (state.wasRunning && !remaining && !paused) {
    const b = s.batch || {};
    const bits = [`${plural(b.done || 0, 'video')} analyzed`];
    if (b.duplicates) bits.push(`${num(b.duplicates)} ${b.duplicates === 1 ? 'copy' : 'copies'} discarded`);
    if (b.text) bits.push(`${num(b.text)} with text set aside`);
    if (b.failed) bits.push(`${num(b.failed)} failed`);
    toast(`Finished: ${bits.join(', ')}`);
  }
  state.wasRunning = remaining > 0;
  if (state.captionsRunning && !capLeft && !paused) toast('Captions are ready');
  state.captionsRunning = capLeft > 0;

  const exporting = renderExport(s);
  if (state.transRunning && !transLeft && !paused) toast('New transcript is ready');
  state.transRunning = transLeft > 0;
  const mainVisible = importing || remaining > 0 || capLeft > 0 || transLeft > 0 || !!paused;
  $('#act-main').hidden = !mainVisible;
  box.hidden = !(mainVisible || exporting);
  if (!mainVisible) return;
  box.classList.toggle('paused', !!paused);

  // Only captions left: a simpler panel without the frame/vision steps.
  if (!remaining && (capLeft || transLeft)) {
    $('#act-icon').outerHTML = paused
      ? `<svg id="act-icon" class="ic pause-ic"><use href="#i-pause"/></svg>`
      : '<span id="act-icon" class="spinner"></span>';
    $('#act-count').textContent = transLeft
      ? `${paused ? 'Paused · ' : ''}Transcribing again · ${plural(transLeft, 'video')} left`
      : `${paused ? 'Paused · ' : ''}Writing captions · ${plural(capLeft, 'video')} left`;
    $('#act-eta').textContent = paused || transLeft ? '' : `about ${fmtEta(capLeft * CAPTION_SECS * 1000)} left`;
    const reason = $('#act-reason');
    reason.hidden = !(paused && paused.reason);
    reason.textContent = paused && paused.reason ? paused.reason : '';
    $('#act-progress').hidden = true;
    const cur = s.current;
    const doing = cur && (cur.stage === 'captions' || cur.stage === 'transcribe');
    $('#act-stats').innerHTML = [doing ? `Now: <b>${esc(cur.file_name)}</b>` : '',
      transLeft && capLeft ? `then captions for <b>${num(capLeft)}</b>` : ''].filter(Boolean).join(' · ');
    renderCooling(s, paused);
    $('#q-pause').hidden = !!paused;
    $('#q-resume').hidden = !paused;
    $('#q-cancel').hidden = !cap.queued;
    $('#imp-cancel').hidden = !importing;
    return;
  }

  const b = s.batch || {};
  const finished = (b.done || 0) + (b.duplicates || 0) + (b.failed || 0);
  const total = finished + remaining;

  $('#act-icon').outerHTML = paused
    ? `<svg id="act-icon" class="ic pause-ic"><use href="#i-pause"/></svg>`
    : '<span id="act-icon" class="spinner"></span>';

  let title;
  if (paused) title = `${paused.auto ? 'Paused automatically' : 'Paused'}${remaining ? ` · ${plural(remaining, 'video')} waiting` : ''}`;
  else if (remaining) title = `Analyzing ${plural(total, 'video')} · ${num(finished)} done`;
  else title = 'Importing videos…';
  $('#act-count').textContent = title;
  const restMs = ((s.heat && s.heat.rest_seconds) || 0) * 1000;
  $('#act-eta').textContent = !paused && remaining && s.avg_ms ? `about ${fmtEta(remaining * (s.avg_ms + restMs))} left` : '';

  const reason = $('#act-reason');
  const why = paused && (paused.reason || (!remaining ? 'New videos you add will wait until you press Resume.' : ''));
  reason.hidden = !why;
  reason.textContent = why || '';

  $('#act-progress').hidden = !remaining;
  if (remaining) {
    $('#act-bar').style.width = `${total ? Math.round((finished / total) * 100) : 0}%`;
    const cur = s.current;
    if (cur) {
      const secs = Math.max(0, Date.now() / 1000 - cur.started_at);
      $('#act-file').innerHTML = `${paused ? 'Finishing' : 'Now'}: <b>${esc(cur.file_name)}</b> · ${secs.toFixed(0)} s`;
    } else {
      $('#act-file').textContent = paused ? 'Nothing running. Press Resume to continue.' : 'Starting the next video…';
    }
    const active = cur ? ({ frames: 0, audio: 1, vision: 2 }[cur.stage] ?? 0) : -1;
    $$('#stepper li').forEach((li, i) => {
      li.classList.toggle('active', i === active);
      li.classList.toggle('done', i < active);
    });
  }

  const stats = [];
  if (importing) stats.push(`Importing from “${esc(baseName(imp.folder))}”: <b>${num(imp.found)}</b> found, <b>${num(imp.added)}</b> new`);
  if (b.duplicates) stats.push(`<b>${num(b.duplicates)}</b> ${b.duplicates === 1 ? 'copy' : 'copies'} discarded`);
  if (b.text) stats.push(`<b>${num(b.text)}</b> with text set aside`);
  if (b.retried) stats.push(`<b>${num(b.retried)}</b> retried`);
  if (b.failed) stats.push(`<b>${num(b.failed)}</b> failed`);
  if (capLeft) stats.push(`then captions for <b>${num(capLeft)}</b>`);
  $('#act-stats').innerHTML = stats.join(' · ');
  renderCooling(s, paused);

  $('#q-pause').hidden = !(remaining && !paused);
  $('#q-resume').hidden = !paused;
  $('#q-cancel').hidden = !(c.queued || cap.queued);
  $('#imp-cancel').hidden = !importing;
}

/* Waiting between videos: the Mac is hot (heat guard) or a rest is set. */
function renderCooling(s, paused) {
  const cool = !paused && s.cooling;
  $('#activity').classList.toggle('cooling', !!cool);
  $('#q-continue').hidden = !cool;
  if (!cool) return;
  const now = Date.now() / 1000;
  if (cool.reason === 'heat') {
    $('#act-icon').outerHTML = '<svg id="act-icon" class="ic pause-ic"><use href="#i-temp"/></svg>';
    $('#act-count').textContent = 'Cooling down';
    const mins = Math.floor((now - cool.since) / 60);
    const text = `The Mac is ${cool.level >= 2 ? 'hot' : 'still warm'}. The next video starts by itself once it has cooled${mins ? ` (waiting ${mins} min)` : ''}.`;
    if (!$('#act-progress').hidden) $('#act-file').textContent = text; else $('#act-stats').textContent = text;
  } else {
    const left = Math.max(0, Math.ceil((cool.until || now) - now));
    const text = `Resting · next video in ${left} s`;
    if (!$('#act-progress').hidden) $('#act-file').textContent = text; else $('#act-stats').textContent = text;
  }
}

function exportHref(format) {
  const p = new URLSearchParams({ format, category: state.category, folder: state.folder, q: state.q });
  return `/api/export?${p}`;
}

function renderHeader() {
  const s = state.summary;
  if (!s) return;
  if (state.page === 'downloads') { renderDlHeader(); return; }
  const c = s.counts;
  const folders = state.page === 'folders';

  let title = VIEW_TITLES[state.status];
  if (folders) title = 'Folders';
  else if (state.folder) title = baseName(state.folder);
  else if (state.category) title = catName(state.category);
  $('#view-title').textContent = title;

  if (folders) {
    $('#view-sub').textContent = `${plural(state.folders.length, 'folder')} · ${plural(c.total, 'video')}`;
  } else {
    const filtered = state.q || state.category || state.folder || state.status !== 'all';
    $('#view-sub').textContent = c.total
      ? `${plural(state.total, 'video')}${filtered ? ` of ${num(c.total)}` : ''}${state.total > state.perPage ? ` · page ${num(state.pageNum)} of ${num(lastPage())}` : ''}${state.similar.videos.length ? ` · ${num(state.similar.videos.length)} with a similar meaning` : ''}`
      : '';
  }

  const pending = $('#analyze-pending');
  if (state.folder && !folders) {
    const f = state.folders.find((x) => x.folder === state.folder);
    const n = f ? f.pending + f.failed : 0;
    pending.hidden = !n;
    pending.dataset.scope = 'folder';
    $('span', pending).textContent = `Analyze ${plural(n, 'video')} in this folder`;
  } else {
    pending.hidden = folders || !c.pending;
    pending.dataset.scope = 'pending';
    $('span', pending).textContent = `Analyze ${plural(c.pending, 'new video')}`;
  }
  const failed = $('#retry-failed');
  failed.hidden = folders || !c.failed || (state.status !== 'failed' && state.status !== 'all') || !!state.folder;
  $('span', failed).textContent = `Retry ${num(c.failed)} failed`;

  $('#export-menu').hidden = folders || !c.done;
  const sp = s.speech;
  $('#m-speech').hidden = !(sp && sp.ok && sp.needs_audio);
  if (sp && sp.needs_audio) $('#m-speech b').textContent = `Add speech to ${plural(sp.needs_audio, 'earlier video')}`;
  $('#exp-csv').href = exportHref('csv');
  $('#exp-json').href = exportHref('json');

  $('#mine-actions').hidden = folders || !!state.picking || !myCategory();
  $('#pick-banner').hidden = folders || !state.picking;
  if (state.picking) $('#pick-title').textContent = `Choose footage for “${state.picking.name}”`;
  renderDiscardPanel();

  const chips = [];
  if (!folders && state.folder) chips.push({ key: 'folder', label: `Folder: ${baseName(state.folder)}` });
  if (!folders && state.category) chips.push({ key: 'category', label: state.category === FAVOURITES ? 'Favourites' : `Category: ${catName(state.category)}` });
  if (state.q) chips.push({ key: 'q', label: `Search: “${state.q}”` });
  $('#filters').innerHTML = chips.map((f) =>
    `<span class="filter-chip">${esc(f.label)}<button data-clear="${f.key}" aria-label="Remove filter">${icon('x')}</button></span>`).join('');
}

/* =========================================================
   Library
   ========================================================= */
const lastPage = (total = state.total) => Math.max(1, Math.ceil(total / state.perPage));

// mode: 'reset' (filters changed: back to page 1), 'refresh' (same page, new data), 'page' (another page)
async function loadVideos(mode = 'reset') {
  if (state.page === 'folders') { await loadFolders(); return; }
  if (state.page === 'downloads') { await loadDownloads(); return; }
  if (mode === 'reset') { state.pageNum = 1; if (!state.picking) clearSelection(); }
  const fetchPage = () => api(`/api/videos?${new URLSearchParams({
    status: statusParam(), category: state.category, folder: state.folder, q: state.q, sort: state.sort,
    limit: state.perPage, offset: (state.pageNum - 1) * state.perPage,
  })}`);
  const seq = ++state.seq;
  let r = await fetchPage();
  if (seq !== state.seq) return; // a newer request replaced this one
  if (!r.videos.length && r.total && state.pageNum > lastPage(r.total)) {
    // videos were removed and this page is now past the end: show the last page instead
    state.pageNum = lastPage(r.total);
    r = await fetchPage();
    if (seq !== state.seq) return;
  }
  state.videos = r.videos;
  state.total = r.total;
  if (state.folder && !state.folders.length) await loadFolderStats();
  loadSimilar();
  renderVideos();
  renderHeader();
}

/* Below the exact matches: footage that means the same, described in other words. It has its own list, so the count,
   the pages and everything done to "all that match" stay exact. */
async function loadSimilar() {
  const params = new URLSearchParams({ status: statusParam(), category: state.category, folder: state.folder, q: state.q });
  const key = state.q && state.pageNum === lastPage() ? String(params) : '';
  if (state.similar.key !== key) state.similar = { key, videos: [], loading: Boolean(key) };
  if (!key) return;
  const { videos } = await api(`/api/videos/similar?${params}`).catch(() => ({ videos: [] }));
  if (state.similar.key !== key) return; // another search by now
  state.similar = { key, videos, loading: false };
  if (state.videos.length) { renderSimilar(); renderSelection(); peekAgain(); } else renderVideos();
  renderHeader();
}

const shown = () => [...state.videos, ...state.similar.videos];

function renderSimilar() {
  const { videos } = state.similar;
  const box = $('#similar');
  box.hidden = state.page !== 'library' || !videos.length;
  if (box.hidden) { $('#similar-videos').innerHTML = ''; return; }
  const alone = !state.videos.length;
  box.classList.toggle('alone', alone);
  $('#similar-title').textContent = alone ? `No video has the exact words “${state.q}”` : `Similar meaning (${num(videos.length)})`;
  $('#similar-note').textContent = alone ? `${videos.length === 1 ? 'This one means' : `These ${num(videos.length)} mean`} about the same. Closest first.`
    : 'Described in other words, closest first. “Select all” and exporting your search leave these out.';
  const list = $('#similar-videos');
  list.className = state.view === 'list' ? 'list' : 'grid';
  list.innerHTML = videos.map(state.view === 'list' ? rowHTML : cardHTML).join('');
}

async function goPage(n) {
  const page = Math.min(Math.max(1, n), lastPage());
  if (page === state.pageNum) return;
  state.pageNum = page;
  await loadVideos('page');
  window.scrollTo({ top: 0 });
}

// 1 … 4 5 [6] 7 8 … 20
function pageNumbers(cur, last) {
  const show = new Set([1, last, cur - 1, cur, cur + 1]);
  if (cur <= 4) [2, 3, 4, 5].forEach((n) => show.add(n));
  if (cur >= last - 3) [last - 4, last - 3, last - 2, last - 1].forEach((n) => show.add(n));
  const nums = [...show].filter((n) => n >= 1 && n <= last).sort((a, b) => a - b);
  const out = [];
  nums.forEach((n, i) => {
    if (i && n - nums[i - 1] === 2) out.push(n - 1); // a gap of one page: just show it
    else if (i && n - nums[i - 1] > 2) out.push('…');
    out.push(n);
  });
  return out;
}

function renderPager() {
  const pager = $('#pager');
  const last = lastPage();
  pager.hidden = state.page !== 'library' || !state.total;
  if (pager.hidden) return;
  const from = (state.pageNum - 1) * state.perPage + 1;
  const to = from + state.videos.length - 1;
  $('#pager-info').textContent = `${num(from)}–${num(to)} of ${plural(state.total, 'video')}`;
  $('#per-page').value = String(state.perPage);
  const cur = state.pageNum;
  $('#pager-pages').innerHTML = last < 2 ? '' : [
    `<button data-page="${cur - 1}" ${cur === 1 ? 'disabled' : ''} aria-label="Previous page" title="Previous page">${icon('left')}</button>`,
    ...pageNumbers(cur, last).map((n) => (n === '…'
      ? '<span class="gap">…</span>'
      : `<button data-page="${n}" ${n === cur ? 'aria-current="page"' : ''} aria-label="Page ${n}">${num(n)}</button>`)),
    `<button data-page="${cur + 1}" ${cur === last ? 'disabled' : ''} aria-label="Next page" title="Next page">${icon('right')}</button>`,
  ].join('');
}

/* ---------- selecting videos ---------- */
function tickHTML(checked, attrs, label) {
  return `<button class="tick" role="checkbox" aria-checked="${checked}" ${attrs} aria-label="${label}">${icon('tick')}</button>`;
}

function clearSelection() {
  state.selected.clear();
  state.lastPicked = null;
  renderSelection();
}

function toggleSelect(id, range = false) {
  if (range && state.lastPicked != null) {
    const ids = shown().map((v) => v.id);
    const a = ids.indexOf(state.lastPicked);
    const b = ids.indexOf(id);
    if (a >= 0 && b >= 0) {
      const on = !state.selected.has(id);
      ids.slice(Math.min(a, b), Math.max(a, b) + 1).forEach((x) => (on ? state.selected.add(x) : state.selected.delete(x)));
      state.lastPicked = id;
      renderSelection();
      return;
    }
  }
  if (state.selected.has(id)) state.selected.delete(id);
  else state.selected.add(id);
  state.lastPicked = id;
  renderSelection();
}

function selectPage(on = true) {
  state.videos.forEach((v) => (on ? state.selected.add(v.id) : state.selected.delete(v.id)));
  renderSelection();
}

async function selectAllMatching() {
  const params = new URLSearchParams({ status: statusParam(), category: state.category, folder: state.folder, q: state.q });
  try {
    const { ids } = await api(`/api/videos/ids?${params}`);
    ids.forEach((id) => state.selected.add(id));
    renderSelection();
  } catch (err) {
    toast(err.message);
  }
}

// Update ticks and the bar without redrawing the videos
function renderSelection() {
  const sel = state.selected;
  const n = sel.size;
  $$('#videos [data-id], #similar [data-id]').forEach((el) => {
    const on = sel.has(Number(el.dataset.id));
    el.classList.toggle('selected', on);
    const t = $('.tick', el);
    if (t) t.setAttribute('aria-checked', String(on));
  });
  const box = $('#videos');
  box.classList.toggle('selecting', n > 0);
  $('#similar-videos').classList.toggle('selecting', n > 0);
  const onPage = state.videos.filter((v) => sel.has(v.id)).length;
  const head = $('[data-check-page]', box);
  if (head) head.setAttribute('aria-checked', onPage === 0 ? 'false' : onPage === state.videos.length ? 'true' : 'mixed');

  const bar = $('#bulkbar');
  bar.hidden = n === 0 || state.page !== 'library';
  document.body.classList.toggle('has-bulk', !bar.hidden);
  if (bar.hidden) return;
  $('#bulk-count').textContent = `${num(n)} selected`;
  const picking = state.picking;
  $('#bulk-keep').hidden = state.status !== 'discarded' || !!picking;
  $('#bulk-delete').hidden = !!picking;
  $('#bulk-cat').hidden = !!picking;
  $('#bulk-scholars').hidden = !!picking;
  $('#bulk-fav').hidden = !!picking;
  $('#bulk-fav span').textContent = state.category === FAVOURITES ? 'Remove from favourites' : 'Favourite';
  $('#bulk-uncat').hidden = !!picking || !myCategory();
  $('#bulk-pick').hidden = !picking;
  if (picking) $('#bulk-pick span').textContent = `Add to “${picking.name}”`;
  $('#bulk-page').hidden = onPage === state.videos.length || state.total <= state.videos.length;
  const all = $('#bulk-all');
  // While choosing footage the selection can hold videos from other views, so compare with this one only.
  all.hidden = picking ? state.total <= state.videos.length : n >= state.total;
  all.textContent = `Select all ${num(state.total)}`;
}

/* ---------- favourites: the heart ---------- */
const heartHTML = (v, cls = '') => `<button class="heart ${cls}" data-fav="${v.id}" aria-pressed="${!!v.favourite}"
  title="${v.favourite ? 'Remove from favourites' : 'Add to favourites'}" aria-label="Favourite">${icon('heart')}</button>`;

// Mark or unmark videos. The hearts change in place: a video you unmark in Favourites stays until you leave,
// so a slip can be undone with another click.
async function setFavourite(ids, on) {
  try {
    const r = await postJSON('/api/videos/favourite', { ids, on });
    const set = new Set(ids);
    shown().forEach((v) => { if (set.has(v.id)) v.favourite = on ? 1 : 0; });
    if (state.open && set.has(state.open.id)) state.open.favourite = on ? 1 : 0;
    $$('[data-fav]').forEach((b) => {
      if (!set.has(Number(b.dataset.fav))) return;
      b.setAttribute('aria-pressed', String(on));
      b.title = on ? 'Remove from favourites' : 'Add to favourites';
    });
    if (state.summary) {
      state.summary.favourites += on ? r.changed : -r.changed;
      $('[data-count="favourites"]').textContent = num(state.summary.favourites);
    }
    return r.changed;
  } catch (err) { toast(err.message); return null; }
}

const toggleFavourite = (btn) => setFavourite([Number(btn.dataset.fav)], btn.getAttribute('aria-pressed') !== 'true');

async function favouriteSelected() {
  const ids = [...state.selected];
  if (!ids.length) return;
  const on = state.category !== FAVOURITES;
  const n = await setFavourite(ids, on);
  if (n === null) return;
  toast(on ? (n ? `${plural(n, 'video')} added to favourites` : 'Already in favourites') : `${plural(n, 'video')} removed from favourites`);
  clearSelection();
  if (!on) loadVideos('refresh');
}

/* ---------- my categories: made by hand, filled with the videos you select ---------- */
const mineDlg = { mode: 'new', ids: [], category: null, has: new Set() }; // mode: new | rename | add

// new: name a category (then choose its footage) · rename: the open category · add: put videos (ids) in some
function openMine(mode, { ids = [], has = [] } = {}) {
  Object.assign(mineDlg, { mode, ids, category: mode === 'rename' ? myCategory() : null, has: new Set(has) });
  if (mode === 'rename' && !mineDlg.category) return;
  const list = mode === 'add' ? myCategories() : [];
  $('#mine-title').textContent = { new: 'New category', rename: 'Rename category', add: `Add ${plural(ids.length, 'video')} to` }[mode];
  $('#mine-list').hidden = !list.length;
  $('#mine-list').innerHTML = list.map((x) => {
    const on = mineDlg.has.has(x.id);
    return `<label class="check"><input type="checkbox" value="${x.id}" ${on ? 'checked disabled' : ''}>
      <span>${esc(x.name)}</span><small>${on ? 'already in it' : num(x.count)}</small></label>`;
  }).join('');
  $('#mine-name-label').textContent = list.length ? 'Or a new category' : 'Name';
  $('#mine-name').value = mineDlg.category ? mineDlg.category.name : '';
  $('#mine-save').textContent = { new: 'Create and choose footage', rename: 'Rename', add: 'Add' }[mode];
  $('#mine-msg').textContent = '';
  $('#mine-dialog').showModal();
  if (!list.length) $('#mine-name').select();
}

async function saveMine(e) {
  e.preventDefault();
  const { mode, ids, category } = mineDlg;
  const name = $('#mine-name').value.trim();
  const picked = $$('#mine-list input:checked:not(:disabled)').map((x) => Number(x.value));
  if (!name && !picked.length) {
    $('#mine-msg').textContent = $('#mine-list').hidden ? 'Give the category a name.' : 'Tick a category, or name a new one.';
    $('#mine-name').focus();
    return;
  }
  const btn = $('#mine-save');
  btn.disabled = true;
  try {
    if (mode === 'rename') {
      await api(`/api/categories/${category.id}`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name }),
      });
      toast('Category renamed');
    } else {
      // The new one first: if its name is taken, nothing has been added yet.
      const made = name ? await postJSON('/api/categories', { name, ids }) : null;
      const into = made ? [made] : [];
      for (const id of picked) into.push(await postJSON(`/api/categories/${id}/videos`, { ids }));
      if (mode === 'add') {
        toast(into.length === 1 ? mineMessage(into[0]) : `Added to ${into.length} categories`);
        clearSelection();
      } else {
        $('#mine-dialog').close();
        await pollOnce();
        startPicking(made);
        return;
      }
    }
    $('#mine-dialog').close();
    await refreshMine();
  } catch (err) {
    $('#mine-msg').textContent = err.message;
  } finally {
    btn.disabled = false;
  }
}

const mineMessage = (r) => (r.added ? `Added ${plural(r.added, 'video')} to “${r.name}”` : `Already in “${r.name}”`);

// After a change: the sidebar counts, the videos on screen and the open video's categories
async function refreshMine() {
  await pollOnce();
  await loadVideos('refresh');
  if (!state.open) return;
  try {
    const { custom_categories: mine } = await api(`/api/videos/${state.open.id}`);
    state.open.custom_categories = mine;
    const box = $('#mine-section'); // only this part: the transcript may be being edited
    if (box) box.outerHTML = mineHTML(state.open);
  } catch { /* the video was just removed */ }
}

function startPicking(category) {
  clearSelection();
  state.picking = { id: category.id, key: category.key, name: category.name };
  state.q = '';
  $('#search').value = '';
  setStatus('all');
  window.scrollTo({ top: 0 });
}

function openMyCategory(key) {
  state.picking = null;
  clearSelection();
  state.q = '';
  $('#search').value = '';
  state.folder = '';
  state.category = ''; // setCategory() on the open category would close it
  setCategory(key);
}

async function finishPicking() {
  const { picking } = state;
  const ids = [...state.selected];
  if (!picking || !ids.length) return;
  const btn = $('#bulk-pick');
  btn.disabled = true;
  try {
    toast(mineMessage(await postJSON(`/api/categories/${picking.id}/videos`, { ids })));
    await pollOnce();
    openMyCategory(picking.key);
  } catch (err) { toast(err.message); } finally { btn.disabled = false; }
}

async function removeFromMine(category, ids) {
  if (!category || !ids.length) return;
  try {
    const r = await postJSON(`/api/categories/${category.id}/videos/remove`, { ids });
    toast(`Removed ${plural(r.removed, 'video')} from “${r.name}”`);
    clearSelection();
    await refreshMine();
  } catch (err) { toast(err.message); }
}

async function deleteMine() {
  const category = myCategory();
  if (!category) return;
  if (await ask({
    title: `Delete “${category.name}”?`,
    text: category.count ? `Only the category goes. Its ${plural(category.count, 'video')} stay${category.count === 1 ? 's' : ''} in the library.` : 'It has no videos.',
    buttons: [{ label: 'Cancel', value: false }, { label: 'Delete category', value: true, kind: 'danger-solid' }],
  }) !== true) return;
  try {
    await api(`/api/categories/${category.id}`, { method: 'DELETE' });
    toast('Category deleted');
    setStatus('all');
    await pollOnce();
  } catch (err) { toast(err.message); }
}

const mineLine = (v) => ((v.custom_categories || []).length
  ? `<div class="mine-line" title="My categories">${icon('mark')}<span>${esc(v.custom_categories.map((x) => x.name).join(', '))}</span></div>` : '');

function mineHTML(v) {
  const mine = v.custom_categories || [];
  return `<section class="section" id="mine-section">
    <div class="section-head"><h4>My categories</h4>
      <div class="btn-row"><button class="btn small" data-act="mine-add">${icon('plus')}Add to category…</button></div></div>
    <div class="chips">${mine.map((x) => `<span class="chip mine">${esc(x.name)}<button data-act="mine-remove" data-cat-id="${x.id}"
      title="Remove from this category" aria-label="Remove from ${esc(x.name)}">${icon('x')}</button></span>`).join('')
      || '<span class="muted">In none of your categories.</span>'}</div>
  </section>`;
}

/* ---------- Discarded: reasons and the text-on-screen check ---------- */
async function loadTextCheck() {
  try { state.textCheck = await api('/api/text-check'); } catch { state.textCheck = null; }
  renderDiscardPanel();
  const job = state.textCheck && state.textCheck.job;
  if (job && job.running) setTimeout(watchTextCheck, 800);
}

async function watchTextCheck() {
  const before = state.textCheck && state.textCheck.job;
  await loadTextCheck();
  const job = state.textCheck && state.textCheck.job;
  if (before && before.running && job && !job.running) {
    toast(job.error ? `Text check stopped: ${job.error}`
      : `Text check done: ${plural(job.done, 'video')} checked, ${num(job.found)} with text set aside`);
    await pollOnce();
    loadVideos('refresh');
  }
}

// About 30 s for macOS to load its text recognition, then roughly 20 videos a second.
const checkTime = (n) => { const m = Math.round((30 + n * 0.05) / 60); return m <= 1 ? 'about a minute' : `about ${m} min`; };

function renderDiscardPanel() {
  const box = $('#discard-panel');
  const show = state.page === 'library' && state.status === 'discarded' && !state.folder && !state.category;
  box.hidden = !show;
  if (!show || !state.summary) return;
  const c = state.summary.counts;
  const tabs = [
    { key: '', label: 'All', n: c.discarded || 0 },
    { key: 'text', label: 'Text on screen', n: c.discarded_text || 0, icon: 'text' },
    { key: 'duplicate', label: 'Copies', n: c.discarded_duplicate || 0, icon: 'copies' },
  ];
  const t = state.textCheck;
  let card = '<div class="tc-card"><span class="spinner"></span></div>';
  if (t) {
    const k = t.counts;
    const job = t.job || {};
    const checkedPct = k.analyzed ? Math.round((Math.min(k.checked, k.analyzed) / k.analyzed) * 100) : 0;
    let action;
    if (job.running) {
      const pct = job.total ? Math.round((job.done / job.total) * 100) : 0;
      action = `<div class="tc-run">
          <div class="tc-run-top"><span class="spinner"></span><b>Checking ${num(job.done)} of ${num(job.total)}</b>
            <span class="muted">${num(job.found)} with text so far</span>
            <button class="btn small" data-tc="stop">Stop</button></div>
          <div class="bar"><span style="width:${pct}%"></span></div>
        </div>`;
    } else if (!t.ok) {
      action = `<div class="notice warn"><b>Text check not available</b>${esc(t.hint || '')}</div>`;
    } else if (k.unchecked) {
      action = `<button class="btn primary" data-tc="start">${icon('text')}Check ${plural(k.unchecked, 'analyzed video')} for text</button>
        <span class="muted tc-note">Reads the frames already saved: ${checkTime(k.unchecked)} · you can keep working</span>`;
    } else {
      action = `<span class="tc-done">${icon('tick')}Every analyzed video is checked</span>`;
    }
    card = `<div class="tc-card">
        <div class="tc-icon">${icon('text')}</div>
        <div class="tc-main">
          <h3>Text on screen</h3>
          <p class="muted">Footage with captions, titles, subtitles or watermarks is set aside here, so your library keeps only clean footage.
            Nothing is deleted: move any of it back whenever you like.</p>
          <div class="tc-stats">
            <span><b>${num(Math.min(k.checked, k.analyzed))}</b> of ${num(k.analyzed)} checked</span>
            <span class="tc-meter" title="${checkedPct}% checked"><i style="width:${checkedPct}%"></i></span>
            <span><b>${num(k.discarded)}</b> with text</span>
            ${k.kept ? `<span><b>${num(k.kept)}</b> moved back</span>` : ''}
          </div>
          <div class="tc-actions">${action}</div>
          <label class="tc-auto"><input type="checkbox" data-tc="auto" ${t.auto ? 'checked' : ''}>
            Check new videos for text before analyzing them</label>
        </div>
      </div>`;
  }
  box.innerHTML = `
    <div class="reason-tabs" role="tablist" aria-label="Why videos were discarded">
      ${tabs.map((x) => `<button role="tab" aria-selected="${state.reason === x.key}" class="${state.reason === x.key ? 'on' : ''}" data-reason="${x.key}">
        ${x.icon ? icon(x.icon) : ''}${x.label}<em>${num(x.n)}</em></button>`).join('')}
    </div>
    ${state.reason === 'duplicate' ? '' : card}`;
}

async function onDiscardPanel(e) {
  const tab = e.target.closest('[data-reason]');
  if (tab && e.type === 'click') {
    state.reason = tab.dataset.reason;
    renderDiscardPanel();
    loadVideos('reset');
    return;
  }
  const el = e.target.closest('[data-tc]');
  if (!el) return;
  const act = el.dataset.tc;
  if (act === 'auto' && e.type === 'change') {
    try { state.textCheck = await postJSON('/api/text-check/settings', { auto: el.checked }); } catch (err) { toast(err.message); }
    renderDiscardPanel();
    return;
  }
  if (e.type !== 'click' || act === 'auto') return;
  el.disabled = true;
  if (act === 'start') el.innerHTML = '<span class="spinner"></span>Getting ready…';
  try {
    state.textCheck = await postJSON('/api/text-check', { action: act });
  } catch (err) { toast(err.message); }
  renderDiscardPanel();
  if (state.textCheck && state.textCheck.job.running) setTimeout(watchTextCheck, 800);
}

async function keepSelected() {
  const ids = [...state.selected];
  if (!ids.length) return;
  try {
    const r = await postJSON('/api/videos/keep', { ids });
    const bits = [];
    if (r.restored) bits.push(`${plural(r.restored, 'video')} back in Analyzed`);
    if (r.queued) bits.push(`${plural(r.queued, 'video')} queued to analyze`);
    toast(bits.join(', ') || 'Nothing to move back');
    clearSelection();
    await pollOnce();
    loadVideos('refresh');
    loadTextCheck();
  } catch (err) { toast(err.message); }
}

async function deleteSelected() {
  const ids = [...state.selected];
  const n = ids.length;
  if (!n) return;
  const choice = await ask({
    title: `Delete ${plural(n, 'video')}?`,
    text: `Remove ${n === 1 ? 'it' : 'them'} from the library only, or also move the video files to the Trash (you can put them back from the Trash).
      Videos that were uploaded into the app are deleted either way.`,
    buttons: [
      { label: 'Cancel', value: null },
      { label: 'Remove from library', value: 'library' },
      { label: 'Move files to Trash', value: 'trash', kind: 'danger-solid' },
    ],
  });
  if (!choice) return;
  const total = { removed: 0, trashed: 0, busy: 0, failed: 0, errors: [] };
  const btn = $('#bulk-delete');
  btn.disabled = true;
  try {
    for (let i = 0; i < n; i += DELETE_CHUNK) {
      if (n > DELETE_CHUNK) toast(`Deleting… ${num(i)} of ${num(n)}`);
      const r = await postJSON('/api/videos/delete', { ids: ids.slice(i, i + DELETE_CHUNK), delete_file: choice === 'trash' });
      ['removed', 'trashed', 'busy', 'failed'].forEach((k) => { total[k] += r[k]; });
      total.errors.push(...r.errors);
    }
  } catch (err) {
    toast(err.message);
  } finally {
    btn.disabled = false;
  }
  if (state.open && ids.includes(state.open.id)) closeDetail();
  clearSelection();
  let msg = choice === 'trash' && total.trashed
    ? `${plural(total.removed, 'video')} deleted · ${num(total.trashed)} moved to the Trash`
    : `${plural(total.removed, 'video')} removed from the library`;
  if (total.busy) msg += ` · ${num(total.busy)} skipped (being analyzed)`;
  if (total.failed) msg += ` · ${num(total.failed)} could not be moved to the Trash`;
  toast(msg);
  if (total.errors.length) console.warn('Delete errors:', total.errors);
  await pollOnce();
  await loadVideos('refresh');
}

async function loadFolderStats() {
  const { folders } = await api('/api/folders');
  state.folders = folders;
}

/* ---------- analyzed folders: a pill each, under the search ---------- */
const READY_SHOWN = 20; // with more than this, the smaller ones wait behind "Show all"
const isReady = (f) => f.folder && f.total > 0 && !(f.pending + f.active + f.failed);

// Downloaded folders end in the time they were saved, and some are only a page's number: then say what they're in
function folderLabel(path, all) {
  const short = (p) => baseName(p).replace(/_\d{13}$/, '');
  const name = short(path);
  const vague = /^\d+$/.test(name) || all.some((f) => f.folder && f.folder !== path && short(f.folder) === name);
  const parent = path.split('/').filter(Boolean).at(-2);
  return vague && parent ? `${parent} / ${name}` : name;
}

async function loadReady() {
  try { await loadFolderStats(); } catch { return; } // keep the pills there are
  renderReady();
}

function renderReady() {
  const box = $('#ready');
  const all = state.folders.filter(isReady).sort((a, b) => b.total - a.total);
  box.hidden = state.page !== 'library' || !all.length;
  if (box.hidden) return;
  const cut = !state.readyAll && all.length > READY_SHOWN;
  const list = cut ? all.filter((f, i) => i < READY_SHOWN || f.folder === state.folder) : all;
  const more = all.length > READY_SHOWN
    ? `<button type="button" class="ready-more" data-ready-all>${cut ? `Show all ${num(all.length)}` : 'Show fewer'}</button>` : '';
  const html = `<span class="ready-label">${icon('check')}Analyzed folders</span>${list.map((f) =>
    `<button type="button" class="ready-pill" data-ready="${esc(f.folder)}" aria-pressed="${f.folder === state.folder}" title="${esc(f.folder)}">
      <span>${esc(folderLabel(f.folder, state.folders))}</span><small>${num(f.total)}</small></button>`).join('')}${more}`;
  if (state.readyHTML === html) return; // called on every poll: leave the focus and the scrolling alone
  state.readyHTML = html;
  const focused = box.contains(document.activeElement) ? document.activeElement.dataset.ready : null;
  box.innerHTML = html;
  if (focused) $$('[data-ready]', box).find((b) => b.dataset.ready === focused)?.focus({ preventScroll: true });
}

// The words in the search stay, and then search inside the folder
function toggleReady(folder) {
  state.folder = folder === state.folder ? '' : folder;
  state.status = 'all';
  state.reason = '';
  state.category = '';
  updateNav();
  loadVideos('reset');
}

function statusPill(v) {
  const st = STATUS[v.status];
  if (!st) return '';
  const stageLabel = { vision: 'Analyzing…', audio: 'Listening…' }[v.stage] || 'Reading video…';
  if (v.status === 'discarded') {
    const d = DISCARD[v.discard_reason] || st;
    return `<span class="pill discarded" title="Discarded">${icon(d.icon)}${d.label}</span>`;
  }
  const label = v.status === 'analyzing' ? stageLabel : st.label;
  return `<span class="pill ${v.status}">${icon(st.icon)}${label}</span>`;
}

function screenText(v) {
  try { return JSON.parse(v.screen_text || '[]'); } catch { return []; }
}

function discardLine(v) {
  if (v.discard_reason === 'text') {
    const t = screenText(v)[0];
    return t ? `Text on screen: “${t.length > 40 ? `${t.slice(0, 40)}…` : t}”` : 'Text on screen';
  }
  return v.duplicate_of ? `Copy of video #${v.duplicate_of}` : 'Discarded';
}

// The status sent to the server: the Discarded view can be narrowed to one reason.
const statusParam = () => (state.status === 'discarded' && state.reason ? `discarded:${state.reason}` : state.status);

function cardInfo(v) {
  if (v.status === 'done') {
    const tags = (v.tags || []).slice(0, 4).map((t) => `#${esc(t)}`).join(' ');
    return `<div class="cat-line">${catDot(v.category)}<span><b>${esc(words(v.category))}</b> · ${esc(words(v.subcategory))}</span></div>
            <div class="tags-line">${tags || '&nbsp;'}</div>`;
  }
  if (v.status === 'failed') return `<div class="err-line">${esc(v.error)}</div>`;
  if (v.status === 'discarded') return `<div class="tags-line">${esc(discardLine(v))}</div>`;
  if (v.status === 'pending') return '<div class="tags-line">Not analyzed yet</div>';
  if (v.status === 'queued') return `<div class="tags-line">${v.attempts ? `Retrying (try ${v.attempts + 1})…` : 'Waiting in line…'}</div>`;
  return '<div class="tags-line">Working on it…</div>';
}

function cardHTML(v) {
  const working = v.status === 'analyzing' ? 'working' : '';
  const on = state.selected.has(v.id);
  return `<article class="card${on ? ' selected' : ''}" tabindex="0" role="button" data-id="${v.id}" aria-label="${esc(displayTitle(v))}">
    <div class="thumb ${working}">
      <img loading="lazy" alt="" src="/api/videos/${v.id}/thumb" onerror="this.parentElement.classList.add('noimg')">
      ${tickHTML(on, `data-check="${v.id}"`, 'Select video')}
      ${v.status === 'analyzing' ? '' : `<button class="card-del" data-del="${v.id}" title="Delete" aria-label="Delete video">${icon('trash')}</button>`}
      ${statusPill(v)}
      ${v.audio_status === 'speech' ? `<span class="pill speech" title="Has speech">${icon('mic')}${esc(LANG[v.audio_lang] || 'Speech')}</span>` : ''}
      ${v.duration_sec ? `<span class="dur">${fmtDur(v.duration_sec)}</span>` : ''}
      ${pfBadge(v.origin)}
    </div>
    <div class="body">${heartHTML(v)}<h3 title="${esc(v.file_name)}" ${v.caption_title && v.title_language ? `lang="${esc(v.title_language)}"` : ''}>${esc(displayTitle(v))}</h3>${cardInfo(v)}${mineLine(v)}</div>
  </article>`;
}

function rowHTML(v) {
  const cat = v.status === 'done'
    ? `<div class="cat-line">${catDot(v.category)}<span><b>${esc(words(v.category))}</b></span></div>`
    : statusPill(v);
  const tags = v.status === 'done' ? (v.tags || []).slice(0, 5).map((t) => `#${esc(t)}`).join(' ')
    : v.status === 'failed' ? esc(v.error) : v.status === 'discarded' ? esc(discardLine(v)) : '';
  const on = state.selected.has(v.id);
  return `<div class="row${on ? ' selected' : ''}" tabindex="0" role="button" data-id="${v.id}">
    ${tickHTML(on, `data-check="${v.id}"`, 'Select video')}
    <img loading="lazy" alt="" src="/api/videos/${v.id}/thumb" onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'noimg'}))">
    <div class="t">${heartHTML(v)}<b>${esc(displayTitle(v))}</b><small>${v.origin ? `${pfIcon(v.origin.platform, 'ic pf-ic')}${esc([pfName(v.origin.platform), v.origin.username && `@${v.origin.username}`].filter(Boolean).join(' · '))}` : esc(v.file_name)}</small></div>
    <div>${cat}${mineLine(v)}</div>
    <div class="tags-line c-tags">${tags}</div>
    <div class="num c-dur">${fmtDur(v.duration_sec)}</div>
    <div class="num">${v.status === 'done' ? esc(words(v.subcategory)) : ''}</div>
  </div>`;
}

function renderVideos() {
  if (state.page !== 'library') return;
  const box = $('#videos');
  const empty = $('#empty');
  $$('.seg button').forEach((b) => b.classList.toggle('on', b.dataset.view === state.view));
  $('.seg').hidden = false;
  $('#sort').hidden = false;

  renderPager();
  renderSimilar();

  if (!state.videos.length) {
    box.innerHTML = '';
    box.className = '';
    renderSelection();
    empty.hidden = !$('#similar').hidden;
    if (empty.hidden) { peekAgain(); return; }
    const total = state.summary ? state.summary.counts.total : 0;
    const mine = myCategory();
    empty.innerHTML = state.category === FAVOURITES && !state.q && !state.folder && !state.picking
      ? `${icon('heart', 'ic big')}<h2>No favourites yet</h2><p>Press the heart on any video you like. In Reel Generator, choose Favourites under Footage to build reels from them.</p>`
      : mine && !mine.count && !state.q && !state.picking
      ? `${icon('mark', 'ic big')}<h2>No footage in “${esc(mine.name)}” yet</h2><p>Choose videos from your library to put in it.</p>
         <button class="btn primary" data-fill-mine>${icon('plus')}Add footage</button>`
      : total && state.similar.loading
      ? `${icon('search', 'ic big')}<h2>No exact match</h2><p>Looking for footage that means the same…</p>`
      : total
      ? `${icon('search', 'ic big')}<h2>No videos match</h2><p>Try a different search, category or folder, or clear the filters.</p>
         <button class="btn" data-clear="all">Clear filters</button>`
      : `${icon('film', 'ic big')}<h2>Let's tag your first videos</h2>
         <p>Pick a folder or drop some videos. A vision model on this Mac watches each one and writes its category, description and tags.</p>
         <ol class="steps3"><li><b>1</b>Add videos</li><li><b>2</b>The model watches them</li><li><b>3</b>Search &amp; copy tags</li></ol>
         <button class="btn primary" data-open-add>${icon('plus')}Add videos</button>`;
    return;
  }
  empty.hidden = true;
  if (state.view === 'list') {
    box.className = 'list';
    box.innerHTML = `<div class="row head">${tickHTML(false, 'data-check-page', 'Select all on this page')}<span></span><span>Video</span><span>Category</span><span class="c-tags">Tags</span><span class="c-dur">Length</span><span>Topic</span></div>`
      + state.videos.map(rowHTML).join('');
  } else {
    box.className = 'grid';
    box.innerHTML = state.videos.map(cardHTML).join('');
  }
  renderSelection();
  peekAgain();
}

/* ---------- hover preview: the video under the pointer plays, without sound, in place of its picture ---------- */
const PEEK_DELAY = 180; // ms, so sweeping across the grid doesn't open every file
const peek = { id: null, video: null, timer: 0 };
const PEEKABLE = ['#videos', '#similar'].map((b) => `${b} .card[data-id], ${b} .row[data-id]`).join(', ');
const peekable = (id) => $$(PEEKABLE).find((el) => el.dataset.id === id);

function peekStop() {
  clearTimeout(peek.timer);
  if (peek.video) { // let go of the file, not only of the element
    peek.video.remove();
    peek.video.removeAttribute('src');
    peek.video.load();
  }
  peek.id = peek.video = null;
}

// In the grid it covers the card's picture; in the list, where pictures are tiny, it floats
// beside the row, clear of its title and heart.
function peekPlace(item, video) {
  if (item.classList.contains('card')) {
    item.querySelector('.thumb').append(video);
    return;
  }
  const row = item.getBoundingClientRect();
  video.classList.add('floating');
  document.body.append(video);
  const left = row.left - video.offsetWidth - 10;
  video.style.left = `${left >= 8 ? left : item.querySelector('.heart').getBoundingClientRect().right + 10}px`;
  video.style.top = `${Math.max(8, Math.min(row.top - 60, window.innerHeight - video.offsetHeight - 8))}px`;
}

function peekStart(item) {
  const video = document.createElement('video');
  Object.assign(video, { className: 'peek', muted: true, loop: true, playsInline: true, autoplay: true });
  video.addEventListener('playing', () => video.classList.add('on'), { once: true }); // the picture stays until then
  video.addEventListener('error', () => { if (peek.video === video) video.remove(); });
  video.src = `/api/videos/${item.dataset.id}/stream`;
  peek.video = video;
  peekPlace(item, video);
}

// The grid is drawn again while videos are being analyzed: keep the preview going where it was
function peekAgain() {
  if (!peek.id) return;
  const item = peekable(peek.id);
  if (!item) peekStop();
  else if (peek.video && !peek.video.error) {
    peekPlace(item, peek.video);
    peek.video.play().catch(() => {});
  }
}

document.addEventListener('pointerover', (e) => {
  if (e.pointerType === 'touch') return;
  const item = e.target.closest(PEEKABLE);
  const id = item ? item.dataset.id : null;
  if (id === peek.id) return;
  peekStop();
  if (!id) return;
  peek.id = id;
  peek.timer = setTimeout(() => {
    const now = peekable(id); // it may have been drawn again
    if (now) peekStart(now);
  }, PEEK_DELAY);
});
document.documentElement.addEventListener('pointerleave', peekStop);
document.addEventListener('scroll', () => { if (peek.video?.classList.contains('floating')) peekStop(); }, { capture: true, passive: true });
document.addEventListener('click', (e) => { // opening the video: it plays there
  if (peek.id && !e.target.closest('button') && e.target.closest(PEEKABLE)) peekStop();
});

/* ---------- folders page ---------- */
async function loadFolders() {
  await loadFolderStats();
  renderFolders();
  renderHeader();
}

function renderFolders() {
  const box = $('#videos');
  $('#empty').hidden = true;
  $('#similar').hidden = true;
  $('#pager').hidden = true;
  if (state.picking) renderSelection(); else clearSelection();
  $('.seg').hidden = true;
  $('#sort').hidden = true;
  const q = state.q.toLowerCase();
  const list = state.folders.filter((f) => !q || f.folder.toLowerCase().includes(q));
  box.className = 'folders';
  if (!list.length) {
    box.innerHTML = `<div class="br-empty">${state.folders.length ? 'No folders match your search.' : 'No folders yet. Add some videos first.'}</div>`;
    return;
  }
  box.innerHTML = `<div class="frow head"><span>Folder</span><span>Progress</span><span class="c-n">Videos</span><span class="c-n">Waiting</span><span class="c-n">Failed</span><span></span></div>`
    + list.map((f) => {
      const pct = f.total ? Math.round((f.done / f.total) * 100) : 0;
      const todo = f.pending + f.failed;
      let action;
      if (f.active) action = `<span class="pill analyzing">${icon('spark')}In progress</span>`;
      else if (todo) action = `<button class="btn small" data-analyze-folder="${esc(f.folder)}" data-n="${todo}">${icon('spark')}Analyze ${num(todo)}</button>`;
      else action = `<span class="pill">${icon('check')}All done</span>`;
      const parent = f.folder.split('/').slice(0, -1).join('/');
      return `<div class="frow">
        <div class="fname"><button data-open-folder="${esc(f.folder)}" title="${esc(f.folder)}">${esc(baseName(f.folder))}</button><small>${esc(parent)}</small></div>
        <div class="fprog"><div class="bar"><span style="width:${pct}%"></span></div>${num(f.done)} of ${num(f.total)} analyzed${f.discarded ? ` · ${num(f.discarded)} discarded` : ''}</div>
        <div class="num c-n">${num(f.total)}</div>
        <div class="num c-n">${num(f.pending + f.active)}</div>
        <div class="num c-n ${f.failed ? 'bad' : ''}">${num(f.failed)}</div>
        ${action}
      </div>`;
    }).join('');
}

/* =========================================================
   Downloads: videos saved with Download Any Content
   ========================================================= */
const PLATFORM_NAMES = { facebook: 'Facebook', instagram: 'Instagram', tiktok: 'TikTok', youtube: 'YouTube', pinterest: 'Pinterest' };
const pfName = (p) => PLATFORM_NAMES[p] || human(p);
const pfIcon = (p, cls = 'ic') => icon(PLATFORM_NAMES[p] ? `pf-${p}` : 'download', cls);
const compact = (n) => new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 }).format(n || 0);
const fmtDay = (t) => (t ? new Date(t * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) : '');
// A post's caption as a title: its first line, without the run of hashtags at the end.
const postTitle = (t) => String(t || '').split('\n')[0].replace(/(\s*#[^\s#]+)+\s*$/u, '').trim() || String(t || '').split('\n')[0];

function pfBadge(o) {
  if (!o) return '';
  const who = o.username ? ` · @${o.username}` : '';
  return `<span class="pf-badge" data-pf="${esc(o.platform)}" title="Downloaded from ${esc(pfName(o.platform) + who)}">${pfIcon(o.platform)}</span>`;
}

// Where one downloaded video is in the library
const DL_STATE = {
  new: { label: 'Not added', icon: 'plus', cls: 'new' },
  waiting: { label: 'Not analyzed', icon: 'clock', cls: 'pending' },
  queued: { label: 'In line', icon: 'clock', cls: 'queued' },
  working: { label: 'Analyzing', icon: 'spark', cls: 'analyzing' },
  done: { label: 'Analyzed', icon: 'check', cls: 'done' },
  failed: { label: 'Failed', icon: 'alert', cls: 'failed' },
  copy: { label: 'In library', icon: 'copies', cls: 'discarded' },
  scholar: { label: 'In Scholars', icon: 'check', cls: 'discarded' },
};
const DL_FILTERS = [['all', 'All'], ['new', 'Not added'], ['todo', 'Not analyzed'], ['done', 'Analyzed']];
const dlTodo = (s) => s.new + s.waiting + s.failed; // what "Add & analyze" would queue

function setDlCount(n) {
  state.dl.newCount = n;
  const em = $('#dl-count');
  em.hidden = !n;
  em.textContent = `${num(n)} new`;
}
async function refreshDlCount() {
  try { setDlCount((await api('/api/from-downloads/count')).new); } catch { /* the downloads database may not exist yet */ }
}

function showDownloads(batchId = null) {
  state.page = 'downloads';
  state.dl.open = batchId;
  state.dl.list = null;
  state.dl.filter = 'all';
  state.dl.picked.clear();
  state.q = '';
  $('#search').value = '';
  updateNav();
  window.scrollTo(0, 0);
  renderDownloads(); // skeleton while loading
  loadDownloads();
}

async function loadDownloads() {
  try {
    if (state.dl.open) {
      const [list] = await Promise.all([api(`/api/from-downloads/${state.dl.open}`), loadBucket()]);
      state.dl.list = list;
    } else {
      const r = await api('/api/from-downloads');
      state.dl.lists = r.lists;
      state.dl.totals = r.totals;
      setDlCount(r.totals.new);
    }
  } catch (e) {
    if (state.dl.open) { // the list was removed in Download Any Content
      state.dl.open = null;
      state.dl.list = null;
      await loadDownloads();
      return;
    }
    toast(e.message);
  }
  if (state.page !== 'downloads') return;
  renderDownloads();
  renderHeader();
}

function renderDlHeader() {
  $('#mine-actions').hidden = true;
  $('#pick-banner').hidden = true;
  const pending = $('#analyze-pending');
  $('#retry-failed').hidden = true;
  $('#export-menu').hidden = true;
  $('#filters').innerHTML = state.q
    ? `<span class="filter-chip">${esc(`Search: “${state.q}”`)}<button data-clear="q" aria-label="Remove filter">${icon('x')}</button></span>` : '';
  pending.dataset.scope = 'downloads';
  const L = state.dl.list;
  if (state.dl.open) {
    const posts = L ? L.posts : [];
    const count = (k) => posts.filter((p) => p.state === k).length;
    const todo = count('new') + count('waiting') + count('failed');
    $('#view-title').textContent = L ? L.name : 'Download list';
    $('#view-sub').textContent = L ? `${pfName(L.platform)} · ${plural(posts.length, 'video')} · ${num(count('done'))} analyzed` : '';
    pending.hidden = !todo || (L && !L.folder_found);
    pending.dataset.n = todo;
    $('span', pending).textContent = count('new') ? `Add & analyze ${plural(todo, 'video')}` : `Analyze ${plural(todo, 'video')}`;
    return;
  }
  const t = state.dl.totals;
  const lists = state.dl.lists || [];
  const todo = lists.filter((x) => x.folder_found).reduce((n, x) => n + dlTodo(x), 0);
  $('#view-title').textContent = 'Downloads';
  $('#view-sub').textContent = t && t.videos
    ? `${plural(t.videos, 'video')} in ${plural(t.lists, 'list')} · ${t.new ? `${num(t.new)} not in the library yet` : 'all in the library'}`
    : '';
  pending.hidden = !todo;
  pending.dataset.n = todo;
  $('span', pending).textContent = t && t.new ? `Add & analyze all ${num(todo)}` : `Analyze ${plural(todo, 'video')}`;
}

function renderDownloads() {
  const box = $('#videos');
  $('#empty').hidden = true;
  $('#similar').hidden = true;
  $('#pager').hidden = true;
  if (state.picking) renderSelection(); else clearSelection();
  $('.seg').hidden = true;
  $('#sort').hidden = true;
  box.className = 'dl-page';
  if (state.dl.open) renderDlList(box);
  else renderDlOverview(box);
}

function dlBar(s) {
  const seg = (k, cls) => (s[k] ? `<span class="${cls}" style="flex:${s[k]}"></span>` : '');
  const label = `${num(s.done)} of ${num(s.videos)} analyzed`;
  return `<div class="dl-bar" role="img" aria-label="${label}">${seg('done', 's-done')}${seg('copy', 's-done')}${seg('scholar', 's-done')}${seg('working', 's-work')}${seg('queued', 's-queue')}${seg('failed', 's-fail')}${seg('waiting', 's-wait')}${seg('new', 's-new')}</div>`;
}

function dlSummary(s) {
  const bits = [];
  if (s.done) bits.push(`<b>${num(s.done)}</b> analyzed`);
  if (s.working) bits.push(`<b>${num(s.working)}</b> analyzing`);
  if (s.queued) bits.push(`<b>${num(s.queued)}</b> in line`);
  if (s.waiting) bits.push(`<b>${num(s.waiting)}</b> not analyzed`);
  if (s.failed) bits.push(`<b class="bad">${num(s.failed)}</b> failed`);
  if (s.copy) bits.push(`<b>${num(s.copy)}</b> already in the library`);
  if (s.scholar) bits.push(`<b>${num(s.scholar)}</b> in Scholars`);
  if (s.new) bits.push(`<b>${num(s.new)}</b> not added`);
  return bits.join(' · ');
}

function dlAction(s) {
  const todo = dlTodo(s);
  if (!s.folder_found) return `<span class="pill failed">${icon('alert')}Folder not found</span>`;
  if (todo) {
    return `<button class="btn small primary" data-dl-add="${s.batch_id}" data-n="${todo}">${icon('spark')}${s.new ? 'Add &amp; analyze' : 'Analyze'} ${num(todo)}</button>`;
  }
  if (s.working) return `<span class="pill analyzing">${icon('spark')}Analyzing…</span>`;
  if (s.queued) return `<span class="pill queued">${icon('clock')}In line</span>`;
  return `<span class="pill done">${icon('check')}All analyzed</span>`;
}

function coversHTML(ids, platform) {
  const imgs = ids.slice(0, 4).map((id) => `<img loading="lazy" alt="" src="/api/download/files/${id}" onerror="this.remove()">`).join('');
  return imgs || `<span class="dl-nocover">${pfIcon(platform, 'ic big')}</span>`;
}

function dlCardHTML(s) {
  const inLib = s.videos - s.new;
  const sub = [plural(s.videos, 'video'), s.images ? `${plural(s.images, 'image')} (not analyzed)` : '', fmtDay(s.created_at)].filter(Boolean).join(' · ');
  return `<article class="dl-card" data-pf="${esc(s.platform)}" data-dl-open="${s.batch_id}" tabindex="0" role="button" aria-label="Open ${esc(s.name)}">
    <div class="dl-covers n${Math.min(s.covers.length, 4)}">${coversHTML(s.covers, s.platform)}
      <span class="pf-chip">${pfIcon(s.platform)}${esc(pfName(s.platform))}</span>
      ${s.new ? `<span class="dl-new">${num(s.new)} new</span>` : ''}
    </div>
    <div class="dl-body">
      <h3 title="${esc(s.folder)}">${esc(s.name)}</h3>
      <p class="dl-sub">${esc(sub)}</p>
      ${dlBar(s)}
      <p class="dl-sum">${dlSummary(s)}</p>
      ${s.downloading ? `<p class="dl-note">${icon('download')}Still downloading ${num(s.downloading)}…</p>` : ''}
      ${s.folder_found ? '' : `<p class="dl-note bad">${icon('alert')}Its folder isn't there. Is the drive connected?</p>`}
      <div class="dl-actions">${dlAction(s)}${inLib && s.folder_found ? `<button class="btn small" data-open-folder="${esc(s.folder)}">Show in library</button>` : ''}</div>
    </div>
  </article>`;
}

function renderDlOverview(box) {
  const lists = state.dl.lists;
  if (!lists) {
    box.innerHTML = `<div class="dl-grid">${'<div class="dl-card skel"><div class="dl-covers"></div><div class="dl-body"><i></i><i></i><i></i></div></div>'.repeat(3)}</div>`;
    return;
  }
  if (!lists.length) {
    box.innerHTML = `<div class="empty">${icon('download', 'ic big')}<h2>No downloaded videos yet</h2>
      <p>Save reels, TikToks, Shorts and pins with Download Any Content. They show up here, ready to analyze.</p>
      <a class="btn primary" href="/download">${icon('download')}Open Download Any Content</a></div>`;
    return;
  }
  const q = state.q.toLowerCase();
  const shown = lists.filter((s) => !q || `${s.name} ${s.source_name} ${pfName(s.platform)} ${s.folder}`.toLowerCase().includes(q));
  box.innerHTML = `<div class="dl-intro">${icon('download')}<p>Videos you saved with <b>Download Any Content</b>, one card per download.
      Add them to the library to analyze them. They stay where they were saved.</p>
      <a class="btn small" href="/download">Open Download Any Content</a></div>`
    + (shown.length ? `<div class="dl-grid">${shown.map(dlCardHTML).join('')}</div>` : '<div class="br-empty">No downloads match your search.</div>');
}

function dlMatches(p, f) {
  if (f === 'new') return p.state === 'new';
  if (f === 'todo') return ['waiting', 'queued', 'working', 'failed'].includes(p.state);
  if (f === 'done') return p.state === 'done' || p.state === 'copy';
  return true;
}
const dlPickable = (p) => p.found && ['new', 'waiting', 'failed'].includes(p.state);

function dlStateText(p) {
  if (p.state === 'new') return p.found ? 'Not in the library yet' : 'File not found';
  if (p.state === 'waiting') return 'In the library, not analyzed';
  if (p.state === 'queued') return 'Waiting in line to be analyzed';
  if (p.state === 'working') return 'Analyzing…';
  if (p.state === 'failed') return 'Analysis failed';
  if (p.state === 'copy') return 'A copy of it is in the library';
  if (p.state === 'scholar') return 'In Scholars, kept apart from your footage';
  return '';
}

function dlPostHTML(p) {
  const st = DL_STATE[p.state] || DL_STATE.new;
  const on = state.dl.picked.has(p.file_id);
  const title = p.title ? postTitle(p.title) : p.file_name;
  const who = [p.username ? `@${p.username}` : p.author_name, p.view_count != null ? `${compact(p.view_count)} views` : '', fmtDay(p.published_at)]
    .filter(Boolean).join(' · ');
  const info = p.state === 'done' && p.category
    ? `<div class="cat-line">${catDot(p.category)}<span><b>${esc(words(p.category))}</b>${p.subcategory ? ` · ${esc(words(p.subcategory))}` : ''}</span></div>`
    : `<div class="tags-line">${esc(dlStateText(p))}</div>`;
  const opens = p.video_id ? 'Open its analysis' : dlPickable(p) ? 'Select it' : '';
  return `<article class="card dl-post${on ? ' selected' : ''}${p.found ? '' : ' gone'}" tabindex="0" role="button" data-dl-post="${p.file_id}"
      aria-label="${esc(title)}${opens ? `. ${opens}` : ''}">
    <div class="thumb ${p.state === 'working' ? 'working' : ''}${p.cover ? '' : ' noimg'}">
      ${p.cover ? `<img loading="lazy" alt="" src="/api/download/files/${p.cover}" onerror="this.parentElement.classList.add('noimg')">` : ''}
      ${dlPickable(p) ? tickHTML(on, `data-dl-tick="${p.file_id}"`, 'Select video') : ''}
      <span class="pill ${st.cls}">${icon(st.icon)}${st.label}</span>
      ${p.found ? `<button class="dl-play" data-dl-play="${p.file_id}" title="Play" aria-label="Play ${esc(title)}">${icon('play')}</button>
      ${bucketBtn(p)}` : ''}
      ${p.duration_ms ? `<span class="dur">${fmtDur(p.duration_ms / 1000)}</span>` : ''}
    </div>
    <div class="body"><h3 title="${esc(p.title || p.file_name)}">${esc(title)}</h3><div class="tags-line">${esc(who)}</div>${info}</div>
  </article>`;
}

/* ---------- the bucket: videos set aside to make reels of later (Reel Generator → Select in bulk → Bucket) ---------- */
const BUCKET_API = '/api/reel-generator/bucket';

async function loadBucket() {
  try {
    const r = await api(BUCKET_API);
    state.dl.bucket = new Set(r.items.map((b) => b.path));
  } catch { /* Reel Generator not there: no bucket */ }
}

function bucketBtn(p, big = false) {
  const on = state.dl.bucket.has(p.path);
  const label = on ? 'In the bucket. Click to take it out' : 'Add to the bucket, to make a reel of it later';
  return big
    ? `<button class="btn ${on ? 'in-bucket' : 'primary'}" data-dl-bucket="${p.file_id}" aria-pressed="${on}">${icon(on ? 'check' : 'bucket')}${on ? 'In the bucket' : 'Add to bucket'}</button>`
    : `<button class="dl-bucket${on ? ' on' : ''}" data-dl-bucket="${p.file_id}" aria-pressed="${on}" title="${label}" aria-label="${label}">${icon(on ? 'check' : 'bucket')}</button>`;
}

function bucketItem(p) {
  return {
    path: p.path, title: p.title ? postTitle(p.title).slice(0, 300) : null, download_file_id: p.file_id, cover_file_id: p.cover || null,
    platform: state.dl.list?.platform || null, username: p.username || null,
    duration: p.duration_ms ? p.duration_ms / 1000 : null, size_bytes: p.size_bytes || null,
  };
}

async function toggleBucket(posts, add) {
  if (!posts.length) return;
  try {
    const r = add
      ? await postJSON(BUCKET_API, { items: posts.map(bucketItem) })
      : await postJSON(`${BUCKET_API}/remove`, { paths: posts.map((p) => p.path) });
    state.dl.bucket = new Set(r.paths);
    const what = posts.length === 1 ? 'it' : plural(posts.length, 'video');
    toast(add ? `Added ${what} to the bucket (${num(r.count)} in it). Make reels of them in Reel Generator → Select in bulk → Bucket.`
      : `Took ${what} out of the bucket (${num(r.count)} left)`);
  } catch (e) {
    toast(e.message);
    return;
  }
  if (state.page === 'downloads') { renderDownloads(); renderDlHeader(); }
  if ($('#play-dialog').open) renderPlayer();
}

/* ---------- the player: watch a downloaded video and read its post ---------- */
function playable() {
  const L = state.dl.list;
  return L ? L.posts.filter((p) => p.found) : [];
}

function openPlayer(fileId) {
  state.dl.playing = fileId;
  renderPlayer();
  const d = $('#play-dialog');
  if (!d.open) d.showModal();
}

function renderPlayer() {
  const list = playable();
  const i = list.findIndex((p) => p.file_id === state.dl.playing);
  const p = list[i];
  const box = $('#play-body');
  if (!p) { $('#play-dialog').close(); return; }
  const old = $('video', box);
  const same = old && Number(old.dataset.id) === p.file_id;
  const title = p.title ? postTitle(p.title) : p.file_name;
  const who = [p.username ? `@${p.username}` : p.author_name, fmtDay(p.published_at)].filter(Boolean).join(' · ');
  const stat = (ic, n, label) => (n != null ? `<span title="${label}">${icon(ic)}<b>${compact(n)}</b><small>${label}</small></span>` : '');
  const info = `
    <div class="play-top">
      <span class="muted small">${num(i + 1)} of ${num(list.length)}</span>
      <span class="spacer"></span>
      <button class="icon-btn" data-play-step="-1" ${i > 0 ? '' : 'disabled'} title="Previous (←)" aria-label="Previous video">${icon('left')}</button>
      <button class="icon-btn" data-play-step="1" ${i < list.length - 1 ? '' : 'disabled'} title="Next (→)" aria-label="Next video">${icon('right')}</button>
      <button class="icon-btn" data-play-close title="Close (Esc)" aria-label="Close">${icon('x')}</button>
    </div>
    <h2 id="play-title">${esc(title)}</h2>
    ${who ? `<p class="muted small">${esc(who)}</p>` : ''}
    <div class="origin-stats">${stat('eye', p.view_count, 'views')}${stat('heart', p.like_count, 'likes')}${stat('chat', p.comment_count, 'comments')}</div>
    ${p.description ? `<p class="play-text">${esc(p.description)}</p>` : ''}
    <p class="play-state">${p.state === 'done' && p.category ? `${catDot(p.category)}<span><b>${esc(words(p.category))}</b>${p.subcategory ? ` · ${esc(words(p.subcategory))}` : ''}</span>` : esc(dlStateText(p))}</p>
    <div class="play-actions">
      ${bucketBtn(p, true)}
      ${p.video_id ? `<button class="btn" data-play-open="${p.video_id}">Open its analysis</button>` : ''}
    </div>
    <p class="muted small play-hint">Videos in the bucket show up in Reel Generator → Select in bulk → Bucket, ready to make into reels.</p>`;
  if (same) {
    $('.play-info', box).innerHTML = info;
    return;
  }
  box.innerHTML = `<div class="play-video"><video data-id="${p.file_id}" src="/api/from-downloads/play/${p.file_id}" controls autoplay playsinline
      ${p.cover ? `poster="/api/download/files/${p.cover}"` : ''}></video></div>
    <div class="play-info">${info}</div>`;
}

function stepPlayer(d) {
  const list = playable();
  const i = list.findIndex((p) => p.file_id === state.dl.playing);
  const next = list[i + d];
  if (next) { state.dl.playing = next.file_id; renderPlayer(); }
}

function onPlayerClick(e) {
  const t = e.target;
  if (t === $('#play-dialog')) { $('#play-dialog').close(); return; }
  const s = t.closest('[data-play-step]');
  if (s) { stepPlayer(Number(s.dataset.playStep)); return; }
  if (t.closest('[data-play-close]')) { $('#play-dialog').close(); return; }
  const b = t.closest('[data-dl-bucket]');
  if (b) {
    const p = state.dl.list.posts.find((x) => x.file_id === Number(b.dataset.dlBucket));
    if (p) toggleBucket([p], !state.dl.bucket.has(p.path));
    return;
  }
  const o = t.closest('[data-play-open]');
  if (o) { $('#play-dialog').close(); openDetail(Number(o.dataset.playOpen)); }
}

function bucketLink() {
  const n = state.dl.bucket.size;
  return `<a class="btn small dl-bucket-link${n ? ' has' : ''}" href="/reel-generator#bucket" title="Make reels of the videos in the bucket">
    ${icon('bucket')}Bucket${n ? ` <em>${num(n)}</em>` : ''}</a>`;
}

function renderDlList(box) {
  const L = state.dl.list;
  if (!L) {
    box.innerHTML = `<div class="grid">${'<div class="card skel"><div class="thumb"></div><div class="body"><i></i><i></i></div></div>'.repeat(6)}</div>`;
    return;
  }
  const posts = L.posts;
  const counts = Object.fromEntries(DL_FILTERS.map(([k]) => [k, posts.filter((p) => dlMatches(p, k)).length]));
  if (state.dl.filter !== 'all' && !counts[state.dl.filter]) state.dl.filter = 'all';
  const q = state.q.toLowerCase();
  const shown = posts.filter((p) => dlMatches(p, state.dl.filter)
    && (!q || `${p.title || ''} ${p.username || ''} ${p.author_name || ''} ${p.file_name}`.toLowerCase().includes(q)));
  // forget picks that can't be added any more (added meanwhile, or filtered out of sight is fine)
  const pickable = new Set(posts.filter(dlPickable).map((p) => p.file_id));
  [...state.dl.picked].forEach((id) => { if (!pickable.has(id)) state.dl.picked.delete(id); });
  const n = state.dl.picked.size;

  box.innerHTML = `
    <div class="dl-head" data-pf="${esc(L.platform)}">
      <button class="btn small" data-dl-back>${icon('left')}All downloads</button>
      <span class="dl-path" title="${esc(L.folder)}">${icon('folder')}<span><bdi>${esc(L.folder)}</bdi></span></span>
      <span class="spacer"></span>
      ${bucketLink()}
      <div class="seg dl-filter" role="group" aria-label="Show">${DL_FILTERS.map(([k, label]) =>
    `<button data-dl-filter="${k}" class="${state.dl.filter === k ? 'on' : ''}" ${counts[k] || k === 'all' ? '' : 'disabled'}>${label}<em>${num(counts[k])}</em></button>`).join('')}</div>
    </div>
    ${L.folder_found ? '' : `<div class="notice warn"><b>The folder isn't there</b>Connect the drive these videos were saved to, then try again.</div>`}
    ${shown.length ? `<div class="grid dl-posts${n ? ' selecting' : ''}">${shown.map(dlPostHTML).join('')}</div>` : '<div class="br-empty">No videos match.</div>'}
    <div class="bulkbar dl-pickbar" ${n ? '' : 'hidden'} role="region" aria-label="Selected videos">
      <button class="bulk-x" data-dl-clear title="Clear selection (Esc)" aria-label="Clear selection">${icon('x')}</button>
      <b aria-live="polite">${num(n)} selected</b>
      ${n < pickable.size ? `<button class="btn small" data-dl-pickall>Select all ${num(pickable.size)}</button>` : ''}
      <button class="btn small" data-dl-bucketsel>${icon('bucket')}Add to bucket</button>
      <button class="btn small" data-dl-addsel="0">Add only</button>
      <button class="btn small primary" data-dl-addsel="1">${icon('spark')}Add &amp; analyze</button>
    </div>`;
  document.body.classList.toggle('has-bulk', n > 0);
}

async function addFromDownloads({ batchIds = [], fileIds = [], analyze = true, n = 0 }) {
  if (analyze && !(await confirmRun(n))) return null;
  try {
    const r = await postJSON('/api/from-downloads/add', { batch_ids: batchIds, file_ids: fileIds, analyze });
    toast(addedMessage(r, analyze));
    state.dl.picked.clear();
    await pollOnce();
    refreshDlCount();
    if (state.page === 'downloads') await loadDownloads();
    return r;
  } catch (e) {
    toast(e.message);
    return null;
  }
}

function addedMessage(r, analyze) {
  const bits = [];
  if (r.added) bits.push(`Added ${plural(r.added, 'video')}`);
  const requeued = analyze ? r.queued - r.added : 0;
  if (requeued > 0) bits.push(`queued ${plural(requeued, 'video')} that ${requeued === 1 ? 'was' : 'were'} already in the library`);
  if (r.already) bits.push(`${num(r.already)} already in the library`);
  if (r.copies) bits.push(`${num(r.copies)} already there as copies`);
  if (r.missing) bits.push(`${num(r.missing)} files not found`);
  if (!bits.length) return 'Nothing new to add';
  const paused = state.summary && state.summary.paused;
  return `${bits.join(', ')}${r.queued ? (paused ? '. They will be analyzed when you press Resume' : '. Analyzing now') : ''}`;
}

function onDownloadsClick(e) {
  const t = e.target;
  const back = t.closest('[data-dl-back]');
  if (back) { showDownloads(); return; }
  const add1 = t.closest('[data-dl-add]');
  if (add1) { addFromDownloads({ batchIds: [Number(add1.dataset.dlAdd)], n: Number(add1.dataset.n) }); return; }
  const f = t.closest('[data-dl-filter]');
  if (f) { state.dl.filter = f.dataset.dlFilter; renderDownloads(); return; }
  if (t.closest('[data-dl-clear]')) { state.dl.picked.clear(); renderDownloads(); return; }
  if (t.closest('[data-dl-pickall]')) {
    state.dl.list.posts.filter(dlPickable).forEach((p) => state.dl.picked.add(p.file_id));
    renderDownloads();
    return;
  }
  const play = t.closest('[data-dl-play]');
  if (play) { openPlayer(Number(play.dataset.dlPlay)); return; }
  const bk = t.closest('[data-dl-bucket]');
  if (bk) {
    const p = state.dl.list.posts.find((x) => x.file_id === Number(bk.dataset.dlBucket));
    if (p) toggleBucket([p], !state.dl.bucket.has(p.path));
    return;
  }
  if (t.closest('[data-dl-bucketsel]')) {
    const posts = state.dl.list.posts.filter((p) => state.dl.picked.has(p.file_id));
    state.dl.picked.clear();
    toggleBucket(posts, true);
    return;
  }
  const sel = t.closest('[data-dl-addsel]');
  if (sel) {
    const ids = [...state.dl.picked];
    addFromDownloads({ fileIds: ids, analyze: sel.dataset.dlAddsel === '1', n: ids.length });
    return;
  }
  if (t.closest('a, button:not(.tick)')) return; // other buttons (Show in library…) are handled elsewhere
  const card = t.closest('[data-dl-open]');
  if (card) { showDownloads(Number(card.dataset.dlOpen)); return; }
  const tick = t.closest('[data-dl-tick]');
  const post = t.closest('[data-dl-post]');
  if (!post) return;
  const p = state.dl.list.posts.find((x) => x.file_id === Number(post.dataset.dlPost));
  if (!p) return;
  // a tick, or any click while picking, picks; otherwise a video in the library opens its analysis
  if (dlPickable(p) && (tick || state.dl.picked.size || e.metaKey || e.shiftKey || !p.video_id)) {
    if (state.dl.picked.has(p.file_id)) state.dl.picked.delete(p.file_id); else state.dl.picked.add(p.file_id);
    renderDownloads();
    const again = $(`[data-dl-post="${p.file_id}"]`);
    if (again) again.focus({ preventScroll: true });
    return;
  }
  if (p.video_id) openDetail(p.video_id);
  else if (!p.found) toast('This file is not where it was saved. Is the drive connected?');
}

/* The "Original post" part of a video's details, for videos that were downloaded. */
function originHTML(v) {
  const o = v.origin;
  if (!o) return '';
  const a = o.author || {};
  const c = o.counts || {};
  const stat = (ic, n, label) => (n != null ? `<span title="${label}">${icon(ic)}<b>${compact(n)}</b><small>${label}</small></span>` : '');
  const name = a.name || (a.username ? `@${a.username}` : pfName(o.platform));
  const line = [a.username && a.name ? `@${a.username}` : '', a.followers != null ? `${compact(a.followers)} followers` : '', fmtDay(o.published_at)]
    .filter(Boolean).join(' · ');
  const text = o.description || o.title || '';
  return `<section class="section origin" data-pf="${esc(o.platform)}">
    <div class="section-head"><h4>Original post</h4>
      ${o.url ? `<a class="btn small" href="${esc(o.url)}" target="_blank" rel="noopener noreferrer">${icon('link')}Open on ${esc(pfName(o.platform))}</a>` : ''}</div>
    <div class="origin-card">
      <div class="origin-top"><span class="pf-dot">${pfIcon(o.platform)}</span>
        <div class="origin-who"><b>${esc(name)}${a.verified ? icon('verified', 'ic ver') : ''}</b><small>${esc(line)}</small></div></div>
      ${text ? `<p class="origin-text">${esc(text)}</p>` : ''}
      <div class="origin-stats">${stat('eye', c.view, 'views')}${stat('heart', c.like, 'likes')}${stat('chat', c.comment, 'comments')}${stat('share', c.share, 'shares')}</div>
      ${o.music ? `<p class="origin-music">${icon('music')}<span>${esc(o.music)}</span></p>` : ''}
      ${o.hashtags && o.hashtags.length ? `<div class="chips">${o.hashtags.slice(0, 14).map((t) => `<span class="chip">#${esc(t)}</span>`).join('')}</div>` : ''}
      ${o.batch ? `<p class="meta">Saved in the download <a href="#" data-act="open-dl" data-batch="${o.batch.id}">${esc(o.batch.name)}</a></p>` : ''}
    </div>
  </section>`;
}

/* The "From downloads" tab of the Add videos dialog */
async function loadDlPick() {
  const box = $('#dl-pick');
  if (!add.dlLists) box.innerHTML = '<div class="br-empty">Loading…</div>';
  try {
    const r = await api('/api/from-downloads');
    const first = !add.dlLists;
    add.dlLists = r.lists;
    if (first) add.dlPick = new Set(r.lists.filter((x) => x.new && x.folder_found).map((x) => x.batch_id));
  } catch (e) {
    box.innerHTML = `<div class="br-empty">${esc(e.message)}</div>`;
    return;
  }
  renderDlPick();
  updateAddButton();
}

function renderDlPick() {
  const lists = add.dlLists || [];
  if (!lists.length) {
    $('#dl-pick').innerHTML = `<div class="br-empty">No downloaded videos yet. Save some with <a href="/download">Download Any Content</a> first.</div>`;
    return;
  }
  $('#dl-pick').innerHTML = lists.map((s) => {
    const todo = dlTodo(s);
    const off = !s.folder_found || !todo;
    const what = !s.folder_found ? 'Folder not found' : s.new ? `${num(s.new)} not added` : todo ? `${num(todo)} not analyzed` : 'All in the library';
    return `<label class="dl-pick-row${off ? ' off' : ''}" data-pf="${esc(s.platform)}">
      <input type="checkbox" data-batch="${s.batch_id}" ${add.dlPick.has(s.batch_id) && !off ? 'checked' : ''} ${off ? 'disabled' : ''}>
      <span class="pf-dot">${pfIcon(s.platform)}</span>
      <span class="t"><b>${esc(s.name)}</b><small>${esc(`${pfName(s.platform)} · ${plural(s.videos, 'video')} · ${what}`)}</small></span>
      <span class="mini-covers">${s.covers.slice(0, 3).map((id) => `<img loading="lazy" alt="" src="/api/download/files/${id}" onerror="this.remove()">`).join('')}</span>
    </label>`;
  }).join('');
}

function dlPickCounts() {
  const picked = (add.dlLists || []).filter((s) => add.dlPick.has(s.batch_id) && s.folder_found);
  return { lists: picked, fresh: picked.reduce((n, s) => n + s.new, 0), todo: picked.reduce((n, s) => n + dlTodo(s), 0) };
}

function updateDlPickButton(btn) {
  const { fresh, todo } = dlPickCounts();
  const analyze = $('#auto-analyze').checked;
  btn.disabled = analyze ? !todo : !fresh;
  if (analyze && todo) btn.textContent = `${fresh ? 'Add & analyze' : 'Analyze'} ${plural(todo, 'video')}`;
  else if (fresh) btn.textContent = `Add ${plural(fresh, 'video')}`;
  else btn.textContent = 'Add videos';
}

async function submitDownloads() {
  const { lists, todo, fresh } = dlPickCounts();
  if (!lists.length) return;
  const analyze = $('#auto-analyze').checked;
  const btn = $('#add-submit');
  btn.disabled = true;
  const r = await addFromDownloads({ batchIds: lists.map((s) => s.batch_id), analyze, n: analyze ? todo : fresh });
  btn.disabled = false;
  if (r) {
    $('#add-dialog').close();
    add.dlLists = null;
  }
}

/* ---------- navigation ---------- */
function showLibrary() {
  state.page = 'library';
  updateNav();
}
function setStatus(status) {
  showLibrary();
  state.status = status;
  state.reason = '';
  state.category = '';
  state.folder = '';
  updateNav();
  loadVideos('reset');
  if (status === 'discarded') loadTextCheck();
}
function setCategory(cat) {
  showLibrary();
  state.category = cat === state.category ? '' : cat;
  state.status = 'all';
  updateNav();
  loadVideos('reset');
}
function setFolder(folder) {
  showLibrary();
  state.folder = folder;
  state.status = 'all';
  state.category = '';
  state.q = '';
  $('#search').value = '';
  updateNav();
  loadVideos('reset');
}
function showFolders() {
  state.page = 'folders';
  state.q = '';
  $('#search').value = '';
  updateNav();
  loadFolders();
}
function setSearch(q) {
  state.q = q;
  $('#search').value = q;
  loadVideos('reset');
}

/* =========================================================
   Detail drawer
   ========================================================= */
const PLATFORMS = [
  { key: 'youtube', label: 'YouTube Shorts' },
  { key: 'instagram', label: 'Instagram' },
  { key: 'tiktok', label: 'TikTok' },
  { key: 'facebook', label: 'Facebook' },
];
const hashtags = (xs) => (xs || []).map((t) => `#${t}`).join(' ');

/* The exact text to paste on each platform. */
function platformText(caps, key) {
  const p = caps[key] || {};
  if (key === 'youtube') return [p.title, p.description, hashtags(p.hashtags)].filter(Boolean).join('\n\n');
  if (key === 'tiktok') return [p.caption, hashtags(p.hashtags)].filter(Boolean).join(' ');
  return [p.caption, hashtags(p.hashtags)].filter(Boolean).join('\n\n');
}

function captionsHTML(v) {
  if (v.status !== 'done') return '';
  const st = v.seo_status;
  if (st === 'queued' || st === 'writing') {
    return `<section class="section"><h4>Captions</h4>
      <div class="notice info"><b>${st === 'writing' ? 'Writing captions…' : 'Waiting to write captions'}</b>Takes about ${CAPTION_SECS} seconds.</div></section>`;
  }
  if (!v.captions) {
    const intro = st === 'failed'
      ? `<div class="notice bad"><b>Couldn't write captions</b>${esc(v.seo_error)}</div>`
      : '<p class="muted">Ready-to-post title, captions and hashtags for YouTube Shorts, Instagram, TikTok and Facebook.</p>';
    return `<section class="section"><h4>Captions</h4>${intro}
      <div class="btn-row" style="margin-top:10px"><button class="btn primary small" data-act="write-captions">${icon('spark')}Write captions</button></div></section>`;
  }
  const c = v.captions;
  const key = PLATFORMS.some((x) => x.key === state.capTab) ? state.capTab : 'instagram';
  const label = PLATFORMS.find((x) => x.key === key).label;
  const p = c[key] || {};
  const body = key === 'youtube'
    ? `<div class="cap-title">${esc(p.title)}</div><div class="cap-text">${esc(p.description)}</div>`
    : `<div class="cap-text">${esc(p.caption)}</div>`;
  return `<section class="section">
    <div class="section-head"><h4>Captions</h4><button class="btn small" data-act="rewrite-captions">${icon('redo')}Rewrite</button></div>
    <div class="cap-head">
      <div>
        <span class="cap-main" lang="${esc(c.title_language || 'en')}">${esc(c.title)}</span>
        ${c.title_source === 'speech'
          ? `<small class="cap-source">${icon('mic')}Title from what's said${c.title_language && c.title_language !== 'en' ? ` · ${esc(LANG[c.title_language] || c.title_language)}` : ''}</small>`
          : '<small class="cap-source">Title from what\'s seen</small>'}
      </div>
      <button class="btn small" data-act="copy-title">${icon('copy')}Copy title</button>
    </div>
    <div class="cap-tabs" role="tablist">${PLATFORMS.map((x) =>
      `<button role="tab" data-act="cap-tab" data-tab="${x.key}" class="${x.key === key ? 'on' : ''}">${x.label}</button>`).join('')}</div>
    <div class="cap-box">${body}<div class="cap-tags">${esc(hashtags(p.hashtags))}</div>
      <div class="btn-row"><button class="btn small primary" data-act="copy-platform">${icon('copy')}Copy for ${label}</button></div>
    </div>
  </section>`;
}

function fmtTime(s) {
  s = Math.floor(s || 0);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

/* Timestamps in the editor: "1:05.5" (minutes:seconds) or plain seconds. */
function fmtStamp(s) {
  s = Math.max(0, Number(s) || 0);
  const m = Math.floor(s / 60);
  const sec = s - m * 60;
  return `${m}:${sec.toFixed(1).padStart(4, '0')}`;
}
function parseStamp(text) {
  const t = String(text || '').trim();
  if (!t) return null;
  const m = t.match(/^(?:(\d+):)?(\d+(?:\.\d+)?)$/);
  if (!m) return NaN;
  return (Number(m[1] || 0) * 60) + Number(m[2]);
}

function segRowHTML(seg) {
  return `<div class="seg-row">
    <button class="icon-btn" data-act="seg-play" title="Play from here" aria-label="Play from here">${icon('play')}</button>
    <input class="seg-start" value="${fmtStamp(seg.start)}" aria-label="Start time" title="Start (minutes:seconds)">
    <input class="seg-end" value="${fmtStamp(seg.end ?? seg.start)}" aria-label="End time" title="End (minutes:seconds)">
    <textarea class="seg-text" rows="1" aria-label="Text">${esc(seg.text)}</textarea>
    <button class="icon-btn" data-act="seg-del" title="Delete line" aria-label="Delete line">${icon('x')}</button>
  </div>`;
}

function speechEditorHTML(v) {
  const segs = (v.speech && v.speech.segments && v.speech.segments.length)
    ? v.speech.segments
    : [{ start: 0, end: 0, text: v.transcript || '' }];
  return `<section class="section" id="speech-section">
    <div class="section-head"><h4>Edit what's said</h4></div>
    <p class="meta" style="margin:0 0 8px">Times are minutes:seconds (e.g. 1:05.5). ▶ plays the video from that line.</p>
    <div class="seg-head"><span></span><span>Start</span><span>End</span><span>Text</span><span></span></div>
    <div class="seg-edit" id="seg-edit" lang="${esc(v.audio_lang || '')}">${segs.map(segRowHTML).join('')}</div>
    <div class="seg-tools">
      <button class="btn small" data-act="seg-add">${icon('plus')}Add line</button>
      <span class="spacer"></span>
      <button class="btn small" data-act="edit-cancel">Cancel</button>
      <button class="btn small primary" data-act="edit-save">${icon('check')}Save transcript</button>
    </div>
  </section>`;
}

function speechHTML(v) {
  if (v.status !== 'done' && !v.audio_status) return '';
  if (state.editing === v.id) return speechEditorHTML(v);
  const sp = v.speech;
  const a = v.analysis || {};
  const busy = v.audio_job === 'queued' || v.audio_job === 'running';
  // No speech found (or no sound at all): nothing to transcribe again, so the button is disabled.
  const noSpeech = v.audio_status === 'no_speech' || v.audio_status === 'no_audio';
  const againTitle = noSpeech ? 'No speech was found in this video' : 'Transcribe the speech again';
  const again = `<button class="btn small" data-act="transcribe" title="${againTitle}" ${busy || noSpeech ? 'disabled' : ''}>${icon('redo')}Transcribe again</button>`;
  const edit = (label) => `<button class="btn small" data-act="edit-transcript" ${busy ? 'disabled' : ''}>${icon('copy')}${label}</button>`;
  const head = (buttons) => `<div class="section-head"><h4>What's said</h4><div class="btn-row">${buttons}</div></div>`;
  const working = busy
    ? `<div class="notice info" style="margin-bottom:10px"><b>${v.audio_job === 'running' ? 'Transcribing again…' : 'Waiting to transcribe again'}</b>The new transcript will replace this one.</div>`
    : '';

  if (v.audio_status === 'speech') {
    const lang = LANG[v.audio_lang] || (v.audio_lang || '').toUpperCase();
    const segs = (sp && sp.segments) || [];
    const lines = segs.length
      ? segs.map((x) => `<p><time>${fmtTime(x.start)}</time><span>${esc(x.text)}</span></p>`).join('')
      : `<p><time></time><span>${esc(v.transcript || '')}</span></p>`;
    const source = sp?.edited
      ? '<span class="edited-mark">edited by hand</span>'
      : `${sp?.max_seconds ? `first ${sp.max_seconds} s` : 'whole video'} · ${esc(sp?.model || 'whisper')} · automatic, may contain mistakes`;
    return `<section class="section" id="speech-section">
      ${head(`<button class="btn small" data-act="copy-transcript">${icon('copy')}Copy</button>${edit('Edit')}${again}`)}
      ${working}
      ${a.speech_summary ? `<p class="speech-summary">${esc(a.speech_summary)}</p>` : ''}
      <div class="transcript" lang="${esc(v.audio_lang || '')}">${lines}</div>
      <p class="meta" style="margin-top:6px">${esc(lang)} · ${source}</p>
    </section>`;
  }

  let body;
  switch (v.audio_status) {
    case 'no_speech': body = '<p class="muted">No speech heard: music, sound or silence.</p>'; break;
    case 'no_audio': body = '<p class="muted">This video has no sound.</p>'; break;
    case 'failed': body = `<div class="notice bad"><b>Couldn't transcribe</b>${esc(sp?.error || '')}</div>`; break;
    default: body = '<p class="muted">Not listened to yet: this video was analyzed before speech was added.</p>';
  }
  return `<section class="section" id="speech-section">
    ${head(`${edit('Type it in')}${again}`)}
    ${working}${body}</section>`;
}

/* Read the editor rows back; marks bad times in red. Returns null if anything is wrong. */
function readEditor() {
  const rows = $$('#seg-edit .seg-row');
  const segments = [];
  let ok = true;
  rows.forEach((row) => {
    const startEl = $('.seg-start', row);
    const endEl = $('.seg-end', row);
    const text = $('.seg-text', row).value.trim();
    const start = parseStamp(startEl.value);
    const end = parseStamp(endEl.value);
    const badStart = start === null || Number.isNaN(start);
    const badEnd = Number.isNaN(end) || (end !== null && !badStart && end < start);
    startEl.classList.toggle('bad', !!text && badStart);
    endEl.classList.toggle('bad', !!text && badEnd);
    if (!text) return; // empty lines are simply dropped
    if (badStart || badEnd) { ok = false; return; }
    segments.push({ start, end: end ?? start, text });
  });
  return ok ? segments : null;
}

function addEditorRow() {
  const box = $('#seg-edit');
  const rows = $$('.seg-row', box);
  const video = $('#drawer video');
  let start = video && !video.paused ? video.currentTime : 0;
  if (!start && rows.length) start = parseStamp($('.seg-end', rows[rows.length - 1]).value) || 0;
  box.insertAdjacentHTML('beforeend', segRowHTML({ start, end: start + 3, text: '' }));
  const text = $('.seg-row:last-child .seg-text', box);
  autosize(text);
  text.focus();
}

function playFrom(btn) {
  const video = $('#drawer video');
  const at = parseStamp($('.seg-start', btn.closest('.seg-row')).value);
  if (!video || at === null || Number.isNaN(at)) return;
  video.currentTime = at;
  video.muted = false;
  video.play().catch(() => {});
}

/* =========================================================
   Delete (from a card or the detail panel)
   ========================================================= */
function ask({ title, text, buttons }) {
  return new Promise((resolve) => {
    const dlg = $('#ask-dialog');
    $('#ask-title').textContent = title;
    $('#ask-text').innerHTML = text;
    const box = $('#ask-buttons');
    box.innerHTML = buttons.map((b, i) => `<button class="btn ${b.kind || ''}" data-i="${i}">${esc(b.label)}</button>`).join('');
    let answered = false;
    const finish = (value) => {
      if (answered) return;
      answered = true;
      if (dlg.open) dlg.close();
      resolve(value);
    };
    box.onclick = (e) => { const b = e.target.closest('[data-i]'); if (b) finish(buttons[Number(b.dataset.i)].value); };
    dlg.onclose = () => finish(null);
    dlg.showModal();
    $('.btn:last-child', box).focus();
  });
}

async function deleteVideo(v) {
  const uploaded = v.source === 'upload';
  const choice = await ask(uploaded
    ? {
      title: 'Delete this video?',
      text: 'It was uploaded into the app, so the app\'s copy will be deleted along with its analysis.',
      buttons: [{ label: 'Cancel', value: null }, { label: 'Delete', value: 'library', kind: 'danger-solid' }],
    }
    : {
      title: 'Delete this video?',
      text: `Remove it from the library only, or also move the video file to the Trash (you can put it back from the Trash).<code>${esc(v.file_path)}</code>`,
      buttons: [
        { label: 'Cancel', value: null },
        { label: 'Remove from library', value: 'library' },
        { label: 'Move file to Trash', value: 'trash', kind: 'danger-solid' },
      ],
    });
  if (!choice) return false;
  try {
    const r = await api(`/api/videos/${v.id}?delete_file=${choice === 'trash'}`, { method: 'DELETE' });
    if (state.open && state.open.id === v.id) closeDetail();
    state.selected.delete(v.id);
    renderSelection();
    toast(r.trashed ? 'Video moved to the Trash' : 'Removed from the library');
    await pollOnce();
    return true;
  } catch (err) {
    toast(err.message);
    return false;
  }
}

/* Text boxes in the transcript editor grow to fit their text. */
function autosize(el) {
  el.style.height = 'auto';
  el.style.height = `${el.scrollHeight + 2}px`;
}

/* Re-render the open drawer in place, keeping the playing video and the scroll position. */
function rerenderDrawer() {
  if (!state.open) return;
  const oldVideo = $('#drawer video');
  const scroll = $('#drawer').scrollTop;
  $('#drawer-body').innerHTML = detailHTML(state.open);
  const newVideo = $('#drawer video');
  if (oldVideo && newVideo) newVideo.replaceWith(oldVideo);
  $('#drawer').scrollTop = scroll;
  $$('#drawer .seg-text').forEach(autosize);
}
function chips(items, cls = '') {
  return (items || []).map((t) => `<span class="chip ${cls}">${esc(words(t))}</span>`).join('') || '<span class="muted">—</span>';
}

function detailHTML(v) {
  const a = v.analysis;
  const busy = v.status === 'queued' || v.status === 'analyzing';
  const all = shown();
  const idx = all.findIndex((x) => x.id === v.id);
  const pos = idx >= 0 && idx < state.videos.length ? `${num(idx + 1)} / ${num(state.total)}` : '';

  const player = v.file_available
    ? `<video src="/api/videos/${v.id}/stream" controls muted loop playsinline preload="metadata"></video>`
    : '<div class="notice warn"><b>File not available</b>Is the drive connected?</div>';

  let summary;
  if (v.status === 'done' && a) {
    const badges = [
      a.footage_type && a.footage_type !== 'real_footage' ? `<span class="pill">${esc(footage(a.footage_type))}</span>` : '',
      ...(a.atmosphere || []).slice(0, 3).map((m) => `<span class="pill">${esc(human(m))}</span>`),
    ].join('');
    summary = `<div class="headline">
      <span class="cat-tag">${catDot(a.category)}${esc(words(a.category))}</span>
      <h3>${esc(human(a.scene !== 'unknown' ? a.scene : a.subcategory))}</h3>
      <div class="sub">${esc(human(a.subcategory))}</div>
      <p>${esc(a.description)}</p>
      <div class="badges">${badges}</div>
    </div>`;
  } else if (v.status === 'discarded' && v.discard_reason === 'text') {
    const found = (v.text_check && v.text_check.found) || [];
    summary = `<div class="notice warn"><b>Set aside: text on screen</b>Captions, titles, subtitles or a watermark stay on screen in
      this video, so it was moved out of the library. Nothing was deleted${v.analysis ? ' and its analysis is kept' : ''}.
      ${found.length ? `<div class="found-text">${found.map((t) => `<span>${esc(t)}</span>`).join('')}</div>` : ''}</div>`;
  } else if (v.status === 'discarded') {
    summary = `<div class="notice info"><b>Discarded: copy of another video</b>This file has exactly the same contents as
      <a href="#" data-act="open-original">video #${v.duplicate_of}</a>, so it was not analyzed again.</div>`;
  } else if (v.status === 'failed') {
    const tries = v.attempts > 1 ? ` (tried ${v.attempts} times)` : '';
    summary = `<div class="notice bad"><b>Analysis failed${tries}</b>${esc(v.error)}</div>`;
  } else if (v.status === 'analyzing') {
    const doing = { vision: 'The vision model is looking at the frames…', audio: 'Listening for speech…' }[v.stage] || 'Reading the video…';
    summary = `<div class="notice info"><b>Analyzing now</b>${doing}</div>`;
  } else if (v.status === 'queued') {
    summary = v.attempts
      ? `<div class="notice warn"><b>Will retry (try ${v.attempts + 1})</b>Last error: ${esc(v.error)}</div>`
      : '<div class="notice info"><b>Waiting in line</b>It will be analyzed shortly.</div>';
  } else {
    summary = '<div class="notice info"><b>Not analyzed yet</b>Click “Analyze” below to tag this video.</div>';
  }

  let sections = '';
  sections += speechHTML(v);
  sections += captionsHTML(v);
  if (v.status === 'done' && a) {
    const res = v.width && v.height ? `${v.width}×${v.height}` : '—';
    const tags = a.suggested_tags || [];
    sections += `
      <section class="section">
        <div class="section-head">
          <h4>Search tags</h4>
          <div class="btn-row">
            <button class="btn small" data-act="copy-hashtags">${icon('copy')}Copy as #hashtags</button>
            <button class="btn small" data-act="copy-tags">${icon('copy')}Copy list</button>
          </div>
        </div>
        <div class="chips">${tags.map((t) => `<button class="chip tag" data-act="tag" data-tag="${esc(t)}" title="Find videos with this tag">${esc(words(t))}</button>`).join('')}</div>
      </section>
      <section class="section">
        <h4>Details</h4>
        <dl class="facts">
          <div><dt>Footage</dt><dd>${esc(footage(a.footage_type))}</dd></div>
          <div><dt>Environment</dt><dd>${esc(human(a.environment) || '—')}</dd></div>
          <div><dt>Time of day</dt><dd>${esc(human(a.time_of_day) || '—')}</dd></div>
          <div><dt>Camera</dt><dd>${esc(human(a.camera_movement) || '—')}</dd></div>
          <div><dt>Style</dt><dd>${esc(human(a.visual_style) || '—')}</dd></div>
          <div><dt>Length · size</dt><dd>${fmtDur(v.duration_sec) || '—'} · ${res}</dd></div>
        </dl>
      </section>
      <section class="section"><h4>Objects</h4><div class="chips">${chips(a.objects)}</div></section>`;
  }

  const frames = (v.frames || []).length
    ? `<section class="section"><h4>Frames the model looked at</h4>
        <div class="frames">${v.frames.map((src, i) => `<img src="${src}?v=${v.updated_at}" alt="Frame ${i + 1}" loading="lazy">`).join('')}</div>
      </section>`
    : '';

  const json = a
    ? `<details class="json section">
        <summary>Structured JSON</summary>
        <div class="btn-row" style="margin-top:10px"><button class="btn small" data-act="copy-json">${icon('copy')}Copy JSON</button></div>
        <pre class="json">${esc(JSON.stringify(a, null, 2))}</pre>
      </details>`
    : '';

  let meta = '';
  if (v.status === 'done') {
    meta = `<p class="meta">Analyzed by ${esc(v.model)} in ${fmtSecs(v.analysis_ms)} · ${new Date(v.analyzed_at * 1000).toLocaleString()}</p>`;
  } else if (v.status === 'discarded' && v.discard_reason === 'text' && v.text_check) {
    meta = `<p class="meta">Checked for text ${new Date(v.text_check.checked_at * 1000).toLocaleString()}</p>`;
  } else if (v.status === 'discarded' && v.analyzed_at) {
    meta = `<p class="meta">Discarded ${new Date(v.analyzed_at * 1000).toLocaleString()}</p>`;
  }
  if (v.exported_path) {
    meta += `<p class="meta">Exported as <a href="#" data-act="reveal-export" title="${esc(v.exported_path)}">${esc(baseName(v.exported_path))}</a></p>`;
  }

  return `
    <div class="d-head">
      <div class="d-title"><h2 id="d-title">${esc(displayTitle(v))}</h2><p title="${esc(v.file_path)}">${esc(v.file_path)}</p></div>
      <span class="d-pos">${pos}</span>
      ${heartHTML(v, 'icon-btn')}
      <button class="icon-btn" data-act="prev" aria-label="Previous video" ${idx <= 0 ? 'disabled' : ''}>${icon('left')}</button>
      <button class="icon-btn" data-act="next" aria-label="Next video" ${idx < 0 || idx >= all.length - 1 ? 'disabled' : ''}>${icon('right')}</button>
      <button class="icon-btn" data-act="close" aria-label="Close">${icon('x')}</button>
    </div>
    <div class="d-body">
      <div class="media">${player}<div>${summary}</div></div>
      ${originHTML(v)}${mineHTML(v)}${sections}${frames}${json}
      <div class="d-actions">
        ${busy ? '' : v.status === 'discarded' && v.discard_reason === 'text'
    ? `<button class="btn primary" data-act="keep" title="It's fine: use it like any other video">${icon('redo')}Move back to library</button>`
    : v.status === 'discarded'
    ? `<button class="btn primary" data-act="analyze-anyway" title="Analyze this copy after all">${icon('spark')}Analyze anyway</button>`
    : `<button class="btn primary" data-act="analyze">${icon(v.status === 'pending' ? 'spark' : 'redo')}${v.status === 'pending' ? 'Analyze' : 'Analyze again'}</button>`}
        ${v.file_available ? `<button class="btn" data-act="reveal">${icon('finder')}Show in Finder</button>` : ''}
        <button class="btn danger" data-act="remove" ${v.status === 'analyzing' ? 'disabled' : ''}>${icon('trash')}Delete…</button>
      </div>
      ${meta}
    </div>`;
}

async function openDetail(id) {
  let v;
  try { v = await api(`/api/videos/${id}`); } catch (e) { toast(e.message); return; }
  if (state.editing && state.editing !== id) state.editing = null;
  const wasOpen = !!state.open;
  state.open = v;
  $('#drawer-body').innerHTML = detailHTML(v);
  $('#drawer').scrollTop = 0;
  if (!wasOpen) {
    $('#scrim').hidden = false;
    const d = $('#drawer');
    d.classList.add('open');
    d.setAttribute('aria-hidden', 'false');
    $('[data-act="close"]', d).focus({ preventScroll: true });
  }
}

async function refreshOpen(force = false) {
  if (!state.open) return;
  // Never redraw while the transcript editor is open: it would throw away unsaved edits.
  if (state.editing === state.open.id && !force) return;
  let v;
  try { v = await api(`/api/videos/${state.open.id}`); } catch { closeDetail(); return; }
  if (v.updated_at === state.open.updated_at && !force) return;
  const oldVideo = $('#drawer video');
  const scroll = $('#drawer').scrollTop;
  state.open = v;
  $('#drawer-body').innerHTML = detailHTML(v);
  const newVideo = $('#drawer video');
  if (oldVideo && newVideo) newVideo.replaceWith(oldVideo);
  $('#drawer').scrollTop = scroll;
}

function closeDetail() {
  const d = $('#drawer');
  const vid = $('video', d);
  if (vid) vid.pause();
  d.classList.remove('open');
  d.setAttribute('aria-hidden', 'true');
  $('#scrim').hidden = true;
  state.open = null;
  state.editing = null;
}

async function step(delta) {
  if (!state.open) return;
  const all = shown();
  const idx = all.findIndex((x) => x.id === state.open.id);
  let next = all[idx + delta];
  if (!next && idx >= 0) {
    // past either end of this page: continue on the next or previous page
    const page = state.pageNum + delta;
    if (page < 1 || page > lastPage()) return;
    await goPage(page);
    next = delta > 0 ? state.videos[0] : state.videos[state.videos.length - 1];
  }
  if (next) openDetail(next.id);
}

async function onDrawerAction(btn, e) {
  const act = btn.dataset.act;
  const v = state.open;
  if (!v) return;
  const a = v.analysis || {};
  switch (act) {
    case 'close': closeDetail(); break;
    case 'prev': step(-1); break;
    case 'next': step(1); break;
    case 'open-original': e.preventDefault(); openDetail(v.duplicate_of); break;
    case 'open-dl': e.preventDefault(); closeDetail(); showDownloads(Number(btn.dataset.batch)); break;
    case 'keep':
      try {
        await postJSON('/api/videos/keep', { ids: [v.id] });
        toast('Moved back to the library');
        await pollOnce();
        openDetail(v.id);
        loadVideos('refresh');
        loadTextCheck();
      } catch (err) { toast(err.message); }
      break;
    case 'analyze-anyway':
      try {
        await postJSON('/api/videos/analyze-anyway', { ids: [v.id] });
        toast('Analyzing it anyway');
        await pollOnce();
        openDetail(v.id);
        loadVideos('refresh');
      } catch (err) { toast(err.message); }
      break;
    case 'mine-add': openMine('add', { ids: [v.id], has: (v.custom_categories || []).map((x) => x.id) }); break;
    case 'mine-remove': removeFromMine({ id: Number(btn.dataset.catId) }, [v.id]); break;
    case 'copy-hashtags': copy((a.suggested_tags || []).map((t) => `#${t.replace(/_/g, '')}`).join(' '), 'Hashtags'); break;
    case 'copy-tags': copy((a.suggested_tags || []).map(words).join(', '), 'Tags'); break;
    case 'copy-json': copy(JSON.stringify(a, null, 2), 'JSON'); break;
    case 'copy-title': copy((v.captions || {}).title || '', 'Title'); break;
    case 'copy-transcript': copy(v.transcript || '', 'Transcript'); break;
    case 'copy-platform': {
      const label = PLATFORMS.find((x) => x.key === state.capTab)?.label || 'Caption';
      copy(platformText(v.captions || {}, state.capTab), `${label} caption`);
      break;
    }
    case 'cap-tab':
      state.capTab = btn.dataset.tab;
      localStorage.setItem('capTab', state.capTab);
      rerenderDrawer();
      break;
    case 'write-captions':
    case 'rewrite-captions':
      try {
        await postJSON('/api/captions', { ids: [v.id], rewrite: act === 'rewrite-captions' });
        toast('Writing captions…');
        await pollOnce();
      } catch (err) { toast(err.message); }
      break;
    case 'reveal-export':
      e.preventDefault();
      api(`/api/videos/${v.id}/reveal?target=export`, { method: 'POST' }).catch((err) => toast(err.message));
      break;
    case 'tag': closeDetail(); showLibrary(); setSearch(btn.dataset.tag); break;
    case 'reveal':
      api(`/api/videos/${v.id}/reveal`, { method: 'POST' }).catch((err) => toast(err.message));
      break;
    case 'analyze':
      try {
        await postJSON('/api/analyze', { ids: [v.id] });
        toast('Added to the queue');
        await pollOnce();
      } catch (err) { toast(err.message); }
      break;
    case 'remove': await deleteVideo(v); break;

    // ----- speech: transcribe again, edit with timestamps -----
    case 'transcribe': {
      if (v.speech && v.speech.edited) {
        const go = await ask({
          title: 'Transcribe again?',
          text: 'This replaces the transcript you edited by hand with a new automatic one.',
          buttons: [{ label: 'Cancel', value: false }, { label: 'Transcribe again', value: true, kind: 'primary' }],
        });
        if (!go) return;
      }
      try {
        await api(`/api/videos/${v.id}/transcribe`, { method: 'POST' });
        toast('Transcribing again…');
        await pollOnce();
        await refreshOpen(true);
      } catch (err) { toast(err.message); }
      break;
    }
    case 'edit-transcript':
      state.editing = v.id;
      rerenderDrawer();
      $('#speech-section')?.scrollIntoView({ block: 'start', behavior: 'smooth' });
      break;
    case 'edit-cancel':
      state.editing = null;
      rerenderDrawer();
      break;
    case 'seg-add': addEditorRow(); break;
    case 'seg-del': btn.closest('.seg-row').remove(); break;
    case 'seg-play': playFrom(btn); break;
    case 'edit-save': {
      const segments = readEditor();
      if (!segments) { toast('Some times are not valid: fix the red boxes (e.g. 1:05.5)'); return; }
      try {
        const r = await api(`/api/videos/${v.id}/transcript`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ segments }),
        });
        state.editing = null;
        toast(r.segments ? `Transcript saved (${plural(r.segments, 'line')}). Rewrite captions to use it in the title.` : 'Transcript cleared');
        await refreshOpen(true);
        await pollOnce();
      } catch (err) { toast(err.message); }
      break;
    }
    default: break;
  }
}

/* =========================================================
   Add videos dialog
   ========================================================= */
const add = { tab: 'folder', info: null, dlLists: null, dlPick: new Set() };

function recentFolders() {
  try { return JSON.parse(localStorage.getItem('recentFolders') || '[]'); } catch { return []; }
}
function rememberFolder(path) {
  const list = [path, ...recentFolders().filter((p) => p !== path)].slice(0, 5);
  localStorage.setItem('recentFolders', JSON.stringify(list));
}

// Talks by scholars live in their own tool: hand the selected videos over.
async function openScholarMove() {
  $('#scholar-title').textContent = `Move ${plural(state.selected.size, 'video')} to Scholars?`;
  $('#scholar-msg').textContent = '';
  $('#scholar-dialog').showModal();
  try {
    const s = await api('/api/scholars/summary');
    $('#scholar-names').innerHTML = s.scholars.map((x) => `<option value="${esc(x.name)}">`).join('');
  } catch { /* the name can still be typed */ }
}

async function moveToScholars(e) {
  e.preventDefault();
  const btn = $('#scholar-save');
  btn.disabled = true;
  try {
    const r = await postJSON('/api/scholars/from-footage', { ids: [...state.selected], scholar: $('#scholar-name').value });
    $('#scholar-dialog').close();
    toast(`${plural(r.moved, 'video')} moved to Scholars${r.busy ? `, ${num(r.busy)} busy right now and left here` : ''}`);
    clearSelection();
    await pollOnce();
    loadVideos('refresh');
  } catch (err) { $('#scholar-msg').textContent = err.message; } finally { btn.disabled = false; }
}

function openAdd(tab = 'folder') {
  const dlg = $('#add-dialog');
  setAddMsg('');
  switchTab(tab);
  renderRecent();
  $('#auto-captions').checked = !!(state.summary && state.summary.auto_captions);
  if (!dlg.open) dlg.showModal();
  if (!add.info) browse(recentFolders()[0] || '');
}

function switchTab(tab) {
  add.tab = tab;
  $$('#add-dialog .tabs button').forEach((b) => b.classList.toggle('on', b.dataset.tab === tab));
  $$('#add-dialog .tab-pane').forEach((p) => { p.hidden = p.dataset.pane !== tab; });
  if (tab === 'downloads') loadDlPick();
  updateAddButton();
}

function renderRecent() {
  const list = recentFolders();
  $('#recent').innerHTML = list.length
    ? `<small>Recent:</small>${list.map((p) => `<button class="chip-btn" data-path="${esc(p)}" title="${esc(p)}">${icon('folder')}${esc(baseName(p))}</button>`).join('')}`
    : '';
}

async function browse(path) {
  try {
    const d = await api(`/api/browse?path=${encodeURIComponent(path)}`);
    add.info = d;
    renderBrowser(d);
    setAddMsg('');
  } catch (e) {
    setAddMsg(e.message, 'err');
  }
}

function renderBrowser(d) {
  $('#br-path').value = d.path;
  $('#br-up').disabled = !d.path;
  const list = $('#br-list');
  if (!d.dirs.length) {
    list.innerHTML = `<div class="br-empty">${d.video_count ? 'No subfolders here.' : 'This folder is empty.'}</div>`;
  } else {
    list.innerHTML = d.dirs.map((x) => {
      const ic = x.kind === 'drive' ? 'drive' : x.kind === 'home' ? 'home' : 'folder';
      return `<button class="br-item ${x.kind}" data-path="${esc(x.path)}">${icon(ic)}<span>${esc(x.name)}</span>${icon('right', 'ic chev')}</button>`;
    }).join('');
  }
  list.scrollTop = 0;

  const info = $('#br-info');
  if (!d.path) {
    info.innerHTML = '<span class="muted">Choose a drive or folder to look inside.</span>';
  } else if (d.video_count) {
    const already = d.in_library ? ` · <span class="muted">${num(d.in_library)} already in the library</span>` : '';
    info.innerHTML = `${icon('film')}<span><b>${plural(d.video_count, 'video')}</b> in “${esc(baseName(d.path))}”${already}</span>`;
  } else {
    info.innerHTML = `<span class="muted">No videos directly in “${esc(baseName(d.path))}”${d.dirs.length ? '. Open a subfolder, or tick “Include subfolders”' : ''}.</span>`;
  }
  updateAddButton();
}

function updateAddButton() {
  const btn = $('#add-submit');
  if (add.tab === 'upload') { btn.hidden = true; return; }
  btn.hidden = false;
  if (add.tab === 'downloads') { updateDlPickButton(btn); return; }
  const d = add.info;
  const recursive = $('#recursive').checked;
  const limit = Number($('#limit').value);
  const available = d && d.path ? Math.max(0, d.video_count - d.in_library) : 0;
  btn.disabled = !d || !d.path || (!available && !recursive);
  const all = limit >= 1000000;
  if (!d || !d.path) btn.textContent = 'Add videos';
  else if (!available && !recursive) btn.textContent = d.video_count ? 'All already added' : 'No videos here';
  else if (recursive) btn.textContent = all ? 'Add all, with subfolders' : `Add up to ${plural(limit, 'video')}`;
  else if (all) btn.textContent = `Add all ${num(available)} videos`;
  else btn.textContent = `Add ${plural(Math.min(limit, available), 'video')}`;
}

function setAddMsg(text, kind = '') {
  const m = $('#add-msg');
  m.textContent = text;
  m.className = `msg ${kind}`;
}

async function submitFolder() {
  const d = add.info;
  if (!d || !d.path) return;
  const recursive = $('#recursive').checked;
  const limit = Number($('#limit').value);
  const analyze = $('#auto-analyze').checked;
  const estimate = recursive ? limit : Math.min(limit, Math.max(0, d.video_count - d.in_library));
  if (analyze && (recursive || estimate > BIG_RUN)) {
    const ok = await confirmBox('Start a big run?',
      `This can add ${recursive && limit >= 1000000 ? 'thousands of' : `up to ${num(estimate)}`} videos and start analyzing them right away.\n\n` +
      'Big runs take hours or days. You can pause at any time.',
      'Add and analyze');
    if (!ok) return;
  }
  const btn = $('#add-submit');
  btn.disabled = true;
  try {
    await postJSON('/api/videos/scan', { folder: d.path, limit, recursive, analyze });
    rememberFolder(d.path);
    $('#add-dialog').close();
    add.info = null;
    toast(`Importing from “${baseName(d.path)}”…`);
    await pollOnce();
  } catch (e) {
    setAddMsg(e.message, 'err');
  } finally {
    btn.disabled = false;
    updateAddButton();
  }
}

async function uploadFiles(fileList) {
  const files = [...fileList].filter((f) => f.type.startsWith('video/') || VIDEO_RE.test(f.name));
  if (!files.length) { toast('No video files in that selection'); return; }
  const fd = new FormData();
  files.forEach((f) => fd.append('files', f));
  fd.append('analyze', String($('#auto-analyze').checked));
  const dlg = $('#add-dialog');
  if (dlg.open) dlg.close();
  toast(`Uploading ${plural(files.length, 'video')}…`);
  try {
    const r = await api('/api/videos/upload', { method: 'POST', body: fd });
    const other = r.skipped.length - (r.duplicates || 0);
    const bits = [`Added ${plural(r.added, 'video')}`];
    if (r.duplicates) bits.push(`${num(r.duplicates)} already in the library`);
    if (other) bits.push(`skipped ${num(other)}`);
    toast(`${bits.join(', ')}${r.queued ? ' — analyzing now' : ''}`);
    await pollOnce();
  } catch (e) {
    toast(e.message);
  }
}

/* =========================================================
   Captions for a whole view, and the export dialog
   ========================================================= */
function viewScopeText() {
  if (state.folder) return `in “${baseName(state.folder)}”`;
  if (state.category) return `in ${catName(state.category)}`;
  if (state.q) return 'matching your search';
  return 'in the library';
}

async function writeCaptionsForView() {
  $('#export-menu').open = false;
  const missing = state.summary ? state.summary.captions.missing : 0;
  if (missing > BIG_RUN && !(await confirmBox('Write captions?',
    `Write captions for every analyzed video ${viewScopeText()} that doesn't have them yet?\n\n` +
    `Up to ${num(missing)} videos at about ${CAPTION_SECS} seconds each (${fmtEta(missing * CAPTION_SECS * 1000)}). You can pause at any time.`,
    'Write captions'))) return;
  queueAction('/api/captions', { category: state.category, folder: state.folder, q: state.q },
    (r) => (r.queued ? `Writing captions for ${plural(r.queued, 'video')}` : `Every analyzed video ${viewScopeText()} already has captions`));
}

function setExpMsg(text, kind = '') {
  const m = $('#exp-msg');
  m.textContent = text;
  m.className = `msg ${kind}`;
}

async function refreshExportPreview() {
  const p = new URLSearchParams({
    category: state.category, folder: state.folder, q: state.q,
    dest: $('#exp-dest').value.trim(), skip_copies: $('#o-skip-copies').checked,
  });
  try {
    const d = await api(`/api/export/preview?${p}`);
    if (!$('#exp-dest').value.trim()) $('#exp-dest').value = d.dest;
    const gb = (b) => `${(b / 1e9).toFixed(b < 1e9 ? 2 : 1)} GB`;
    const lowSpace = d.bytes > d.free_bytes - 1e9;
    const skipped = $('#o-skip-copies').checked && d.copies ? ` · ${num(d.copies)} copies skipped` : '';
    const noCaps = d.count - d.with_captions;
    $('#exp-summary').innerHTML = `
      <div><b>${num(d.count)}</b><span>videos ${esc(viewScopeText())}${skipped}</span></div>
      <div class="${noCaps ? 'warn' : ''}"><b>${num(d.with_captions)}</b><span>${noCaps ? `have captions · ${num(noCaps)} will use the description` : 'all have captions'}</span></div>
      <div class="${lowSpace ? 'warn' : ''}"><b>${gb(d.bytes)}</b><span>to copy · ${gb(d.free_bytes)} free</span></div>`;
    const btn = $('#exp-start');
    btn.disabled = !d.count || lowSpace;
    btn.textContent = d.count ? `Export ${plural(d.count, 'video')}` : 'Nothing to export';
    if (lowSpace) setExpMsg('Not enough free space in that folder.', 'err');
    else if (d.already_exported) setExpMsg(`${num(d.already_exported)} were exported before and will be skipped.`);
    else setExpMsg('');
  } catch (e) {
    setExpMsg(e.message, 'err');
  }
}

async function openExport() {
  $('#export-menu').open = false;
  $('#exp-dest').value = localStorage.getItem('exportDest') || '';
  $('#exp-summary').innerHTML = '';
  setExpMsg('Counting videos…');
  const dlg = $('#export-dialog');
  if (!dlg.open) dlg.showModal();
  await refreshExportPreview();
}

async function startExport() {
  const dest = $('#exp-dest').value.trim();
  const btn = $('#exp-start');
  btn.disabled = true;
  try {
    await postJSON('/api/export/start', {
      category: state.category, folder: state.folder, q: state.q, dest,
      skip_copies: $('#o-skip-copies').checked, rename: $('#o-rename').checked,
      metadata: $('#o-metadata').checked, finder_tags: $('#o-finder').checked,
      caption_files: $('#o-captions').checked, by_category: $('#o-by-category').checked,
    });
    localStorage.setItem('exportDest', dest);
    $('#export-dialog').close();
    toast('Export started');
    await pollOnce();
  } catch (e) {
    setExpMsg(e.message, 'err');
  } finally {
    btn.disabled = false;
  }
}

/* =========================================================
   Wiring
   ========================================================= */
async function queueAction(path, body, message) {
  try {
    const r = await postJSON(path, body);
    if (message) toast(message(r));
    await pollOnce();
  } catch (e) { toast(e.message); }
}

function init() {
  // Sidebar
  $('#add-btn').addEventListener('click', () => openAdd('folder'));
  $('.nav').addEventListener('click', (e) => {
    const s = e.target.closest('[data-status]');
    if (s) { setStatus(s.dataset.status); return; }
    if (e.target.closest('[data-page="folders"]')) { showFolders(); return; }
    if (e.target.closest('[data-page="downloads"]')) { showDownloads(); return; }
    if (e.target.closest('#mine-new')) { openMine('new'); return; }
    const c = e.target.closest('[data-cat]');
    if (c) setCategory(c.dataset.cat);
  });

  // My categories
  $('#bulk-fav').addEventListener('click', favouriteSelected);
  $('#mine-form').addEventListener('submit', saveMine);
  $('#mine-cancel').addEventListener('click', () => $('#mine-dialog').close());
  $('#mine-dialog').addEventListener('click', (e) => { if (e.target === e.currentTarget) e.currentTarget.close(); });
  $('#mine-fill').addEventListener('click', () => startPicking(myCategory()));
  $('#mine-rename').addEventListener('click', () => openMine('rename'));
  $('#mine-delete').addEventListener('click', deleteMine);
  $('#pick-cancel').addEventListener('click', () => openMyCategory(state.picking.key));
  $('#bulk-pick').addEventListener('click', finishPicking);
  $('#bulk-cat').addEventListener('click', () => openMine('add', { ids: [...state.selected] }));
  $('#bulk-scholars').addEventListener('click', openScholarMove);
  $('#scholar-form').addEventListener('submit', moveToScholars);
  $('#scholar-cancel').addEventListener('click', () => $('#scholar-dialog').close());
  $('#bulk-uncat').addEventListener('click', () => removeFromMine(myCategory(), [...state.selected]));

  // Toolbar
  let t;
  $('#search').addEventListener('input', (e) => {
    clearTimeout(t);
    t = setTimeout(() => {
      state.q = e.target.value.trim();
      if (state.page === 'folders') { renderFolders(); renderHeader(); } else if (state.page === 'downloads') { renderDownloads(); renderHeader(); } else loadVideos('reset');
    }, 250);
  });
  $('#ready').addEventListener('click', (e) => {
    const b = e.target.closest('[data-ready]');
    if (b) { toggleReady(b.dataset.ready); return; }
    if (e.target.closest('[data-ready-all]')) { state.readyAll = !state.readyAll; renderReady(); }
  });
  $('#sort').value = state.sort;
  $('#sort').addEventListener('change', (e) => { state.sort = e.target.value; localStorage.setItem('sort', state.sort); loadVideos('reset'); });
  $('.seg').addEventListener('click', (e) => {
    const b = e.target.closest('[data-view]');
    if (!b) return;
    state.view = b.dataset.view;
    localStorage.setItem('view', state.view);
    renderVideos();
  });

  // Queue controls
  $('#q-pause').addEventListener('click', () => queueAction('/api/queue/pause', {}, () => 'Pausing after the current video'));
  $('#q-resume').addEventListener('click', () => queueAction('/api/queue/resume', {}, () => 'Resumed'));
  $('#q-continue').addEventListener('click', () => queueAction('/api/queue/continue', {}, () => 'Starting the next video'));
  $('#q-heat').addEventListener('click', openHeat);
  $('#heat-engine').addEventListener('click', openHeat);
  $('#heat-guard').addEventListener('change', (e) => saveHeat({ heat_guard: e.target.checked }));
  $('#heat-rest').addEventListener('change', (e) => saveHeat({ rest_seconds: Number(e.target.value) }));
  $('#heat-dialog').addEventListener('click', (e) => { if (e.target === e.currentTarget) e.currentTarget.close(); });
  $('#q-cancel').addEventListener('click', async () => {
    const s = state.summary;
    const videos = s ? s.counts.queued : 0;
    const caps = s ? s.captions.queued : 0;
    const what = [videos && plural(videos, 'video waiting to be analyzed', 'videos waiting to be analyzed'),
      caps && plural(caps, 'video waiting for captions', 'videos waiting for captions')].filter(Boolean).join(' and ');
    if (!(await confirmBox('Clear the queue?', `${what[0].toUpperCase()}${what.slice(1)}.\n\nThey go back to how they were before. Whatever is running now will finish.`, 'Clear queue'))) return;
    try {
      if (videos) await postJSON('/api/queue/cancel');
      if (caps) await postJSON('/api/captions/cancel');
      toast('Queue cleared');
      await pollOnce();
    } catch (e) { toast(e.message); }
  });
  $('#imp-cancel').addEventListener('click', () => queueAction('/api/import/cancel', {}, () => 'Stopping the import…'));
  $('#exp-cancel').addEventListener('click', () => queueAction('/api/export/cancel', {}, () => 'Stopping the export…'));
  $('#exp-reveal').addEventListener('click', () => postJSON('/api/export/reveal').catch((e) => toast(e.message)));

  // Captions & export menu, export dialog, captions setting
  $('#m-captions').addEventListener('click', writeCaptionsForView);
  $('#m-export').addEventListener('click', openExport);
  $('#m-speech').addEventListener('click', async () => {
    $('#export-menu').open = false;
    const n = state.summary?.speech?.needs_audio || 0;
    if (!(await confirmRun(n))) return;
    queueAction('/api/analyze', { scope: 'needs_audio', category: state.category, folder: state.folder, q: state.q },
      (r) => (r.queued ? `Analyzing ${plural(r.queued, 'video')} again with speech` : 'Nothing to redo in this view'));
  });
  $('#m-open-export').addEventListener('click', () => {
    $('#export-menu').open = false;
    postJSON('/api/export/reveal').catch((e) => toast(e.message));
  });
  $('#exp-start').addEventListener('click', startExport);
  // Download by opening the file's address: the server sends it as an attachment, so the page stays.
  // (Unlike the `download` attribute, this also works in the desktop app, which saves it to Downloads.)
  for (const id of ['#exp-csv', '#exp-json']) {
    $(id).addEventListener('click', (e) => {
      e.preventDefault();
      $('#export-menu').open = false;
      location.href = e.currentTarget.href;
    });
  }
  let expT;
  $('#exp-dest').addEventListener('input', () => { clearTimeout(expT); expT = setTimeout(refreshExportPreview, 400); });
  $('#o-skip-copies').addEventListener('change', refreshExportPreview);
  $('#export-dialog').addEventListener('click', (e) => { if (e.target === e.currentTarget) e.currentTarget.close(); });
  $('#auto-captions').addEventListener('change', (e) =>
    postJSON('/api/settings', { auto_captions: e.target.checked })
      .then((r) => toast(r.auto_captions ? 'Captions will be written after each analysis' : 'Captions only when you ask'))
      .catch((err) => toast(err.message)));

  // Header actions + filter chips + empty state + folders page
  $('#analyze-pending').addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    if (btn.dataset.scope === 'downloads') {
      const lists = state.dl.open ? [state.dl.open] : (state.dl.lists || []).map((x) => x.batch_id);
      addFromDownloads({ batchIds: lists, n: Number(btn.dataset.n) });
      return;
    }
    if (btn.dataset.scope === 'folder') {
      const f = state.folders.find((x) => x.folder === state.folder);
      if (!(await confirmRun(f ? f.pending + f.failed : 0))) return;
      queueAction('/api/analyze', { scope: 'unfinished', folder: state.folder }, (r) => `${plural(r.queued, 'video')} added to the queue`);
    } else {
      if (!(await confirmRun(state.summary ? state.summary.counts.pending : 0))) return;
      queueAction('/api/analyze', { scope: 'pending' }, (r) => `${plural(r.queued, 'video')} added to the queue`);
    }
  });
  $('#retry-failed').addEventListener('click', () =>
    queueAction('/api/analyze', { scope: 'failed' }, (r) => `Retrying ${plural(r.queued, 'video')}`));
  $('#pager-pages').addEventListener('click', (e) => {
    const b = e.target.closest('[data-page]');
    if (b && !b.disabled) goPage(Number(b.dataset.page));
  });
  $('#per-page').addEventListener('change', (e) => {
    const first = (state.pageNum - 1) * state.perPage; // keep the first video on screen in view
    state.perPage = Number(e.target.value);
    localStorage.setItem('perPage', state.perPage);
    state.pageNum = Math.floor(first / state.perPage) + 1;
    loadVideos('page');
  });
  $('#bulk-clear').addEventListener('click', clearSelection);
  $('#bulk-page').addEventListener('click', () => selectPage(true));
  $('#bulk-all').addEventListener('click', selectAllMatching);
  $('#bulk-delete').addEventListener('click', deleteSelected);
  $('#bulk-keep').addEventListener('click', keepSelected);
  $('#discard-panel').addEventListener('click', onDiscardPanel);
  $('#discard-panel').addEventListener('change', onDiscardPanel);
  document.addEventListener('click', async (e) => {
    const clear = e.target.closest('[data-clear]');
    if (clear) {
      const k = clear.dataset.clear;
      if (k === 'category' || k === 'all') state.category = '';
      if (k === 'folder' || k === 'all') state.folder = '';
      if (k === 'q' || k === 'all') { state.q = ''; $('#search').value = ''; }
      if (k === 'all') setStatus('all');
      else if (state.page === 'folders') { renderFolders(); renderHeader(); } else if (state.page === 'downloads') { renderDownloads(); renderHeader(); } else { updateNav(); loadVideos('reset'); }
    }
    if (e.target.closest('[data-open-add]')) openAdd('folder');
    if (e.target.closest('[data-fill-mine]')) startPicking(myCategory());
    const of = e.target.closest('[data-open-folder]');
    if (of) setFolder(of.dataset.openFolder);
    const af = e.target.closest('[data-analyze-folder]');
    if (af) {
      if (!(await confirmRun(Number(af.dataset.n)))) return;
      queueAction('/api/analyze', { scope: 'unfinished', folder: af.dataset.analyzeFolder },
        (r) => `${plural(r.queued, 'video')} from “${baseName(af.dataset.analyzeFolder)}” added to the queue`);
    }
    const menu = $('#export-menu');
    if (menu.open && !e.target.closest('#export-menu')) menu.open = false;
    if (e.target.closest('.menu-pop a')) menu.open = false;
  });

  // Library
  const onVideosClick = (e) => {
    if (state.page === 'downloads') { onDownloadsClick(e); return; }
    const all = e.target.closest('[data-check-page]');
    if (all) {
      e.stopPropagation();
      selectPage(all.getAttribute('aria-checked') !== 'true');
      return;
    }
    const tick = e.target.closest('[data-check]');
    if (tick) {
      e.stopPropagation();
      toggleSelect(Number(tick.dataset.check), e.shiftKey);
      return;
    }
    const fav = e.target.closest('[data-fav]');
    if (fav) {
      e.stopPropagation();
      toggleFavourite(fav);
      return;
    }
    const del = e.target.closest('[data-del]');
    if (del) {
      e.stopPropagation();
      const v = shown().find((x) => x.id === Number(del.dataset.del));
      if (v) deleteVideo(v);
      return;
    }
    const el = e.target.closest('[data-id]');
    if (!el) return;
    // While some videos are selected, a click (or Cmd/Shift-click) picks videos instead of opening them
    if (state.picking || state.selected.size || e.metaKey || e.shiftKey) toggleSelect(Number(el.dataset.id), e.shiftKey);
    else openDetail(Number(el.dataset.id));
  };
  const onVideosKey = (e) => {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    if (state.page === 'downloads') {
      if (e.target.closest('button, a')) return;
      const el = e.target.closest('[data-dl-open], [data-dl-post]');
      if (el) { e.preventDefault(); el.click(); }
      return;
    }
    if (e.target.closest('button')) return; // ticks and buttons handle their own keys
    const el = e.target.closest('[data-id]');
    if (!el) return;
    e.preventDefault();
    if (state.picking || state.selected.size) toggleSelect(Number(el.dataset.id));
    else openDetail(Number(el.dataset.id));
  };
  for (const box of [$('#videos'), $('#similar')]) {
    box.addEventListener('click', onVideosClick);
    box.addEventListener('keydown', onVideosKey);
  }

  // Drawer
  // Player (Downloads → a list → ▶)
  $('#play-dialog').addEventListener('click', onPlayerClick);
  $('#play-dialog').addEventListener('close', () => { $('#play-body').innerHTML = ''; state.dl.playing = null; });
  $('#drawer').addEventListener('click', (e) => { const f = e.target.closest('[data-fav]'); if (f) toggleFavourite(f); });
  $('#drawer').addEventListener('click', (e) => { const b = e.target.closest('[data-act]'); if (b && !b.disabled) onDrawerAction(b, e); });
  $('#drawer').addEventListener('input', (e) => { if (e.target.matches('.seg-text')) autosize(e.target); });
  $('#scrim').addEventListener('click', closeDetail);

  // Add dialog
  $('.tabs').addEventListener('click', (e) => { const b = e.target.closest('[data-tab]'); if (b) switchTab(b.dataset.tab); });
  $('#br-list').addEventListener('click', (e) => { const b = e.target.closest('[data-path]'); if (b) browse(b.dataset.path); });
  $('#recent').addEventListener('click', (e) => { const b = e.target.closest('[data-path]'); if (b) browse(b.dataset.path); });
  $('#br-up').addEventListener('click', () => { if (add.info) browse(add.info.parent || ''); });
  $('#br-places').addEventListener('click', () => browse(''));
  $('#br-path').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); browse(e.target.value.trim()); } });
  $('#limit').addEventListener('change', updateAddButton);
  $('#recursive').addEventListener('change', updateAddButton);
  $('#add-submit').addEventListener('click', () => (add.tab === 'downloads' ? submitDownloads() : submitFolder()));
  $('#auto-analyze').addEventListener('change', updateAddButton);
  $('#dl-pick').addEventListener('change', (e) => {
    const box = e.target.closest('[data-batch]');
    if (!box) return;
    if (box.checked) add.dlPick.add(Number(box.dataset.batch)); else add.dlPick.delete(Number(box.dataset.batch));
    updateAddButton();
  });
  $('#add-dialog').addEventListener('click', (e) => { if (e.target === e.currentTarget) e.currentTarget.close(); });

  const drop = $('#dropzone');
  const input = $('#file-input');
  ['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); e.stopPropagation(); drop.classList.add('over'); }));
  ['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove('over'); }));
  drop.addEventListener('drop', (e) => { e.stopPropagation(); uploadFiles(e.dataTransfer.files); });
  drop.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); input.click(); } });
  input.addEventListener('change', () => { uploadFiles(input.files); input.value = ''; });

  // Drop anywhere on the window
  const overlay = $('#drop-overlay');
  let depth = 0;
  const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes('Files');
  window.addEventListener('dragenter', (e) => { if (!hasFiles(e) || $('#add-dialog').open) return; depth++; overlay.hidden = false; });
  window.addEventListener('dragleave', () => { depth = Math.max(0, depth - 1); if (!depth) overlay.hidden = true; });
  window.addEventListener('dragover', (e) => e.preventDefault());
  window.addEventListener('drop', (e) => {
    e.preventDefault();
    depth = 0;
    overlay.hidden = true;
    if (hasFiles(e) && !$('#add-dialog').open) uploadFiles(e.dataTransfer.files);
  });

  // Keyboard
  document.addEventListener('keydown', (e) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName);
    if ($('#play-dialog').open) {
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); stepPlayer(e.key === 'ArrowLeft' ? -1 : 1); }
      return;
    }
    if (e.key === '/' && !typing && !$('#add-dialog').open) { e.preventDefault(); $('#search').focus(); return; }
    if (e.key === 'Escape' && !state.open && state.selected.size && !document.querySelector('dialog[open]')) { clearSelection(); return; }
    if (e.key === 'Escape' && !state.open && state.page === 'downloads' && state.dl.picked.size && !document.querySelector('dialog[open]')) {
      state.dl.picked.clear(); renderDownloads(); return;
    }
    if (!state.open || $('#add-dialog').open || $('#mine-dialog').open || $('#scholar-dialog').open) return;
    if (e.key === 'Escape') closeDetail();
    else if (e.key === 'ArrowLeft' && !typing) step(-1);
    else if (e.key === 'ArrowRight' && !typing) step(1);
    else if (e.key.toLowerCase() === 'f' && !typing && !e.metaKey && !e.ctrlKey && !e.altKey) toggleFavourite($('#drawer [data-fav]'));
  });

  pollLoop();
  refreshDlCount();
  setInterval(refreshDlCount, 20000);
}

init();
