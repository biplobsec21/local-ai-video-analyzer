/* The thumbnail editor, shared by the Reel Generator (SEO panel) and Platforms (upload form).
   A picture to build on: a frame of the reel (its footage, or the exported video as viewers see it) or your own
   image; big text over it (the AI suggests short texts from what is said); and the look (zoom and move, darken,
   a shade behind the text, text style). Saved as a JPEG with the reel, with how it was built, so it can be edited
   again. openThumbEditor({ projectId, name, onSaved }) */
import { esc } from './html.js';

const API = '/api/reel-generator';
const SHAPES = {
  '9:16': { w: 1080, h: 1920, label: 'Vertical 9:16', note: 'Shorts feed' },
  '16:9': { w: 1920, h: 1080, label: 'Wide 16:9', note: 'search and channel page' },
};
const COLORS = ['#ffffff', '#ffd400', '#ff3b30', '#34c759', '#0a84ff', '#111111'];
const STYLES = { outline: 'Outline', shadow: 'Shadow', box: 'Box' };
const FONT = '-apple-system, "SF Pro Display", "Helvetica Neue", "Geeza Pro", "Noto Naskh Arabic", Arial, sans-serif';
const RTL = /[֐-ࣿיִ-﷿ﹰ-ﻼ]/;
const MAX_BYTES = 1.9 * 1024 * 1024;
const TEXT_SIZE = 16; // % of the short side: big enough to read on a phone in the feed

const svg = (d) => `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
const I = {
  x: svg('<path d="M6 6l12 12M18 6L6 18"/>'),
  spark: svg('<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5L18 18M6 18l2.5-2.5M15.5 8.5L18 6"/>'),
  img: svg('<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="9" cy="10" r="1.8"/><path d="M21 16l-5-5-8 8"/>'),
  trash: svg('<path d="M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12"/>'),
};

let dlg = null;
let st = null;

function css() {
  if (document.querySelector('link[data-thumb-editor]')) return;
  const l = document.createElement('link');
  l.rel = 'stylesheet';
  l.href = '/static/shared/thumb-editor.css';
  l.dataset.thumbEditor = '1';
  document.head.append(l);
}

async function api(path, opts = {}) {
  const r = await fetch(API + path, opts);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || `Error ${r.status}`);
  return data;
}

function blankSpec(info) {
  return {
    shape: info.aspect === '16:9' ? '16:9' : '9:16',
    bg: { kind: 'frame', t: 0, source: 'footage', color: '#1f2a24' },
    zoom: 1, panX: 0, panY: 0, darken: 0.15,
    text: '', size: TEXT_SIZE, pos: 'middle', color: '#ffffff', style: 'outline', boxColor: '#000000', shade: true,
  };
}

/* Moments worth a look: the middle of each footage clip (up to 8), else evenly over the reel. */
function candidates(info) {
  const clips = [...info.clips].sort((a, b) => (b.end - b.start) - (a.end - a.start)).slice(0, 8);
  if (clips.length) return clips.map((c) => +(((c.start + c.end) / 2).toFixed(2))).sort((a, b) => a - b);
  const d = info.duration || 0;
  return d ? Array.from({ length: 6 }, (_, i) => +((d * (i + 0.5)) / 6).toFixed(2)) : [];
}

const frameUrl = (t, source) => `${API}/projects/${st.id}/thumbnail/frame?t=${t}&source=${source}`;

export async function openThumbEditor({ projectId, name = '', onSaved = null }) {
  css();
  if (!dlg) {
    dlg = document.createElement('dialog');
    dlg.className = 'te';
    dlg.setAttribute('aria-label', 'Thumbnail');
    document.body.append(dlg);
    wire();
  }
  st = { id: projectId, name, onSaved, info: null, spec: null, img: null, file: null, hadSource: false,
    busy: 'load', ideas: [], ideasBusy: false, msg: '', dirty: false };
  render();
  dlg.showModal();
  try {
    st.info = await api(`/projects/${projectId}/thumbnail`);
    st.spec = { ...blankSpec(st.info), ...(st.info.thumbnail?.spec || {}) };
    st.spec.bg = { ...blankSpec(st.info).bg, ...(st.spec.bg || {}) };
    st.hadSource = Boolean(st.info.thumbnail?.source_url);
    st.busy = null;
    render();
    if (st.spec.bg.kind === 'image' && st.info.thumbnail?.source_url) await loadImage(st.info.thumbnail.source_url);
    else if (st.spec.bg.kind === 'frame') {
      const cands = candidates(st.info);
      await loadFrame(st.info.thumbnail ? st.spec.bg.t : cands[Math.floor(cands.length / 2)] ?? 0, st.spec.bg.source);
      render(); // the chosen moment shows as picked
    } else draw();
  } catch (e) {
    st.busy = null;
    st.msg = e.message;
    render();
  }
}

function loadImg(src) {
  return new Promise((res, rej) => {
    const im = new Image();
    im.onload = () => res(im);
    im.onerror = () => rej(new Error('That picture could not be loaded.'));
    im.src = src;
  });
}

async function loadFrame(t, source = 'footage') {
  st.spec.bg = { ...st.spec.bg, kind: 'frame', t, source };
  st.busy = 'frame';
  paintState();
  try {
    st.img = await loadImg(frameUrl(t, source));
    st.msg = '';
  } catch {
    st.img = null;
    st.msg = source === 'export' ? 'Couldn’t read the exported video.' : 'Couldn’t read the footage. Is the drive connected?';
  }
  st.busy = null;
  paintState();
  draw();
}

async function loadImage(src, file = null) {
  st.busy = 'frame';
  paintState();
  try {
    st.img = await loadImg(src);
    st.spec.bg = { ...st.spec.bg, kind: 'image' };
    if (file) st.file = file;
    st.msg = '';
  } catch (e) {
    st.msg = e.message;
  }
  st.busy = null;
  paintState();
  draw();
}

/* ---------- drawing ---------- */

function wrap(ctx, text, maxW) {
  const out = [];
  for (const para of String(text).split('\n')) {
    const words = para.split(/\s+/).filter(Boolean);
    let line = '';
    for (const w of words) {
      const next = line ? `${line} ${w}` : w;
      if (line && ctx.measureText(next).width > maxW) { out.push(line); line = w; } else line = next;
    }
    if (line) out.push(line);
  }
  return out;
}

function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

function paint(canvas) {
  const s = st.spec;
  const { w: W, h: H } = SHAPES[s.shape];
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = s.bg.color || '#1f2a24';
  ctx.fillRect(0, 0, W, H);
  if (st.img && s.bg.kind !== 'color') { // cover the frame, then zoom and move
    const im = st.img;
    const k = Math.max(W / im.naturalWidth, H / im.naturalHeight) * s.zoom;
    const dw = im.naturalWidth * k;
    const dh = im.naturalHeight * k;
    const x = (W - dw) / 2 + s.panX * Math.max(0, (dw - W) / 2);
    const y = (H - dh) / 2 + s.panY * Math.max(0, (dh - H) / 2);
    ctx.drawImage(im, x, y, dw, dh);
  }
  if (s.darken > 0) {
    ctx.fillStyle = `rgba(0,0,0,${s.darken})`;
    ctx.fillRect(0, 0, W, H);
  }
  const text = (s.text || '').trim();
  if (!text) return;
  let px = Math.round((s.size / 100) * Math.min(W, H) * (s.shape === '9:16' ? 1 : 0.9));
  ctx.font = `800 ${px}px ${FONT}`;
  ctx.direction = RTL.test(text) ? 'rtl' : 'ltr';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  let lines = wrap(ctx, text, W * 0.9);
  const widest = Math.max(...lines.map((l) => ctx.measureText(l).width));
  const room = Math.min(W * 0.94 / widest, (H * 0.8) / (px * 1.16 * lines.length)); // a long word or many lines
  if (room < 1) {
    px = Math.floor(px * room);
    ctx.font = `800 ${px}px ${FONT}`;
    lines = wrap(ctx, text, W * 0.9);
  }
  const lh = px * 1.16;
  const block = lh * lines.length;
  const margin = H * (s.shape === '9:16' ? 0.14 : 0.1);
  const top = s.pos === 'top' ? margin : s.pos === 'bottom' ? H - margin - block : (H - block) / 2;
  if (s.shade) { // a soft shade behind the text so it reads on any picture
    const pad = block * 0.9 + px;
    const g = ctx.createLinearGradient(0, top - pad, 0, top + block + pad);
    g.addColorStop(0, 'rgba(0,0,0,0)');
    g.addColorStop(0.5, 'rgba(0,0,0,0.55)');
    g.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = g;
    ctx.fillRect(0, top - pad, W, block + pad * 2);
  }
  lines.forEach((line, i) => {
    const y = top + lh * i + lh / 2;
    if (s.style === 'box') {
      const tw = ctx.measureText(line).width;
      const padX = px * 0.35;
      ctx.fillStyle = s.boxColor;
      roundRect(ctx, W / 2 - tw / 2 - padX, y - lh / 2 + px * 0.04, tw + padX * 2, lh - px * 0.08, px * 0.18);
      ctx.fill();
    }
    ctx.save();
    if (s.style === 'shadow') {
      ctx.shadowColor = 'rgba(0,0,0,0.85)';
      ctx.shadowBlur = px * 0.35;
      ctx.shadowOffsetY = px * 0.06;
    }
    if (s.style === 'outline') {
      ctx.lineJoin = 'round';
      ctx.lineWidth = Math.max(4, px * 0.14);
      ctx.strokeStyle = s.color === '#111111' ? '#ffffff' : '#000000';
      ctx.strokeText(line, W / 2, y);
    }
    ctx.fillStyle = s.color;
    ctx.fillText(line, W / 2, y);
    ctx.restore();
  });
}

function draw() {
  const c = dlg.querySelector('#te-canvas');
  if (!c || !st.spec) return;
  paint(c);
  const small = dlg.querySelector('#te-small');
  if (small) {
    const k = 168 / Math.max(c.width, c.height);
    small.width = Math.round(c.width * k);
    small.height = Math.round(c.height * k);
    small.getContext('2d').drawImage(c, 0, 0, small.width, small.height);
  }
}

/* ---------- page ---------- */

function render() {
  if (!st.spec) {
    dlg.innerHTML = `<div class="te-wrap"><header class="te-head"><h2>Thumbnail</h2><span class="grow"></span>
      <button class="icon-btn" type="button" data-te="close" aria-label="Close">${I.x}</button></header>
      <div class="te-load">${st.msg ? `<p class="te-msg">${esc(st.msg)}</p>` : '<span class="te-spin"></span>'}</div></div>`;
    return;
  }
  const s = st.spec;
  const info = st.info;
  const cands = candidates(info);
  const hasExport = info.has_export;
  const scroll = dlg.querySelector('.te-side')?.scrollTop || 0; // keep the controls where they were
  dlg.innerHTML = `<div class="te-wrap">
    <header class="te-head">
      <div class="grow"><h2>Thumbnail</h2><p class="muted small">${esc(st.name || info.title)}</p></div>
      <button class="btn small" type="button" data-te="auto" title="A frame from the middle of the reel with a short text from what is said">${I.spark}Make one for me</button>
      <button class="icon-btn" type="button" data-te="close" title="Close (Esc)" aria-label="Close">${I.x}</button>
    </header>
    <div class="te-body">
      <div class="te-stage">
        <canvas id="te-canvas" class="te-canvas ${s.shape === '9:16' ? 'tall' : 'wide'}" aria-label="Thumbnail preview: drag to move the picture"></canvas>
        <p class="muted small te-hint">Drag the picture to move it.</p>
      </div>
      <div class="te-side">
        <section class="te-sec"><h3>Shape</h3>
          <div class="te-seg">${Object.entries(SHAPES).map(([k, v]) => `<button type="button" data-shape="${k}" class="${s.shape === k ? 'on' : ''}"><b>${v.label}</b><small>${v.note}</small></button>`).join('')}</div>
        </section>
        <section class="te-sec"><h3>Picture</h3>
          ${cands.length ? `<div class="te-frames">${cands.map((t) => `<button type="button" data-frame="${t}" class="${s.bg.kind === 'frame' && Math.abs(s.bg.t - t) < 0.05 && s.bg.source === 'footage' ? 'on' : ''}" title="${t.toFixed(1)} s"><img src="${frameUrl(t, 'footage')}" alt="" loading="lazy"></button>`).join('')}</div>` : '<p class="muted small">No footage in this reel yet.</p>'}
          ${info.duration ? `<label class="te-row"><span>Any moment</span><input type="range" id="te-t" min="0" max="${Math.max(0, info.duration - 0.1).toFixed(2)}" step="0.1" value="${s.bg.t || 0}"><output id="te-t-out">${(s.bg.t || 0).toFixed(1)} s</output></label>` : ''}
          <div class="te-acts">
            ${hasExport ? `<label class="te-check"><input type="checkbox" id="te-export" ${s.bg.source === 'export' ? 'checked' : ''}> From the exported video (with captions)</label>` : ''}
            <label class="btn small">${I.img}Use my own picture<input type="file" id="te-file" accept="image/jpeg,image/png,image/webp" hidden></label>
          </div>
          ${st.busy === 'frame' ? '<p class="muted small"><span class="te-spin sm"></span> Loading the picture…</p>' : ''}
        </section>
        <section class="te-sec"><h3>Text</h3>
          <textarea id="te-text" rows="2" maxlength="80" placeholder="2-5 big words (Return for a new line)" dir="auto">${esc(s.text)}</textarea>
          <div class="te-ideas">
            <button type="button" class="btn small" data-te="ideas" ${st.ideasBusy ? 'disabled' : ''}>${st.ideasBusy ? '<span class="te-spin sm"></span>' : I.spark}Suggest text</button>
            ${[...st.ideas, ...(info.title ? [info.title] : [])].map((x) => `<button type="button" class="te-chip" data-idea="${esc(x)}" dir="auto">${esc(x)}</button>`).join('')}
          </div>
          <label class="te-row"><span>Size</span><input type="range" id="te-size" min="8" max="32" step="0.5" value="${s.size}"></label>
          <div class="te-row"><span>Place</span><div class="te-seg sm">${['top', 'middle', 'bottom'].map((p) => `<button type="button" data-pos="${p}" class="${s.pos === p ? 'on' : ''}">${p[0].toUpperCase() + p.slice(1)}</button>`).join('')}</div></div>
          <div class="te-row"><span>Colour</span><div class="te-colors">${COLORS.map((c) => `<button type="button" data-color="${c}" class="${s.color === c ? 'on' : ''}" style="--c:${c}" aria-label="Text colour ${c}"></button>`).join('')}</div></div>
          <div class="te-row"><span>Style</span><div class="te-seg sm">${Object.entries(STYLES).map(([k, v]) => `<button type="button" data-style="${k}" class="${s.style === k ? 'on' : ''}">${v}</button>`).join('')}</div></div>
        </section>
        <section class="te-sec"><h3>Look</h3>
          <label class="te-row"><span>Zoom</span><input type="range" id="te-zoom" min="1" max="3" step="0.02" value="${s.zoom}"></label>
          <label class="te-row"><span>Darken</span><input type="range" id="te-darken" min="0" max="0.7" step="0.01" value="${s.darken}"></label>
          <label class="te-check"><input type="checkbox" id="te-shade" ${s.shade ? 'checked' : ''}> Shade behind the text</label>
        </section>
        <section class="te-sec te-smallsec"><h3>Small, as in a list</h3><canvas id="te-small"></canvas></section>
      </div>
    </div>
    <footer class="te-foot">
      <p class="te-msg" role="alert" ${st.msg ? '' : 'hidden'}>${esc(st.msg)}</p>
      <span class="grow muted small">YouTube: 9:16 for Shorts, 16:9 for videos. The channel must be verified for custom thumbnails.</span>
      ${info.thumbnail ? `<button type="button" class="btn small danger" data-te="remove">${I.trash}Remove</button>` : ''}
      <button type="button" class="btn" data-te="close">Cancel</button>
      <button type="button" class="btn primary" data-te="save" ${st.busy ? 'disabled' : ''}>${st.busy === 'save' ? '<span class="te-spin sm"></span>' : ''}Save thumbnail</button>
    </footer>
  </div>`;
  dlg.querySelector('.te-side').scrollTop = scroll;
  draw();
}

/* Small updates that don't redraw the whole panel (keeps sliders and typing smooth). */
function paintState() {
  const save = dlg.querySelector('[data-te=save]');
  if (save) save.disabled = Boolean(st.busy);
  const m = dlg.querySelector('.te-msg');
  if (m) { m.textContent = st.msg; m.hidden = !st.msg; }
}

async function ideas() {
  st.ideasBusy = true;
  render();
  try {
    const r = await api(`/projects/${st.id}/thumbnail/text`, { method: 'POST' });
    st.ideas = r.texts || [];
    if (!st.ideas.length) st.msg = 'The AI had no short text this time: try again.';
  } catch (e) {
    st.msg = e.message;
  }
  st.ideasBusy = false;
  render();
}

async function auto() {
  const cands = candidates(st.info);
  const mid = cands.length ? cands[Math.floor(cands.length / 2)] : 0;
  Object.assign(st.spec, { zoom: 1, panX: 0, panY: 0, darken: 0.15, size: TEXT_SIZE, pos: 'middle', color: '#ffffff', style: 'outline', shade: true });
  st.file = null;
  const ideasP = st.ideas.length ? Promise.resolve() : ideas();
  await loadFrame(mid, 'footage');
  await ideasP;
  st.spec.text = st.ideas[0] || st.info.title || '';
  render();
}

function toBlob(canvas, q) {
  return new Promise((res) => canvas.toBlob(res, 'image/jpeg', q));
}

async function save() {
  st.busy = 'save';
  render();
  try {
    const c = document.createElement('canvas');
    paint(c);
    let blob = null;
    for (const q of [0.9, 0.82, 0.72, 0.6]) {
      blob = await toBlob(c, q);
      if (blob.size <= MAX_BYTES) break;
    }
    const fd = new FormData();
    fd.append('image', blob, 'thumbnail.jpg');
    fd.append('spec', JSON.stringify(st.spec));
    if (st.spec.bg.kind === 'image' && st.file) fd.append('source', st.file, st.file.name || 'picture');
    fd.append('keep_source', String(st.spec.bg.kind === 'image' && !st.file && st.hadSource));
    const r = await api(`/projects/${st.id}/thumbnail`, { method: 'POST', body: fd });
    st.onSaved?.(r.thumbnail);
    dlg.close();
  } catch (e) {
    st.busy = null;
    st.msg = e.message;
    render();
  }
}

async function remove() {
  try {
    await api(`/projects/${st.id}/thumbnail`, { method: 'DELETE' });
    st.onSaved?.(null);
    dlg.close();
  } catch (e) {
    st.msg = e.message;
    paintState();
  }
}

let frameTimer = 0;

function wire() {
  dlg.addEventListener('click', (e) => {
    if (e.target === dlg) { dlg.close(); return; }
    const b = e.target.closest('button');
    if (!b || !st?.spec && b.dataset.te !== 'close') return;
    const s = st.spec;
    const d = b.dataset;
    if (d.te === 'close') dlg.close();
    else if (d.te === 'save') save();
    else if (d.te === 'remove') remove();
    else if (d.te === 'ideas') ideas();
    else if (d.te === 'auto') auto();
    else if (d.shape) { s.shape = d.shape; render(); }
    else if (d.frame) { st.file = null; loadFrame(Number(d.frame), 'footage').then(render); }
    else if (d.idea !== undefined) { s.text = d.idea; dlg.querySelector('#te-text').value = d.idea; draw(); }
    else if (d.pos) { s.pos = d.pos; render(); }
    else if (d.color) { s.color = d.color; render(); }
    else if (d.style) { s.style = d.style; render(); }
  });
  dlg.addEventListener('input', (e) => {
    const t = e.target;
    const s = st?.spec;
    if (!s) return;
    if (t.id === 'te-text') s.text = t.value;
    else if (t.id === 'te-size') s.size = Number(t.value);
    else if (t.id === 'te-zoom') s.zoom = Number(t.value);
    else if (t.id === 'te-darken') s.darken = Number(t.value);
    else if (t.id === 'te-t') {
      dlg.querySelector('#te-t-out').textContent = `${Number(t.value).toFixed(1)} s`;
      clearTimeout(frameTimer);
      frameTimer = setTimeout(() => { st.file = null; loadFrame(Number(t.value), s.bg.source === 'export' ? 'export' : 'footage'); }, 250);
      return;
    } else return;
    draw();
  });
  dlg.addEventListener('change', (e) => {
    const t = e.target;
    const s = st?.spec;
    if (!s) return;
    if (t.id === 'te-shade') { s.shade = t.checked; draw(); }
    if (t.id === 'te-export') loadFrame(s.bg.t || 0, t.checked ? 'export' : 'footage');
    if (t.id === 'te-file' && t.files?.[0]) {
      const f = t.files[0];
      if (f.size > 25 * 1024 * 1024) { st.msg = 'Use a picture under 25 MB.'; paintState(); return; }
      loadImage(URL.createObjectURL(f), f);
    }
  });
  let drag = null; // move the picture by dragging it
  dlg.addEventListener('pointerdown', (e) => {
    if (e.target.id !== 'te-canvas' || !st?.spec) return;
    drag = { x: e.clientX, y: e.clientY, px: st.spec.panX, py: st.spec.panY, w: e.target.clientWidth, h: e.target.clientHeight };
    e.target.setPointerCapture(e.pointerId);
  });
  dlg.addEventListener('pointermove', (e) => {
    if (!drag) return;
    const s = st.spec;
    const im = st.img;
    if (!im) return;
    const { w: W, h: H } = SHAPES[s.shape];
    const k = Math.max(W / im.naturalWidth, H / im.naturalHeight) * s.zoom;
    const overX = (im.naturalWidth * k - W) / 2; // how far the picture reaches past each side
    const overY = (im.naturalHeight * k - H) / 2;
    const dx = ((e.clientX - drag.x) / drag.w) * W; // in canvas pixels
    const dy = ((e.clientY - drag.y) / drag.h) * H;
    if (overX > 1) s.panX = Math.max(-1, Math.min(1, drag.px + dx / overX));
    if (overY > 1) s.panY = Math.max(-1, Math.min(1, drag.py + dy / overY));
    draw();
  });
  dlg.addEventListener('pointerup', () => { drag = null; });
  dlg.addEventListener('close', () => { dlg.innerHTML = ''; });
}
