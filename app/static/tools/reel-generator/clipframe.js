/* Moving, zooming and cropping a footage clip in the player (CapCut-style). Click the video to select the clip under
   the playhead: drag it to move it, drag a corner or scroll / pinch to zoom it. In crop mode the clip shows whole
   and a crop box with handles picks the part of it that is used.

   The clip's keys (scale, pos_x, pos_y, crop_x/y/w/h) are those of framing.py, which the export uses: the preview
   (preview.js place()) and the export do the same sums, so what you see is what is exported. */
import { FRAME_DEFAULT, frameOf } from './preview.js';

const SNAP = 6; // px on screen
const KEEP = 0.04; // share of the frame a moved clip keeps on it
const MIN_CROP = 0.05;
export const MIN_SCALE = 0.1;
export const MAX_SCALE = 8;
const CORNERS = ['nw', 'ne', 'se', 'sw'];
const HANDLES = ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w'];
export const CROP_ASPECTS = [['free', 'Free'], ['frame', 'Frame'], ['9:16', '9:16'], ['1:1', '1:1'], ['16:9', '16:9']];

const r4 = (v) => Math.round(v * 10000) / 10000;
const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), hi);

export class ClipStage {
  /* layer: the element over the video, under the text and shapes. hooks:
       state()        -> { index, clip, selected, cropping, aspect, out: {width, height} } (index: the clip under
                         the playhead, -1 none; aspect: the crop box's locked shape key)
       rect(i)        -> the clip's rect on screen (preview.screenRect), or null
       select(i)      the clip was clicked (i: its index)
       begin()        -> an undo point, before a drag changes anything (null: locked)
       live()         the clip changed (redraw the preview and the panel)
       commit(point)  the drag is over: keep the change
       cropDone()     leave crop mode
       cropAspect(k)  lock the crop box to a shape (CROP_ASPECTS) */
  constructor(layer, hooks) {
    this.layer = layer;
    this.h = hooks;
    this.key = null;
    this.guides = { v: [], h: [] };
    this.wheel = null;
    layer.addEventListener('pointerdown', (e) => this.down(e));
    layer.addEventListener('dblclick', (e) => { if (!this.h.state().cropping && this.h.state().index >= 0) this.h.dblclick?.(); e.preventDefault(); });
    layer.addEventListener('wheel', (e) => this.onWheel(e), { passive: false });
    layer.addEventListener('click', (e) => {
      const b = e.target.closest('[data-crop]');
      if (!b) return;
      if (b.dataset.crop === 'done') this.h.cropDone();
      else if (b.dataset.crop === 'reset') this.resetCrop();
      else this.h.cropAspect(b.dataset.crop);
    });
  }

  draw(force = false) {
    const s = this.h.state();
    const r = s.index >= 0 && (s.selected || s.cropping) ? this.h.rect(s.index) : null;
    const W = this.layer.clientWidth;
    const H = this.layer.clientHeight;
    const key = `${W}x${H}|${s.index}|${s.selected}|${s.cropping}|${s.aspect}|${r ? [r.left, r.top, r.width, r.height].map((v) => v.toFixed(1)) : ''}|${JSON.stringify(s.clip ? frameOf(s.clip) : null)}|${this.guides.v}|${this.guides.h}`;
    if (key === this.key && !force) return;
    this.key = key;
    this.layer.classList.toggle('crop', Boolean(s.cropping && r));
    if (!r) { this.layer.innerHTML = ''; return; }
    const box = (x, y, w, h) => `left:${x}px;top:${y}px;width:${w}px;height:${h}px`;
    if (s.cropping) {
      const f = frameOf(s.clip);
      const cx = r.left + f.crop_x * r.width;
      const cy = r.top + f.crop_y * r.height;
      const pc = Math.round(f.crop_w * 100);
      const ph = Math.round(f.crop_h * 100);
      this.layer.innerHTML = `<div class="cf-crop" style="${box(cx, cy, f.crop_w * r.width, f.crop_h * r.height)}">
          <span class="cf-third v1"></span><span class="cf-third v2"></span><span class="cf-third h1"></span><span class="cf-third h2"></span>
          ${HANDLES.map((d) => `<span class="cf-h" data-hd="${d}"></span>`).join('')}</div>
        <div class="cf-bar" role="toolbar" aria-label="Crop">
          ${CROP_ASPECTS.map(([k, l]) => `<button type="button" data-crop="${k}" aria-pressed="${s.aspect === k}">${l}</button>`).join('')}
          <span class="cf-size">${pc}% × ${ph}%</span>
          <button type="button" data-crop="reset" title="Use the whole picture">Reset</button>
          <button type="button" data-crop="done" class="cf-done" title="Done (Enter)">Done</button>
        </div>`;
      return;
    }
    const guides = [...this.guides.v.map((x) => `<span class="ov-guide v" style="left:${x * W}px"></span>`),
      ...this.guides.h.map((y) => `<span class="ov-guide h" style="top:${y * H}px"></span>`)].join('');
    // the part of the clip that is on the frame: a zoomed-in clip's own edges are off screen, and so would its handles be
    const x0 = Math.max(0, r.left);
    const y0 = Math.max(0, r.top);
    const x1 = Math.min(W, r.left + r.width);
    const y1 = Math.min(H, r.top + r.height);
    this.layer.innerHTML = `<div class="cf-frame" style="${box(x0, y0, Math.max(0, x1 - x0), Math.max(0, y1 - y0))}">
      ${CORNERS.map((d) => `<span class="cf-h" data-hd="${d}"></span>`).join('')}</div>${guides}`;
  }

  /* the crop box's width / height in source px, for a locked shape (null: free) */
  aspectRatio(s, size) {
    const { aspect, out } = s;
    if (!aspect || aspect === 'free') return null;
    if (aspect === 'frame') return out.width / out.height;
    const [a, b] = aspect.split(':').map(Number);
    return a / b;
  }

  resetCrop() {
    const s = this.h.state();
    if (!s.clip) return;
    const point = this.h.begin();
    if (!point) return;
    Object.assign(s.clip, { crop_x: 0, crop_y: 0, crop_w: 1, crop_h: 1 });
    this.h.live();
    this.h.commit(point);
  }

  /* move v (a share of the frame) onto the nearest of the edges / centre within SNAP px: [offset, guide] */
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
    if (e.button !== 0 || e.target.closest('[data-crop]')) return;
    const s = this.h.state();
    if (s.index < 0) return;
    const hd = e.target.closest('[data-hd]')?.dataset.hd;
    if (s.cropping) {
      if (!hd && !e.target.closest('.cf-crop')) return;
      e.preventDefault();
      this.dragCrop(e, s, hd);
      return;
    }
    if (!s.selected) this.h.select(s.index);
    e.preventDefault();
    const st = this.h.state();
    if (!st.clip) return;
    const r = this.h.rect(st.index);
    if (!r) return;
    this.dragFrame(e, st, r, hd);
  }

  /* the frame: move (body) or zoom around the centre (a corner) */
  dragFrame(e, s, r, hd) {
    const clip = s.clip;
    const f0 = frameOf(clip);
    const W = this.layer.clientWidth;
    const H = this.layer.clientHeight;
    const lr = this.layer.getBoundingClientRect();
    const cx = lr.left + r.left + r.width / 2;
    const cy = lr.top + r.top + r.height / 2;
    const d0 = Math.max(8, Math.hypot(e.clientX - cx, e.clientY - cy));
    const sx = e.clientX;
    const sy = e.clientY;
    let point = null;
    document.body.classList.add('ov-dragging');
    const move = (ev) => {
      if (!point && Math.hypot(ev.clientX - sx, ev.clientY - sy) < 3) return;
      if (!point) { point = this.h.begin(); if (!point) return; }
      const guides = { v: [], h: [] };
      const free = ev.altKey; // hold ⌥ to place freely
      if (hd) {
        let scale = f0.scale * (Math.hypot(ev.clientX - cx, ev.clientY - cy) / d0);
        if (!free && Math.abs(scale - 1) < 0.03) scale = 1; // back to exactly filling the frame
        clip.scale = r4(clamp(scale, MIN_SCALE, MAX_SCALE));
      } else {
        const w = r.width / W; // the clip's size, shares of the frame
        const h = r.height / H;
        let px = f0.pos_x + (ev.clientX - sx) / W;
        let py = f0.pos_y + (ev.clientY - sy) / H;
        if (!free) {
          const left = 0.5 + px - w / 2;
          const top = 0.5 + py - h / 2;
          px += this.snap([left, left + w / 2, left + w], W, guides.v);
          py += this.snap([top, top + h / 2, top + h], H, guides.h);
        }
        const mx = 0.5 + w / 2 - KEEP; // a part of it stays on the frame, so it can't get lost
        const my = 0.5 + h / 2 - KEEP;
        clip.pos_x = r4(clamp(px, -mx, mx));
        clip.pos_y = r4(clamp(py, -my, my));
      }
      this.guides = guides;
      this.h.live();
    };
    const up = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
      window.removeEventListener('pointercancel', up);
      document.body.classList.remove('ov-dragging');
      this.guides = { v: [], h: [] };
      this.draw(true);
      if (point) this.h.commit(point);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
    window.addEventListener('pointercancel', up);
  }

  /* the crop box: move it (body) or drag an edge or corner; with a locked shape the corners keep it */
  dragCrop(e, s, hd) {
    const clip = s.clip;
    const r = this.h.rect(s.index);
    if (!r) return;
    const f0 = frameOf(clip);
    const ratio = this.aspectRatio(s);
    const [srcW, srcH] = r.size;
    const sx = e.clientX;
    const sy = e.clientY;
    let point = null;
    document.body.classList.add('ov-dragging');
    const move = (ev) => {
      if (!point && Math.hypot(ev.clientX - sx, ev.clientY - sy) < 2) return;
      if (!point) { point = this.h.begin(); if (!point) return; }
      const dx = (ev.clientX - sx) / r.width;
      const dy = (ev.clientY - sy) / r.height;
      let { crop_x: x, crop_y: y, crop_w: w, crop_h: h } = f0;
      if (!hd) {
        x = clamp(f0.crop_x + dx, 0, 1 - w);
        y = clamp(f0.crop_y + dy, 0, 1 - h);
      } else {
        if (hd.includes('w')) { x = clamp(f0.crop_x + dx, 0, f0.crop_x + f0.crop_w - MIN_CROP); w = f0.crop_x + f0.crop_w - x; }
        if (hd.includes('e')) w = clamp(f0.crop_w + dx, MIN_CROP, 1 - f0.crop_x);
        if (hd.includes('n')) { y = clamp(f0.crop_y + dy, 0, f0.crop_y + f0.crop_h - MIN_CROP); h = f0.crop_y + f0.crop_h - y; }
        if (hd.includes('s')) h = clamp(f0.crop_h + dy, MIN_CROP, 1 - f0.crop_y);
        if (ratio) {
          // keep the shape: w * srcW / (h * srcH) = ratio, from the side that was dragged, inside the picture
          const fromW = hd === 'e' || hd === 'w' || (hd.length === 2 && Math.abs(dx) >= Math.abs(dy));
          if (fromW) h = (w * srcW) / ratio / srcH; else w = (h * srcH * ratio) / srcW;
          const maxW = hd.includes('w') ? f0.crop_x + f0.crop_w : 1 - (hd.includes('e') ? f0.crop_x : x);
          const maxH = hd.includes('n') ? f0.crop_y + f0.crop_h : 1 - (hd.includes('s') ? f0.crop_y : y);
          const k = Math.min(1, maxW / w, maxH / h);
          w *= k; h *= k;
          if (hd.includes('w')) x = f0.crop_x + f0.crop_w - w;
          if (hd.includes('n')) y = f0.crop_y + f0.crop_h - h;
          if (hd === 'e' || hd === 'w') y = clamp(f0.crop_y + (f0.crop_h - h) / 2, 0, 1 - h);
          if (hd === 'n' || hd === 's') x = clamp(f0.crop_x + (f0.crop_w - w) / 2, 0, 1 - w);
        }
      }
      Object.assign(clip, { crop_x: r4(x), crop_y: r4(y), crop_w: r4(Math.max(MIN_CROP, w)), crop_h: r4(Math.max(MIN_CROP, h)) });
      this.h.live();
    };
    const up = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
      window.removeEventListener('pointercancel', up);
      document.body.classList.remove('ov-dragging');
      this.draw(true);
      if (point) this.h.commit(point);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
    window.addEventListener('pointercancel', up);
  }

  /* scroll or pinch (a trackpad pinch is a wheel with ctrl) over the selected clip: zoom; one undo step per gesture */
  onWheel(e) {
    const s = this.h.state();
    if (!s.selected || s.cropping || !s.clip) return;
    e.preventDefault();
    if (!this.wheel) {
      const point = this.h.begin();
      if (!point) return;
      this.wheel = { point, timer: 0 };
    }
    const k = Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0015));
    s.clip.scale = r4(clamp(frameOf(s.clip).scale * k, MIN_SCALE, MAX_SCALE));
    this.h.live();
    clearTimeout(this.wheel.timer);
    this.wheel.timer = setTimeout(() => { const { point } = this.wheel; this.wheel = null; this.h.commit(point); }, 400);
  }
}

/* the crop box locked to a shape, as large as fits, around the current one's centre */
export function fitCropAspect(clip, ratio, size) {
  const f = frameOf(clip);
  if (!ratio || !size) return;
  const [srcW, srcH] = size;
  let w = 1;
  let h = (w * srcW) / ratio / srcH;
  if (h > 1) { h = 1; w = (h * srcH * ratio) / srcW; }
  const cx = f.crop_x + f.crop_w / 2;
  const cy = f.crop_y + f.crop_h / 2;
  Object.assign(clip, {
    crop_w: r4(w), crop_h: r4(h), crop_x: r4(clamp(cx - w / 2, 0, 1 - w)), crop_y: r4(clamp(cy - h / 2, 0, 1 - h)),
  });
}

export const resetFrame = (clip) => Object.assign(clip, FRAME_DEFAULT);
