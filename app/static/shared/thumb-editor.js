/* The thumbnail editor, shared by the Reel Generator (SEO panel) and Platforms (upload form).
   A picture to build on: a frame of the reel (its footage, or the exported video as viewers see it) or your own
   image; big text over it (the AI suggests short texts from what is said); and the look (zoom and move, darken,
   a shade behind the text, text style). Saved as a JPEG with the reel, with how it was built, so it can be edited
   again. openThumbEditor({ projectId, name, onSaved, picture })
   picture: { url, name } to start from that picture (the Image Generation library hands its pictures in this way). */
import { esc } from './html.js';

const API = '/api/reel-generator';
const SHAPES = {
  '9:16': { w: 1080, h: 1920, label: 'Vertical 9:16', note: 'Shorts feed' },
  '16:9': { w: 1920, h: 1080, label: 'Wide 16:9', note: 'search and channel page' },
};
/* Facebook and Instagram covers, drawn with the thumbnail and saved beside it (covers.py says why): 9:16, with the
   words kept in the middle band SAFE that the 4:5 feeds, Instagram's 3:4 grid and the players' captions leave alone;
   for a wide thumbnail, Facebook uses it as it is and Instagram gets a 4:5 cover. */
const COVERS = { facebook: 'Facebook', instagram: 'Instagram' };
const SAFE = [0.15, 0.8];
const COLORS = ['#ffffff', '#ffd400', '#ff3b30', '#34c759', '#0a84ff', '#111111'];
const BOX_COLORS = ['#000000', '#ffffff', '#ffd400', '#ff3b30', '#0a84ff', '#1f7a4d'];
const STYLES = { outline: 'Outline', shadow: 'Shadow', box: 'Box' };
/* Fonts: every font family on this Mac (GET /fonts lists them: yours and the styled ones first). The editor draws
   in the page, so a font is used by its family name; one the browser can't use is left out of the picker.
   A text's font is 'system' (the clean default), a family name, or one of the short names thumbnails were saved
   with before the full list (OLD_NAMES). */
const SYSTEM_STACK = '-apple-system, "SF Pro Display", "Helvetica Neue"';
const OLD_NAMES = { impact: 'Impact', avenir: 'Avenir Next', tall: 'Avenir Next Condensed', futura: 'Futura',
  rounded: 'Arial Rounded MT Bold', slab: 'Rockwell', serif: 'Georgia', elegant: 'Didot', typewriter: 'American Typewriter',
  marker: 'Marker Felt', chalk: 'Chalkduster', copperplate: 'Copperplate', naskh: 'Geeza Pro', thuluth: 'Diwan Thuluth',
  kufi: 'Diwan Kufi', mishafi: 'Mishafi', farah: 'Farah', baghdad: 'Baghdad', damascus: 'Damascus', nile: 'Al Nile' };
// Some typefaces draw small or large for their size and are scaled to look like the others: these by hand (narrow
// Arabic calligraphy), Latin ones by the height of their capitals (boostOf).
const BOOST = { 'Diwan Thuluth': 1.5, Mishafi: 1.5, 'Mishafi Gold': 1.5, 'Diwan Kufi': 0.85 };
const GROUPS = { yours: 'Yours', modern: 'Modern', elegant: 'Elegant', hand: 'Handwritten and script', plain: 'More' };
const SAMPLES = { latin: 'mmmmmmmmmmlliWWQ', arabic: 'بسم الله الرحمن الرحيم', urdu: 'بسم الله الرحمن الرحيم', bangla: 'আমার সোনার বাংলা', hindi: 'नमस्ते दुनिया' };
const SHOW = { latin: 'Aa Bb Cc', arabic: 'أبجد هوز', bangla: 'অ আ ক খ', hindi: 'अ आ क ख' };
// Offered when the Mac's list can't be had (no fontconfig, or the app not yet restarted after an update): the
// typefaces that come with macOS.
const BUILT_IN = [
  ...['Impact', 'Avenir Next', 'Avenir Next Condensed', 'Futura', 'Arial Rounded MT Bold', 'Rockwell', 'American Typewriter', 'Copperplate']
    .map((name) => ({ name, kind: 'modern', scripts: ['latin'] })),
  ...['Georgia', 'Didot'].map((name) => ({ name, kind: 'elegant', scripts: ['latin'] })),
  ...['Marker Felt', 'Chalkduster'].map((name) => ({ name, kind: 'hand', scripts: ['latin'] })),
  ...['Geeza Pro', 'Diwan Thuluth', 'Diwan Kufi', 'Mishafi', 'Farah', 'Baghdad', 'Damascus', 'Al Nile'].map((name) => ({ name, kind: 'plain', scripts: ['arabic'] })),
  { name: 'Kohinoor Bangla', kind: 'plain', scripts: ['bangla', 'latin'] }, { name: 'Kohinoor Devanagari', kind: 'plain', scripts: ['hindi', 'latin'] },
].map((f) => ({ native: '', latin: '', italic: true, own: false, generic: false,
  weight: ['Impact', 'Arial Rounded MT Bold', 'Chalkduster', 'Diwan Thuluth', 'Diwan Kufi', 'Mishafi', 'Farah', 'Baghdad'].includes(f.name) ? 400 : 700, ...f }));
const LATIN_FALLBACK = '"Geeza Pro", "Noto Naskh Arabic", Arial, sans-serif';
const ARABIC_FALLBACK = '-apple-system, "Helvetica Neue", Arial, sans-serif';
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
    font: 'system', italic: false,
    words: [], // words given their own look or moved: { i (place in the text), w (the word), font, italic, color, style, boxColor, scale, dx, dy }
  };
}

/* ---------- fonts and words ---------- */

let fontList = null; // the Mac's fonts, asked once per page
const fontMap = new Map();
const usableCache = new Map();
const boostCache = new Map();
let probe = null;
const probeCtx = () => (probe ||= document.createElement('canvas').getContext('2d'));
const quoted = (name) => `"${String(name).replace(/["\\]/g, '')}"`;

function loadFonts() {
  if (fontList) return;
  fontList = [];
  const use = (list) => {
    fontList = list.length ? list : BUILT_IN;
    for (const f of fontList) fontMap.set(f.name, f);
    if (dlg?.open && st?.spec) render(); // weights and the picker are known now
  };
  api('/fonts').then((r) => use(r.fonts || []), () => use([]));
}

/* Can the browser draw with this font? Text set in it is then a different width than in the fallback alone. */
function usable(f) {
  if (usableCache.has(f.name)) return usableCache.get(f.name);
  const c = probeCtx();
  const sample = SAMPLES[f.scripts.includes('latin') ? 'latin' : f.scripts[0]] || SAMPLES.latin;
  const ok = ['monospace', 'serif'].some((fb) => {
    c.font = `40px ${fb}`;
    const plain = c.measureText(sample).width;
    c.font = `40px ${quoted(f.name)}, ${fb}`;
    return Math.abs(c.measureText(sample).width - plain) > 0.5;
  });
  usableCache.set(f.name, ok);
  return ok;
}

/* How much bigger a font is drawn to look the size of the others: capitals as tall as the clean default's
   (Copperplate's are small, a script face's lower still), within 0.85-1.5. */
function boostOf(name, latin) {
  if (BOOST[name]) return BOOST[name];
  if (!latin) return 1;
  if (boostCache.has(name)) return boostCache.get(name);
  const c = probeCtx();
  const cap = (family) => { c.font = `700 100px ${family}`; return c.measureText('H').actualBoundingBoxAscent || 70; };
  const boost = Math.max(0.85, Math.min(1.5, Math.round((cap(SYSTEM_STACK) / cap(`${quoted(name)}, ${SYSTEM_STACK}`)) * 20) / 20));
  boostCache.set(name, boost);
  return boost;
}

function fontInfo(key) {
  const name = OLD_NAMES[key] || key;
  if (!name || name === 'system') return { name: 'system', family: SYSTEM_STACK, weight: 800, boost: 1, other: false };
  const f = fontMap.get(name);
  const latin = f ? f.scripts.includes('latin') : true;
  return { name, family: quoted(name), weight: f?.weight || 700, boost: boostOf(name, latin), other: !latin };
}

function fontStack(key) {
  const f = fontInfo(key);
  return `${f.family}, ${f.other ? ARABIC_FALLBACK : LATIN_FALLBACK}`;
}

function fontStr(key, italic, px) {
  return `${italic ? 'italic ' : ''}${fontInfo(key).weight} ${px}px ${fontStack(key)}`;
}

function scriptOf(text) {
  if (/[\u0980-\u09FF]/.test(text)) return 'bangla';
  if (/[\u0900-\u097F]/.test(text)) return 'hindi';
  return RTL.test(text) ? 'arabic' : 'latin';
}

/* The fonts offered for a text: those that can write it. "Styled": yours, then the modern, elegant and handwritten
   ones (for Arabic, Bangla and Hindi: the typefaces made for that script). "All": every one, plain ones too. */
function fontChoices(text) {
  const need = scriptOf(text);
  const all = (fontList || []).filter((f) => f.scripts.includes(need) && usable(f));
  const styled = all.filter((f) => (need === 'latin' ? f.kind !== 'plain' : !f.generic));
  return { need, all, styled };
}

/* The text the look controls change: the selected word, or the whole text. Its script decides the fonts offered
   (an English word in an Arabic text gets Latin fonts). */
function lookText() {
  const tok = st.sel != null ? tokens(st.spec.text)[st.sel] : null;
  return tok ? tok.w : st.spec.text;
}

function fontButtons() {
  const s = st.spec;
  const tok = st.sel != null ? tokens(s.text)[st.sel] : null;
  const current = fontInfo(currentLook().font).name;
  const { need, all, styled } = fontChoices(lookText());
  const q = (st.fontQ || '').trim().toLowerCase();
  const shown = q ? all.filter((f) => `${f.name} ${f.native} ${f.latin}`.toLowerCase().includes(q)) : st.fontTab === 'all' ? all : styled;
  const sample = ((tok ? tok.w : s.text.split('\n')[0]) || '').trim().slice(0, 16) || SHOW[need];
  const one = (name, label, f) => {
    const i = fontInfo(name);
    return `<button type="button" data-font="${esc(name)}" class="${current === name ? 'on' : ''}" title="${esc(label)}">
      <b dir="auto" style="font-family:${esc(fontStack(name))};font-weight:${i.weight};font-size:${Math.round(17 * Math.min(i.boost, 1.3))}px">${esc(sample)}</b>
      <small>${esc(label)}${f?.own ? ' · yours' : ''}</small></button>`;
  };
  const label = (f) => (f.latin ? `${f.latin} (${f.name})` : f.native && scriptOf(f.native) === need ? `${f.name} · ${f.native}` : f.name);
  let html = q ? '' : one('system', 'Clean (the default)');
  let group = '';
  for (const f of shown) {
    const g = need !== 'latin' && f.kind !== 'yours' ? (f.generic ? 'plain' : 'script') : f.kind;
    if (!q && g !== group) { group = g; html += `<h4 class="te-fgroup">${g === 'script' ? 'Made for this script' : GROUPS[g]}</h4>`; }
    html += one(f.name, label(f), f);
  }
  if (!fontList?.length) html += '<p class="muted small te-fnone">Loading this Mac’s fonts…</p>';
  else if (!shown.length) html += `<p class="muted small te-fnone">${q ? 'No font with that name can write this text.' : 'No other font on this Mac can write this text.'}</p>`;
  return html;
}

function fontPicker() {
  const { all, styled } = fontChoices(lookText());
  const tab = st.fontTab === 'all' ? 'all' : 'styled';
  return `<div class="te-fontbox">
      <div class="te-fontbar">
        <div class="te-seg sm"><button type="button" data-fonttab="styled" class="${tab === 'styled' ? 'on' : ''}">Styled ${styled.length || ''}</button><button type="button" data-fonttab="all" class="${tab === 'all' ? 'on' : ''}">All ${all.length || ''}</button></div>
        <input type="search" id="te-fontq" placeholder="Search fonts" value="${esc(st.fontQ || '')}" aria-label="Search fonts" autocomplete="off" spellcheck="false">
      </div>
      <div class="te-fonts" id="te-fonts">${fontButtons()}</div>
    </div>`;
}

/* Every word of the text, numbered in order, with the line (paragraph) it was typed on. */
function tokens(text) {
  const out = [];
  String(text || '').split('\n').forEach((para, p) => {
    for (const w of para.split(/\s+/).filter(Boolean)) out.push({ i: out.length, w, p });
  });
  return out;
}

const override = (s, i, w) => (s.words || []).find((o) => o.i === i && o.w === w);

/* How one word looks: the text's look, then what was changed for that word. */
function wordLook(s, i, w) {
  const o = override(s, i, w) || {};
  return { font: s.font || 'system', italic: Boolean(s.italic), color: s.color, style: s.style, boxColor: s.boxColor,
    scale: 1, dx: 0, dy: 0, ...o };
}

function setWord(i, patch) {
  const s = st.spec;
  const t = tokens(s.text)[i];
  if (!t) return;
  let o = override(s, i, t.w);
  if (!o) { o = { i, w: t.w }; s.words = [...(s.words || []), o]; }
  Object.assign(o, patch);
}

/* After the text is edited, a changed word keeps its look if the same word is still there (the nearest one). */
function remapWords(s) {
  const toks = tokens(s.text);
  const taken = new Set();
  s.words = (s.words || []).map((o) => {
    if (toks[o.i]?.w === o.w && !taken.has(o.i)) { taken.add(o.i); return o; }
    const near = toks.filter((t) => t.w === o.w && !taken.has(t.i)).sort((a, b) => Math.abs(a.i - o.i) - Math.abs(b.i - o.i))[0];
    if (!near) return null;
    taken.add(near.i);
    return { ...o, i: near.i };
  }).filter(Boolean);
}

/* The look the controls show and change: the selected word's, or the whole text's. */
function currentLook() {
  const s = st.spec;
  const t = st.sel != null ? tokens(s.text)[st.sel] : null;
  return t ? wordLook(s, t.i, t.w) : { font: s.font || 'system', italic: Boolean(s.italic), color: s.color, style: s.style, boxColor: s.boxColor, scale: 1 };
}

function setLook(patch) {
  if (st.sel != null && tokens(st.spec.text)[st.sel]) setWord(st.sel, patch);
  else Object.assign(st.spec, patch);
}

const isDark = (hex) => {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex || '');
  if (!m) return false;
  const n = parseInt(m[1], 16);
  return (0.299 * (n >> 16) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255)) / 255 < 0.25;
};

/* Moments worth a look: the middle of each footage clip (up to 8), else evenly over the reel. */
function candidates(info) {
  const clips = [...info.clips].sort((a, b) => (b.end - b.start) - (a.end - a.start)).slice(0, 8);
  if (clips.length) return clips.map((c) => +(((c.start + c.end) / 2).toFixed(2))).sort((a, b) => a - b);
  const d = info.duration || 0;
  return d ? Array.from({ length: 6 }, (_, i) => +((d * (i + 0.5)) / 6).toFixed(2)) : [];
}

const frameUrl = (t, source) => `${API}/projects/${st.id}/thumbnail/frame?t=${t}&source=${source}`;

export async function openThumbEditor({ projectId, name = '', onSaved = null, picture = null }) {
  css();
  if (!dlg) {
    dlg = document.createElement('dialog');
    dlg.className = 'te';
    dlg.setAttribute('aria-label', 'Thumbnail');
    document.body.append(dlg);
    wire();
  }
  st = { id: projectId, name, onSaved, info: null, spec: null, img: null, file: null, hadSource: false,
    busy: 'load', ideas: [], ideasBusy: false, msg: '', dirty: false, sel: null, boxes: [], fontTab: 'styled', fontQ: '' };
  loadFonts();
  render();
  dlg.showModal();
  try {
    st.info = await api(`/projects/${projectId}/thumbnail`);
    st.spec = { ...blankSpec(st.info), ...(st.info.thumbnail?.spec || {}) };
    st.spec.bg = { ...blankSpec(st.info).bg, ...(st.spec.bg || {}) };
    st.hadSource = Boolean(st.info.thumbnail?.source_url);
    st.busy = null;
    render();
    if (picture?.url) await usePicture(picture);
    else if (st.spec.bg.kind === 'image' && st.info.thumbnail?.source_url) await loadImage(st.info.thumbnail.source_url);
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

/* A picture handed in by another tool: it becomes the background (kept with the reel like a picture of your own),
   and the shape follows it (a wide picture makes a 16:9 thumbnail). */
async function usePicture({ url, name: fileName = 'picture.png' }) {
  try {
    const r = await fetch(url);
    if (!r.ok) throw new Error();
    const blob = await r.blob();
    const file = new File([blob], fileName, { type: blob.type || 'image/png' });
    await loadImage(URL.createObjectURL(blob), file);
    if (st.img) {
      st.spec.shape = st.img.naturalWidth > st.img.naturalHeight ? '16:9' : '9:16';
      Object.assign(st.spec, { zoom: 1, panX: 0, panY: 0 });
      render();
    }
  } catch {
    st.msg = 'That picture could not be loaded.';
    paintState();
  }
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

/* Words in lines: each word measured in its own font and size; a new line where the text has one or the line is full. */
function layout(ctx, s, toks, px, maxW) {
  const bpx = px * fontInfo(s.font).boost;
  ctx.font = fontStr(s.font, s.italic, bpx);
  const space = Math.max(ctx.measureText(' ').width, bpx * 0.26); // calligraphy fonts have almost no space
  const lines = [];
  let line = null;
  for (const t of toks) {
    const k = wordLook(s, t.i, t.w);
    const wpx = px * (k.scale || 1) * fontInfo(k.font).boost;
    ctx.font = fontStr(k.font, k.italic, wpx);
    const width = ctx.measureText(t.w).width;
    if (!line || t.p !== line.p || line.width + space + width > maxW) {
      line = { p: t.p, items: [], width: 0, space };
      lines.push(line);
    }
    line.width += (line.items.length ? space : 0) + width;
    line.items.push({ ...t, k, px: wpx, width });
  }
  for (const l of lines) l.h = Math.max(...l.items.map((x) => x.px)) * 1.16;
  return lines;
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

/* The size of the picture for YouTube or a cover, and the band its words must stay in (null: the whole picture). */
function frameOf(s, target = 'youtube') {
  const { w, h } = SHAPES[s.shape];
  if (target === 'youtube' || (s.shape === '16:9' && target === 'facebook')) return { W: w, H: h, band: null };
  if (s.shape === '16:9') return { W: 1080, H: 1350, band: null }; // Instagram: 4:5
  return { W: w, H: h, band: [SAFE[0] * h, SAFE[1] * h] };
}

function paint(canvas, target = 'youtube') {
  const s = st.spec;
  const { W, H, band } = frameOf(s, target);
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
  // the text, word by word
  const toks = tokens(s.text);
  if (!toks.length) return [];
  const rtl = RTL.test(s.text);
  let px = Math.round((s.size / 100) * Math.min(W, H) * (s.shape === '9:16' ? 1 : 0.9));
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  let lines = layout(ctx, s, toks, px, W * 0.9);
  const sumH = (ls) => ls.reduce((a, l) => a + l.h, 0);
  const pad = (ls) => (toks.some((t) => wordLook(s, t.i, t.w).style === 'box') ? Math.max(...ls.flatMap((l) => l.items.map((x) => x.px))) * 0.7 : 0);
  const tall = band ? (band[1] - band[0]) * 0.94 : H * 0.8;
  const room = Math.min(W * 0.92 / (Math.max(...lines.map((l) => l.width)) + pad(lines)), tall / sumH(lines)); // a long word, many lines
  if (room < 1) {
    px = Math.floor(px * room);
    lines = layout(ctx, s, toks, px, W * 0.9);
  }
  const block = sumH(lines);
  const margin = H * (s.shape === '9:16' ? 0.14 : 0.1);
  const [b0, b1] = band || [margin, H - margin]; // a cover keeps the words in its middle band
  const top = band ? (s.pos === 'top' ? b0 + H * 0.01 : s.pos === 'bottom' ? b1 - block : (b0 + b1 - block) / 2)
    : (s.pos === 'top' ? margin : s.pos === 'bottom' ? H - margin - block : (H - block) / 2);
  if (s.shade) { // a soft shade behind the text so it reads on any picture
    const pad = block * 0.9 + px;
    const g = ctx.createLinearGradient(0, top - pad, 0, top + block + pad);
    g.addColorStop(0, 'rgba(0,0,0,0)');
    g.addColorStop(0.5, 'rgba(0,0,0,0.55)');
    g.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = g;
    ctx.fillRect(0, top - pad, W, block + pad * 2);
  }
  // where each word goes: lines centred, words right to left for Arabic, then moved by what the word was dragged
  const placed = [];
  let y = top;
  lines.forEach((l, li) => {
    let x = rtl ? (W + l.width) / 2 : (W - l.width) / 2;
    for (const it of l.items) {
      const cx = rtl ? x - it.width / 2 : x + it.width / 2;
      x += (rtl ? -1 : 1) * (it.width + l.space);
      const moved = Boolean(it.k.dx || it.k.dy);
      placed.push({ ...it, li, moved, cx: cx + (it.k.dx || 0) * W, cy: y + l.h / 2 + (it.k.dy || 0) * H, lh: it.px * 1.16 });
    }
    y += l.h;
  });
  // boxes: words side by side on a line with the same box share one
  let run = null;
  const flush = () => {
    if (!run) return;
    const big = Math.max(...run.map((p) => p.px));
    const x0 = Math.min(...run.map((p) => p.cx - p.width / 2));
    const x1 = Math.max(...run.map((p) => p.cx + p.width / 2));
    const lh = big * 1.16;
    const cy = run[0].cy;
    ctx.fillStyle = run[0].k.boxColor || '#000000';
    roundRect(ctx, x0 - big * 0.35, cy - lh / 2 + big * 0.04, x1 - x0 + big * 0.7, lh - big * 0.08, big * 0.18);
    ctx.fill();
    run = null;
  };
  for (const p of placed) {
    if (p.k.style !== 'box') { flush(); continue; }
    const prev = run?.[run.length - 1];
    if (prev && !p.moved && !prev.moved && prev.li === p.li && prev.k.boxColor === p.k.boxColor) run.push(p);
    else { flush(); run = [p]; }
  }
  flush();
  for (const p of placed) {
    ctx.save();
    ctx.font = fontStr(p.k.font, p.k.italic, p.px);
    ctx.direction = RTL.test(p.w) ? 'rtl' : 'ltr';
    if (p.k.style === 'shadow') {
      ctx.shadowColor = 'rgba(0,0,0,0.85)';
      ctx.shadowBlur = p.px * 0.35;
      ctx.shadowOffsetY = p.px * 0.06;
    }
    if (p.k.style === 'outline') {
      ctx.lineJoin = 'round';
      ctx.lineWidth = Math.max(4, p.px * 0.14);
      ctx.strokeStyle = isDark(p.k.color) ? '#ffffff' : '#000000';
      ctx.strokeText(p.w, p.cx, p.cy);
    }
    ctx.fillStyle = p.k.color;
    ctx.fillText(p.w, p.cx, p.cy);
    ctx.restore();
  }
  return placed.map((p) => ({ i: p.i, w: p.w, x0: p.cx - p.width / 2 - p.px * 0.15, x1: p.cx + p.width / 2 + p.px * 0.15,
    y0: p.cy - p.lh / 2, y1: p.cy + p.lh / 2 }));
}

function draw() {
  const c = dlg.querySelector('#te-canvas');
  if (!c || !st.spec) return;
  st.boxes = paint(c) || [];
  const small = dlg.querySelector('#te-small');
  if (small) {
    const k = 168 / Math.max(c.width, c.height);
    small.width = Math.round(c.width * k);
    small.height = Math.round(c.height * k);
    small.getContext('2d').drawImage(c, 0, 0, small.width, small.height);
  }
  clearTimeout(coverTimer);
  coverTimer = setTimeout(drawCovers, 120);
  const b = st.sel != null && st.boxes.find((x) => x.i === st.sel);
  if (b) { // a dashed frame around the selected word (only on screen, not in the saved picture)
    const ctx = c.getContext('2d');
    ctx.save();
    ctx.lineWidth = Math.max(3, c.width / 320);
    ctx.setLineDash([ctx.lineWidth * 4, ctx.lineWidth * 3]);
    ctx.strokeStyle = '#3ddc97';
    ctx.strokeRect(b.x0, b.y0, b.x1 - b.x0, b.y1 - b.y0);
    ctx.restore();
  }
}

let coverTimer = 0;

/* The covers, small: Facebook as its 4:5 feed shows it, Instagram as its 3:4 profile grid does (a wide thumbnail:
   Facebook whole, Instagram's 4:5 cover). Drawn a moment after the thumbnail so typing stays smooth. */
function drawCovers() {
  if (!dlg?.open || !st?.spec) return;
  const big = document.createElement('canvas');
  for (const name of Object.keys(COVERS)) {
    const out = dlg.querySelector(`#te-cover-${name}`);
    if (!out) continue;
    paint(big, name);
    const crop = st.spec.shape === '9:16' ? (name === 'instagram' ? 3 / 4 : 4 / 5) : null; // width / height shown
    const sh = crop ? Math.min(big.height, big.width / crop) : big.height;
    const sy = (big.height - sh) / 2;
    const k = 150 / Math.max(big.width, sh);
    out.width = Math.round(big.width * k);
    out.height = Math.round(sh * k);
    out.getContext('2d').drawImage(big, 0, sy, big.width, sh, 0, 0, out.width, out.height);
  }
}

/* ---------- page ---------- */

function wordsHtml() {
  const s = st.spec;
  const toks = tokens(s.text);
  if (!toks.length) return '<span class="muted small">Type a text first.</span>';
  return `<button type="button" class="te-chip ${st.sel == null ? 'on' : ''}" data-word="all">All words</button>${toks.map((t) =>
    `<button type="button" class="te-chip ${st.sel === t.i ? 'on' : ''} ${override(s, t.i, t.w) ? 'set' : ''}" data-word="${t.i}" dir="auto" title="${override(s, t.i, t.w) ? 'Has its own look' : 'Give this word its own look'}">${esc(t.w)}</button>`).join('')}`;
}

/* Text look: for the whole text, or for the selected word. */
function lookHtml() {
  const s = st.spec;
  const tok = st.sel != null ? tokens(s.text)[st.sel] : null;
  const k = currentLook();
  const custom = !COLORS.includes(k.color);
  return `<div class="te-row te-words-row"><span>Words</span><div class="te-words" id="te-words">${wordsHtml()}</div></div>
    ${tok ? `<div class="te-editing"><span>Changing <b dir="auto">${esc(tok.w)}</b> only</span>
        <button type="button" class="btn small" data-te="word-reset" ${override(s, tok.i, tok.w) ? '' : 'disabled'}>Reset word</button>
        <button type="button" class="btn small" data-word="all">Done</button></div>`
      : (s.words || []).length ? `<div class="te-editing"><span class="muted small">Words you changed keep their own look.</span>
        <button type="button" class="btn small" data-te="words-reset">Reset all words</button></div>` : ''}
    ${tok ? `<label class="te-row"><span>Word size</span><input type="range" id="te-wsize" min="0.4" max="2.5" step="0.05" value="${k.scale || 1}"><output id="te-wsize-out">${Math.round((k.scale || 1) * 100)}%</output></label>`
      : `<label class="te-row"><span>Size</span><input type="range" id="te-size" min="8" max="32" step="0.5" value="${s.size}"></label>
    <div class="te-row"><span>Place</span><div class="te-seg sm">${['top', 'middle', 'bottom'].map((p) => `<button type="button" data-pos="${p}" class="${s.pos === p ? 'on' : ''}">${p[0].toUpperCase() + p.slice(1)}</button>`).join('')}</div></div>`}
    <div class="te-row te-top"><span>Font</span>${fontPicker()}</div>
    <div class="te-row"><span>Colour</span><div class="te-colors">${COLORS.map((c) => `<button type="button" data-color="${c}" class="${k.color === c ? 'on' : ''}" style="--c:${c}" aria-label="Text colour ${c}"></button>`).join('')}
      <label class="te-pick ${custom ? 'on' : ''}" title="Any colour" style="--c:${esc(k.color)}"><input type="color" id="te-color" value="${esc(/^#[0-9a-f]{6}$/i.test(k.color) ? k.color : '#ffffff')}"></label></div></div>
    <div class="te-row"><span>Style</span><div class="te-style"><div class="te-seg sm">${Object.entries(STYLES).map(([key, v]) => `<button type="button" data-style="${key}" class="${k.style === key ? 'on' : ''}">${v}</button>`).join('')}</div>
      <button type="button" class="te-italic ${k.italic ? 'on' : ''}" data-te="italic" title="Italic" aria-pressed="${k.italic}"><i>I</i></button></div></div>
    ${k.style === 'box' ? `<div class="te-row"><span>Box colour</span><div class="te-colors">${BOX_COLORS.map((c) => `<button type="button" data-box="${c}" class="${(k.boxColor || '#000000') === c ? 'on' : ''}" style="--c:${c}" aria-label="Box colour ${c}"></button>`).join('')}</div></div>` : ''}`;
}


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
  const fontScroll = dlg.querySelector('#te-fonts')?.scrollTop || 0;
  dlg.innerHTML = `<div class="te-wrap">
    <header class="te-head">
      <div class="grow"><h2>Thumbnail</h2><p class="muted small">${esc(st.name || info.title)}</p></div>
      <button class="btn small" type="button" data-te="auto" title="A frame from the middle of the reel with a short text from what is said">${I.spark}Make one for me</button>
      <button class="icon-btn" type="button" data-te="close" title="Close (Esc)" aria-label="Close">${I.x}</button>
    </header>
    <div class="te-body">
      <div class="te-stage">
        <canvas id="te-canvas" class="te-canvas ${s.shape === '9:16' ? 'tall' : 'wide'}" aria-label="Thumbnail preview: drag to move the picture"></canvas>
        <p class="muted small te-hint">Drag the picture to move it. Click a word to change its look, drag a word to move it.</p>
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
${lookHtml()}
        </section>
        <section class="te-sec"><h3>Look</h3>
          <label class="te-row"><span>Zoom</span><input type="range" id="te-zoom" min="1" max="3" step="0.02" value="${s.zoom}"></label>
          <label class="te-row"><span>Darken</span><input type="range" id="te-darken" min="0" max="0.7" step="0.01" value="${s.darken}"></label>
          <label class="te-check"><input type="checkbox" id="te-shade" ${s.shade ? 'checked' : ''}> Shade behind the text</label>
        </section>
        <section class="te-sec te-smallsec"><h3>Small, as in a list</h3><canvas id="te-small"></canvas></section>
        <section class="te-sec te-smallsec"><h3>Facebook and Instagram covers</h3>
          <p class="muted small">Saved with the thumbnail. ${s.shape === '9:16' ? 'The words move into the middle, so the feed and grid crops keep them.' : 'Instagram gets a 4:5 cover; Facebook uses the wide thumbnail.'}</p>
          <div class="te-covers">${Object.entries(COVERS).map(([k, v]) => `<figure><canvas id="te-cover-${k}"></canvas><figcaption class="muted small">${v}${s.shape === '9:16' ? (k === 'instagram' ? ' grid' : ' feed') : ''}</figcaption></figure>`).join('')}</div>
        </section>
      </div>
    </div>
    <footer class="te-foot">
      <p class="te-msg" role="alert" ${st.msg ? '' : 'hidden'}>${esc(st.msg)}</p>
      <span class="grow muted small">YouTube: 9:16 for Shorts, 16:9 for videos. The channel must be verified for custom thumbnails. Facebook and Instagram covers are saved with it.</span>
      ${info.thumbnail ? `<button type="button" class="btn small danger" data-te="remove">${I.trash}Remove</button>` : ''}
      <button type="button" class="btn" data-te="close">Cancel</button>
      <button type="button" class="btn primary" data-te="save" ${st.busy ? 'disabled' : ''}>${st.busy === 'save' ? '<span class="te-spin sm"></span>' : ''}Save thumbnail</button>
    </footer>
  </div>`;
  dlg.querySelector('.te-side').scrollTop = scroll;
  const fl = dlg.querySelector('#te-fonts');
  if (fl) fl.scrollTop = fontScroll;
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
  Object.assign(st.spec, { zoom: 1, panX: 0, panY: 0, darken: 0.15, size: TEXT_SIZE, pos: 'middle', color: '#ffffff', style: 'outline',
    boxColor: '#000000', shade: true, font: 'system', italic: false, words: [] });
  st.sel = null;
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
    if (tokens(st.spec.text).length) { // the covers with the words moved (without words, the app makes them)
      for (const name of Object.keys(COVERS)) {
        const cc = document.createElement('canvas');
        paint(cc, name);
        let cb = null;
        for (const q of [0.9, 0.82, 0.72]) {
          cb = await toBlob(cc, q);
          if (cb.size <= MAX_BYTES) break;
        }
        fd.append(`image_${name}`, cb, `thumbnail-${name}.jpg`);
      }
    }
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
    else if (d.idea !== undefined) { s.text = d.idea; remapWords(s); st.sel = null; render(); }
    else if (d.word) { st.sel = d.word === 'all' ? null : Number(d.word); render(); }
    else if (d.te === 'word-reset') { const t = tokens(s.text)[st.sel]; s.words = (s.words || []).filter((o) => !(t && o.i === t.i && o.w === t.w)); render(); }
    else if (d.te === 'words-reset') { s.words = []; render(); }
    else if (d.te === 'italic') { setLook({ italic: !currentLook().italic }); render(); }
    else if (d.pos) { s.pos = d.pos; render(); }
    else if (d.font) { setLook({ font: d.font }); render(); }
    else if (d.fonttab) { st.fontTab = d.fonttab; st.fontQ = ''; render(); }
    else if (d.color) { setLook({ color: d.color }); render(); }
    else if (d.box) { setLook({ boxColor: d.box }); render(); }
    else if (d.style) { setLook({ style: d.style }); render(); }
  });
  dlg.addEventListener('input', (e) => {
    const t = e.target;
    const s = st?.spec;
    if (!s) return;
    if (t.id === 'te-text') {
      s.text = t.value;
      const sel = st.sel != null ? tokens(s.text)[st.sel] : null;
      remapWords(s);
      if (st.sel != null && !sel) st.sel = null;
      const box = dlg.querySelector('#te-words');
      if (box) box.innerHTML = wordsHtml();
    } else if (t.id === 'te-fontq') { // filter the fonts as you type: only the list changes, the box keeps focus
      st.fontQ = t.value;
      dlg.querySelector('#te-fonts').innerHTML = fontButtons();
      return;
    } else if (t.id === 'te-size') s.size = Number(t.value);
    else if (t.id === 'te-wsize') {
      setWord(st.sel, { scale: Number(t.value) });
      dlg.querySelector('#te-wsize-out').textContent = `${Math.round(Number(t.value) * 100)}%`;
    } else if (t.id === 'te-color') setLook({ color: t.value });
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
    if (t.id === 'te-color') render(); // shows the picked colour as chosen
    if (t.id === 'te-export') loadFrame(s.bg.t || 0, t.checked ? 'export' : 'footage');
    if (t.id === 'te-file' && t.files?.[0]) {
      const f = t.files[0];
      if (f.size > 25 * 1024 * 1024) { st.msg = 'Use a picture under 25 MB.'; paintState(); return; }
      loadImage(URL.createObjectURL(f), f);
    }
  });
  let drag = null; // drag a word to move it, or the picture to move the picture
  const toCanvas = (e, c) => {
    const r = c.getBoundingClientRect();
    return { x: ((e.clientX - r.left) / r.width) * c.width, y: ((e.clientY - r.top) / r.height) * c.height };
  };
  const wordAt = (e, c) => {
    const { x, y } = toCanvas(e, c);
    return [...(st.boxes || [])].reverse().find((b) => x >= b.x0 && x <= b.x1 && y >= b.y0 && y <= b.y1);
  };
  dlg.addEventListener('pointerdown', (e) => {
    if (e.target.id !== 'te-canvas' || !st?.spec) return;
    const c = e.target;
    const hit = wordAt(e, c);
    const base = { x: e.clientX, y: e.clientY, w: c.clientWidth, h: c.clientHeight, moved: false };
    if (hit) {
      const k = wordLook(st.spec, hit.i, hit.w);
      drag = { ...base, word: hit.i, dx: k.dx || 0, dy: k.dy || 0, changed: st.sel !== hit.i };
      st.sel = hit.i;
      draw();
    } else drag = { ...base, px: st.spec.panX, py: st.spec.panY };
    c.setPointerCapture(e.pointerId);
  });
  dlg.addEventListener('pointermove', (e) => {
    if (!drag) {
      if (e.target.id === 'te-canvas' && st?.spec) e.target.style.cursor = wordAt(e, e.target) ? 'move' : '';
      return;
    }
    if (Math.abs(e.clientX - drag.x) + Math.abs(e.clientY - drag.y) > 3) drag.moved = true;
    const s = st.spec;
    if (drag.word != null) {
      const snap = (v) => (Math.abs(v) < 0.01 ? 0 : Math.max(-0.5, Math.min(0.5, v))); // back in its place when near it
      setWord(drag.word, { dx: snap(drag.dx + (e.clientX - drag.x) / drag.w), dy: snap(drag.dy + (e.clientY - drag.y) / drag.h) });
      draw();
      return;
    }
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
  dlg.addEventListener('pointerup', () => {
    const d = drag;
    drag = null;
    if (!d) return;
    if (d.word != null) { if (d.changed || d.moved) render(); } // the controls now change this word
    else if (!d.moved && st.sel != null) { st.sel = null; render(); } // a click on the picture: back to all words
  });
  dlg.addEventListener('keydown', (e) => { // arrow keys nudge the selected word
    if (st?.sel == null || !e.key.startsWith('Arrow') || e.target.matches('input, textarea')) return;
    const t = tokens(st.spec.text)[st.sel];
    if (!t) return;
    e.preventDefault();
    const k = wordLook(st.spec, t.i, t.w);
    const step = e.shiftKey ? 0.02 : 0.004;
    const dx = (k.dx || 0) + (e.key === 'ArrowLeft' ? -step : e.key === 'ArrowRight' ? step : 0);
    const dy = (k.dy || 0) + (e.key === 'ArrowUp' ? -step : e.key === 'ArrowDown' ? step : 0);
    setWord(st.sel, { dx: Math.max(-0.5, Math.min(0.5, dx)), dy: Math.max(-0.5, Math.min(0.5, dy)) });
    draw();
  });
  dlg.addEventListener('close', () => { dlg.innerHTML = ''; });
}
