/* Reel Generator: the list of reels (upload narrations, watch them get transcribed and matched to footage)
   and the router between it and the editor (#/p/<id>). */
import {
  $, API, STAGES, ago, api, askExport, clock, exportName, confirmBox, esc, ownStill, send, thumb, timeLeft, toast,
} from './common.js';
import { openEditor, closeEditor } from './editor.js';
import { openBulk } from './bulk.js';

const state = { projects: [], active: [], batches: [], batch: null, status: null, timer: 0, renaming: null, cards: null,
  where: {}, whereAt: 0, // where: project id -> its uploads (Platforms), looked up every 30 s
  tags: [], tag: localStorage.getItem('rgGroup') || null, tagging: null }; // groups; the one shown; the reel getting one

async function loadWhere() {
  if (Date.now() - state.whereAt < 30000) return;
  state.whereAt = Date.now();
  try {
    const r = await fetch('/api/platforms/map');
    if (!r.ok) return;
    const m = await r.json();
    state.where = Object.fromEntries(m.reels.filter((x) => x.uploads.length).map((x) => [x.project_id, x.uploads]));
  } catch { /* Platforms isn't there: no markers */ }
}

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
      api('/tags').catch(() => ({ tags: [] })), loadWhere()]);
    state.projects = data.projects;
    state.active = data.active;
    state.batches = b.batches;
    state.tags = g.tags;
    if (state.batch && !state.batches.some((x) => x.id === state.batch)) state.batch = null;
    if (state.tag && !state.tags.some((t) => t.name === state.tag)) setGroup(null);
    renderGroups();
    renderBatches();
    render();
    renderSeoBar();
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

const SITE = { youtube: 'YouTube', facebook: 'Facebook', instagram: 'Instagram', tiktok: 'TikTok' }; // the map's platform → its name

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
  if (!note && p.jobs?.seo?.status === 'failed' && !p.has_seo) note = `SEO not written: ${esc(p.jobs.seo.error || '')}`;
  if (p.has_seo && p.seo_old) meta.push('<span class="seo-done old" title="Written before the latest SEO fixes: open the reel, press SEO, then Write everything again (or use Write SEO for all reels)">SEO ↻</span>');
  else if (p.has_seo) meta.push('<span class="seo-done" title="YouTube SEO written: open the reel and press SEO">SEO ✓</span>');
  const ups = (state.where[p.id] || []).filter((u) => u.status !== 'failed');
  if (ups.length) {
    const site = (u) => SITE[u.platform] || 'YouTube';
    const where = [...new Set(ups.map((u) => `${u.account || site(u)} (${site(u)})${u.status === 'done' ? '' : ', uploading'}`))];
    const sites = [...new Set(ups.map(site))]; // YouTube first, then Facebook, as the map lists them
    sites.sort((a, b) => Object.values(SITE).indexOf(a) - Object.values(SITE).indexOf(b));
    meta.push(`<a class="seo-done" href="/platforms" title="Uploaded to: ${esc(where.join(', '))}. See where each reel is on Platforms.">On ${esc(sites.join(' & '))}${ups.length > 1 ? ` ×${ups.length}` : ''}</a>`);
  }
  if (p.original) meta.push('<span class="own-mark" title="This reel keeps its own video: no library footage is matched">Original video</span>');
  if (!note && p.speech === 'no_speech' && !p.clips) note = 'No speech found';
  const busy = ['waiting', 'transcribing', 'transcribed', 'suggesting'].includes(p.stage);
  const canOpen = !busy || p.segments;
  const name = state.renaming === p.id
    ? `<input class="rename" value="${esc(p.name)}" maxlength="120" aria-label="New name">`
    : `<h3 class="proj-name">${canOpen ? `<a href="#/p/${p.id}">${esc(p.name)}</a>` : esc(p.name)}</h3>`;
  const art = p.cover === 0 ? `<img src="${ownStill(p.id)}" alt="" loading="lazy">` : p.cover
    ? `<img src="${thumb(p.cover)}" alt="" loading="lazy">`
    : '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12h2l2-6 3 12 3-9 2 3h4"/></svg>';
  return `<article class="proj" data-id="${p.id}">
    <a class="proj-art ${p.cover ? '' : 'empty'}" ${canOpen ? `href="#/p/${p.id}"` : ''} tabindex="-1" aria-hidden="true">${art}</a>
    <div class="proj-main">
      ${name}
      <p class="meta">${meta.join(' · ')}</p>
      <p class="stage-line"><span class="badge ${st.tone}">${busy ? '<span class="dot"></span>' : ''}${st.label}</span>${note ? `<span class="note">${note}</span>` : ''}</p>
      ${groupLine(p)}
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

/* ---------- groups ---------- */
function setGroup(name) {
  state.tag = name || null;
  if (state.tag) localStorage.setItem('rgGroup', state.tag); else localStorage.removeItem('rgGroup');
}

/* The groups a reel is in (click one to see only that group), and adding one. */
function groupLine(p) {
  const tags = p.tags || [];
  const adding = state.tagging === p.id;
  if (!tags.length && !adding) {
    return `<p class="group-line"><button type="button" class="tag-add" data-act="tag" title="Put this reel in a group">+ Group</button></p>`;
  }
  return `<p class="group-line">${tags.map((t) => `<span class="tagchip ${state.tag === t ? 'on' : ''}"><button type="button" class="tag-name" data-act="group" data-tag="${esc(t)}" title="Show only this group">${esc(t)}</button><button type="button" data-act="untag" data-tag="${esc(t)}" aria-label="Take this reel out of ${esc(t)}" title="Take it out of this group">×</button></span>`).join('')}
    ${adding ? `<input class="tag-input" list="tag-list" maxlength="40" placeholder="Group name, Return" aria-label="Add a group">`
    : `<button type="button" class="tag-add" data-act="tag" title="Put this reel in another group">+</button>`}</p>`;
}

/* The group filter above the list. */
function renderGroups() {
  const el = $('#groups');
  if (!state.tags.length) { el.innerHTML = ''; return; }
  el.innerHTML = `<span class="groups-label">Groups</span>
    <button type="button" class="gchip ${state.tag ? '' : 'on'}" data-group="">All</button>
    ${state.tags.map((t) => `<button type="button" class="gchip ${state.tag === t.name ? 'on' : ''}" data-group="${esc(t.name)}">${esc(t.name)} <small>${t.count}</small></button>`).join('')}
    <datalist id="tag-list">${state.tags.map((t) => `<option value="${esc(t.name)}"></option>`).join('')}</datalist>`;
}

$('#groups').addEventListener('click', (e) => {
  const b = e.target.closest('[data-group]');
  if (!b) return;
  setGroup(b.dataset.group);
  state.cards = null;
  renderGroups();
  render();
  renderSeoBar();
});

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
  if (!b) return;
  state.batch = b.dataset.batch ? Number(b.dataset.batch) : null;
  state.cards = null;
  renderBatches();
  render();
  renderSeoBar();
});

const bulkDone = (batchId) => { state.batch = batchId; state.cards = null; refresh(); };
$('#bulk-open').addEventListener('click', () => openBulk({ onDone: bulkDone }));
// Footage Analyzer → Downloads → "Bucket" links to /reel-generator#bucket: open the bulk panel on the bucket
if (location.hash === '#bucket') {
  history.replaceState(null, '', location.pathname);
  openBulk({ onDone: bulkDone, view: 'bucket' });
}

/* ---------- YouTube SEO for many reels ---------- */
const SEO_RESEARCH = 'rgSeoResearch'; // shared with the SEO panel
/* The reels on the list: one batch's and/or one group's, or all. */
const shownReels = () => state.projects.filter((p) => (!state.batch || p.batch_id === state.batch)
  && (!state.tag || (p.tags || []).includes(state.tag)));
const noSpeech = (p) => p.speech === 'no_speech' || (p.stage === 'failed' && !p.segments);
const pendingSeo = () => state.active.filter((j) => j.kind === 'seo');

function renderSeoBar() {
  const shown = shownReels();
  const btn = $('#seo-bulk');
  btn.hidden = !shown.length;
  const which = state.tag ? 'this group' : state.batch ? 'this batch' : 'all reels';
  $('#seo-bulk-label').textContent = `Write SEO for ${which}…`;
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
  $('#seob-title').textContent = `Write YouTube SEO for ${state.tag ? 'this group' : state.batch ? 'this batch' : 'all reels'}`;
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
  $('#count').textContent = state.projects.length ? `${shown.length < state.projects.length ? `${shown.length} of ` : ''}${state.projects.length}` : '';
  if (!state.projects.length) {
    state.cards = null;
    list.innerHTML = `<div class="empty-state"><span class="tile"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 18V6l11-2v12"/><circle cx="6" cy="18" r="3"/><circle cx="17" cy="16" r="3"/></svg></span>
      <h2>No reels yet</h2><p>Add a narration above. It is transcribed on this Mac, then matched with footage you already analyzed in Footage Analyzer.</p></div>`;
    return;
  }
  if (document.activeElement?.classList.contains('rename') || document.activeElement?.classList.contains('tag-input')) return; // don't redraw under the cursor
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
    } else if (act === 'tag') {
      state.tagging = id;
      render();
      return;
    } else if (act === 'untag') {
      await send(`/projects/${id}/tags`, 'PUT', { tags: (p.tags || []).filter((t) => t !== btn.dataset.tag) });
    } else if (act === 'group') {
      setGroup(btn.dataset.tag);
      state.cards = null;
      renderGroups();
      render();
      renderSeoBar();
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
