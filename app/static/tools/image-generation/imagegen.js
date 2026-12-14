/* Image Generation library: make pictures and YouTube thumbnails with ComfyUI on this Mac, keep them in a library,
   and hand them to the reel thumbnail editor (which adds the words).

   Four ways to make a picture:
     create     from a description
     reference  from 1–4 pictures and an instruction ("put this person in a mosque at sunset")
     style      a new picture, or one of yours redrawn, in the style of a picture you like
     thumbnail  a 16:9 YouTube thumbnail from what the video is about, its tone and vibe, with room for the title;
                or a new thumbnail from one you have */
import { esc } from '../../shared/html.js';
import { openThumbEditor } from '../../shared/thumb-editor.js';

const API = '/api/image-generation';
const $ = (s, el = document) => el.querySelector(s);
const MODES = {
  create: { label: 'From a description', note: 'Describe the picture' },
  reference: { label: 'From pictures', note: 'Change or combine pictures' },
  style: { label: 'Copy a style', note: 'The look of a picture you like' },
  thumbnail: { label: 'YouTube thumbnail', note: '16:9, room for the title' },
};
const SHAPES = { square: 'Square', wide: 'Wide 16:9', vertical: 'Vertical 9:16', portrait: 'Portrait 4:5' };
const SIDES = { left: 'Left', right: 'Right', top: 'Top', bottom: 'Bottom', '': 'None' };
const FILTERS = { all: 'All', made: 'Made here', added: 'Added', thumbnails: 'Thumbnails', favourites: 'Favourites' };
const TONE_NAMES = {
  calm: 'Calm', hopeful: 'Hopeful', heavy: 'Heavy', awe: 'Awe', devotional: 'Devotional', urgent: 'Urgent',
  joyful: 'Joyful', reflective: 'Reflective', tender: 'Tender',
};
const I = {
  x: '<svg class="ic" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>',
  plus: '<svg class="ic" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>',
  spark: '<svg class="ic" viewBox="0 0 24 24"><path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8zM19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z"/></svg>',
  star: '<svg class="ic" viewBox="0 0 24 24"><path d="M12 4l2.4 5 5.4.6-4 3.7 1.1 5.4L12 16l-4.9 2.7 1.1-5.4-4-3.7 5.4-.6z"/></svg>',
  eye: '<svg class="ic" viewBox="0 0 24 24"><path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/></svg>',
  again: '<svg class="ic" viewBox="0 0 24 24"><path d="M4 12a8 8 0 0114-5.3L20 9M20 4v5h-5M20 12a8 8 0 01-14 5.3L4 15M4 20v-5h5"/></svg>',
  reel: '<svg class="ic" viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="14" rx="2.5"/><path d="M3 9.5h18M7.5 5l2 4.5M13 5l2 4.5M10 13v3.5l3.2-1.75z"/></svg>',
  folder: '<svg class="ic" viewBox="0 0 24 24"><path d="M3.5 7.5a2 2 0 012-2h4l2 2h7a2 2 0 012 2v7a2 2 0 01-2 2h-13a2 2 0 01-2-2z"/></svg>',
  trash: '<svg class="ic" viewBox="0 0 24 24"><path d="M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12"/></svg>',
  dl: '<svg class="ic" viewBox="0 0 24 24"><path d="M12 4v12m0 0l-4-4m4 4l4-4M4 18v1a1 1 0 001 1h14a1 1 0 001-1v-1"/></svg>',
  ok: '<svg class="ic" viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
};

const st = {
  status: null, images: [], show: 'all', mode: 'create', busy: false, viewer: null, designBusy: false,
  form: { prompt: '', shape: 'square', count: 2, refs: [], style_ref: null, content_ref: null, base: null,
    tone: '', vibe: '', text_space: 'left', reel: null },
  picking: null, reels: null, reelFor: null,
};
const byId = (id) => st.images.find((im) => im.id === id);
const busyCount = () => st.images.filter((im) => im.status === 'queued' || im.status === 'running').length;

async function api(path, opts = {}) {
  const r = await fetch(API + path, opts);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `Error ${r.status}`);
  return data;
}
const post = (path, body) => api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body ?? {}) });

function toast(text, bad = false) {
  const t = $('#toast');
  t.textContent = text;
  t.classList.toggle('bad', bad);
  t.classList.add('show');
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.remove('show'), bad ? 7000 : 3500);
}

/* ---------- ComfyUI: the badge and the setup guide ---------- */

function renderEngine() {
  const c = st.status?.comfy;
  const el = $('#engine');
  if (!c) { el.innerHTML = ''; return; }
  const ready = c.running && !c.missing_files.length && !c.missing_nodes.length;
  const label = ready ? 'ComfyUI ready' : c.running ? 'ComfyUI needs files' : 'ComfyUI not running';
  el.innerHTML = `<button class="engine-btn ${ready ? 'ok' : 'warn'}" type="button" data-act="setup" title="${esc(c.url || '')}">
    <span class="dot"></span>${label}</button>`;
  renderSetup();
}

function renderSetup() {
  const c = st.status?.comfy;
  const box = $('#setup');
  const ready = c?.running && !c.missing_files.length && !c.missing_nodes.length;
  if (!c || (ready && !box.dataset.open)) { box.hidden = true; return; }
  box.hidden = false;
  const files = c.model.files;
  const missing = new Set((c.missing_files || []).map((f) => f.file));
  const fileRow = (f) => {
    const have = c.running && !missing.has(f.file);
    return `<li class="file ${have ? 'have' : ''}">
      <span class="file-state">${have ? I.ok : ''}</span>
      <div class="grow"><b>${esc(f.file)}</b> <span class="muted">${esc(f.kind)} · ${esc(f.size)}</span>
        <div class="muted small">Put it in <code>ComfyUI/models/${esc(f.folder)}/</code></div></div>
      ${have ? '<span class="chip ok">Found</span>' : `<a class="btn small" href="${esc(f.url)}" target="_blank" rel="noopener">Download</a>`}
    </li>`;
  };
  box.innerHTML = `
    <div class="setup-head">
      <div class="grow">
        <h2>${ready ? 'ComfyUI is ready' : c.running ? 'ComfyUI is running: it still needs the model files' : 'Set up ComfyUI on this Mac'}</h2>
        <p class="muted">${esc(c.model.name)} (${esc(c.model.licence)}, free for commercial use) makes the pictures. It runs on this Mac's GPU; nothing is sent anywhere.</p>
      </div>
      ${ready ? '<button class="icon-btn" type="button" data-act="setup-close" aria-label="Close">' + I.x + '</button>' : ''}
    </div>
    <ol class="steps">
      <li class="${c.running ? 'done' : ''}"><b>Install ComfyUI Desktop</b> for Apple Silicon from
        <a href="https://www.comfy.org/download" target="_blank" rel="noopener">comfy.org/download</a>, open it and finish its setup
        (choose <i>MPS</i> when it asks for the GPU). Keep the app open while you make pictures.
        ${c.running ? `<span class="chip ok">${I.ok} Running${c.version ? ` · v${esc(c.version)}` : ''}</span>` : `<span class="chip warn">Not found at ${esc((c.url ? [c.url] : c.candidates).join(' or '))}</span>`}</li>
      <li class="${c.running && !missing.size ? 'done' : ''}"><b>Download the three model files</b> (about 15.6 GB) into ComfyUI's models folder
        (ComfyUI Desktop: <i>Settings → About</i> shows where it is; usually <code>~/Documents/ComfyUI/models</code>).
        <ul class="files">${files.map(fileRow).join('')}</ul></li>
      <li><b>Check again</b> here once the files are in place. The first picture after ComfyUI starts takes a minute or two
        while the models load; after that a picture takes well under a minute.
        ${c.missing_nodes?.length ? `<p class="bad small">This ComfyUI is too old for FLUX.2 (it lacks ${esc(c.missing_nodes.slice(0, 4).join(', '))}): update it from its menu.</p>` : ''}</li>
    </ol>
    <div class="setup-foot">
      <button class="btn primary" type="button" data-act="recheck">${I.again}Check again</button>
      <details class="addr"><summary class="muted small">ComfyUI at another address?</summary>
        <div class="addr-row"><input id="comfy-url" class="field" placeholder="http://127.0.0.1:8188" value="${esc(c.url && c.url !== (c.candidates || [])[0] ? c.url : '')}" aria-label="ComfyUI address">
        <button class="btn small" type="button" data-act="save-url">Use</button></div>
        <p class="muted small">Only addresses on this Mac. Empty: try 127.0.0.1:8000 (ComfyUI Desktop) and 127.0.0.1:8188.</p>
      </details>
    </div>`;
}

async function loadStatus() {
  try {
    st.status = await api('/status');
  } catch (e) {
    st.status = null;
    $('#engine').innerHTML = `<span class="chip warn">${esc(e.message)}</span>`;
    return;
  }
  renderEngine();
}

/* ---------- the form ---------- */

function renderModes() {
  $('#modes').innerHTML = Object.entries(MODES).map(([k, m]) => `
    <button type="button" role="tab" class="mode ${st.mode === k ? 'on' : ''}" aria-selected="${st.mode === k}" data-mode="${k}">
      <b>${m.label}</b><small>${m.note}</small></button>`).join('');
}

function slot(id, label, { remove = true, hint = '' } = {}) {
  const im = id ? byId(id) : null;
  if (im) {
    return `<div class="slot filled"><img src="${esc(im.small)}" alt="">
      ${remove ? `<button type="button" class="slot-x" data-unpick="${label}" data-id="${id}" aria-label="Remove">${I.x}</button>` : ''}</div>`;
  }
  return `<button type="button" class="slot" data-pick="${label}">${I.plus}<span>${hint || 'Choose'}</span></button>`;
}

function renderForm() {
  const f = st.form;
  const m = st.mode;
  const shape = m === 'thumbnail' ? '' : `
    <div class="row"><span class="lbl">Shape</span><div class="seg">${Object.entries(SHAPES).map(([k, v]) =>
      `<button type="button" class="${f.shape === k ? 'on' : ''}" data-shape="${k}">${v}</button>`).join('')}</div></div>`;
  const count = `<div class="row"><span class="lbl">How many</span><div class="seg">${[1, 2, 3, 4].map((n) =>
    `<button type="button" class="${f.count === n ? 'on' : ''}" data-count="${n}">${n}</button>`).join('')}</div></div>`;
  let body = '';
  if (m === 'create') {
    body = `<label class="fld"><span class="lbl">Describe the picture</span>
      <textarea id="f-prompt" rows="5" maxlength="1500" placeholder="A quiet mosque courtyard at dawn, soft golden light through arches, a single lantern, cinematic photo">${esc(f.prompt)}</textarea></label>`;
  } else if (m === 'reference') {
    body = `<div class="fld"><span class="lbl">Pictures to start from <span class="muted">(up to 4: a person, a place, an object…)</span></span>
        <div class="slots">${f.refs.map((id) => slot(id, 'refs')).join('')}${f.refs.length < 4 ? slot(null, 'refs', { hint: 'Add a picture' }) : ''}</div></div>
      <label class="fld"><span class="lbl">What to do with them</span>
      <textarea id="f-prompt" rows="4" maxlength="1500" placeholder="Make it night with a full moon and lanterns · Put the man from picture 1 in the place from picture 2 · Change the sky to a stormy sunset">${esc(f.prompt)}</textarea></label>`;
  } else if (m === 'style') {
    const sd = f.style_ref ? byId(f.style_ref)?.design : null;
    body = `<div class="pair">
        <div class="fld"><span class="lbl">The style to copy</span>${slot(f.style_ref, 'style_ref', { hint: 'A picture you like' })}</div>
        <div class="fld"><span class="lbl">Redraw this picture <span class="muted">(optional)</span></span>${slot(f.content_ref, 'content_ref', { hint: 'Your picture' })}</div>
      </div>
      ${sd ? `<p class="design-line">${I.eye}<span>${esc(sd.summary || '')}</span></p>` : f.style_ref ? '<p class="muted small">Its design is read by the vision model when the picture is made (or open it in the library to read it now).</p>' : ''}
      <label class="fld"><span class="lbl">${f.content_ref ? 'Anything to change' : 'What the new picture shows'} <span class="muted">${f.content_ref ? '(optional)' : ''}</span></span>
      <textarea id="f-prompt" rows="3" maxlength="1500" placeholder="${f.content_ref ? 'Make the sky warmer' : 'An old man reading the Quran by a window'}">${esc(f.prompt)}</textarea></label>`;
  } else {
    const reel = f.reel;
    body = `<div class="fld"><span class="lbl">The video is about</span>
        <textarea id="f-prompt" rows="3" maxlength="1500" placeholder="The difference between the highest and the lowest level in Jannah">${esc(f.prompt)}</textarea>
        <button type="button" class="link small" data-act="from-reel">${I.reel}${reel ? `From “${esc(reel.name)}”: choose another reel` : 'Fill in from a reel'}</button></div>
      <div class="fld"><span class="lbl">Tone</span><div class="tones">${Object.entries(TONE_NAMES).map(([k, v]) =>
        `<button type="button" class="tone ${f.tone === k ? 'on' : ''}" data-tone="${k}" title="${esc(st.status?.tones?.[k] || '')}">${v}</button>`).join('')}</div></div>
      <label class="fld"><span class="lbl">Vibe and details <span class="muted">(optional)</span></span>
        <input id="f-vibe" class="field" maxlength="300" value="${esc(f.vibe)}" placeholder="desert at night, a lone traveller, stars, deep blue and gold"></label>
      <div class="row"><span class="lbl">Room for the title</span><div class="seg">${Object.entries(SIDES).map(([k, v]) =>
        `<button type="button" class="${f.text_space === k ? 'on' : ''}" data-side="${k}">${v}</button>`).join('')}</div></div>
      <div class="fld"><span class="lbl">Start from a thumbnail you have <span class="muted">(optional: a new one with its feel)</span></span>${slot(f.base, 'base', { hint: 'A thumbnail' })}</div>`;
  }
  const ready = st.status?.comfy?.running && !st.status.comfy.missing_files.length;
  $('#make').innerHTML = `${body}${shape}${count}
    <div class="make-foot">
      <button class="btn primary big" type="submit" ${st.busy ? 'disabled' : ''}>${I.spark}${st.busy ? 'Adding…' : `Make ${f.count > 1 ? `${f.count} pictures` : 'the picture'}`}</button>
      ${ready ? '' : '<p class="muted small">ComfyUI isn’t ready yet: pictures wait in the queue until it is.</p>'}
      ${m === 'thumbnail' ? '<p class="muted small">The picture has no words: add the title in the reel’s thumbnail editor (“Use for a reel thumbnail”).</p>' : ''}
    </div>`;
}

function readForm() {
  const p = $('#f-prompt');
  if (p) st.form.prompt = p.value;
  const v = $('#f-vibe');
  if (v) st.form.vibe = v.value;
}

async function submit() {
  readForm();
  const f = st.form;
  const body = { mode: st.mode, prompt: f.prompt.trim(), shape: f.shape, count: f.count };
  if (st.mode === 'reference') body.refs = f.refs;
  if (st.mode === 'style') Object.assign(body, { style_ref: f.style_ref, refs: f.content_ref ? [f.content_ref] : [] });
  if (st.mode === 'thumbnail') Object.assign(body, { tone: f.tone, vibe: f.vibe.trim(), text_space: f.text_space, base: f.base, project_id: f.reel?.id ?? null });
  st.busy = true;
  renderForm();
  try {
    const r = await post('/generate', body);
    toast(r.ids.length > 1 ? `${r.ids.length} pictures added to the queue` : 'Added to the queue');
    st.show = st.mode === 'thumbnail' && st.show === 'thumbnails' ? 'thumbnails' : 'all';
    await loadImages();
  } catch (e) {
    toast(e.message, true);
  }
  st.busy = false;
  renderForm();
}

/* ---------- the library ---------- */

function card(im) {
  const going = im.status === 'queued' || im.status === 'running';
  const ratio = im.width && im.height ? `${im.width} / ${im.height}` : '1';
  const pic = im.small ? `<img src="${esc(im.small)}" alt="" loading="lazy">` : '';
  const over = going
    ? `<div class="over"><span class="spin"></span><span>${esc(im.status === 'queued' && !im.step ? 'Waiting' : im.step || 'Working')}</span></div>`
    : im.status === 'failed' ? `<div class="over bad"><b>Couldn’t make it</b><span>${esc((im.error || '').slice(0, 140))}</span></div>` : '';
  return `<button type="button" class="pic ${im.status}" data-open="${im.id}" style="aspect-ratio:${ratio}" title="${esc(im.title || '')}">
    ${pic}${over}
    <span class="pic-tags">${im.kind === 'added' ? '<span class="tag">Added</span>' : im.mode === 'thumbnail' ? '<span class="tag">Thumbnail</span>' : ''}${im.favourite ? `<span class="tag fav">${I.star}</span>` : ''}</span>
  </button>`;
}

function renderGrid() {
  $('#filters').innerHTML = Object.entries(FILTERS).map(([k, v]) =>
    `<button type="button" class="filter ${st.show === k ? 'on' : ''}" data-show="${k}">${v}</button>`).join('');
  const n = busyCount();
  const q = $('#queue');
  q.hidden = !n;
  if (n) {
    const c = st.status?.comfy;
    const why = c && !c.running ? ' · waiting for ComfyUI' : '';
    q.innerHTML = `<span class="spin"></span><b>${n} picture${n > 1 ? 's' : ''} in the queue</b><span class="muted">${why}</span>
      <span class="grow"></span><button class="btn small" type="button" data-act="cancel-all">Stop all</button>`;
  }
  const list = st.images;
  $('#grid').innerHTML = list.length ? list.map(card).join('') : `
    <div class="empty-state">
      <span class="tile">${I.spark}</span>
      <h2>${st.show === 'all' ? 'Nothing here yet' : 'No pictures here'}</h2>
      <p>${st.show === 'all' ? 'Make a picture on the left, or add pictures to start from: references, styles you like, thumbnails to remake. You can also drop them on this page.' : 'Pictures show here as you make or add them.'}</p>
    </div>`;
}

async function loadImages() {
  try {
    const r = await api(`/images?show=${st.show}`);
    st.images = r.images;
  } catch (e) {
    toast(e.message, true);
  }
  renderGrid();
  if (st.viewer) renderViewer();
  if (st.picking) renderPicker();
  schedule();
}

let timer = 0;
function schedule() {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    if (document.hidden) return schedule();
    if (busyCount()) await loadImages();
    else schedule();
  }, busyCount() ? 1500 : 10000);
}

async function addFiles(files, pickFor = null) {
  const list = [...files].filter((f) => /^image\/(png|jpeg|webp)$/.test(f.type));
  if (!list.length) { toast('Add PNG, JPEG or WebP pictures.', true); return; }
  const fd = new FormData();
  list.forEach((f) => fd.append('files', f, f.name));
  try {
    const r = await api('/images', { method: 'POST', body: fd });
    if (r.skipped.length) toast(`Not added: ${r.skipped.map((s) => s.file).join(', ')} (${r.skipped[0].reason})`, true);
    else toast(r.added.length > 1 ? `${r.added.length} pictures added` : 'Picture added');
    if (st.show !== 'all' && st.show !== 'added') st.show = 'all';
    await loadImages();
    if (pickFor && r.added.length) {
      r.added.forEach((im) => choose(pickFor, im.id));
      closeDialog('#picker');
    }
  } catch (e) {
    toast(e.message, true);
  }
}

/* ---------- choosing a picture ---------- */

function openPicker(field) {
  st.picking = field;
  $('#picker-title').textContent = { refs: 'Choose a picture to start from', style_ref: 'Choose the style to copy',
    content_ref: 'Choose the picture to redraw', base: 'Choose a thumbnail to start from' }[field] || 'Choose a picture';
  renderPicker();
  $('#picker').showModal();
}

function renderPicker() {
  const ready = st.images.filter((im) => im.status === 'done' && im.small);
  const used = new Set([...st.form.refs, st.form.style_ref, st.form.content_ref, st.form.base].filter(Boolean));
  $('#picker-grid').innerHTML = ready.length ? ready.map((im) => `
    <button type="button" class="pic ${used.has(im.id) ? 'used' : ''}" data-choose="${im.id}" style="aspect-ratio:${im.width} / ${im.height}">
      <img src="${esc(im.small)}" alt="" loading="lazy"></button>`).join('')
    : '<p class="muted">No pictures in the library yet: add one from this Mac.</p>';
}

function choose(field, id) {
  const f = st.form;
  if (field === 'refs') { if (!f.refs.includes(id) && f.refs.length < 4) f.refs.push(id); }
  else f[field] = id;
  if (field === 'style_ref' || field === 'base') readDesignSoon(id);
  renderForm();
}

/* The design of a style picture is read as soon as it is chosen (it's kept), so the line under it shows what was seen. */
async function readDesignSoon(id) {
  const im = byId(id);
  if (!im || im.design) return;
  try {
    const r = await post(`/images/${id}/design`);
    Object.assign(im, r.image);
    renderForm();
  } catch { /* read when the picture is made */ }
}

/* ---------- one picture ---------- */

function renderViewer() {
  const im = byId(st.viewer);
  const dlg = $('#viewer');
  if (!im) { if (dlg.open) dlg.close(); return; }
  const going = im.status === 'queued' || im.status === 'running';
  const d = im.design;
  const req = im.request || {};
  const facts = [
    im.width && `${im.width} × ${im.height}`,
    im.kind === 'made' && MODES[im.mode]?.label,
    im.kind === 'made' && req.tone && TONE_NAMES[req.tone],
    im.seed != null && im.kind === 'made' && `seed ${im.seed}`,
    im.seconds && `${Math.round(im.seconds)} s`,
  ].filter(Boolean);
  const refs = (im.refs || []).map(byId).filter(Boolean);
  dlg.innerHTML = `
    <div class="vw">
      <div class="vw-pic">${im.url ? `<img src="${esc(im.url)}" alt="">` : going ? `<div class="over"><span class="spin"></span><span>${esc(im.step || 'Waiting')}</span></div>` : `<div class="over bad"><b>Couldn’t make it</b><span>${esc(im.error || '')}</span></div>`}</div>
      <aside class="vw-side">
        <header class="vw-head">
          <input id="vw-title" class="vw-title" value="${esc(im.title || '')}" maxlength="120" aria-label="Name">
          <button class="icon-btn fav ${im.favourite ? 'on' : ''}" type="button" data-act="fav" aria-label="Favourite" title="Favourite">${I.star}</button>
          <button class="icon-btn" type="button" data-close aria-label="Close">${I.x}</button>
        </header>
        <p class="muted small">${facts.map(esc).join(' · ')}</p>
        ${im.status === 'done' ? `<div class="vw-acts">
          ${im.width > im.height ? `<button class="btn primary" type="button" data-act="to-reel">${I.reel}Use for a reel thumbnail</button>` : ''}
          <button class="btn" type="button" data-act="use-ref">Start from this</button>
          <button class="btn" type="button" data-act="use-style">Copy its style</button>
          ${im.width > im.height ? '<button class="btn" type="button" data-act="use-base">New thumbnail like this</button>' : ''}
          ${im.kind === 'made' ? `<button class="btn" type="button" data-act="again">${I.again}Make again</button>` : ''}
        </div>` : going ? '<div class="vw-acts"><button class="btn" type="button" data-act="cancel">Stop</button></div>'
          : im.kind === 'made' ? `<div class="vw-acts"><button class="btn" type="button" data-act="again">${I.again}Try again</button></div>` : ''}
        ${refs.length ? `<div class="vw-sec"><h3>Made from</h3><div class="vw-refs">${refs.map((r) => `<button type="button" data-open="${r.id}"><img src="${esc(r.small)}" alt=""></button>`).join('')}</div></div>` : ''}
        ${im.prompt ? `<div class="vw-sec"><h3>What the model was told</h3><p class="prompt">${esc(im.prompt)}</p>
          <button class="link small" type="button" data-act="reuse">Use this description</button></div>` : ''}
        ${im.status === 'done' ? `<div class="vw-sec"><h3>Design and style</h3>
          ${d ? `<p>${esc(d.summary)}</p><dl class="design">
            ${[['Style', d.style], ['Lighting', d.lighting], ['Mood', d.mood], ['Composition', d.composition], ['Background', d.background], ['Text on it', d.text]]
              .filter(([, v]) => v).map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join('')}
            ${d.palette?.length ? `<dt>Colours</dt><dd>${d.palette.map(esc).join(', ')}</dd>` : ''}
          </dl><button class="link small" type="button" data-act="design-again">Read again</button>`
          : `<p class="muted small">The vision model on this Mac reads its style, colours, light and layout, so the look can be carried to other pictures.</p>
             <button class="btn small" type="button" data-act="design" ${st.designBusy ? 'disabled' : ''}>${st.designBusy ? '<span class="spin sm"></span>Reading…' : `${I.eye}Read its design`}</button>`}
        </div>` : ''}
        <footer class="vw-foot">
          ${im.url ? `<a class="btn small" href="${esc(im.url)}" download="${esc((im.title || 'picture').replace(/[^\w\- ]+/g, '').slice(0, 60) || 'picture')}">${I.dl}Save a copy</a>
          <button class="btn small" type="button" data-act="reveal">${I.folder}Show in Finder</button>` : ''}
          <span class="grow"></span>
          <button class="btn small danger" type="button" data-act="delete">${I.trash}Delete</button>
        </footer>
      </aside>
    </div>`;
  if (!dlg.open) dlg.showModal();
}

async function viewerAct(act) {
  const im = byId(st.viewer);
  if (!im) return;
  const f = st.form;
  const use = (mode, fn) => { st.mode = mode; fn(); renderModes(); renderForm(); closeDialog('#viewer'); $('#make').scrollIntoView({ behavior: 'smooth', block: 'start' }); };
  try {
    if (act === 'fav') { Object.assign(im, await api(`/images/${im.id}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ favourite: !im.favourite }) })); renderViewer(); renderGrid(); }
    else if (act === 'use-ref') use('reference', () => { if (!f.refs.includes(im.id)) f.refs = [...f.refs, im.id].slice(-4); });
    else if (act === 'use-style') use('style', () => { f.style_ref = im.id; readDesignSoon(im.id); });
    else if (act === 'use-base') use('thumbnail', () => { f.base = im.id; });
    else if (act === 'reuse') use(im.mode || 'create', () => {
      const r = im.request || {};
      Object.assign(f, { prompt: r.prompt || im.prompt || '', shape: r.shape || f.shape });
      if (r.mode === 'thumbnail') Object.assign(f, { tone: r.tone || '', vibe: r.vibe || '', text_space: r.text_space ?? 'left', base: r.base || null });
      if (r.mode === 'reference') f.refs = (r.refs || []).filter(byId);
      if (r.mode === 'style') Object.assign(f, { style_ref: r.style_ref || null, content_ref: (r.refs || [])[0] || null });
    });
    else if (act === 'again') { await post(`/images/${im.id}/again`); toast('Added to the queue'); await loadImages(); }
    else if (act === 'cancel') { await post(`/images/${im.id}/cancel`); await loadImages(); }
    else if (act === 'reveal') await post(`/images/${im.id}/reveal`);
    else if (act === 'delete') {
      if (!confirm('Delete this picture from the library? Its file is removed too.')) return;
      await api(`/images/${im.id}`, { method: 'DELETE' });
      for (const k of ['style_ref', 'content_ref', 'base']) if (f[k] === im.id) f[k] = null;
      f.refs = f.refs.filter((id) => id !== im.id);
      closeDialog('#viewer');
      await loadImages();
      renderForm();
    } else if (act === 'design' || act === 'design-again') {
      st.designBusy = true;
      renderViewer();
      try {
        const r = await post(`/images/${im.id}/design${act === 'design-again' ? '?again=true' : ''}`);
        Object.assign(im, r.image);
      } finally {
        st.designBusy = false;
        renderViewer();
        renderForm();
      }
    } else if (act === 'to-reel') { st.reelFor = 'thumbnail'; await openReels(); }
  } catch (e) {
    toast(e.message, true);
  }
}

/* ---------- reels ---------- */

async function openReels() {
  $('#reels-q').value = '';
  $('#reels-title').textContent = st.reelFor === 'thumbnail' ? 'Use for which reel’s thumbnail?' : 'Fill in from which reel?';
  $('#reels-list').innerHTML = '<p class="muted"><span class="spin sm"></span> Loading reels…</p>';
  $('#reels').showModal();
  try {
    st.reels = (await api('/reels')).reels;
  } catch (e) {
    st.reels = [];
    toast(e.message, true);
  }
  renderReels();
}

function renderReels() {
  const q = $('#reels-q').value.trim().toLowerCase();
  const list = (st.reels || []).filter((r) => !q || `${r.name} ${r.title}`.toLowerCase().includes(q));
  $('#reels-list').innerHTML = list.length ? list.map((r) => `
    <button type="button" class="reel-row" data-reel="${r.id}">
      <b>${esc(r.name)}</b>${r.title ? `<span>${esc(r.title)}</span>` : ''}
      ${r.tone ? `<span class="chip">${esc(TONE_NAMES[r.tone] || r.tone)}</span>` : ''}
    </button>`).join('') : `<p class="muted">${st.reels?.length ? 'No reel matches.' : 'No reels yet: make one in the Reel Generator.'}</p>`;
}

function pickReel(id) {
  const r = (st.reels || []).find((x) => x.id === id);
  if (!r) return;
  closeDialog('#reels');
  if (st.reelFor === 'thumbnail') {
    const im = byId(st.viewer);
    if (!im?.url) return;
    openThumbEditor({ projectId: r.id, name: r.name, picture: { url: im.url, name: `image-${im.id}.png` },
      onSaved: (t) => toast(t ? `Thumbnail saved with “${r.name}”` : 'Thumbnail removed') });
    return;
  }
  readForm();
  const said = r.said ? ` ${r.said.slice(0, 220)}` : '';
  Object.assign(st.form, { reel: r, prompt: `${r.title || r.name}.${said}`.trim() });
  if (r.tone && TONE_NAMES[r.tone]) st.form.tone = r.tone;
  renderForm();
}

/* ---------- wiring ---------- */

function closeDialog(sel) {
  const d = $(sel);
  if (d.open) d.close();
}

function bind() {
  $('#modes').addEventListener('click', (e) => {
    const b = e.target.closest('[data-mode]');
    if (!b) return;
    readForm();
    st.mode = b.dataset.mode;
    if (st.mode === 'thumbnail') st.form.count = Math.max(st.form.count, 2);
    renderModes();
    renderForm();
  });
  const form = $('#make');
  form.addEventListener('submit', (e) => { e.preventDefault(); submit(); });
  form.addEventListener('click', (e) => {
    const t = e.target.closest('button');
    if (!t || t.type === 'submit') return;
    readForm();
    const d = t.dataset;
    if (d.shape) st.form.shape = d.shape;
    else if (d.count) st.form.count = Number(d.count);
    else if (d.tone !== undefined) st.form.tone = st.form.tone === d.tone ? '' : d.tone;
    else if (d.side !== undefined) st.form.text_space = d.side;
    else if (d.pick) { openPicker(d.pick); return; }
    else if (d.unpick) {
      const id = Number(d.id);
      if (d.unpick === 'refs') st.form.refs = st.form.refs.filter((x) => x !== id);
      else st.form[d.unpick] = null;
    } else if (d.act === 'from-reel') { st.reelFor = 'form'; openReels(); return; }
    else return;
    renderForm();
  });
  form.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); submit(); } });

  $('#filters').addEventListener('click', (e) => {
    const b = e.target.closest('[data-show]');
    if (b) { st.show = b.dataset.show; loadImages(); }
  });
  $('#grid').addEventListener('click', (e) => {
    const b = e.target.closest('[data-open]');
    if (b) { st.viewer = Number(b.dataset.open); renderViewer(); }
  });
  $('#queue').addEventListener('click', async (e) => {
    if (!e.target.closest('[data-act=cancel-all]')) return;
    await post('/cancel').catch((err) => toast(err.message, true));
    loadImages();
  });
  $('#add-files').addEventListener('change', (e) => { addFiles(e.target.files); e.target.value = ''; });
  $('#picker-files').addEventListener('change', (e) => { addFiles(e.target.files, st.picking); e.target.value = ''; });
  $('#picker-grid').addEventListener('click', (e) => {
    const b = e.target.closest('[data-choose]');
    if (!b) return;
    choose(st.picking, Number(b.dataset.choose));
    closeDialog('#picker');
  });
  $('#picker').addEventListener('close', () => { st.picking = null; });

  const viewer = $('#viewer');
  viewer.addEventListener('click', (e) => {
    if (e.target === viewer || e.target.closest('[data-close]')) { viewer.close(); return; }
    const open = e.target.closest('[data-open]');
    if (open) { st.viewer = Number(open.dataset.open); renderViewer(); return; }
    const a = e.target.closest('[data-act]');
    if (a) viewerAct(a.dataset.act);
  });
  viewer.addEventListener('change', async (e) => {
    if (e.target.id !== 'vw-title' || !e.target.value.trim()) return;
    try {
      Object.assign(byId(st.viewer), await api(`/images/${st.viewer}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title: e.target.value }) }));
      renderGrid();
    } catch (err) { toast(err.message, true); }
  });
  viewer.addEventListener('close', () => { st.viewer = null; });
  for (const sel of ['#picker', '#reels']) {
    const d = $(sel);
    d.addEventListener('click', (e) => { if (e.target === d || e.target.closest('[data-close]')) d.close(); });
  }
  $('#reels-q').addEventListener('input', renderReels);
  $('#reels-list').addEventListener('click', (e) => {
    const b = e.target.closest('[data-reel]');
    if (b) pickReel(Number(b.dataset.reel));
  });

  $('#setup').addEventListener('click', async (e) => {
    const a = e.target.closest('[data-act]');
    if (!a) return;
    if (a.dataset.act === 'recheck') { a.disabled = true; await loadStatus(); renderForm(); toast(st.status?.comfy?.running ? 'Checked' : 'ComfyUI still isn’t answering', !st.status?.comfy?.running); }
    else if (a.dataset.act === 'setup-close') { delete $('#setup').dataset.open; renderSetup(); }
    else if (a.dataset.act === 'save-url') {
      try {
        const c = await api('/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ comfy_url: $('#comfy-url').value }) });
        st.status.comfy = c;
        renderEngine();
        renderForm();
      } catch (err) { toast(err.message, true); }
    }
  });
  $('#engine').addEventListener('click', (e) => {
    if (!e.target.closest('[data-act=setup]')) return;
    const box = $('#setup');
    if (box.hidden) { box.dataset.open = '1'; renderSetup(); box.scrollIntoView({ behavior: 'smooth' }); }
    else { delete box.dataset.open; renderSetup(); }
  });

  // dropping pictures anywhere on the page adds them to the library
  let depth = 0;
  const hint = $('#drop');
  const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes('Files');
  document.addEventListener('dragenter', (e) => { if (hasFiles(e)) { depth++; hint.hidden = false; } });
  document.addEventListener('dragleave', (e) => { if (hasFiles(e) && --depth <= 0) { depth = 0; hint.hidden = true; } });
  document.addEventListener('dragover', (e) => { if (hasFiles(e)) e.preventDefault(); });
  document.addEventListener('drop', (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    depth = 0;
    hint.hidden = true;
    addFiles(e.dataTransfer.files, $('#picker').open ? st.picking : null);
  });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) { loadImages(); loadStatus(); } });
  // until ComfyUI is ready, look again now and then (it may have just been opened)
  setInterval(() => {
    const c = st.status?.comfy;
    if (!document.hidden && !(c?.running && !c.missing_files.length)) loadStatus().then(renderForm);
  }, 20000);
}

bind();
renderModes();
renderForm();
loadStatus().then(renderForm);
loadImages();
