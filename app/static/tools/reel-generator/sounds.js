/* Background audio: the Audio lane's bars and the Audio panel. The same rules as effects.clean_audio() and audio.py on
   the server; the editor keeps the list in settings.audio and the player (preview.js) plays it. */
import { clock, esc } from './common.js';

export const MAX_SOUNDS = 8;
export const MIN_SOUND = 0.2;
export const ACCEPT = 'audio/*,video/*,.mp3,.m4a,.wav,.aac,.flac,.ogg,.opus,.mp4,.mov,.m4v,.webm,.mkv,.avi';
const round = (v, n = 100) => Math.round(v * n) / n;

/* A new one: under the whole reel, quiet, starting over if it is shorter. */
export const newSound = (file, id, duration) => ({
  id, src: file.src, name: file.name || 'Audio', length: file.length, start: 0, end: round(duration), in_point: 0, loop: true,
  volume: 20, fade_in: 0, fade_out: 1.5,
});

/* The latest it can end: with the reel, or where its file does when it doesn't start over. */
export const maxEnd = (a, duration) => (a.loop ? duration : Math.min(duration, a.start + a.length - a.in_point));

export function normSound(a, duration) {
  a.in_point = round(Math.min(Math.max(0, a.in_point || 0), Math.max(0, a.length - MIN_SOUND)));
  a.start = round(Math.min(Math.max(0, a.start || 0), Math.max(0, duration - MIN_SOUND)));
  a.end = round(Math.max(a.start + MIN_SOUND, Math.min(a.end || 0, maxEnd(a, duration))));
}

/* Trim the start to `t`: what plays after it stays where it is. */
export function trimStart(a, before, t) {
  const low = a.loop ? 0 : Math.max(0, before.start - before.in_point);
  a.start = round(Math.min(Math.max(low, t), a.end - MIN_SOUND));
  const at = before.in_point + a.start - before.start;
  a.in_point = round(Math.min(a.loop ? ((at % a.length) + a.length) % a.length : Math.max(0, at), Math.max(0, a.length - MIN_SOUND)));
}

export function barHtml(a, { pps, duration, top, selected }) {
  const end = Math.min(a.end, duration);
  return `<div class="ab ${selected ? 'sel' : ''} ${a.volume ? '' : 'off'}" data-ab="${a.id}" title="${esc(a.name)} · ${clock(a.start)}–${clock(end)} · ${a.volume}%"
    style="left:${a.start * pps}px;width:${Math.max(6, (end - a.start) * pps)}px;top:${top}px">
    <canvas class="ab-wave" aria-hidden="true"></canvas><span class="ob-h l" data-edge="start"></span>
    <span class="ab-t">♪ ${esc(a.name)} · ${a.volume ? `${a.volume}%` : 'muted'}</span><span class="ob-h r" data-edge="end"></span></div>`;
}

/* Its loudness over its time on the reel, starting over where the file does; lower when its volume is. */
export function drawBar(canvas, a, data, duration) {
  const w = canvas.clientWidth;
  const h = canvas.clientHeight;
  if (!w || !h || !data?.peaks?.length) return;
  canvas.width = Math.min(Math.round(w * (window.devicePixelRatio || 1)), 8000);
  canvas.height = h;
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = getComputedStyle(canvas).color;
  const span = Math.min(a.end, duration) - a.start;
  const gain = 0.3 + 0.7 * (a.volume / 100);
  for (let x = 0; x < canvas.width; x++) {
    const from = a.in_point + (x / canvas.width) * span;
    const to = a.in_point + ((x + 1) / canvas.width) * span;
    let m = 0;
    for (let k = Math.floor(from * data.per_second); k <= Math.floor(to * data.per_second); k++) {
      m = Math.max(m, data.peaks[a.loop ? k % data.peaks.length : k] || 0);
    }
    const tall = Math.max(1, m * gain * (h - 2));
    ctx.fillRect(x, (h - tall) / 2, 1, tall);
  }
}

export function panelHtml(list, cur, { duration, busy }) {
  const full = busy || list.length >= MAX_SOUNDS;
  return `
    <div class="ov-add">
      <button class="ov-tile" type="button" data-a-act="add" ${full ? 'disabled' : ''}><span class="ov-tile-ic">♪</span>
        <b>${busy ? 'Adding…' : 'Add background audio'}</b><span class="muted small">Music, nature sounds or a recitation: MP3, M4A, WAV… or a video's sound</span></button>
    </div>
    <div class="ov-cols">
      <section class="ov-layers"><h3>Background audio <span class="muted small">${list.length || ''}</span></h3>
        ${list.length ? `<ol class="ov-list">${list.map((a) => `
          <li class="ov-row ${a.id === cur?.id ? 'sel' : ''}" data-a-id="${a.id}">
            <span class="ov-sw au">♪</span>
            <span class="ov-name"><span dir="auto">${esc(a.name)}</span><span class="muted small">${clock(a.start)}–${clock(Math.min(a.end, duration))} · ${a.volume ? `${a.volume}%` : 'muted'}</span></span>
            <button class="icon-btn danger" type="button" data-a-act="del" title="Delete (⌫)" aria-label="Delete">✕</button>
          </li>`).join('')}</ol>
          <p class="muted small">On the timeline's Audio lane, drag a bar to move it and its ends to trim it. The export mixes it
            under the narration, which keeps its loudness.</p>`
    : '<p class="muted small">Nothing yet. Added audio plays under the narration for the whole reel until you change it.</p>'}
      </section>
      ${cur ? inspector(cur, duration) : list.length ? '<section class="ov-insp"><p class="muted">Select one to change its volume, fades and times.</p></section>' : ''}
    </div>`;
}

export const fmtSound = (field, v) => (field === 'volume' ? (v ? `${v}%` : 'muted') : v ? `${Number(v).toFixed(1)} s` : 'off');

function inspector(a, duration) {
  const range = (text, field, max, step) => `<label class="range">${text} <b>${fmtSound(field, a[field])}</b>
    <input type="range" min="0" max="${max}" step="${step}" value="${a[field]}" data-a="${field}"></label>`;
  const num = (text, field, value = a[field]) => `<label class="num">${text}<input type="number" min="0" step="0.1" value="${+value.toFixed(2)}" data-a="${field}"></label>`;
  return `<section class="ov-insp" aria-label="Selected audio">
    <h3><span class="au-name" dir="auto">${esc(a.name)}</span> <span class="spacer"></span>
      <button class="btn small ghost danger" type="button" data-a-act="del" title="Delete (⌫)">Delete</button></h3>
    <div class="ov-group">
      ${range('Volume', 'volume', 100, 1)}
      ${range('Fade in', 'fade_in', 10, 0.5)}
      ${range('Fade out', 'fade_out', 10, 0.5)}
      <label class="check"><input type="checkbox" data-a="loop" ${a.loop ? 'checked' : ''}> Start over when the file ends (${clock(a.length)} long)</label>
    </div>
    <div class="ov-group"><span class="lbl">When it plays <span class="muted">(seconds)</span></span>
      <div class="num-row">${num('From', 'start')}${num('To', 'end', Math.min(a.end, duration))}${num('Skip into file', 'in_point')}</div>
      <div class="btnrow"><button class="btn small" type="button" data-a-act="start-here">Start at playhead</button>
        <button class="btn small" type="button" data-a-act="end-here">End at playhead</button>
        <button class="btn small ghost" type="button" data-a-act="whole">Whole reel</button></div>
    </div>
  </section>`;
}
