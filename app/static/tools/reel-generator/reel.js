/* Reel Generator: the list of reels (upload narrations, watch them get transcribed and matched to footage)
   and the router between it and the editor (#/p/<id>). */
import {
  $, API, STAGES, ago, api, askExport, clock, exportName, confirmBox, esc, send, thumb, timeLeft, toast,
} from './common.js';
import { openEditor, closeEditor } from './editor.js';
import { openBulk } from './bulk.js';

const state = { projects: [], active: [], batches: [], batch: null, status: null, timer: 0, renaming: null, cards: null };

/* ---------- router ---------- */
function route() {
  const m = location.hash.match(/^#\/p\/(\d+)/);
  if (m) {
    $('#home').hidden = true;
    $('#editor').hidden = false;
    document.body.classList.add('editing');
    openEditor(Number(m[1]));
  } else {
    closeEditor();
    $('#editor').hidden = true;
    $('#home').hidden = false;
    document.body.classList.remove('editing');
    refresh();
  }
}
window.addEventListener('hashchange', route);

/* ---------- status and warnings ---------- */
async function loadStatus() {
  try { state.status = await api('/status'); } catch { return; }
  const w = [];
  if (state.status.db_error) w.push(`<div class="warn"><b>The Reel Generator can't start.</b> ${esc(state.status.db_error)}</div>`);
  if (!state.status.transcribe) w.push(`<div class="warn"><b>Transcription is not available.</b> ${esc(state.status.transcribe_hint || '')}</div>`);
  if (!state.status.ffmpeg) w.push(`<div class="warn"><b>Export needs the full ffmpeg.</b> ${esc(state.status.ffmpeg_hint || '')}</div>`);
  $('#warnings').innerHTML = w.join('');
}

/* ---------- upload ---------- */
function upload(files) {
  if (!files.length) return;
  const form = new FormData();
  for (const f of files) form.append('files', f, f.name);
  const xhr = new XMLHttpRequest();
  xhr.open('POST', `${API}/projects`);
  $('#upload').hidden = false;
  $('#upload-text').textContent = `Uploading ${files.length} file${files.length > 1 ? 's' : ''}…`;
  $('#upload-bar').style.width = '0%';
  xhr.upload.onprogress = (e) => {
    if (e.lengthComputable) $('#upload-bar').style.width = `${Math.round((e.loaded / e.total) * 100)}%`;
  };
  xhr.onload = () => {
    $('#upload').hidden = true;
    let data = null;
    try { data = JSON.parse(xhr.responseText); } catch { /* not JSON */ }
    if (xhr.status >= 400 || !data) {
      toast((data && data.detail) || 'Upload failed', { bad: true });
      return;
    }
    const made = data.created.length;
    const skipped = data.skipped.map((s) => `${s.file} (${s.reason.toLowerCase()})`);
    if (skipped.length) {
      toast(`${made ? `Added ${made} reel${made > 1 ? 's' : ''}. ` : ''}Skipped ${skipped.join(', ')}.`, { bad: !made });
    } else {
      toast(`Added ${made} reel${made > 1 ? 's' : ''}: transcribing now`);
    }
    refresh();
  };
  xhr.onerror = () => { $('#upload').hidden = true; toast('Upload failed: is the app still running?', { bad: true }); };
  xhr.send(form);
}

$('#pick').addEventListener('click', () => $('#files').click());
$('#files').addEventListener('change', (e) => { upload([...e.target.files]); e.target.value = ''; });
const drop = $('#drop');
['dragenter', 'dragover'].forEach((ev) => document.addEventListener(ev, (e) => {
  if ($('#home').hidden || !e.dataTransfer?.types?.includes('Files')) return;
  e.preventDefault();
  drop.classList.add('over');
}));
['dragleave', 'drop'].forEach((ev) => document.addEventListener(ev, (e) => {
  if (ev === 'dragleave' && e.relatedTarget) return;
  drop.classList.remove('over');
}));
document.addEventListener('drop', (e) => {
  if ($('#home').hidden || !e.dataTransfer?.files?.length) return;
  e.preventDefault();
  upload([...e.dataTransfer.files]);
});

/* ---------- list ---------- */
async function refresh() {
  clearTimeout(state.timer);
  if ($('#home').hidden) return;
  try {
    const [data, b] = await Promise.all([api('/projects'), api('/batches').catch(() => ({ batches: [] }))]);
    state.projects = data.projects;
    state.active = data.active;
    state.batches = b.batches;
    if (state.batch && !state.batches.some((x) => x.id === state.batch)) state.batch = null;
    renderBatches();
    render();
  } catch (e) {
    $('#projects').innerHTML = `<p class="muted">Could not load the reels: ${esc(e.message)}</p>`;
  }
  const busy = state.projects.some((p) => STAGES[p.stage]?.tone === 'busy' || p.stage === 'waiting') || state.active.length;
  state.timer = setTimeout(refresh, busy ? 1500 : 8000);
}

function jobLine(p) {
  const job = state.active.find((j) => j.project_id === p.id);
  if (!job) return '';
  if (job.kind === 'export') {
    if (job.status === 'queued') return '<div class="job"><span class="muted small">In line to export</span></div>';
    const pct = Math.round((job.progress || 0) * 100);
    const eta = job.eta ? ` · ${timeLeft(job.eta)}` : '';
    return `<div class="job"><div class="bar"><span style="width:${pct}%"></span></div>
      <span class="muted small">${esc(job.step || 'Exporting')} · ${pct}%${eta}</span>
      <button class="btn small ghost" data-act="cancel" data-job="${job.id}">Cancel</button></div>`;
  }
  if (job.status === 'queued' && job.error) return `<div class="job"><span class="muted small">${esc(job.error)}</span></div>`;
  return job.status === 'running' ? '<div class="job"><div class="bar unknown"><span></span></div></div>' : '';
}

function card(p) {
  const st = STAGES[p.stage] || STAGES.waiting;
  const meta = [clock(p.duration, false)];
  if (p.language_name) meta.push(esc(p.language_name));
  if (p.segments) meta.push(`${p.segments} segment${p.segments > 1 ? 's' : ''}`);
  if (p.clips) meta.push(`${p.clips} clip${p.clips > 1 ? 's' : ''}`);
  meta.push(`added ${ago(p.created_at)}`);
  const exportJob = p.jobs?.export;
  let note = p.note ? esc(p.note) : '';
  if (!note && exportJob?.status === 'failed') note = `Export failed: ${esc(exportJob.error || '')}`;
  if (!note && p.speech === 'no_speech' && !p.clips) note = 'No speech found';
  const busy = ['waiting', 'transcribing', 'transcribed', 'suggesting'].includes(p.stage);
  const canOpen = !busy || p.segments;
  const name = state.renaming === p.id
    ? `<input class="rename" value="${esc(p.name)}" maxlength="120" aria-label="New name">`
    : `<h3 class="proj-name">${canOpen ? `<a href="#/p/${p.id}">${esc(p.name)}</a>` : esc(p.name)}</h3>`;
  const art = p.cover
    ? `<img src="${thumb(p.cover)}" alt="" loading="lazy">`
    : '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12h2l2-6 3 12 3-9 2 3h4"/></svg>';
  return `<article class="proj" data-id="${p.id}">
    <a class="proj-art ${p.cover ? '' : 'empty'}" ${canOpen ? `href="#/p/${p.id}"` : ''} tabindex="-1" aria-hidden="true">${art}</a>
    <div class="proj-main">
      ${name}
      <p class="meta">${meta.join(' · ')}</p>
      <p class="stage-line"><span class="badge ${st.tone}">${busy ? '<span class="dot"></span>' : ''}${st.label}</span>${note ? `<span class="note">${note}</span>` : ''}</p>
      ${jobLine(p)}
    </div>
    <div class="proj-actions">
      ${p.stage === 'failed' ? '<button class="btn small" data-act="retry">Try again</button>' : ''}
      ${p.last_export_path ? '<button class="btn small" data-act="reveal">Show in Finder</button>' : ''}
      ${p.last_export_path ? `<a class="btn small" href="/platforms?file=${encodeURIComponent(p.last_export_path)}" title="Upload the exported reel to YouTube">Upload</a>` : ''}
      ${['ready', 'exported'].includes(p.stage) ? '<button class="btn small" data-act="export">Export</button>' : ''}
      ${canOpen ? `<a class="btn small ${['ready', 'exported'].includes(p.stage) ? 'primary' : ''}" href="#/p/${p.id}">Open</a>` : ''}
      <button class="icon-btn" data-act="rename" aria-label="Rename ${esc(p.name)}" title="Rename">
        <svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16z"/></svg></button>
      <button class="icon-btn danger" data-act="delete" aria-label="Delete ${esc(p.name)}" title="Delete">
        <svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M9 7V5a1 1 0 011-1h4a1 1 0 011 1v2M6 7l1 12a2 2 0 002 2h6a2 2 0 002-2l1-12"/></svg></button>
    </div>
  </article>`;
}

/* Bulk batches: progress while drafts are being made, and a filter to see one batch's reels. */
function renderBatches() {
  const el = $('#batches');
  const recent = state.batches.filter((b) => b.working > 0 || b.id === state.batch || Date.now() / 1000 - b.created_at < 3 * 86400).slice(0, 6);
  if (!recent.length) { el.innerHTML = ''; return; }
  el.innerHTML = `<button type="button" class="bt ${state.batch ? '' : 'on'}" data-batch="">All reels <small>${state.projects.length}</small></button>
    ${recent.map((b) => {
    const pct = b.total ? Math.round(((b.ready + b.failed) / b.total) * 100) : 0;
    const line = b.working ? `${b.ready} of ${b.total} drafted` : `${b.ready} draft${b.ready === 1 ? '' : 's'}${b.failed ? ` · ${b.failed} failed` : ''}`;
    return `<button type="button" class="bt ${state.batch === b.id ? 'on' : ''} ${b.working ? 'busy' : ''}" data-batch="${b.id}" title="Show only this batch's reels">
      <span class="bt-name">${b.working ? '<span class="spin" aria-hidden="true"></span>' : ''}${esc(b.name)}</span>
      <small>${line}</small>
      ${b.working ? `<span class="bt-bar"><span style="width:${pct}%"></span></span>` : ''}
    </button>`;
  }).join('')}`;
}

$('#batches').addEventListener('click', (e) => {
  const b = e.target.closest('[data-batch]');
  if (!b) return;
  state.batch = b.dataset.batch ? Number(b.dataset.batch) : null;
  state.cards = null;
  renderBatches();
  render();
});

const bulkDone = (batchId) => { state.batch = batchId; state.cards = null; refresh(); };
$('#bulk-open').addEventListener('click', () => openBulk({ onDone: bulkDone }));
// Footage Analyzer → Downloads → "Bucket" links to /reel-generator#bucket: open the bulk panel on the bucket
if (location.hash === '#bucket') {
  history.replaceState(null, '', location.pathname);
  openBulk({ onDone: bulkDone, view: 'bucket' });
}

function render() {
  const list = $('#projects');
  const shown = state.batch ? state.projects.filter((p) => p.batch_id === state.batch) : state.projects;
  $('#count').textContent = state.projects.length ? `${state.batch ? `${shown.length} of ` : ''}${state.projects.length}` : '';
  if (!state.projects.length) {
    state.cards = null;
    list.innerHTML = `<div class="empty-state"><span class="tile"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 18V6l11-2v12"/><circle cx="6" cy="18" r="3"/><circle cx="17" cy="16" r="3"/></svg></span>
      <h2>No reels yet</h2><p>Add a narration above. It is transcribed on this Mac, then matched with footage you already analyzed in Footage Analyzer.</p></div>`;
    return;
  }
  if (document.activeElement?.classList.contains('rename')) return; // don't redraw under the cursor
  // Replace only the cards that changed, so a click on one reel isn't lost while another one's progress ticks.
  const cards = shown.map((p) => [p.id, card(p)]);
  if (!state.cards || [...list.children].some((el) => !state.cards.has(Number(el.dataset.id)))) {
    list.innerHTML = '';
    state.cards = new Map();
  }
  const keep = new Set(cards.map(([id]) => id));
  for (const [id] of state.cards) {
    if (!keep.has(id)) { $(`.proj[data-id="${id}"]`, list)?.remove(); state.cards.delete(id); }
  }
  let prev = null;
  for (const [id, html] of cards) {
    let el = $(`.proj[data-id="${id}"]`, list);
    if (!el || state.cards.get(id) !== html) {
      const tpl = document.createElement('template');
      tpl.innerHTML = html.trim();
      const fresh = tpl.content.firstElementChild;
      if (el) el.replaceWith(fresh); else list.insertBefore(fresh, prev ? prev.nextSibling : list.firstChild);
      el = fresh;
      state.cards.set(id, html);
    } else if (el.previousElementSibling !== prev) {
      list.insertBefore(el, prev ? prev.nextSibling : list.firstChild);
    }
    prev = el;
  }
  const input = $('.rename', list);
  if (input) { input.focus(); input.select(); }
}

$('#projects').addEventListener('click', async (e) => {
  const btn = e.target.closest('[data-act]');
  if (!btn) return;
  const id = Number(btn.closest('.proj').dataset.id);
  const p = state.projects.find((x) => x.id === id);
  const act = btn.dataset.act;
  try {
    if (act === 'retry') {
      await send(`/projects/${id}/transcribe`, 'POST', { replace: true });
      toast('Transcribing again');
    } else if (act === 'cancel') {
      await send(`/jobs/${btn.dataset.job}/cancel`, 'POST');
      toast('Export canceled');
    } else if (act === 'reveal') {
      await send('/reveal', 'POST', { path: p.last_export_path });
    } else if (act === 'export') {
      await startExport(p);
    } else if (act === 'rename') {
      state.renaming = id;
      render();
      return;
    } else if (act === 'delete') {
      const ok = await confirmBox(`Delete “${p.name}”?`,
        'The reel, its uploaded narration and its edits are removed. Library footage and reels you already exported are not touched.',
        'Delete');
      if (!ok) return;
      await send(`/projects/${id}`, 'DELETE');
      toast('Reel deleted');
    }
  } catch (err) {
    toast(err.message, { bad: true });
  }
  refresh();
});

async function finishRename(input, save) {
  const id = Number(input.closest('.proj').dataset.id);
  const p = state.projects.find((x) => x.id === id);
  state.renaming = null;
  const name = input.value.trim();
  input.blur();
  if (save && name && name !== p.name) {
    try {
      await send(`/projects/${id}`, 'PUT', { version: p.version, name });
    } catch (err) { toast(err.message, { bad: true }); }
  }
  refresh();
}
$('#projects').addEventListener('keydown', (e) => {
  if (!e.target.classList.contains('rename')) return;
  if (e.key === 'Enter') finishRename(e.target, true);
  if (e.key === 'Escape') finishRename(e.target, false);
});
$('#projects').addEventListener('focusout', (e) => {
  if (e.target.classList.contains('rename') && state.renaming) finishRename(e.target, true);
});

export async function startExport(p) {
  const status = state.status || await api('/status');
  if (!status.ffmpeg) { toast(status.ffmpeg_hint, { bad: true }); return false; }
  const answer = await askExport(exportName(p), status.export_folder);
  if (!answer) return false;
  const r = await send(`/projects/${p.id}/export`, 'POST', answer);
  if (state.status) state.status.export_folder = r.folder;
  toast(`Exporting to ${r.folder}`);
  return true;
}

loadStatus();
route();
