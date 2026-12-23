/* Platforms → change when a scheduled video goes public, from its side panel. YouTube: the time is moved on YouTube
   itself (routes.py change_publish_at), with this channel's free best times a click away. That needs a sign-in that
   lets the app edit videos; a channel signed in before that was asked for is offered to sign in again (or Studio).
   A Facebook Page's scheduled reel is moved on Facebook the same way (change_facebook_time); if Facebook refuses, the
   error comes with a link to that one reel in Business Suite. */
import { esc } from '../../shared/html.js';
import { $, ext, icon, paint, renderSide, send, toast, when } from './util.js';
import { bookedTimes, upcomingSlots } from './plan.js';

const AHEAD_MIN = 15 * 60 * 1000; // as the server checks: 15 minutes to 6 months ahead
const AHEAD_MAX = 180 * 86400 * 1000;
const FB_AHEAD_MAX = 29 * 86400 * 1000; // Facebook's own limit
const onFb = (a) => a?.platform === 'facebook';
const most = (a) => (onFb(a) ? FB_AHEAD_MAX : AHEAD_MAX);

const rt = { video: null, account: null, at: '', slots: null, booked: [], loading: null, saving: false, error: '', studio: '', side: null };
let deps = { connect: () => {}, onChanged: () => {} };

// a datetime-local input's value for an ISO time, in this Mac's time zone
const localInput = (iso) => {
  const d = new Date(iso);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
};
// an ISO time with this Mac's offset, as the server wants it
const withOffset = (ms) => {
  const d = new Date(ms);
  const off = -d.getTimezoneOffset();
  const pad = (n) => String(Math.floor(Math.abs(n))).padStart(2, '0');
  return `${localInput(d.toISOString())}:00${off >= 0 ? '+' : '-'}${pad(off / 60)}:${pad(off % 60)}`;
};

/* A video with a time to go public that hasn't come: scheduled, or still processing on YouTube. */
export const isScheduled = (r) => Boolean(r.id && r.publish_at && Date.parse(r.publish_at) > Date.now()
  && ['scheduled', 'processing'].includes(r.state));

/* The button next to "Edit in Studio", for a video that is scheduled. */
export const retimeButton = (r) => (isScheduled(r) && rt.video !== r.id
  ? `<button class="btn small" type="button" data-rt-open="${esc(r.id)}" data-k="rt-open">${icon('clock')} Change time</button>` : '');

/* The editor, open below the video's facts. */
export function retimeSection(r, account) {
  if (rt.video !== r.id || !isScheduled(r) || !account) return '';
  const fb = onFb(account);
  if (fb || account.can_edit) queueMicrotask(() => loadSlots(account)); // (signed in again since it opened, say)
  const studio = r.studio_url ? ext(r.studio_url, 'Change it in Studio', 'btn small') : '';
  rt.studio = fb && r.studio_url ? ext(r.studio_url, 'Open this reel in Business Suite', 'btn small') : '';
  if (!fb && !account.can_edit) {
    return `<section class="retime" id="retime"><h3>Change when it goes public</h3>
      <p class="callout">${icon('lock')}<span>To change the time from here, sign in to YouTube again once and allow the app
        to <b>edit your videos</b> (Google asks on its page). The app only ever changes a scheduled time with it.</span></p>
      <div class="side-acts"><button class="btn small primary" type="button" data-rt-signin data-k="rt-signin">Sign in again</button>
        ${studio}<button class="btn small" type="button" data-rt-cancel data-k="rt-cancel">Cancel</button></div></section>`;
  }
  const now = Date.now();
  const mine = Date.parse(r.publish_at);
  const free = (rt.slots?.account === account.id ? rt.slots.items : [])
    .filter((s) => (!s.booked || s.booked.video_id === r.id) && Date.parse(s.at) < now + most(account) && Math.abs(Date.parse(s.at) - mine) > 60000)
    .slice(0, 9);
  const at = rt.at ? Date.parse(rt.at) : null;
  return `<section class="retime" id="retime"><h3>${fb ? 'Change when it posts' : 'Change when it goes public'}</h3>
    <p class="muted small">Now: <b>${esc(when(r.publish_at))}</b>. ${fb ? 'Facebook posts it by itself then.' : 'YouTube keeps it private until then.'}</p>
    ${rt.slots?.account !== account.id ? '<p class="muted small">Loading the best times…</p>' : free.length ? `<div class="when-slots" role="group" aria-label="Free best times">
      ${free.map((s) => `<button type="button" class="when-slot ${at === Date.parse(s.at) ? 'on' : ''}" data-rt-at="${esc(s.at)}" data-k="rt-${esc(s.at)}" title="${esc(s.idea ? `Idea: ${s.idea}` : '')}">
        <small>${esc(s.day)}${s.rank === 1 ? ' · ★ Best' : ''}</small><b>${esc(s.time)}</b><small>${esc(s.group)}</small></button>`).join('')}</div>`
    : '<p class="muted small">No free best time in the next 7 days: pick one below.</p>'}
    <label class="when-any"><span class="muted small">Or any time:</span>
      <input id="rt-at" type="datetime-local" value="${at ? localInput(new Date(at).toISOString()) : ''}"
        min="${localInput(new Date(now + AHEAD_MIN).toISOString())}" max="${localInput(new Date(now + most(account)).toISOString())}"></label>
    <div id="rt-pick">${pickLine()}</div>
    <div class="side-acts"><button class="btn small primary" type="button" data-rt-save data-k="rt-save" ${at && !rt.saving ? '' : 'disabled'}>
        ${rt.saving ? '<span class="spin"></span> Saving…' : `${icon('check')} Save new time`}</button>
      <button class="btn small" type="button" data-rt-cancel data-k="rt-cancel">Cancel</button></div>
    <p class="muted small">It is changed on ${fb ? 'Facebook' : 'YouTube'} right away. Pick 15 minutes to ${fb ? '29 days' : '6 months'} ahead.</p></section>`;
}

function pickLine() {
  if (rt.error) return `<p class="callout bad">${icon('warn')}<span>${esc(rt.error)}</span></p>${rt.studio ? `<div class="side-acts">${rt.studio}</div>` : ''}`;
  if (!rt.at) return '';
  const near = rt.booked.find((b) => b.video_id !== rt.video && Math.abs(b.publish_at * 1000 - Date.parse(rt.at)) < 20 * 60000);
  return `<p class="when-pick">${icon('clock')} ${onFb(rt.account) ? 'Posts' : 'Goes public'} <b>${esc(when(rt.at))}</b></p>${
    near ? `<p class="callout warn">${icon('warn')}<span>“${esc(near.title)}” ${Math.abs(near.publish_at * 1000 - Date.parse(rt.at)) < 60000 ? 'goes out at that time too' : `goes out close to it: ${esc(when(near.publish_at * 1000))}`}.</span></p>` : ''}`;
}

/* Only the line under the field and the Save button: redrawing the whole panel would close the date picker. */
function repaint() {
  paint($('#rt-pick'), pickLine());
  const b = $('[data-rt-save]');
  if (b) b.disabled = !rt.at || rt.saving;
}

async function loadSlots(account) {
  if (rt.slots?.account === account.id || rt.loading === account.id) return;
  rt.loading = account.id;
  let items = [];
  try { items = await upcomingSlots(account); } catch { /* any time is still there */ }
  try { rt.booked = await bookedTimes(account); } catch { rt.booked = []; }
  rt.loading = null;
  rt.slots = { account: account.id, items };
  if (rt.video) renderSide();
}

export function openRetime(videoId, account) {
  Object.assign(rt, { video: videoId, account, at: '', saving: false, error: '' });
  renderSide();
  $('#retime')?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
}

function close() {
  Object.assign(rt, { video: null, at: '', saving: false, error: '' });
  renderSide();
}

async function save() {
  const { video, account } = rt;
  const ms = Date.parse(rt.at);
  if (!video || !account || !ms) return;
  if (ms < Date.now() + AHEAD_MIN) { rt.error = 'Pick a time at least 15 minutes from now.'; repaint(); return; }
  if (ms > Date.now() + most(account)) { rt.error = `Pick a time within ${onFb(account) ? '29 days' : '6 months'}.`; repaint(); return; }
  rt.saving = true;
  rt.error = '';
  repaint();
  try {
    const d = await (onFb(account)
      ? send(`/facebook/accounts/${account.id}/videos/${encodeURIComponent(video)}/publish-at`, 'PUT', { publish_at: withOffset(ms) })
      : send(`/youtube/accounts/${account.id}/videos/${encodeURIComponent(video)}/publish-at`, 'PUT', { publish_at: withOffset(ms) }));
    rt.slots = null; // what is free has changed
    close();
    if (d.confirmed === false) {
      toast(`Facebook took the new time (${when(d.publish_at)}) but still shows the old one. Sync in two minutes to check.`, true);
      return;
    }
    toast(`${onFb(account) ? 'Now posts' : 'Now goes public'} ${when(d.publish_at)}`);
    deps.onChanged(video, d, account);
  } catch (err) {
    rt.saving = false;
    const signIn = err.status === 403 && !onFb(account);
    if (signIn) account.can_edit = 0; // the sign-in doesn't allow it: offer to sign in again
    rt.error = signIn ? '' : err.message;
    if (signIn) renderSide(); else repaint();
  }
}

export function bindRetime(d) {
  deps = { ...deps, ...d };
  document.addEventListener('click', (e) => {
    const t = e.target.closest('button');
    if (!t) return;
    if (t.dataset.rtOpen) openRetime(t.dataset.rtOpen, rt.side || deps.account());
    else if (t.dataset.rtAt) { rt.at = t.dataset.rtAt; rt.error = ''; renderSide(); }
    else if (t.dataset.rtSave !== undefined) save();
    else if (t.dataset.rtCancel !== undefined) close();
    else if (t.dataset.rtSignin !== undefined) deps.connect();
  });
  document.addEventListener('change', (e) => {
    if (e.target.id !== 'rt-at') return;
    const v = e.target.value;
    rt.at = v ? new Date(v).toISOString() : '';
    rt.error = '';
    document.querySelectorAll('[data-rt-at]').forEach((b) => b.classList.toggle('on', rt.at && Date.parse(b.dataset.rtAt) === Date.parse(rt.at)));
    repaint();
  });
}

/* A different channel or video in the panel: the editor closes. account: whose video it is, when not deps.account()'s. */
export function retimeFor(videoId, account = null) { rt.side = account; if (rt.video && rt.video !== videoId) Object.assign(rt, { video: null, at: '', error: '' }); }
