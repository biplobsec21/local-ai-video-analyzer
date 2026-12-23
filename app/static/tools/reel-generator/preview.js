/* The editor's player. The narration (<audio>) is the clock; footage plays in two stacked, always-muted <video>
   elements so the next clip can load behind the current one (and cross-fade over it). Looks and the gentle zoom
   are CSS versions of the export's ffmpeg filters (same presets, see effects.py), and the subtitles are drawn
   from the same layout the export burns in. */
import { esc, stream } from './common.js';

export const MIN_SPEED = 0.6;

function rgba(hex, alpha) {
  const n = parseInt(hex.slice(1), 16);
  return `rgb(${n >> 16} ${(n >> 8) & 255} ${n & 255} / ${alpha})`;
}
const ZOOM = 0.08;
const CROP_INSET = 0.86; // the picture's size while its crop is edited
const DRIFT = 0.3;

/* How a clip fills its time: same rule as timeline.playback() on the server. */
export function playback(clip, sourceDuration, extra = 0) {
  const span = clip.end - clip.start + extra;
  const available = (sourceDuration || 0) - clip.in_point;
  if (!sourceDuration || available >= span) return { speed: 1, loop: false };
  if (available >= span * MIN_SPEED) return { speed: available / span, loop: false };
  return { speed: 1, loop: true };
}

/* Background audio: where in its file it is at time t of the reel, and how loud (audio.mix_graph on the server). */
export function soundPosition(a, t) {
  const at = a.in_point + t - a.start;
  return a.loop ? at % a.length : at;
}
export function soundGain(a, t, duration) {
  const end = Math.min(a.end, duration);
  const span = end - a.start;
  const into = Math.min(a.fade_in, span);
  const out = Math.min(a.fade_out, span);
  let g = a.volume / 100;
  if (into > 0) g *= Math.min(1, Math.max(0, (t - a.start) / into));
  if (out > 0) g *= Math.min(1, Math.max(0, (end - t) / out));
  return g;
}

/* Where a clip sits in the frame: the same keys and sums as framing.py on the server (clean() and rect()). */
export const FRAME_DEFAULT = { scale: 1, pos_x: 0, pos_y: 0, crop_x: 0, crop_y: 0, crop_w: 1, crop_h: 1 };
export const FRAME_KEYS = Object.keys(FRAME_DEFAULT);
export const frameOf = (clip) => Object.fromEntries(FRAME_KEYS.map((k) => [k, Number.isFinite(clip?.[k]) ? clip[k] : FRAME_DEFAULT[k]]));
export const isPlainFrame = (clip) => FRAME_KEYS.every((k) => Math.abs(frameOf(clip)[k] - FRAME_DEFAULT[k]) < 1e-6);

/* The cropped picture on the frame, in output px (it may reach past the frame); s: source px -> output px. */
export function frameRect(f, srcW, srcH, outW, outH, fit) {
  const cw = f.crop_w * srcW;
  const ch = f.crop_h * srcH;
  const base = fit === 'fill' ? Math.max(outW / cw, outH / ch) : Math.min(outW / cw, outH / ch);
  const s = base * f.scale;
  const width = cw * s;
  const height = ch * s;
  return { left: outW / 2 + f.pos_x * outW - width / 2, top: outH / 2 + f.pos_y * outH - height / 2, width, height, s };
}

export function sourceTime(clip, t, sourceDuration) {
  const local = Math.max(0, t - clip.start);
  const pb = playback(clip, sourceDuration);
  if (pb.loop) {
    const avail = Math.max(0.1, sourceDuration - clip.in_point);
    return clip.in_point + (local % avail);
  }
  return clip.in_point + local * pb.speed;
}

/* The vintage finish's colour (finish.picture_steps) as CSS, added to the colour look. Grain, flicker and the lens
   flare are only in the export. */
export function withFinish(look, fin) {
  const v = (fin?.vintage || 0) / 100;
  if (!v) return look;
  const css = `sepia(${(0.32 * v).toFixed(3)}) saturate(${(1 - 0.26 * v).toFixed(3)}) contrast(${(1 - 0.07 * v).toFixed(3)}) brightness(${(1 + 0.02 * v).toFixed(3)})`;
  return look === 'none' ? css : `${look} ${css}`;
}

export class Preview {
  constructor(els, getState) {
    this.els = els; // {screen, va, vb, backdrop, subs, audio, nofootage, fxBlur, fxShade, fxVignette}
    this.get = getState;
    this.slots = [{ el: els.va, vid: null, idx: -1 }, { el: els.vb, vid: null, idx: -1 }];
    this.active = 0;
    this.t = 0;
    this.playing = false;
    this.sounds = new Map(); // the background audio's players, by id
    this.groupKey = null;
    this.onTime = () => {};
    this.onPlayState = () => {};
    this.ctx = els.backdrop.getContext('2d');
    this.cropping = -1; // the clip whose crop is being edited: shown whole, uncropped
    for (const s of this.slots) {
      s.el.muted = true;
      s.el.addEventListener('seeked', () => this.draw());
      s.el.addEventListener('loadeddata', () => this.draw());
      s.el.addEventListener('loadedmetadata', () => this.draw(true));
    }
    els.audio.addEventListener('ended', () => this.pause());
    this.loop = this.loop.bind(this);
    requestAnimationFrame(this.loop);
  }

  get time() { return this.t; }

  setSource(url) {
    this.pause();
    this.els.audio.src = url;
    this.t = 0;
    for (const s of this.slots) { s.el.removeAttribute('src'); s.el.load(); s.vid = null; s.idx = -1; }
    this.groupKey = null;
    this.dropSounds();
  }

  play() {
    const { duration } = this.get();
    if (this.t >= duration - 0.05) this.seek(0);
    this.els.audio.currentTime = this.t;
    this.els.audio.play().catch(() => {});
    this.playing = true;
    this.syncSounds(true);
    this.onPlayState(true);
  }

  pause() {
    this.els.audio.pause();
    this.playing = false;
    this.syncSounds();
    for (const s of this.slots) s.el.pause();
    this.onPlayState(false);
  }

  toggle() { if (this.playing) this.pause(); else this.play(); }

  seek(t) {
    const { duration } = this.get();
    this.t = Math.min(Math.max(0, t), duration || 0);
    this.els.audio.currentTime = this.t;
    this.draw(true);
    this.onTime(this.t);
  }

  loop() {
    if (this.playing) {
      this.t = this.els.audio.currentTime;
      this.draw();
      this.onTime(this.t);
    }
    requestAnimationFrame(this.loop);
  }

  dropSounds(keep = []) {
    for (const [id, s] of this.sounds) {
      if (keep.some((a) => a.id === id && a.url === s.url)) continue;
      s.el.pause();
      s.el.removeAttribute('src');
      s.el.load();
      this.sounds.delete(id);
    }
  }

  /* Keep the background audio in step with the narration. `pressed`: play was just pressed, when the browser lets
     every player start; the ones whose time hasn't come stop again at once and may then start by themselves later. */
  syncSounds(pressed = false) {
    const { sounds = [], duration } = this.get();
    const t = this.t;
    this.dropSounds(sounds);
    for (const a of sounds) {
      let s = this.sounds.get(a.id);
      if (!s) {
        s = { url: a.url, el: new Audio(a.url) };
        s.el.preload = 'auto';
        this.sounds.set(a.id, s);
      }
      const { el } = s;
      el.loop = a.loop;
      el.volume = Math.min(1, Math.max(0, soundGain(a, t, duration)));
      if (pressed && el.paused) el.play().catch(() => {});
      const want = soundPosition(a, t);
      if (!this.playing || t < a.start || t >= Math.min(a.end, duration) || (!a.loop && want > a.length - 0.05)) {
        if (!el.paused) el.pause();
        continue;
      }
      let off = Math.abs(el.currentTime - want);
      if (a.loop) off = Math.min(off, Math.abs(a.length - off));
      if (el.readyState >= 1 && !el.seeking && off > (el.paused ? 0.04 : DRIFT)) el.currentTime = want;
      if (el.paused) el.play().catch(() => {});
    }
  }

  clipIndexAt(t) {
    const { clips } = this.get();
    for (let i = 0; i < clips.length; i++) if (t >= clips[i].start && t < clips[i].end) return i;
    return clips.length && t >= clips[clips.length - 1].end - 1e-6 ? clips.length - 1 : -1;
  }

  /* Make `slot` show clip i at time t. */
  sync(slot, clip, t, playing) {
    const { videos } = this.get();
    const v = videos[clip.video_id] || {};
    const want = sourceTime(clip, t, v.duration);
    const el = slot.el;
    if (slot.vid !== clip.video_id) {
      slot.vid = clip.video_id;
      el.src = stream(clip.video_id);
      el.currentTime = want;
    } else if (el.readyState >= 1 && Math.abs(el.currentTime - want) > (playing ? DRIFT : 0.04)) {
      el.currentTime = want;
    }
    el.playbackRate = playback(clip, v.duration).speed;
    if (playing && el.paused) el.play().catch(() => {});
    if (!playing && !el.paused) el.pause();
  }

  draw(force = false) {
    const { clips, settings, catalog, duration } = this.get();
    const t = this.t;
    const i = this.clipIndexAt(t);
    const look = withFinish(catalog?.looks?.[settings.look]?.css || 'none', settings.finish);
    const blur = settings.fit === 'blur';
    this.syncSounds();
    this.els.screen.classList.toggle('fit-blur', blur);
    this.els.nofootage.hidden = i >= 0;
    if (i < 0) {
      for (const s of this.slots) { s.el.style.opacity = 0; s.el.pause(); s.idx = -1; }
      this.drawSubs(t);
      this.afterDraw?.(t, force);
      return;
    }
    const clip = clips[i];
    let cur = this.slots[this.active];
    if (cur.idx !== i || force) {
      const other = this.slots[1 - this.active];
      const reuse = cur.idx !== i && other.vid === clip.video_id && other.idx === i;
      if (cur.idx !== i) {
        // Switch: the incoming clip goes on top (pre-loaded in the other element when possible).
        const incoming = reuse || cur.vid !== clip.video_id ? other : cur;
        if (incoming !== cur) {
          const fade = this.playing && settings.transition === 'crossfade' && cur.idx >= 0 && Math.abs(cur.idx - i) === 1;
          incoming.el.style.transition = fade ? `opacity ${settings.transition_seconds}s linear` : 'none';
          incoming.el.style.zIndex = 2;
          cur.el.style.zIndex = 1;
          incoming.el.style.opacity = fade ? 0 : 1;
          if (fade) requestAnimationFrame(() => { incoming.el.style.opacity = 1; });
          const out = cur;
          setTimeout(() => { if (this.slots[this.active] !== out) { out.el.style.opacity = 0; out.el.pause(); } },
            fade ? settings.transition_seconds * 1000 + 50 : 0);
          this.active = 1 - this.active;
          cur = incoming;
        }
        cur.idx = i;
      }
    }
    cur.el.style.opacity = 1;
    cur.el.style.zIndex = 2;
    this.sync(cur, clip, t, this.playing);
    for (const s of this.slots) {
      s.el.style.filter = look;
      if (s.idx >= 0 && clips[s.idx]) {
        const c = clips[s.idx];
        const p = settings.motion === 'zoom' && this.cropping !== s.idx
          ? Math.min(1, Math.max(0, (t - c.start) / Math.max(0.1, c.end - c.start))) : 0;
        this.place(s, c, 1 + ZOOM * p);
      }
    }
    // Load the next clip behind this one shortly before it is needed.
    const next = clips[i + 1];
    const other = this.slots[1 - this.active];
    if (next && next.start - t < 2.5 && other.idx !== i + 1 && other.el.style.opacity !== '1') {
      other.idx = i + 1;
      this.sync(other, next, next.start, false);
      other.el.style.opacity = 0;
    }
    if (blur) this.drawBackdrop(cur.el, look, clip);
    this.drawSubs(t);
    this.afterDraw?.(t, force); // the text and shapes over the video (overlays.js)
    if (duration && t >= duration) this.pause();
  }

  /* The size of a clip's source picture: the loaded video's, else the library's. */
  sourceSize(slot, clip) {
    const el = slot?.el;
    if (el && slot.vid === clip.video_id && el.readyState >= 1 && el.videoWidth) return [el.videoWidth, el.videoHeight];
    const v = this.get().videos[clip.video_id] || {};
    return v.width && v.height ? [v.width, v.height] : null;
  }

  /* The clip's rect on screen, in screen px (null until the source's size is known). While its crop is edited it
     shows whole, fitted inside the frame. */
  screenRect(clip, slot = null, index = -1) {
    const { settings } = this.get();
    const size = this.sourceSize(slot || this.slots.find((s) => s.idx === index && s.vid === clip.video_id)
      || this.slots.find((s) => s.vid === clip.video_id), clip);
    if (!size) return null;
    const out = this.outSize();
    const k = this.els.screen.clientWidth / out.width;
    const cropping = index >= 0 && index === this.cropping;
    const f = cropping ? { ...FRAME_DEFAULT } : frameOf(clip);
    const r = frameRect(f, size[0], size[1], out.width, out.height, cropping ? 'blur' : settings.fit);
    if (cropping) { // a margin round the picture, so the crop box's edges and handles are clear of the frame's corners
      const m = CROP_INSET;
      Object.assign(r, { left: out.width / 2 + (r.left - out.width / 2) * m, top: out.height / 2 + (r.top - out.height / 2) * m,
        width: r.width * m, height: r.height * m });
    }
    return { left: r.left * k, top: r.top * k, width: r.width * k, height: r.height * k, k, size, frame: f };
  }

  outSize() {
    const { settings, catalog } = this.get();
    return catalog?.aspects?.[settings.aspect] || { width: 1080, height: 1920 };
  }

  /* Lay a slot's video where its clip sits: sized to the whole source, cut to the crop with clip-path, so moving
     and zooming never reloads anything. `zoom` is the gentle zoom (Ken Burns), around the frame's centre. */
  place(slot, clip, zoom) {
    const el = slot.el;
    const r = this.screenRect(clip, slot, slot.idx);
    if (!r) { // not known yet: the plain fit
      el.style.cssText = `filter:${el.style.filter};opacity:${el.style.opacity};z-index:${el.style.zIndex};transition:${el.style.transition}`;
      el.style.objectFit = this.get().settings.fit === 'blur' ? 'contain' : 'cover';
      el.style.transform = `scale(${zoom})`;
      return;
    }
    const f = r.frame;
    // the whole source picture, placed so that its crop lands on r
    const sw = r.width / f.crop_w;
    const sh = r.height / f.crop_h;
    const left = r.left - f.crop_x * sw;
    const top = r.top - f.crop_y * sh;
    const st = el.style;
    st.objectFit = 'fill';
    st.inset = 'auto';
    st.left = `${left}px`;
    st.top = `${top}px`;
    st.width = `${sw}px`;
    st.height = `${sh}px`;
    const pct = (v) => `${(v * 100).toFixed(4)}%`;
    st.clipPath = isPlainFrame(f) ? '' : `inset(${pct(f.crop_y)} ${pct(1 - f.crop_x - f.crop_w)} ${pct(1 - f.crop_y - f.crop_h)} ${pct(f.crop_x)})`;
    st.transformOrigin = `${this.els.screen.clientWidth / 2 - left}px ${this.els.screen.clientHeight / 2 - top}px`;
    st.transform = zoom !== 1 ? `scale(${zoom})` : '';
  }

  drawBackdrop(el, look, clip) {
    const c = this.els.backdrop;
    if (c.width !== 180) { c.width = 180; c.height = Math.round(180 * (this.els.screen.clientHeight / Math.max(1, this.els.screen.clientWidth))); }
    if (el.readyState < 2) return;
    this.ctx.filter = `blur(10px) ${look === 'none' ? '' : look}`;
    // the clip's cropped picture, filling the frame (as the export's blurred background)
    const f = frameOf(clip);
    const sx = f.crop_x * (el.videoWidth || 1);
    const sy = f.crop_y * (el.videoHeight || 1);
    const vw = f.crop_w * (el.videoWidth || 1);
    const vh = f.crop_h * (el.videoHeight || 1);
    const scale = Math.max(c.width / vw, c.height / vh) * 1.1;
    const w = vw * scale;
    const h = vh * scale;
    this.ctx.drawImage(el, sx, sy, vw, vh, (c.width - w) / 2, (c.height - h) / 2, w, h);
  }

  /* ---------- making the text stand out: the curves of subtitles.fx() on the server ---------- */
  drawFx(layout) {
    const { fxBlur, fxShade, fxVignette } = this.els;
    const fx = layout?.fx;
    const fxKey = `${JSON.stringify(fx)}|${this.els.screen.clientWidth}`;
    if (fxKey === this.fxKey) return;
    this.fxKey = fxKey;
    const v = fx?.vignette || 0;
    const dim = fx?.dim || 0;
    const layers = [];
    if (dim) layers.push(`linear-gradient(rgb(0 0 0 / ${dim}), rgb(0 0 0 / ${dim}))`); // the dark overlay
    if (v) {
      const stops = [`transparent ${fx.inner * 100}%`];
      for (let d = fx.inner + 0.05; d <= 1.0001; d += 0.05) {
        stops.push(`rgb(0 0 0 / ${(v * ((d - fx.inner) / (1 - fx.inner)) ** 1.5).toFixed(3)}) ${(d * 100).toFixed(1)}%`);
      }
      layers.push(`radial-gradient(ellipse farthest-corner at 50% 50%, ${stops.join(', ')})`);
    }
    if (layers.length) fxVignette.style.background = layers.join(', ');
    fxVignette.hidden = !layers.length;
    const b = fx?.backdrop;
    const band = (alpha) => {
      // weight 1 - smoothstep(core, 1, |y - center| / half), from 1.0 above the centre to 1.0 below it
      const stops = [];
      for (let k = -1; k <= 1.0001; k += 0.1) {
        const t = Math.min(1, Math.max(0, (Math.abs(k) - b.core) / (1 - b.core)));
        const y = ((b.center + k * b.half) / layout.height) * 100;
        stops.push(`rgb(0 0 0 / ${(alpha * (1 - t * t * (3 - 2 * t))).toFixed(3)}) ${y.toFixed(2)}%`);
      }
      return `linear-gradient(to bottom, ${stops.join(', ')})`;
    };
    fxShade.hidden = !(b && b.shade);
    if (b && b.shade) fxShade.style.background = band(b.shade);
    fxBlur.hidden = !(b && b.blur);
    if (b && b.blur) {
      const px = b.blur * (this.els.screen.clientWidth / layout.width);
      fxBlur.style.backdropFilter = fxBlur.style.webkitBackdropFilter = `blur(${px.toFixed(1)}px)`;
      fxBlur.style.maskImage = fxBlur.style.webkitMaskImage = band(1);
    }
  }

  /* ---------- subtitles ---------- */
  drawSubs(t) {
    const { layout } = this.get();
    const box = this.els.subs;
    if (!layout || !layout.style.show) { box.innerHTML = ''; this.groupKey = null; this.drawFx(layout); return; }
    const gi = layout.groups.findIndex((g) => t >= g.start && t < g.end);
    const st = layout.style;
    const scale = this.els.screen.clientWidth / layout.width;
    const key = `${gi}|${scale.toFixed(3)}|${JSON.stringify(st)}|${JSON.stringify(layout.fx)}|${gi >= 0 ? layout.groups[gi].words.map((w) => w.text).join(' ') : ''}`;
    if (key !== this.groupKey) {
      this.groupKey = key;
      this.drawFx(layout);
      if (gi < 0) { box.innerHTML = ''; return; }
      const g = layout.groups[gi];
      box.style.setProperty('--size', `${st.size * scale * 0.86}px`);
      box.style.setProperty('--stroke', `${st.outline * scale * 2}px`);
      box.style.setProperty('--shadow', `${Math.max(1, st.outline / 2) * scale}px`);
      box.style.setProperty('--color', st.color);
      box.style.setProperty('--hl', st.highlight);
      box.style.setProperty('--pop', st.pop / 100);
      box.style.setProperty('--mid', (100 + st.pop) / 200);
      box.style.setProperty('--margin', `${st.margin * scale}px`);
      box.style.setProperty('--side', `${st.side_margin * scale}px`);
      box.style.fontFamily = `"${st.font}", -apple-system, sans-serif`;
      box.dataset.pos = st.position;
      const words = g.words.map((w, j) => `<span data-j="${j}">${esc(w.text)}</span>`).join(' ');
      const bx = st.box;
      box.innerHTML = `<div class="line" dir="auto">${bx
        ? `<span class="bx" style="background:${rgba(bx.color, bx.opacity)};padding:${bx.pad * scale}px ${bx.pad * scale}px">${words}</span>`
        : words}</div>`;
    }
    if (gi < 0) return;
    const g = layout.groups[gi];
    const on = g.words.findIndex((w) => t >= w.on && t < w.off);
    box.querySelectorAll('span[data-j]').forEach((s) => {
      const active = Number(s.dataset.j) === on;
      if (active !== s.classList.contains('on')) s.classList.toggle('on', active);
    });
  }
}
