/* Reel Generator: the list of reels (upload narrations, watch them get transcribed and matched to footage)
   and the router between it and the editor (#/p/<id>). */
import {
  $, API, STAGES, ago, api, askExport, clock, exportName, confirmBox, esc, ownStill, send, thumb, timeLeft, toast,
} from './common.js';
import { openEditor, closeEditor } from './editor.js';
import { openBulk } from './bulk.js';
import * as channels from './channels.js';
import * as talks from './talks.js';

const state = { projects: [], active: [], batches: [], batch: null, status: null, timer: 0, renaming: null, cards: null,
  tags: [], tag: localStorage.getItem('rgGroup') || null, tagging: null, // groups; the one shown; the reel getting one
  q: '', stage: '', sort: localStorage.getItem('rgSort') || '', // what the toolbar says
  opened: new Set() }; // reels that show all their groups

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
  // The page is read fresh from disk, the server's code only when it starts: after an update they can differ.
  if (state.status.restart_needed || !(state.status.features || []).includes('audio')) {
    w.push('<div class="warn"><b>Restart the app to finish updating it.</b> It was updated while it was running, so new options (such as background audio) are ignored until it starts again. Quit it and open it again, or in the Terminal that runs it press Ctrl+C and start it again.</div>');
  }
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
    const [data, b, g] = await Promise.all([api('/projects'), api('/batches').catch(() => ({ batches: [] })),
      api('/tags').catch(() => ({ tags: [] })), channels.load(), talks.loadScholars()]);
    state.projects = data.projects;
    state.active = data.active;
    state.batches = b.batches;
    state.tags = g.tags;
    if (state.batch && !state.batches.some((x) => x.id === state.batch)) state.batch = null;
    if (state.tag && !state.tags.some((t) => t.name === state.tag)) setGroup(null);
    drawAll();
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
  if (job.kind === 'seo') {
    if (job.status === 'running') return '<div class="job"><div class="bar unknown"><span></span></div><span class="muted small">Writing YouTube SEO…</span></div>';
    return `<div class="job"><span class="muted small">${esc(job.error || 'In line to write YouTube SEO')}</span></div>`;
  }
  if (job.status === 'queued' && job.error) return `<div class="job"><span class="muted small">${esc(job.error)}</span></div>`;
  return job.status === 'running' ? '<div class="job"><div class="bar unknown"><span></span></div></div>' : '';
}

/* A reel's own title often isn't what it is called on a channel, above all when it has the name of a downloaded file. */
const isCode = (name) => !/\s/.test(name.trim()) && name.length > 12;

function meta(p) {
  const out = [clock(p.duration, false)];
  if (p.language_name) out.push(esc(p.language_name));
  out.push(`Added ${ago(p.created_at)}`);
  if (p.has_seo && p.seo_old) out.push('<span title="Written before the latest SEO fixes: open the reel, press SEO, then Write everything again (or use Write SEO for all reels)">SEO can be improved</span>');
  else if (p.has_seo) out.push('<span title="The YouTube title, description and tags are written: open the reel and press SEO">SEO written</span>');
  if (p.original) out.push('<span title="This reel keeps its own video: no library footage is matched">Original video</span>');
  const made = [p.segments && `${p.segments} segment${p.segments > 1 ? 's' : ''}`, p.clips && `${p.clips} clip${p.clips > 1 ? 's' : ''}`].filter(Boolean).join(', ');
  return `<p class="meta" ${made ? `title="${made}"` : ''}>${out.join('<i aria-hidden="true">·</i>')}</p>`;
}

/* One button for what comes next; everything else is in the menu. */
function nextStep(p) {
  if (p.stage === 'failed') return '<button type="button" class="btn small lb-next" data-act="retry">Try again</button>';
  if (p.stage === 'ready') return '<button type="button" class="btn small lb-next" data-act="export">Export</button>';
  if (!p.last_export_path) return '';
  const c = channels.wanted();
  const site = c?.platform === 'facebook' ? 'site=facebook&' : '';
  const on = channels.placesOf(p.id).length;
  return `<a class="btn small ${on ? '' : 'lb-next'}" href="/platforms?${site}file=${encodeURIComponent(p.last_export_path)}" data-upload="${c?.platform === 'youtube' ? c.id : ''}"
    title="${on ? 'Upload it to another channel' : 'Upload the exported reel'}">Upload</a>`;
}

function card(p) {
  const st = STAGES[p.stage] || STAGES.waiting;
  const exportJob = p.jobs?.export;
  let note = p.note ? esc(p.note) : '';
  if (!note && exportJob?.status === 'failed') note = `Export failed: ${esc(exportJob.error || '')}`;
  if (!note && p.jobs?.seo?.status === 'failed' && !p.has_seo) note = `SEO not written: ${esc(p.jobs.seo.error || '')}`;
  if (!note && p.speech === 'no_speech' && !p.clips) note = 'No speech found';
  const busy = ['waiting', 'transcribing', 'transcribed', 'suggesting'].includes(p.stage);
  const canOpen = !busy || p.segments;
  const places = channels.placesOf(p.id);
  const known = isCode(p.name) && places.find((u) => u.title && u.title !== p.name)?.title;
  const name = state.renaming === p.id
    ? `<input class="rename" value="${esc(p.name)}" maxlength="120" aria-label="New name">`
    : `<h3 class="proj-name">${canOpen ? `<a href="#/p/${p.id}">${esc(known || p.name)}</a>` : esc(known || p.name)}${known ? ` <small title="The reel’s name here. Rename it in the menu.">${esc(p.name)}</small>` : ''}</h3>`;
  const art = p.cover === 0 ? `<img src="${ownStill(p.id)}" alt="" loading="lazy">` : p.cover
    ? `<img src="${thumb(p.cover)}" alt="" loading="lazy">`
    : '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12h2l2-6 3 12 3-9 2 3h4"/></svg>';
  const stage = p.stage === 'exported' ? '' : `<span class="badge ${st.tone}">${busy ? '<span class="dot"></span>' : ''}${st.label}</span>`;
  return `<article class="proj" data-id="${p.id}">
    <a class="proj-art ${p.cover ? '' : 'empty'}" ${canOpen ? `href="#/p/${p.id}"` : ''} tabindex="-1" aria-hidden="true">${art}</a>
    <div class="proj-main">
      ${name}
      ${meta(p)}
      <div class="lb-where">${stage}${channels.tagsHTML(p, !stage)}${note ? `<span class="note">${note}</span>` : ''}</div>
      ${groupLine(p)}
      ${jobLine(p)}
    </div>
    <div class="proj-actions">
      ${nextStep(p)}
      ${canOpen ? `<a class="btn small" href="#/p/${p.id}">Edit</a>` : ''}
      <button type="button" class="icon-btn" data-act="more" aria-haspopup="menu" aria-label="More for ${esc(p.name)}" title="More">
        <svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><circle cx="5.5" cy="12" r=".9"/><circle cx="12" cy="12" r=".9"/><circle cx="18.5" cy="12" r=".9"/></svg></button>
    </div>
  </article>`;
}

/* ---------- the menu of one reel ---------- */
const menu = $('#more-menu');
function openMenu(btn, p) {
  const item = (act, text, cls = '') => `<button type="button" role="menuitem" class="${cls}" data-act="${act}">${text}</button>`;
  menu.dataset.id = p.id;
  menu.innerHTML = [
    p.stage === 'exported' && item('export', 'Export again…'),
    p.last_export_path && item('reveal', 'Show in Finder'),
    item('tag', 'Add to a group'), item('rename', 'Rename'), '<hr>', item('delete', 'Delete…', 'bad'),
  ].filter(Boolean).join('');
  menu.showPopover();
  const at = btn.getBoundingClientRect();
  const size = menu.getBoundingClientRect();
  menu.style.left = `${Math.max(8, Math.min(at.right - size.width, innerWidth - size.width - 8))}px`;
  menu.style.top = `${at.bottom + 6 + size.height > innerHeight ? Math.max(8, at.top - size.height - 6) : at.bottom + 6}px`;
  menu.querySelector('button').focus();
}
menu.addEventListener('keydown', (e) => {
  const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
  if (!step) return;
  e.preventDefault();
  const all = [...menu.querySelectorAll('button')];
  all[(all.indexOf(document.activeElement) + step + all.length) % all.length].focus();
});
addEventListener('scroll', () => { if (menu.matches(':popover-open')) menu.hidePopover(); }, { passive: true });

/* ---------- groups ---------- */
function setGroup(name) {
  state.tag = name || null;
  if (state.tag) localStorage.setItem('rgGroup', state.tag); else localStorage.removeItem('rgGroup');
}

const SHOWN_GROUPS = 3;
/* The groups a reel is in: click one to see only that group. Adding one is in the menu. */
function groupLine(p) {
  const adding = state.tagging === p.id;
  const tags = [...(p.tags || [])].sort((a, b) => (b === state.tag) - (a === state.tag)); // the one looked at comes first
  if (!tags.length && !adding) return '';
  const all = adding || state.opened.has(p.id) || tags.length <= SHOWN_GROUPS + 1;
  return `<p class="group-line">${(all ? tags : tags.slice(0, SHOWN_GROUPS)).map((t) => `<span class="lb-group ${state.tag === t ? 'on' : ''}"><button type="button" data-act="group" data-tag="${esc(t)}" title="Show only this group">${esc(t)}</button><button type="button" class="lb-x" data-act="untag" data-tag="${esc(t)}" aria-label="Take this reel out of ${esc(t)}" title="Take it out of this group">×</button></span>`).join('')}
    ${all ? '' : `<button type="button" class="lb-moregroups" data-act="groups" title="${esc(tags.slice(SHOWN_GROUPS).join(', '))}">+${tags.length - SHOWN_GROUPS} more</button>`}
    ${adding ? '<input class="tag-input" list="tag-list" maxlength="40" placeholder="Group name, Return" aria-label="Add a group">' : ''}</p>`;
}

/* ---------- the toolbar: what the list shows ---------- */
const STAGE_FILTERS = { // name, which stages
  '': ['Any status'], working: ['In progress', ['waiting', 'transcribing', 'transcribed', 'suggesting', 'exporting']],
  ready: ['Ready to edit', ['ready']], exported: ['Exported', ['exported']], failed: ['Failed', ['failed']],
};
const inStage = (p, k) => !k || STAGE_FILTERS[k][1].includes(p.stage);
const option = (value, text, chosen) => `<option value="${esc(value)}" ${chosen ? 'selected' : ''}>${esc(text)}</option>`;
const setHTML = (el, html) => { if (el.dataset.was !== html) { el.innerHTML = html; el.dataset.was = html; } }; // an open menu isn't redrawn

function renderTools() {
  $('#tools').hidden = !state.projects.length;
  const n = (k) => state.projects.filter((p) => inStage(p, k)).length;
  setHTML($('#stage'), Object.entries(STAGE_FILTERS).filter(([k]) => !k || k === state.stage || n(k))
    .map(([k, [name]]) => option(k, k ? `${name} (${n(k)})` : name, k === state.stage)).join(''));
  setHTML($('#group'), option('', state.tags.length ? 'All groups' : 'No groups yet', !state.tag)
    + state.tags.map((t) => option(t.name, `${t.name} (${t.count})`, t.name === state.tag)).join(''));
  $('#group').hidden = !state.tags.length;
  setHTML($('#tag-list'), state.tags.map((t) => `<option value="${esc(t.name)}"></option>`).join(''));
  $('#sort').value = state.sort;
  for (const [id, on] of [['stage', state.stage], ['group', state.tag]]) $(`#${id}`).classList.toggle('on', Boolean(on));
  if (document.activeElement !== $('#find')) $('#find').value = state.q;
  $('#clear').hidden = !filtered();
  const side = channels.sideHTML(state.projects);
  $('#side').hidden = !side;
  setHTML($('#side'), side);
  setHTML($('#channels'), channels.stripHTML(state.projects));
}
const filtered = () => Boolean(talks.isPicked() || state.q.trim() || state.stage || state.tag || state.batch || channels.isPicked());
function drawAll() {
  const making = talks.isOpen(); // a scholar's talks are looked at, in place of the reels
  talks.draw(state.projects, jobLine);
  renderTools();
  if (making) $('#tools').hidden = true;
  for (const id of ['channels', 'batches', 'projects']) $(`#${id}`).hidden = making;
  renderBatches();
  render();
  renderSeoBar();
  if (making) $('#seo-bulk').hidden = true;
}
function show(change = {}) { // something in the toolbar was changed
  Object.assign(state, change);
  state.cards = null;
  drawAll();
}
function clearAll() {
  channels.pick(null);
  talks.pickNone();
  setGroup(null);
  $('#find').value = '';
  show({ q: '', stage: '', batch: null });
}

$('#find').addEventListener('input', (e) => show({ q: e.target.value }));
$('#stage').addEventListener('change', (e) => show({ stage: e.target.value }));
$('#group').addEventListener('change', (e) => { setGroup(e.target.value); show(); });
$('#sort').addEventListener('change', (e) => { localStorage.setItem('rgSort', e.target.value); show({ sort: e.target.value }); });
$('#clear').addEventListener('click', clearAll);
$('#channels').addEventListener('click', (e) => {
  const b = e.target.closest('[data-channel]');
  if (!b) return;
  channels.pick(b.dataset.channel, state.projects);
  show();
  $(`#channels [data-channel="${b.dataset.channel}"]`)?.focus();
});
$('#side').addEventListener('click', (e) => {
  const b = e.target.closest('[data-side]');
  if (!b) return;
  channels.setSide(b.dataset.side);
  show();
  $(`#side [data-side="${b.dataset.side}"]`)?.focus();
});
document.addEventListener('keydown', (e) => {
  if (e.key !== '/' || $('#home').hidden || $('dialog[open]') || /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) return;
  e.preventDefault();
  const find = $(talks.isOpen() ? '#tk-find' : '#find');
  find?.focus();
  find?.select();
});
// a channel's picture that can't be loaded any more: its first letter stays
document.addEventListener('error', (e) => { if (e.target.matches?.('.lb-face img')) e.target.remove(); }, true);

async function finishTag(input, save) {
  const id = Number(input.closest('.proj').dataset.id);
  const p = state.projects.find((x) => x.id === id);
  state.tagging = null;
  const add = input.value.split(',').map((x) => x.trim()).filter(Boolean);
  input.blur();
  if (save && add.length) {
    try {
      await send(`/projects/${id}/tags`, 'PUT', { tags: [...(p.tags || []), ...add] });
    } catch (err) { toast(err.message, { bad: true }); }
  }
  refresh();
}
$('#projects').addEventListener('keydown', (e) => {
  if (!e.target.classList.contains('tag-input')) return;
  if (e.key === 'Enter') finishTag(e.target, true);
  if (e.key === 'Escape') finishTag(e.target, false);
});
$('#projects').addEventListener('focusout', (e) => {
  if (e.target.classList.contains('tag-input') && state.tagging) finishTag(e.target, true);
});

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
  if (b) show({ batch: b.dataset.batch ? Number(b.dataset.batch) : null });
});

const bulkDone = (batchId) => { clearAll(); state.batch = batchId; refresh(); }; // the new drafts are shown, whatever was looked at
$('#bulk-open').addEventListener('click', () => openBulk({ onDone: bulkDone }));
// Footage Analyzer → Downloads → "Bucket" links to /reel-generator#bucket: open the bulk panel on the bucket
if (location.hash === '#bucket') {
  history.replaceState(null, '', location.pathname);
  openBulk({ onDone: bulkDone, view: 'bucket' });
}

/* ---------- YouTube SEO for many reels ---------- */
const SEO_RESEARCH = 'rgSeoResearch'; // shared with the SEO panel
const plain = (s) => (s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/['’]/g, '').replace(/[-_]+/g, ' ');
/* The reels on the list, in its order. A search looks at the name, groups, file and what it is called on the channels. */
function shownReels() {
  const words = plain(state.q).split(/\s+/).filter(Boolean);
  const out = state.projects.filter((p) => {
    if (state.batch && p.batch_id !== state.batch) return false;
    if (state.tag && !(p.tags || []).includes(state.tag)) return false;
    if (!inStage(p, state.stage) || !channels.fits(p.id) || !talks.fits(p.id)) return false;
    if (!words.length) return true;
    const all = plain([p.name, ...(p.tags || []), p.source_name, p.last_export_path?.split('/').pop(), ...channels.placesOf(p.id).map((u) => u.title)].join(' '));
    return words.every((w) => all.includes(w));
  });
  const by = { edited: (a, b) => b.updated_at - a.updated_at, name: (a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }), long: (a, b) => b.duration - a.duration }[state.sort];
  return by ? out.sort(by) : out;
}
const noSpeech = (p) => p.speech === 'no_speech' || (p.stage === 'failed' && !p.segments);
const pendingSeo = () => state.active.filter((j) => j.kind === 'seo');

function renderSeoBar() {
  const shown = shownReels();
  const btn = $('#seo-bulk');
  btn.hidden = !shown.length;
  $('#seo-bulk-label').textContent = filtered() ? `Write SEO for ${shown.length === 1 ? 'this reel' : `these ${shown.length} reels`}…` : 'Write SEO for all reels…';
  const jobs = pendingSeo();
  const running = jobs.find((j) => j.status === 'running');
  $('#seo-progress').innerHTML = jobs.length
    ? `<span class="spin" aria-hidden="true"></span><span>${running ? `Writing SEO for “${esc(running.project_name)}”` : 'Waiting to write SEO'} · ${jobs.length} left</span>
       <button type="button" class="btn small ghost" id="seo-stop">Stop</button>`
    : '';
}

function openSeoBulk() {
  const busy = new Set(pendingSeo().map((j) => j.project_id));
  const all = shownReels();
  const reels = all.filter((p) => !busy.has(p.id)); // the ones already in line stay there
  const had = reels.filter((p) => p.has_seo).length;
  const silent = reels.filter((p) => !p.has_seo && noSpeech(p)).length;
  const dlg = $('#seob');
  const overwrite = $('#seob-overwrite');
  const research = $('#seob-research');
  // SEO written before the latest fixes (and not edited by hand) can be written again without touching the rest
  const old = reels.filter((p) => p.has_seo && p.seo_old && !p.seo_edited && !noSpeech(p)).length;
  const oldEdited = reels.filter((p) => p.has_seo && p.seo_old && p.seo_edited).length;
  const outdated = $('#seob-outdated');
  $('#seob-outdated-row').hidden = !old;
  outdated.checked = old > 0;
  $('#seob-outdated-text').innerHTML = `Write it again for the ${old} written before the latest SEO fixes
    <small class="muted">Their tags may still have footage words, and the main phrase was never checked against real searches.${oldEdited ? ` ${oldEdited} more you edited by hand ${oldEdited === 1 ? 'is' : 'are'} left alone.` : ''}</small>`;
  overwrite.checked = false;
  research.checked = localStorage.getItem(SEO_RESEARCH) !== '0';
  $('#seob-title').textContent = `Write YouTube SEO for ${filtered() ? `the ${all.length} shown reel${all.length === 1 ? '' : 's'}` : 'all reels'}`;
  $('#seob-text').textContent = 'Each reel gets a title, description, tags and hashtags written from what is said in it, '
    + 'in the narration\'s language. They are written one after another in the background: you can keep working.';
  const update = () => {
    const again = (p) => outdated.checked && p.seo_old && !p.seo_edited;
    const todo = reels.filter((p) => !noSpeech(p) && (overwrite.checked || !p.has_seo || again(p))).length;
    const kept = reels.filter((p) => p.has_seo && !again(p)).length;
    $('#seob-counts').innerHTML = [
      `<li><b>${todo}</b> reel${todo === 1 ? '' : 's'} to write</li>`,
      kept && !overwrite.checked ? `<li>${kept} already ha${kept === 1 ? 's' : 've'} SEO: left as ${kept === 1 ? 'it is' : 'they are'}</li>` : '',
      silent ? `<li>${silent} without speech: left out</li>` : '',
      busy.size && all.some((p) => busy.has(p.id)) ? `<li>${all.filter((p) => busy.has(p.id)).length} already being written</li>` : '',
    ].join('');
    $('#seob-time').textContent = todo ? `About ${Math.max(1, Math.round((todo * 15) / 60))} min with the AI on this Mac.` : '';
    $('#seob-go').disabled = !todo;
    $('#seob-go').textContent = todo ? `Write SEO for ${todo} reel${todo === 1 ? '' : 's'}` : 'Nothing to write';
  };
  overwrite.onchange = update;
  outdated.onchange = update;
  update();
  const finish = () => { dlg.close(); $('#seob-form').onsubmit = null; };
  $('#seob-cancel').onclick = finish;
  $('#seob-form').onsubmit = async (e) => {
    e.preventDefault();
    localStorage.setItem(SEO_RESEARCH, research.checked ? '1' : '0');
    const ids = reels.filter((p) => !noSpeech(p)).map((p) => p.id);
    finish();
    try {
      const r = await send('/seo/bulk', 'POST', { project_ids: ids, overwrite: overwrite.checked, outdated: outdated.checked, research: research.checked });
      toast(r.queued ? `Writing SEO for ${r.queued} reel${r.queued === 1 ? '' : 's'} in the background` : 'Every reel already has SEO');
    } catch (err) { toast(err.message, { bad: true }); }
    refresh();
  };
  dlg.showModal();
}

$('#seo-bulk').addEventListener('click', openSeoBulk);
$('#seo-progress').addEventListener('click', async (e) => {
  if (!e.target.closest('#seo-stop')) return;
  try {
    const r = await send('/seo/stop', 'POST');
    toast(r.canceled ? `Stopped: ${r.canceled} reel${r.canceled === 1 ? '' : 's'} left without SEO` : 'Stopped');
  } catch (err) { toast(err.message, { bad: true }); }
  refresh();
});

function render() {
  const list = $('#projects');
  const shown = shownReels();
  $('#count').textContent = state.projects.length ? `${shown.length < state.projects.length && !talks.isOpen() ? `${shown.length} of ` : ''}${state.projects.length}` : '';
  drop.classList.toggle('slim', state.projects.length > 0); // the steps are for the first time
  if (!state.projects.length) {
    state.cards = null;
    list.innerHTML = `<div class="empty-state"><span class="tile"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 18V6l11-2v12"/><circle cx="6" cy="18" r="3"/><circle cx="17" cy="16" r="3"/></svg></span>
      <h2>No reels yet</h2><p>Add a narration above. It is transcribed on this Mac, then matched with footage you already analyzed in Footage Analyzer.</p></div>`;
    return;
  }
  if (document.activeElement?.classList.contains('rename') || document.activeElement?.classList.contains('tag-input')) return; // don't redraw under the cursor
  if (!shown.length) {
    state.cards = null;
    list.innerHTML = `<div class="lb-none"><b>${channels.isPicked() && !state.q.trim() && !talks.isPicked() ? channels.noneText() : 'No reel matches'}</b><button type="button" class="btn small" data-clear>Show all reels</button></div>`;
    return;
  }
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
  $('.tag-input', list)?.focus();
}

async function act(e) {
  if (e.target.closest('[data-clear]')) { clearAll(); return; }
  const up = e.target.closest('[data-upload]');
  if (up?.dataset.upload) localStorage.setItem('pfYtAccount', up.dataset.upload); // Platforms opens on the channel looked at
  const btn = e.target.closest('[data-act]');
  if (!btn) return;
  const id = Number(btn.closest('[data-id]').dataset.id);
  const p = state.projects.find((x) => x.id === id);
  const act = btn.dataset.act;
  if (act === 'more') { openMenu(btn, p); return; }
  if (menu.contains(btn)) menu.hidePopover();
  if (!p) return; // deleted in the meantime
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
    } else if (act === 'tag') {
      state.tagging = id;
      render();
      return;
    } else if (act === 'untag') {
      await send(`/projects/${id}/tags`, 'PUT', { tags: (p.tags || []).filter((t) => t !== btn.dataset.tag) });
    } else if (act === 'groups') {
      state.opened.add(id);
      render();
      return;
    } else if (act === 'group') {
      setGroup(btn.dataset.tag);
      show();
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
}
$('#projects').addEventListener('click', act);
menu.addEventListener('click', act);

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

talks.bind({ redraw: () => show(), refresh });
loadStatus();
route();
