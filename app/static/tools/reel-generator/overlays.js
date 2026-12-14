/* Text and shapes over the video ("overlays", kept in settings.overlays; checked by effects.clean_overlays and
   burned into the export by overlays.py with libass). This draws them over the preview and lets you pick one,
   move it, resize it and snap it to the frame's edges and centre lines.

   Positions and sizes are shares of the frame: a rectangle's x, y is its top-left corner; a text's x, y is the
   point it hangs from (left / centre / right edge by its alignment, and its vertical middle). */
import { esc } from './common.js';

export const FONT_FACTOR = 0.86; // CSS px per libass font-size unit (the subtitles use the same)
export const MAX_OVERLAYS = 40;
export const FADE = 0.25; // s, overlays.FADE_MS
export const BLUR_SIGMA = 30; // the strongest blur, px at 1080 (effects.BLUR_SIGMA)
const boxed = (o) => o.kind !== 'text'; // a rectangle, a blur or an image: a box with a size
const CORNERS = ['nw', 'ne', 'se', 'sw'];
const SNAP = 6; // px on screen
const MIN_SHARE = 0.02;
const KEEP = 0.04; // share of the frame a dragged box keeps on screen
const ANCHOR = { left: 0, center: 0.5, right: 1 };
const HANDLES = ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w'];

export const uid = () => Math.random().toString(36).slice(2, 10);

export function newOverlay(kind, { t, duration, settings, ...extra }) {
  const start = t < duration - 0.5 ? Math.round(t * 10) / 10 : 0;
  const base = { id: uid(), kind, start, end: duration, opacity: 100, fade: false };
  if (kind === 'rect') {
    return { ...base, x: 0.2, y: 0.42, w: 0.6, h: 0.16, fill: '#000000', opacity: 60, radius: 30, stroke: 0, stroke_color: '#FFFFFF' };
  }
  if (kind === 'image') { // `picture`: {src, width, height, name} from the upload; a width of 40%, its own shape
    const { picture: p, width: W = 1080, height: H = 1920 } = extra;
    const w = 0.4;
    const ar = p.width / p.height;
    const h = Math.min(0.9, (w * W) / ar / H);
    return { ...base, start: 0, end: duration, x: (1 - w) / 2, y: (1 - h) / 2, w, h: Math.round(h * 10000) / 10000,
      ar, src: p.src, name: p.name || '' };
  }
  if (kind === 'blur') { // a channel name or a logo is usually there all the time: the whole reel
    return { ...base, start: 0, end: duration, x: 0.3, y: 0.46, w: 0.4, h: 0.08, strength: 60 };
  }
  return {
    ...base, x: 0.5, y: 0.5, text: 'Your text', font: settings.subtitles.font, size: 7, color: '#FFFFFF', bold: true,
    align: 'center', outline: 3, outline_color: '#000000',
  };
}

export const visibleAt = (o, t) => t >= o.start && t < o.end;

/* how far faded in at time t (1 = fully shown) */
export function fadeAt(o, t) {
  if (!o.fade) return 1;
  return Math.max(0, Math.min(1, (t - o.start) / FADE, (o.end - t) / FADE));
}

export function label(o) {
  if (o.kind === 'rect') return 'Rectangle';
  if (o.kind === 'blur') return 'Blur';
  if (o.kind === 'image') return o.name ? `Image · ${o.name}` : 'Image';
  const line = (o.text || '').split('\n').find((x) => x.trim()) || 'Empty text';
  return line.length > 40 ? `${line.slice(0, 40)}…` : line;
}

export class OverlayStage {
  /* layer: the element over the video; hooks:
       state()        -> { overlays, width, height, selected } (output size in px)
       font(name)     -> CSS font-family for a font setting
       select(id)     pick an overlay (null: none)
       begin()        -> an undo point, before a drag changes anything
       live()         something moved (redraw what shows the numbers)
       commit(point)  the drag is over: keep the change
       edit(id)       double-click: edit this text */
  constructor(layer, hooks) {
    this.layer = layer;
    this.h = hooks;
    this.key = null;
    this.t = 0;
    this.guides = { v: [], h: [] };
    layer.addEventListener('pointerdown', (e) => this.down(e));
    layer.addEventListener('dblclick', (e) => {
      const el = e.target.closest('[data-ov]');
      if (el) this.h.edit(el.dataset.ov);
    });
  }

  get scale() { return this.layer.clientWidth / this.h.state().width; }

  draw(t, force = false) {
    this.t = t;
    const s = this.h.state();
    const W = this.layer.clientWidth;
    const H = this.layer.clientHeight;
    const vis = s.overlays.filter((o) => visibleAt(o, t));
    const key = `${W}x${H}|${s.selected}|${JSON.stringify(vis)}|${this.guides.v}|${this.guides.h}`;
    if (key !== this.key || force) {
      this.key = key;
      this.render(vis, s, W, H);
    }
    for (const o of vis) {
      if (!o.fade) continue;
      const el = this.layer.querySelector(`[data-ov="${o.id}"]`);
      if (el) el.style.opacity = (o.opacity / 100) * fadeAt(o, t);
    }
  }

  render(vis, s, W, H) {
    const scale = W / s.width;
    const short = Math.min(s.width, s.height);
    // blurs work on the footage, under every other layer (as in the export): drawn first, so they blur only it
    const order = [...vis.filter((o) => o.kind === 'blur'), ...vis.filter((o) => o.kind !== 'blur')];
    const html = order.map((o) => {
      const op = (o.opacity / 100) * fadeAt(o, this.t);
      const sel = o.id === s.selected ? ' sel' : '';
      if (o.kind === 'image') {
        return `<img class="ov ov-img${sel}" data-ov="${o.id}" src="${esc(this.h.image(o.src))}" alt="" draggable="false"
          style="left:${o.x * W}px;top:${o.y * H}px;width:${o.w * W}px;height:${o.h * H}px;opacity:${op}">`;
      }
      if (o.kind === 'blur') { // the same blur the export uses, scaled to the preview
        const px = BLUR_SIGMA * (o.strength / 100) * (short / 1080) * scale;
        const f = `blur(${px.toFixed(1)}px)`;
        return `<div class="ov ov-blur${sel}" data-ov="${o.id}" style="left:${o.x * W}px;top:${o.y * H}px;width:${o.w * W}px;height:${o.h * H}px;
          backdrop-filter:${f};-webkit-backdrop-filter:${f}"></div>`;
      }
      if (o.kind === 'rect') {
        const w = o.w * W;
        const h = o.h * H;
        const r = (o.radius / 100) * Math.min(w, h) / 2;
        const stroke = o.stroke * (short / 1080) * scale;
        return `<div class="ov ov-rect${sel}" data-ov="${o.id}" style="left:${o.x * W}px;top:${o.y * H}px;width:${w}px;height:${h}px;
          background:${o.fill};border-radius:${r}px;opacity:${op};${stroke ? `box-shadow:0 0 0 ${stroke}px ${o.stroke_color};` : ''}"></div>`;
      }
      const size = short * (o.size / 100) * scale * FONT_FACTOR;
      const outline = o.outline * (short / 1080) * scale * 2;
      return `<div class="ov ov-text${sel}" data-ov="${o.id}" dir="auto" style="left:${o.x * W}px;top:${o.y * H}px;
        transform:translate(${-ANCHOR[o.align] * 100}%,-50%);text-align:${o.align};font-family:${esc(this.h.font(o.font))};
        font-size:${size}px;font-weight:${o.bold ? 700 : 400};color:${o.color};opacity:${op};
        ${outline ? `-webkit-text-stroke:${outline}px ${o.outline_color};` : ''}">${esc(o.text) || '&nbsp;'}</div>`;
    }).join('');
    const guides = [...this.guides.v.map((x) => `<span class="ov-guide v" style="left:${x * W}px"></span>`),
      ...this.guides.h.map((y) => `<span class="ov-guide h" style="top:${y * H}px"></span>`)].join('');
    this.layer.innerHTML = html + guides;
    const sel = vis.find((o) => o.id === s.selected);
    if (sel) this.frame(sel);
  }

  /* the selection frame and its handles, around the box as it shows on screen */
  frame(o) {
    const el = this.layer.querySelector(`[data-ov="${o.id}"]`);
    if (!el) return;
    const lr = this.layer.getBoundingClientRect();
    const r = el.getBoundingClientRect();
    const handles = o.kind === 'image' || o.kind === 'text' ? CORNERS : HANDLES;
    const f = document.createElement('div');
    f.className = `ov-frame ${o.kind}`;
    f.style.cssText = `left:${r.left - lr.left}px;top:${r.top - lr.top}px;width:${r.width}px;height:${r.height}px`;
    f.innerHTML = handles.map((d) => `<span class="ov-h" data-hd="${d}"></span>`).join('');
    this.layer.append(f);
  }

  /* the box of an overlay on screen, as shares of the frame (texts are measured) */
  box(o) {
    if (boxed(o)) return { x: o.x, y: o.y, w: o.w, h: o.h };
    const el = this.layer.querySelector(`[data-ov="${o.id}"]`);
    const W = this.layer.clientWidth || 1;
    const H = this.layer.clientHeight || 1;
    const w = el ? el.offsetWidth / W : 0.2;
    const h = el ? el.offsetHeight / H : 0.08;
    return { x: o.x - ANCHOR[o.align] * w, y: o.y - h / 2, w, h };
  }

  /* move v (a share of the frame) onto the nearest of the edges/centre within SNAP px; returns [offset, guide] */
  snap(points, size, guides) {
    let best = null;
    for (const p of points) {
      for (const g of [0, 0.5, 1]) {
        const d = g - p;
        if (Math.abs(d) * size <= SNAP && (!best || Math.abs(d) < Math.abs(best[0]))) best = [d, g];
      }
    }
    if (best) guides.push(best[1]);
    return best ? best[0] : 0;
  }

  down(e) {
    if (e.button !== 0) return;
    const hd = e.target.closest('[data-hd]')?.dataset.hd;
    const el = e.target.closest('[data-ov]');
    const s = this.h.state();
    const id = hd ? s.selected : el?.dataset.ov;
    if (!id) return; // the screen itself: the editor deselects
    e.preventDefault();
    e.stopPropagation();
    if (id !== s.selected) this.h.select(id);
    const o = this.h.state().overlays.find((x) => x.id === id);
    if (!o) return;
    const start = { ...o };
    const box0 = this.box(o);
    const W = this.layer.clientWidth;
    const H = this.layer.clientHeight;
    const sx = e.clientX;
    const sy = e.clientY;
    let point = null;
    document.body.classList.add('ov-dragging');

    const move = (ev) => {
      const dx = (ev.clientX - sx) / W;
      const dy = (ev.clientY - sy) / H;
      if (!point && Math.hypot(ev.clientX - sx, ev.clientY - sy) < 3) return;
      if (!point) point = this.h.begin();
      const guides = { v: [], h: [] };
      const free = ev.altKey; // hold ⌥ to place freely
      if (!hd) {
        // move: the box's edges and centre snap to the frame's
        let x = box0.x + dx;
        let y = box0.y + dy;
        if (!free) {
          x += this.snap([x, x + box0.w / 2, x + box0.w], W, guides.v);
          y += this.snap([y, y + box0.h / 2, y + box0.h], H, guides.h);
        }
        // a part of it always stays on the frame, so it can't get lost off the edge
        x = Math.min(Math.max(x, KEEP - box0.w), 1 - KEEP);
        y = Math.min(Math.max(y, KEEP - box0.h), 1 - KEEP);
        o.x = round(x + (o.kind === 'text' ? ANCHOR[o.align] * box0.w : 0));
        o.y = round(y + (o.kind === 'text' ? box0.h / 2 : 0));
      } else if (boxed(o)) {
        let { x, y, w, h } = start;
        if (hd.includes('w')) { x = start.x + dx; w = start.w - dx; }
        if (hd.includes('e')) w = start.w + dx;
        if (hd.includes('n')) { y = start.y + dy; h = start.h - dy; }
        if (hd.includes('s')) h = start.h + dy;
        if ((ev.shiftKey || o.kind === 'image') && hd.length === 2) { // keep the shape (an image always does)
          const k = Math.max(w / start.w, h / start.h);
          if (hd.includes('w')) x = start.x + start.w - start.w * k;
          if (hd.includes('n')) y = start.y + start.h - start.h * k;
          w = start.w * k; h = start.h * k;
        }
        if (!free) {
          if (hd.includes('w')) { const d = this.snap([x], W, guides.v); x += d; w -= d; }
          if (hd.includes('e')) w += this.snap([x + w], W, guides.v);
          if (hd.includes('n')) { const d = this.snap([y], H, guides.h); y += d; h -= d; }
          if (hd.includes('s')) h += this.snap([y + h], H, guides.h);
        }
        if (w < MIN_SHARE) { if (hd.includes('w')) x -= MIN_SHARE - w; w = MIN_SHARE; }
        if (h < MIN_SHARE) { if (hd.includes('n')) y -= MIN_SHARE - h; h = MIN_SHARE; }
        Object.assign(o, { x: round(x), y: round(y), w: round(w), h: round(h) });
      } else {
        // a text's corner scales its size around the point it hangs from
        const sxn = hd.includes('e') ? 1 : -1;
        const syn = hd.includes('s') ? 1 : -1;
        const grow = (sxn * (ev.clientX - sx) + syn * (ev.clientY - sy)) / Math.max(20, (box0.w * W + box0.h * H) / 2);
        o.size = Math.round(Math.min(30, Math.max(2, start.size * (1 + grow))) * 10) / 10;
      }
      this.guides = guides;
      this.draw(this.t, true);
      this.h.live();
    };
    // the layer is redrawn while dragging, so listen on the window rather than capture on an element
    const up = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
      window.removeEventListener('pointercancel', up);
      document.body.classList.remove('ov-dragging');
      this.guides = { v: [], h: [] };
      this.draw(this.t, true);
      if (point) this.h.commit(point);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
    window.addEventListener('pointercancel', up);
  }
}

const round = (v) => Math.round(v * 10000) / 10000;
