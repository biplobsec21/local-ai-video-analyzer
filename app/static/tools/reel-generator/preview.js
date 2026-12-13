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
const DRIFT = 0.3;

/* How a clip fills its time: same rule as timeline.playback() on the server. */
export function playback(clip, sourceDuration, extra = 0) {
  const span = clip.end - clip.start + extra;
  const available = (sourceDuration || 0) - clip.in_point;
  if (!sourceDuration || available >= span) return { speed: 1, loop: false };
  if (available >= span * MIN_SPEED) return { speed: available / span, loop: false };
  return { speed: 1, loop: true };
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

export class Preview {
  constructor(els, getState) {
    this.els = els; // {screen, va, vb, backdrop, subs, audio, nofootage, fxBlur, fxShade, fxVignette}
    this.get = getState;
    this.slots = [{ el: els.va, vid: null, idx: -1 }, { el: els.vb, vid: null, idx: -1 }];
    this.active = 0;
    this.t = 0;
    this.playing = false;
    this.groupKey = null;
    this.onTime = () => {};
    this.onPlayState = () => {};
    this.ctx = els.backdrop.getContext('2d');
    for (const s of this.slots) {
      s.el.muted = true;
      s.el.addEventListener('seeked', () => this.draw());
      s.el.addEventListener('loadeddata', () => this.draw());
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
  }

  play() {
    const { duration } = this.get();
    if (this.t >= duration - 0.05) this.seek(0);
    this.els.audio.currentTime = this.t;
    this.els.audio.play().catch(() => {});
    this.playing = true;
    this.onPlayState(true);
  }

  pause() {
    this.els.audio.pause();
    this.playing = false;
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
    const look = catalog?.looks?.[settings.look]?.css || 'none';
    const blur = settings.fit === 'blur';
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
      s.el.style.objectFit = blur ? 'contain' : 'cover';
      if (s.idx >= 0 && clips[s.idx]) {
        const c = clips[s.idx];
        const p = settings.motion === 'zoom' ? Math.min(1, Math.max(0, (t - c.start) / Math.max(0.1, c.end - c.start))) : 0;
        s.el.style.transform = `scale(${1 + ZOOM * p})`;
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
    if (blur) this.drawBackdrop(cur.el, look);
    this.drawSubs(t);
    this.afterDraw?.(t, force); // the text and shapes over the video (overlays.js)
    if (duration && t >= duration) this.pause();
  }

  drawBackdrop(el, look) {
    const c = this.els.backdrop;
    if (c.width !== 180) { c.width = 180; c.height = Math.round(180 * (this.els.screen.clientHeight / Math.max(1, this.els.screen.clientWidth))); }
    if (el.readyState < 2) return;
    this.ctx.filter = `blur(10px) ${look === 'none' ? '' : look}`;
    const vw = el.videoWidth || 1;
    const vh = el.videoHeight || 1;
    const scale = Math.max(c.width / vw, c.height / vh) * 1.1;
    const w = vw * scale;
    const h = vh * scale;
    this.ctx.drawImage(el, (c.width - w) / 2, (c.height - h) / 2, w, h);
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
