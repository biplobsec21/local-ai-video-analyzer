/* Upload planner: the best upload times for the next 7 days, in the Best times view of the Platforms page.

   The server works out the times (in this Mac's time zone), the Hijri date, the occasions and what to post
   (app/platforms/schedule.py). Clicking a time opens a panel from the right: where it lands around the world, today's occasions and
   the ones coming up, content ideas, what's trending on YouTube this week (live, through the channel's sign-in) and
   the researched trends on other platforms. */
import { esc } from '../../shared/html.js';
import { regionOf, setRegion } from '../../shared/trend-region.js';

const $ = (sel, root = document) => root.querySelector(sel);
const API = '/api/platforms';
const TZ = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';

const plan = {
  data: null,
  error: '',
  account: null, // the channel on screen: { id, status }
  loadedAt: 0,
  open: null, // { day, slot } shown in the popup
  live: {}, // query -> { items, words, checked_at } | { error }
  query: '',
  liveRegion: 'en', // whose trending list the popup shows (a trend-radar region id)
  scheduled: [], // this channel's uploads scheduled to go public: { id, video_id, title, publish_at (epoch s), status, state }
};

/* ---------- scheduled uploads ----------
   A planned time is "booked" when an upload is scheduled within 20 minutes of it. */
export async function loadScheduled() {
  const a = plan.account;
  if (!a) return;
  if (timesMode() === 'day') { loadPlan(a, true); return; } // the suggestions work around what is scheduled
  try {
    plan.scheduled = (await api(schedPath(a))).items;
  } catch { plan.scheduled = []; }
  renderPlan();
}

// a Facebook Page's scheduled reels, or a channel's scheduled shorts
const schedPath = (a) => `/${a.platform === 'facebook' ? 'facebook' : 'youtube'}/accounts/${a.id}/scheduled`;
const isPage = () => plan.account?.platform === 'facebook';
const bookedAt = (iso) => {
  const t = Date.parse(iso) / 1000;
  return plan.scheduled.find((u) => Math.abs(u.publish_at - t) <= 20 * 60) || null;
};

/* Every short scheduled on a day (this Mac's date), at whatever time: what the day already has. */
const dateOf = (sec) => {
  const d = new Date(sec * 1000);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};
const scheduledOn = (date) => plan.scheduled.filter((u) => dateOf(u.publish_at) === date);
const clockOf = (sec) => new Date(sec * 1000).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', hour12: true }) // as the times above;
// how a scheduled short stands, when it isn't simply waiting for its time: [label, class]
const SCHED_STATE = { public: ['Live', 'ok'], late: ['Still private', 'bad'], processing: ['Processing', ''],
  queued: ['Waiting to upload', ''], uploading: ['Uploading', ''], failed: ['Upload failed', 'bad'] };

/* The planned times still ahead for a channel, for the upload panel's "Scheduled" choice. Reads that channel's own
   audience and scheduled uploads without changing what the planner card shows. */
export async function upcomingSlots(account) {
  if (!account) return [];
  const same = plan.account?.id === account.id && plan.data;
  const aud = localStorage.getItem(`pfAudience:${account.id}`) || 'global';
  const data = same ? plan.data
    : await api(planQuery(aud, account));
  const booked = (await api(schedPath(account))).items;
  if (same) { plan.scheduled = booked; renderPlan(); }
  const now = Date.now() + 15 * 60 * 1000; // YouTube needs a little time first
  return data.days.flatMap((d) => d.slots.map((s) => {
    const t = Date.parse(s.at) / 1000;
    return { at: s.at, time: s.time, day: d.is_today ? 'Today' : d.label, rank: s.rank, group: groupOf(s),
      idea: s.idea?.topic || '', booked: booked.find((u) => Math.abs(u.publish_at - t) <= 20 * 60) || null };
  })).filter((s) => Date.parse(s.at) > now);
}
/* What is scheduled on a YouTube channel already: [{ publish_at, title, … }]. */
export const bookedTimes = async (account) => (await api(schedPath(account))).items;
let deps = { toast: () => {}, icon: () => '', glyph: () => '', schedule: () => {}, onSignedOut: () => {} };

const nf = new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 });
const audKey = () => `pfAudience:${plan.account?.id ?? ''}`;
const audience = () => localStorage.getItem(audKey()) || 'global';
const perDay = () => Number(localStorage.getItem('pfPerDay')) || 4;
/* How the times are chosen: day (each day's best, around what is already scheduled), same (the same times every
   day: the week's best) or mine (your own times, every day). */
const TIME_MODES = [['day', 'Best each day'], ['same', 'Same every day'], ['mine', 'My own times']];
const timesMode = () => localStorage.getItem('pfTimesMode') || (localStorage.getItem('pfSameTimes') === '1' ? 'same' : 'day');
const myTimes = () => (localStorage.getItem('pfMyTimes') || '').split(',').filter((t) => /^\d\d:\d\d$/.test(t)).sort();
const saveMyTimes = (t) => localStorage.setItem('pfMyTimes', [...new Set(t)].filter(Boolean).sort().join(','));
// the uploads a day the page counts with: your own times are as many as you set
const dayCount = () => (timesMode() === 'mine' && myTimes().length ? myTimes().length : perDay());
const planQuery = (aud, account) => {
  const mode = timesMode();
  const how = mode === 'same' ? '&same=true' : mode === 'mine' && myTimes().length ? `&times=${myTimes().join(',')}`
    : account ? `&account=${account.id}` : '';
  return `/schedule?tz=${encodeURIComponent(TZ)}&audience=${encodeURIComponent(aud)}&days=7&per_day=${perDay()}${how}`;
};
const clock24 = (hhmm) => { const [h, m] = hhmm.split(':').map(Number); return new Date(2000, 0, 1, h, m).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', hour12: true }); };
/* Your own times to start from: the times your shorts are already scheduled at on two days or more (most used first),
   then the best suggestions that aren't near them, up to your uploads a day. */
function startingTimes() {
  const n = perDay();
  const count = new Map();
  for (const u of plan.scheduled) {
    const d = new Date(u.publish_at * 1000);
    const k = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
    count.set(k, (count.get(k) || 0) + 1);
  }
  const out = [...count.entries()].filter(([, c]) => c >= 2).sort((a, b) => b[1] - a[1]).map(([k]) => k).slice(0, n);
  const mins = (k) => { const [h, m] = k.split(':').map(Number); return h * 60 + m; };
  const near = (a, b) => { const x = Math.abs(mins(a) - mins(b)); return Math.min(x, 1440 - x) < 120; };
  const day = plan.data?.days.find((d) => !d.is_today) || plan.data?.days[0];
  for (const s of [...(day?.slots || [])].sort((a, b) => a.rank - b.rank)) {
    if (out.length >= n) break;
    const k = s.at.slice(11, 16);
    if (!out.some((o) => near(o, k))) out.push(k);
  }
  return out.length ? out : ['20:00'];
}
// which part of the world a time is mainly for (from the regions it reaches best)
const GROUP = { pk: 'South Asia', in: 'South Asia', bd: 'South Asia', sa: 'Middle East', ae: 'Middle East',
  eg: 'Middle East', tr: 'Middle East', ng: 'UK & Africa', uk: 'UK & Europe', eu: 'UK & Europe', us: 'USA',
  usw: 'USA', id: 'SE Asia', my: 'SE Asia' };
const groupOf = (s) => GROUP[s.focus?.[0]] || '';

async function api(path) {
  const res = await fetch(API + path);
  let data = null;
  try { data = await res.json(); } catch { /* empty */ }
  if (res.status === 401) deps.onSignedOut(); // Google ended the sign-in: the page shows it
  if (!res.ok) throw new Error((data && typeof data.detail === 'string' && data.detail) || `${res.status} ${res.statusText}`);
  return data;
}

/* ---------- the card ---------- */
export function planCard() {
  return '<div id="yt-plan" class="card plan"></div>';
}

/* The channel on screen changed state (signed in again, say) without the card being drawn again. */
export function planAccount(account) {
  plan.account = account;
}

export async function loadPlan(account, force = false) {
  const same = plan.account?.id === account?.id;
  plan.account = account;
  if (!force && same && plan.data && Date.now() - plan.loadedAt < 20 * 60 * 1000
      && plan.data.days[0]?.date === today()) { renderPlan(); return; }
  if (!same) plan.data = null;
  renderPlan();
  try {
    plan.data = await api(planQuery(audience(), account));
    plan.error = '';
    plan.loadedAt = Date.now();
    if (account) {
      try { plan.scheduled = (await api(schedPath(account))).items; } catch { plan.scheduled = []; }
    }
  } catch (err) {
    plan.error = err.message;
  }
  renderPlan();
}

function today() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

const OCC_KIND = { islamic: 'occ-islamic', global: 'occ-global', west: 'occ-west', weekly: 'occ-weekly' };
function prevDayName(day) {
  const d = new Date(`${day.date}T12:00:00`);
  d.setDate(d.getDate() - 1);
  return d.toLocaleDateString(undefined, { weekday: 'short' });
}

function renderPlan() {
  const el = $('#yt-plan');
  if (!el) return;
  const p = plan.data;
  const head = `<div class="card-title plan-title">
      <span class="plan-ic" aria-hidden="true">${deps.icon('clock')}</span>
      <h3>Best upload times · next 7 days</h3>
      <label class="plan-aud">Times
        <select id="plan-mode">${TIME_MODES.map(([k, n]) => `<option value="${k}" ${k === timesMode() ? 'selected' : ''}>${n}</option>`).join('')}</select></label>
      ${timesMode() === 'mine' ? '' : `<label class="plan-aud">Uploads a day
        <select id="plan-per">${[1, 2, 3, 4, 5, 6].map((n) => `<option ${n === perDay() ? 'selected' : ''}>${n}</option>`).join('')}</select></label>`}
      <label class="plan-aud">Audience
        <select id="plan-aud">${(p?.audiences || [{ id: 'global', name: 'Global (English)' }]).map((a) =>
          `<option value="${a.id}" ${a.id === audience() ? 'selected' : ''}>${esc(a.name)}</option>`).join('')}</select></label>
      <button id="plan-refresh" class="icon-btn" type="button" title="Work out again" aria-label="Work out the times again">${deps.icon('refresh')}</button>
    </div>`;
  if (plan.error && !p) {
    el.innerHTML = `${head}<p class="msg">${esc(plan.error)}</p>`;
    return;
  }
  if (!p) {
    el.innerHTML = `${head}<div class="plan-days">${'<div class="pday skel"><p></p><p></p></div>'.repeat(7)}</div>`;
    return;
  }
  const week = new Set(p.days.map((d) => d.date));
  const inWeek = plan.scheduled.filter((u) => week.has(dateOf(u.publish_at))).length;
  el.innerHTML = `${head}
    <p class="muted plan-sub">Times are in your time zone (<b>${esc(p.timezone.replace(/_/g, ' '))}</b>), for a
      ${esc(p.audience.name)} audience. <b>Click a time</b> to see the occasion, what to post and what’s trending.
      ${modeNote(p)}
      ${plan.account ? `<span class="plan-count">${deps.icon('check')} <b>${inWeek} ${isPage() ? (inWeek === 1 ? 'reel is' : 'reels are') : inWeek === 1 ? 'short is' : 'shorts are'}</b> already scheduled in these 7 days.</span>` : ''}</p>
    ${p.mode === 'mine' ? myTimesEditor() : ''}
    <div class="plan-days">${p.days.map((d, i) => dayRow(d, i)).join('')}</div>
    <p class="muted plan-note">${esc(p.calendar_note)} Upload times are a model of when viewers are active; after a
      few weeks, compare with YouTube Studio → Analytics → Audience → “When your viewers are on YouTube”.</p>`;
}

const listTimes = (t) => (t.length < 2 ? t.join('') : `${t.slice(0, -1).join(', ')} and ${t.at(-1)}`);

function modeNote(p) {
  const times = `<b>${esc(listTimes(p.days[0].slots.map((s) => s.time)))}</b>`;
  const text = p.mode === 'same' ? `Every day: ${times}, the best over these 7 days together.`
    : p.mode === 'mine' ? `Your own times, every day: ${times}. Each shows how strong it is that day.`
      : plan.account ? `Each day’s best times, around the ${isPage() ? 'reels' : 'shorts'} already scheduled: those count as that day’s uploads.` : '';
  return text ? `<span class="plan-same-note">${text}</span>` : '';
}

/* A new time in the middle of the longest gap between your times (on the half hour). */
function freeTime(times) {
  if (!times.length) return '20:00';
  const m = times.map((t) => { const [h, mm] = t.split(':').map(Number); return h * 60 + mm; }).sort((a, b) => a - b);
  let best = [0, m[0]];
  m.forEach((x, i) => {
    const next = i + 1 < m.length ? m[i + 1] : m[0] + 1440;
    if (next - x > best[0]) best = [next - x, x];
  });
  const at = (Math.round((best[1] + best[0] / 2) / 30) * 30) % 1440;
  return `${String(Math.floor(at / 60)).padStart(2, '0')}:${String(at % 60).padStart(2, '0')}`;
}

/* Your own times: change, take off or add one; saved on this Mac. */
function myTimesEditor() {
  const t = myTimes();
  return `<div class="mytimes" role="group" aria-label="Your own upload times">
      <span class="mytimes-head">${deps.icon('clock')} Your times</span>
      ${t.map((k, i) => `<span class="mytime"><input type="time" value="${k}" data-mytime="${i}" step="300" aria-label="Upload time ${i + 1}">
        <button type="button" class="mytime-del" data-mytime-del="${i}" aria-label="Take off ${esc(clock24(k))}" title="Take off">${deps.icon('x')}</button></span>`).join('')}
      ${t.length < 12 ? `<button type="button" class="btn small" id="mytime-add">+ Add a time</button>` : ''}
    </div>`;
}

function dayRow(d, i) {
  const occ = d.occasions.map((o) => `<span class="occ ${OCC_KIND[o.kind] || ''}" title="${esc(o.note)}">${esc(o.name)}</span>`);
  const soon = d.upcoming.find((u) => u.in_days <= Math.max(u.lead, 1));
  if (soon) occ.push(`<span class="occ occ-soon" title="${esc(soon.note)}">${esc(soon.name)} in ${soon.in_days} d</span>`);
  const slots = d.slots.map((s, k) => {
    const booked = bookedAt(s.at);
    // 12:00–3:59 AM is the night before, which is how people think of it
    const night = new Date(s.at).getHours() < 4 ? `<small class="night">night of ${esc(prevDayName(d))}</small>` : '';
    // a day's times stay put all day; the ones gone by are shown as passed
    return `<button class="pslot ${s.rank === 1 ? 'best' : ''} ${booked ? 'booked' : ''} ${s.past ? 'past' : ''}" type="button" data-pday="${i}" data-pslot="${k}"
        title="${esc([s.past ? 'This time has passed' : '', booked ? `Scheduled: ${booked.title}` : '', s.why, s.idea ? `Reel idea: ${s.idea.topic}` : ''].filter(Boolean).join('\n'))}">
      <small>${esc([s.rank === 1 ? '★ Best' : '', groupOf(s), s.past ? 'passed' : ''].filter(Boolean).join(' · '))}</small><b>${esc(s.time)}</b>${night}
      ${booked ? `<span class="pidea pbooked">${deps.icon('check')} ${esc(booked.title)}</span>`
        : s.idea ? `<span class="pidea">${esc(s.idea.topic)}</span>` : ''}<i class="pscore" style="--s:${s.score}%"></i></button>`;
  }).join('') || `<span class="muted small pfull">${scheduledOn(d.date).length >= dayCount() ? `${deps.icon('check')} All ${dayCount()} of this day’s uploads are scheduled` : 'No good time left'}</span>`;
  const mine = scheduledOn(d.date);
  const heat = d.heat.map((h, k) => {
    const from = Date.parse(h.at) / 1000;
    const here = mine.filter((u) => u.publish_at >= from && u.publish_at < from + 1800);
    const what = here.length ? ` · scheduled: ${here.map((u) => u.title).join(', ')}` : '';
    return `<button type="button" class="hc ${here.length ? 'sch' : ''}" data-pday="${i}" data-heat="${k}"
      style="--s:${h.score}" ${h.past ? 'disabled' : ''} title="${esc(h.time)} · ${h.score}${esc(what)}"
      aria-label="${esc(d.label)} ${esc(h.time)}, score ${h.score}${esc(what)}"></button>`;
  }).join('');
  return `<div class="pday ${d.is_today ? 'today' : ''}">
    <div class="pday-date"><b>${d.is_today ? 'Today' : esc(d.label.split(' ')[0])} <span>${esc(d.label.split(' ').slice(1).join(' '))}</span></b>
      <small>${esc(d.hijri)}</small></div>
    <div class="pday-slots">${slots}</div>
    ${plan.account ? schedRow(d, mine) : ''}
    <div class="pday-occ">${occ.join('') || `<span class="muted small">${esc(d.theme?.title || '')}</span>`}</div>
    <div class="heat-wrap"><div class="heat" role="group" aria-label="Every half hour of ${esc(d.label)}">${heat}</div>
      <div class="heat-axis" aria-hidden="true"><span>12 AM</span><span>6 AM</span><span>12 PM</span><span>6 PM</span><span>12 AM</span></div></div>
  </div>`;
}

/* What a day already has: each short scheduled on it, at any time, with how it stands. */
function schedRow(d, mine) {
  const per = dayCount();
  const head = !mine.length ? '<b>Nothing scheduled</b>'
    : `<b>${mine.length} scheduled</b>${mine.length >= per ? ` <span class="full">· ${per} a day reached</span>`
      : ` <span>· ${per - mine.length} more for ${per} a day</span>`}`;
  const chips = mine.sort((a, b) => a.publish_at - b.publish_at).map((u) => {
    const [label, cls] = SCHED_STATE[u.state] || ['', ''];
    const night = new Date(u.publish_at * 1000).getHours() < 4 ? ` <small>night of ${esc(prevDayName(d))}</small>` : '';
    const inner = `<time>${esc(clockOf(u.publish_at))}${night}</time><span class="psch-title">${esc(u.title)}</span>${
      label ? `<em class="${cls}">${esc(label)}</em>` : ''}`;
    const tip = `${clockOf(u.publish_at)} · ${u.title}${label ? ` · ${label}` : ''}`;
    return u.video_id ? `<button type="button" class="psch ${esc(u.state || '')}" data-video="${esc(u.video_id)}" title="${esc(tip)}">${inner}</button>`
      : `<span class="psch ${esc(u.state || '')}" title="${esc(tip)}">${inner}</span>`;
  }).join('');
  return `<div class="pday-sched"><span class="psch-head">${deps.icon('clock')} ${head}</span>${chips}</div>`;
}

/* ---------- the popup ---------- */
async function openSlot(dayIndex, slot) {
  const d = plan.data.days[dayIndex];
  plan.open = { day: dayIndex, slot };
  plan.query = liveQuery(d);
  plan.liveRegion = slot.west ? 'us' : 'en'; // a time for US/UK viewers shows what's trending there
  $('#plan-pop').innerHTML = popup(d, slot);
  if (!$('#plan-pop').open) $('#plan-pop').showModal();
  $('#plan-pop .pop-body').scrollTop = 0;
  loadLive(plan.query);
}

async function openHeat(dayIndex, k) {
  const d = plan.data.days[dayIndex];
  const h = d.heat[k];
  try {
    const s = await api(`/schedule/slot?at=${encodeURIComponent(h.at)}&audience=${encodeURIComponent(audience())}`);
    s.time = h.time; // the same clock text as the strip
    openSlot(dayIndex, s);
  } catch (err) {
    deps.toast(err.message, true);
  }
}

/* Which search the live YouTube list uses: today's occasion, else one coming up soon, else the Hijri month. */
const MONTH_QUERY = { 1: 'hijri_new_year', 3: 'mawlid', 7: 'rajab_start', 8: 'shaban_start', 9: 'ramadan_days', 10: 'eid_fitr', 12: 'dhul_hijjah' };
function liveQuery(d) {
  const o = d.occasions.find((x) => x.kind !== 'weekly')
    || d.upcoming.find((u) => u.in_days <= Math.max(u.lead, 1))
    || (MONTH_QUERY[d.hijri_month] ? { id: MONTH_QUERY[d.hijri_month] } : null)
    || d.occasions[0];
  return o ? `occasion:${o.id}` : 'q:islamic shorts';
}

function popup(d, s) {
  const p = plan.data;
  const top = s.regions.slice(0, 9);
  const theme = d.theme;
  return `<div class="pop-head">
      <div class="grow">
        <p class="eyebrow">Upload plan · ${esc(p.audience.name)}</p>
        <h2>${esc(d.weekday)} ${esc(d.label.split(' ').slice(1).join(' '))} · ${esc(s.time)}</h2>
        <p class="muted">${esc(d.hijri)}${theme?.sacred ? ' · <b>sacred month</b>' : ''} · ${s.rank === 1 ? 'Best time' : esc(s.label === 'Your pick' ? 'Your pick' : `Upload for ${groupOf(s) || 'more viewers'}`)} ·
          score <b>${s.score}</b>/100 · ${esc(s.utc)} UTC</p>
      </div>
      ${!bookedAt(s.at) && Date.parse(s.at) > Date.now() + 15 * 60000 ? `<button id="plan-upload" class="btn primary" type="button" ${plan.account?.status === 'connected' ? '' : 'disabled'}>${isPage() ? 'Schedule a reel' : 'Schedule an upload'}</button>` : ''}
      <button id="plan-close" class="icon-btn" type="button" aria-label="Close">${deps.icon('x')}</button>
    </div>
    <div class="pop-body">
      ${bookedAt(s.at) ? `<p class="booked-note">${deps.icon('check')} Scheduled for this time: <b>${esc(bookedAt(s.at).title)}</b></p>` : ''}
      ${s.idea ? `<section class="pop-sec">
        <h3>Reel for this upload</h3>
        <article class="idea main-idea">
          <div class="idea-top"><span class="chip">${esc(s.idea.format)}</span><small class="muted">${esc(s.idea.why)}</small></div>
          <b>${esc(s.idea.topic)}</b>
          <p class="hook">Hook: “${esc(s.idea.hook)}”</p>
          <p class="htags">${s.idea.hashtags.map(esc).join(' ')}</p>
          <button class="link idea-copy" type="button" data-idea="slot">Copy</button>
        </article>
      </section>` : ''}
      <section class="pop-sec">
        <h3>Why this time</h3>
        <p>${esc(s.why)}.</p>
        <div class="regions">${top.map((r) => `<div class="reg band-${r.band}">
            <span class="reg-name">${esc(r.name)} <small>${Math.round(r.weight * 100)}%</small></span>
            <span class="reg-time">${esc(r.day)} ${esc(r.time)}</span>
            <span class="reg-bar"><i style="--a:${Math.min(100, Math.round(r.activity * 100))}%"></i></span>
            <span class="reg-band">${esc(r.band)}</span></div>`).join('')}</div>
        <p class="muted small">Bars: how active viewers in each place are in the 3 hours after upload, when a Short gets
          its first push. % = share of your audience.</p>
      </section>

      <div class="pop-cols">
        <section class="pop-sec">
          <h3>On this day</h3>
          ${d.occasions.length ? d.occasions.map((o) => `<div class="occ-row">
              <span class="occ ${OCC_KIND[o.kind] || ''}">${esc(o.name)}</span><p>${esc(o.note)}</p>
              <p class="htags">${o.hashtags.map(esc).join(' ')}</p></div>`).join('')
            : '<p class="muted">No special occasion.</p>'}
          ${theme ? `<div class="occ-row"><span class="occ occ-month">${esc(theme.month)}</span><p>${esc(theme.title)}${
            theme.topics.length ? `: ${theme.topics.map(esc).join(', ')}` : ''}.</p></div>` : ''}
        </section>
        <section class="pop-sec">
          <h3>Coming up</h3>
          <ol class="soon">${d.upcoming.map((u) => `<li>
              <span class="soon-n"><b>${u.in_days}</b><small>day${u.in_days === 1 ? '' : 's'}</small></span>
              <div><b>${esc(u.name)}</b><small class="muted">${fmtDate(u.date)}${u.hijri ? ` · ${esc(u.hijri)}` : ''}</small>
                <small>${u.start_posting <= d.date ? '<b class="go">Start posting now</b>' : `Start posting ${fmtDate(u.start_posting)}`}</small></div></li>`).join('')}</ol>
        </section>
      </div>

      <section class="pop-sec">
        <h3>What to post</h3>
        <div class="ideas">${d.ideas.map((i, k) => `<article class="idea">
            <div class="idea-top"><span class="chip">${esc(i.format)}</span><small class="muted">${esc(i.why)}</small></div>
            <b>${esc(i.topic)}</b>
            <p class="hook">“${esc(i.hook)}”</p>
            <p class="htags">${i.hashtags.map(esc).join(' ')}</p>
            <button class="link idea-copy" type="button" data-idea="${k}">Copy</button>
          </article>`).join('')}</div>
        <p class="muted small">Check every ayah and hadith reference with a qualified source before you post.</p>
      </section>

      <section class="pop-sec">
        <div class="sec-head"><h3>Trending on YouTube this week</h3><span id="live-sub" class="muted small"></span></div>
        <div class="live-q">${queryChips(d)}
          <label class="live-en">Viewers in <select id="live-region">${(p.radar_regions || []).map((r) =>
            `<option value="${r.id}" ${r.id === plan.liveRegion ? 'selected' : ''}>${esc(r.name)}</option>`).join('')}</select></label>
          <form id="live-form" class="live-search"><input id="live-q" type="search" placeholder="Search another topic" aria-label="Search trending Shorts for a topic"></form></div>
        <div id="live"></div>
      </section>

      <section class="pop-sec">
        <div class="sec-head"><h3>Trending across platforms</h3><span class="muted small">${trendAge(p.trends)}</span></div>
        <div class="now">${p.trends.now.map((t) => `<div class="now-item"><b>${esc(t.topic)}</b><small class="muted">${esc(t.why)}</small>
            <p>${t.angles.map((a) => `<span class="chip">${esc(a)}</span>`).join('')}</p></div>`).join('')}</div>
        <div class="plats">${p.trends.platforms.map((pl) => `<div class="plat" data-site="${pl.id}">
            <h4><span class="mark small">${deps.glyph(pl.id)}</span>${esc(pl.name)}</h4>
            <ul>${pl.formats.map((f) => `<li>${esc(f)}</li>`).join('')}</ul>
            <p class="htags">${pl.hashtags.map(esc).join(' ')}</p></div>`).join('')}</div>
        <ul class="tips">${p.trends.tips.map((t) => `<li>${esc(t)}</li>`).join('')}</ul>
        <p class="sources muted small">Sources: ${p.trends.sources.map((x) => `<a href="${esc(x.url)}" data-ext>${esc(x.title)}</a>`).join(' · ')}</p>
      </section>
    </div>`;
}

function queryChips(d) {
  const seen = new Set();
  const opts = [];
  const add = (key, label) => { if (!seen.has(key)) { seen.add(key); opts.push([key, label]); } };
  add(liveQuery(d), 'For this day');
  d.upcoming.slice(0, 4).forEach((u) => add(`occasion:${u.id}`, u.name));
  add('q:islamic shorts', 'Islamic Shorts');
  add('q:quran recitation', 'Quran recitation');
  add('q:islamic reminder', 'Reminders');
  return opts.map(([k, label]) => `<button type="button" class="qchip ${k === plan.query ? 'on' : ''}" data-live="${esc(k)}">${esc(label)}</button>`).join('');
}

function trendAge(t) {
  const days = Math.floor((Date.now() - Date.parse(`${t.researched}T00:00:00`)) / 86400000);
  const when = fmtDate(t.researched);
  return days > t.stale_after_days ? `<span class="stale">Researched ${when}: over ${t.stale_after_days} days old, check again</span>`
    : `Researched ${when}`;
}

function fmtDate(iso) {
  return new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });
}

/* ---------- live YouTube list ---------- */

async function loadLive(key, refresh = false) {
  plan.query = key;
  document.querySelectorAll('#plan-pop .qchip').forEach((b) => b.classList.toggle('on', b.dataset.live === key));
  const box = $('#live');
  if (!box) return;
  const a = isPage() ? deps.youtube?.() : plan.account; // a Page: what's trending is read through your YouTube channel
  if (!a || a.status !== 'connected') {
    box.innerHTML = `<p class="muted">${isPage() ? 'Connect a YouTube channel' : 'Connect the channel (or sign in again)'} to see what’s trending on YouTube.</p>`;
    return;
  }
  const cacheKey = `${plan.liveRegion}|${key}`;
  const cached = plan.live[cacheKey];
  if (cached && !refresh) { renderLive(cached); return; }
  box.innerHTML = `<div class="live-grid">${'<div class="lv skel"><div class="thumb"></div><p></p><p></p></div>'.repeat(6)}</div>`;
  const [kind, value] = [key.slice(0, key.indexOf(':')), key.slice(key.indexOf(':') + 1)];
  try {
    const r = await api(`/youtube/accounts/${a.id}/trending?${kind === 'occasion' ? 'occasion' : 'q'}=${encodeURIComponent(value)}&region=${plan.liveRegion}${refresh ? '&refresh=1' : ''}`);
    plan.live[cacheKey] = r;
    if (plan.query === key) renderLive(r);
  } catch (err) {
    plan.live[cacheKey] = { error: err.message };
    if (plan.query === key) renderLive(plan.live[cacheKey]);
  }
}

function renderLive(r) {
  const box = $('#live');
  if (!box) return;
  if (r.error) {
    box.innerHTML = `<p class="msg">${esc(r.error)}</p>`;
    $('#live-sub').textContent = '';
    return;
  }
  $('#live-sub').innerHTML = `“${esc(r.query)}”${r.region ? ` · ${esc(r.region)}` : ''} · most viewed, last 7 days · checked ${ago(r.checked_at)}
    <button id="live-refresh" class="link" type="button">Check again</button>`;
  if (!r.items.length) { box.innerHTML = '<p class="muted">No Shorts found for this in the last 7 days.</p>'; return; }
  box.innerHTML = `${r.words.length ? `<p class="words"><span class="muted small">Topics in these titles:</span>
      ${r.words.map((w) => `<span class="chip">${esc(w.word)} <small>${w.count}</small></span>`).join('')}</p>` : ''}
    <div class="live-grid">${r.items.slice(0, 12).map((v) => `<a class="lv" href="${esc(v.url)}" data-ext title="${esc(v.title)}">
      <div class="thumb">${v.thumbnail ? `<img src="${esc(v.thumbnail)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : ''}</div>
      <b>${esc(v.title)}</b>
      <small class="muted">${esc(v.channel || '')} · ${nf.format(v.views || 0)} views · ${ago(v.published_at)}</small></a>`).join('')}</div>`;
}

function ago(when) {
  const t = typeof when === 'number' ? when * 1000 : Date.parse(when);
  if (!t) return '';
  const s = (Date.now() - t) / 1000;
  if (s < 90) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}

async function copyIdea(k) {
  const d = plan.data.days[plan.open.day];
  const i = k === 'slot' ? plan.open.slot.idea : d.ideas[Number(k)];
  const text = `${i.topic}\nHook: ${i.hook}\n${i.hashtags.join(' ')}`;
  try { await navigator.clipboard.writeText(text); deps.toast('Idea copied'); } catch { deps.toast('Couldn’t copy', true); }
}

/* ---------- events ---------- */
export function bindPlan(d) {
  deps = d;
  document.addEventListener('click', (e) => {
    const t = e.target.closest('button');
    if (!t || !(t.closest('#yt-plan') || t.closest('#plan-pop'))) return;
    if (t.dataset.pslot !== undefined) {
      const day = plan.data.days[Number(t.dataset.pday)];
      openSlot(Number(t.dataset.pday), day.slots[Number(t.dataset.pslot)]);
    } else if (t.dataset.heat !== undefined) openHeat(Number(t.dataset.pday), Number(t.dataset.heat));
    else if (t.dataset.live) loadLive(t.dataset.live);
    else if (t.dataset.idea !== undefined) copyIdea(t.dataset.idea);
    else if (t.id === 'plan-close') $('#plan-pop').close();
    else if (t.id === 'plan-upload') { $('#plan-pop').close(); deps.schedule(plan.open.slot.at); }
    else if (t.id === 'plan-refresh') loadPlan(plan.account, true);
    else if (t.dataset.mytimeDel !== undefined) {
      const k = myTimes();
      k.splice(Number(t.dataset.mytimeDel), 1);
      saveMyTimes(k);
      if (!k.length) localStorage.setItem('pfTimesMode', 'day'); // none left: back to the suggestions
      loadPlan(plan.account, true);
    } else if (t.id === 'mytime-add') {
      const k = myTimes();
      saveMyTimes([...k, freeTime(k)]);
      loadPlan(plan.account, true);
    }
    else if (t.id === 'live-refresh') loadLive(plan.query, true);
  });
  document.addEventListener('change', (e) => {
    if (e.target.id === 'live-region') { plan.liveRegion = e.target.value; loadLive(plan.query); return; }
    if (e.target.id === 'plan-mode') {
      localStorage.setItem('pfTimesMode', e.target.value);
      if (e.target.value === 'mine' && !myTimes().length) saveMyTimes(startingTimes());
      loadPlan(plan.account, true);
      return;
    }
    if (e.target.dataset.mytime !== undefined) {
      if (!/^\d\d:\d\d$/.test(e.target.value)) return; // still being typed
      const k = myTimes();
      k[Number(e.target.dataset.mytime)] = e.target.value;
      saveMyTimes(k);
      loadPlan(plan.account, true);
      return;
    }
    if (e.target.id === 'plan-per') {
      localStorage.setItem('pfPerDay', e.target.value);
      loadPlan(plan.account, true);
      return;
    }
    if (e.target.id !== 'plan-aud') return;
    localStorage.setItem(audKey(), e.target.value);
    loadPlan(plan.account, true);
  });
  document.addEventListener('submit', (e) => {
    if (e.target.id !== 'live-form') return;
    e.preventDefault();
    const q = $('#live-q').value.trim();
    if (q) loadLive(`q:${q}`);
  });
  const pop = $('#plan-pop');
  pop.addEventListener('click', (e) => { if (e.target === pop) pop.close(); });
  // a new day, or back after a while: work the times out again
  document.addEventListener('visibilitychange', () => { if (!document.hidden && plan.account) loadPlan(plan.account); });
}

/* ---------- trend radar ----------
   For one region (USA by default): the most-viewed Islamic Shorts of the last 7 days, the fastest-rising ones of the
   last 3 days (views per hour: the likeliest to go viral this week), and what is coming up in the next 30 days. */
const radar = {
  region: 'us', // each channel keeps its own
  tab: 'rising',
  q: '', // '' = every Islamic topic
  data: null,
  error: '',
  loading: false,
  hideSpam: localStorage.getItem('pfRadarSpam') !== '0',
};

/* A title that is only hashtags ("islamicvlog #islamicvlog #shorts") says nothing about the topic: hashtag farms. */
const realWords = (title) => (title || '').replace(/#[\p{L}\p{N}_]+/gu, ' ').match(/[\p{L}\p{N}']{2,}/gu) || [];
const isSpam = (v) => realWords(v.title).length < 3;
const STOP = new Set(('a an and are as at be by for from how in is it its me my of on or our the this to was we what when who '
  + 'why with you your shorts short video viral status new full ft vs fyp foryou trending youtubeshorts reels').split(' '));
/* The words and tags that come up in 2 or more of these titles (the server does the same for the unfiltered list). */
function wordsOf(items) {
  const seen = new Map();
  for (const v of items) {
    const words = new Set((v.title || '').toLowerCase().match(/[#\p{L}\p{N}']{3,}/gu)?.map((w) => w.replace(/^[#']+|'+$/g, '')) || []);
    (v.tags || []).forEach((g) => g.length <= 30 && words.add(g.toLowerCase().replace(/^#/, '')));
    for (const w of words) if (w && !STOP.has(w) && !/^\d+$/.test(w)) seen.set(w, (seen.get(w) || 0) + 1);
  }
  return [...seen].filter(([, n]) => n >= 2).sort((a, b) => b[1] - a[1]).slice(0, 14).map(([word, count]) => ({ word, count }));
}

export function radarCard() {
  return '<div id="yt-radar" class="card radar"></div>';
}

export async function loadRadar(refresh = false) {
  const a = plan.account;
  if (!$('#yt-radar')) return;
  if (!a || a.status !== 'connected') {
    radar.data = null;
    radar.error = 'Connect this channel (or sign in again) to see the trend radar.';
    renderRadar();
    return;
  }
  radar.region = regionOf(a.id);
  radar.loading = true;
  radar.error = '';
  renderRadar();
  try {
    radar.data = await api(`/youtube/accounts/${a.id}/radar?region=${radar.region}&q=${encodeURIComponent(radar.q)}${refresh ? '&refresh=1' : ''}`);
  } catch (err) {
    radar.error = err.message;
  }
  radar.loading = false;
  renderRadar();
}

const REGION_NAMES = [['us', 'USA'], ['gb', 'UK'], ['ca', 'Canada'], ['au', 'Australia'], ['en', 'Worldwide, English'],
  ['all', 'Worldwide, every language'], ['pk', 'Pakistan'], ['in', 'India'], ['bd', 'Bangladesh'], ['sa', 'Saudi Arabia'],
  ['ae', 'UAE'], ['eg', 'Egypt'], ['ng', 'Nigeria'], ['my', 'Malaysia'], ['id', 'Indonesia']];

function renderRadar() {
  const el = $('#yt-radar');
  if (!el) return;
  const r = radar.data;
  const regions = r?.regions?.map((x) => [x.id, x.name]) || REGION_NAMES;
  const name = (regions.find(([id]) => id === radar.region) || [, 'USA'])[1];
  const n = (k) => (r && !radar.loading ? ` <small>${r[k]?.length ?? 0}</small>` : '');
  el.innerHTML = `<div class="card-title plan-title">
      <span class="plan-ic" aria-hidden="true">${deps.icon('spark')}</span>
      <h3>Trend radar</h3>
      <label class="plan-aud">Viewers in
        <select id="radar-region">${regions.map(([id, nm]) => `<option value="${id}" ${id === radar.region ? 'selected' : ''}>${esc(nm)}</option>`).join('')}</select></label>
      <button id="radar-refresh" class="icon-btn" type="button" title="Check YouTube again" aria-label="Check YouTube again">${deps.icon('refresh')}</button>
    </div>
    <p class="muted plan-sub">What Islamic Shorts are getting views for viewers in <b>${esc(name)}</b> right now, what’s
      rising fast, and what’s coming up.${r ? ` Checked ${ago(r.checked_at)}.` : ''}</p>
    <div class="rtabs" role="tablist">
      <button type="button" role="tab" class="rtab ${radar.tab === 'rising' ? 'on' : ''}" data-rtab="rising" aria-selected="${radar.tab === 'rising'}">Rising fast · may go viral this week${n('rising')}</button>
      <button type="button" role="tab" class="rtab ${radar.tab === 'viral' ? 'on' : ''}" data-rtab="viral" aria-selected="${radar.tab === 'viral'}">Viral this week${n('viral')}</button>
      <button type="button" role="tab" class="rtab ${radar.tab === 'soon' ? 'on' : ''}" data-rtab="soon" aria-selected="${radar.tab === 'soon'}">Coming up · 30 days${r && !radar.loading ? ` <small>${r.upcoming.length}</small>` : ''}</button>
    </div>
    ${radar.tab !== 'soon' ? `<div class="live-q">
      <button type="button" class="qchip ${!radar.q ? 'on' : ''}" data-radar-q="">All Islamic topics</button>
      ${radar.q ? `<button type="button" class="qchip on" data-radar-q="${esc(radar.q)}">“${esc(radar.q)}”</button>` : ''}
      <label class="live-en"><input id="radar-spam" type="checkbox" ${radar.hideSpam ? 'checked' : ''}> Hide hashtag-only titles</label>
      <form id="radar-form" class="live-search"><input id="radar-q" type="search" placeholder="Search a topic, e.g. jesus in islam" aria-label="Search a topic"></form>
    </div>` : ''}
    <div class="radar-body">${radarBody()}</div>
    ${r?.notes ? westNotes(r.notes) : ''}`;
}

function radarBody() {
  const r = radar.data;
  if (radar.error) return `<p class="msg">${esc(radar.error)}</p>`;
  if (radar.loading || !r) return `<div class="live-grid">${'<div class="lv skel"><div class="thumb"></div><p></p><p></p></div>'.repeat(8)}</div>`;
  if (radar.tab === 'soon') return comingUp(r.upcoming);
  const all = radar.tab === 'rising' ? r.rising : r.viral;
  const items = radar.hideSpam ? all.filter((v) => !isSpam(v)) : all;
  const hidden = all.length - items.length;
  const words = wordsOf(items);
  const intro = radar.tab === 'rising'
    ? 'Posted in the last 3 days, ranked by views per hour since upload. A Short still climbing this fast usually keeps going for days: these topics and formats are your best bet for this week.'
    : 'The most-viewed Islamic Shorts posted in the last 7 days.';
  if (!items.length) return `<p class="muted">${intro}</p><p class="muted">Nothing found. Try “Worldwide, English” or another topic.</p>`;
  return `<p class="muted small">${intro}${hidden ? ` ${hidden} hashtag-only title${hidden === 1 ? '' : 's'} hidden.` : ''}
      YouTube can’t sort by where viewers live: this is what it shows to viewers in that country${radar.region === 'all' ? '' : ' and language'}.</p>
    ${words.length ? `<p class="words"><span class="muted small">Topics in these titles:</span>
      ${words.map((w) => `<button type="button" class="chip wchip" data-radar-q="${esc(w.word)}" title="Search this topic">${esc(w.word)} <small>${w.count}</small></button>`).join('')}</p>` : ''}
    <div class="live-grid">${items.slice(0, 16).map((v) => `<a class="lv" href="${esc(v.url)}" data-ext title="${esc(v.title)}">
      <div class="thumb">${v.thumbnail ? `<img src="${esc(v.thumbnail)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : ''}
        ${v.per_hour != null ? `<span class="vph">${nf.format(v.per_hour)}/h</span>` : ''}</div>
      <b>${esc(v.title)}</b>
      <small class="muted">${esc(v.channel || '')}</small>
      <small class="muted">${nf.format(v.views || 0)} views · ${v.hours != null ? `${v.hours} h old` : ago(v.published_at)}</small></a>`).join('')}</div>`;
}

function comingUp(list) {
  if (!list.length) return '<p class="muted">Nothing big in the next 30 days.</p>';
  return `<p class="muted small">Topics that will be searched soon. Start posting on the “start” date so your Shorts are
      already being shown when searches rise. <b>Check early traction</b> shows what is already getting views for it.</p>
    <ol class="soon radar-soon">${list.map((u) => `<li>
      <span class="soon-n"><b>${u.in_days}</b><small>day${u.in_days === 1 ? '' : 's'}</small></span>
      <div class="grow">
        <b>${esc(u.name)}</b> ${u.western ? '<span class="occ occ-global">US & UK</span>' : ''}
        <small class="muted">${fmtDate(u.date)}${u.hijri ? ` · ${esc(u.hijri)}` : ''} · ${esc(u.note)}</small>
        <small>${u.start_posting <= today() ? '<b class="go">Start posting now</b>' : `Start posting ${fmtDate(u.start_posting)}`}</small>
        <ul class="soon-ideas">${u.ideas.map((i) => `<li><span class="chip">${esc(i.format)}</span> ${esc(i.topic)}</li>`).join('')}</ul>
      </div>
      <button type="button" class="btn small" data-radar-q="${esc(u.query)}" data-radar-tab="rising">Check early traction</button>
    </li>`).join('')}</ol>`;
}

function westNotes(n) {
  return `<details class="west-notes">
    <summary>What works with ${esc(n.title)} <span class="muted small">(researched ${fmtDate(plan.data?.trends?.researched || today())})</span></summary>
    <ul>${n.formats.map((f) => `<li>${esc(f)}</li>`).join('')}</ul>
    <p class="warn-note">${deps.icon('warn')} ${esc(n.warning)}</p>
    <p class="sources muted small">Sources: ${n.sources.map((x) => `<a href="${esc(x.url)}" data-ext>${esc(x.title)}</a>`).join(' · ')}</p>
  </details>`;
}

export function bindRadar() {
  document.addEventListener('click', (e) => {
    const t = e.target.closest('button');
    if (!t || !t.closest('#yt-radar')) return;
    if (t.dataset.rtab) { radar.tab = t.dataset.rtab; renderRadar(); return; }
    if (t.dataset.radarQ !== undefined) {
      radar.q = t.dataset.radarQ;
      if (t.dataset.radarTab) radar.tab = t.dataset.radarTab;
      loadRadar();
      return;
    }
    if (t.id === 'radar-refresh') loadRadar(true);
  });
  document.addEventListener('change', (e) => {
    if (e.target.id === 'radar-spam') {
      radar.hideSpam = e.target.checked;
      localStorage.setItem('pfRadarSpam', radar.hideSpam ? '1' : '0');
      renderRadar();
      return;
    }
    if (e.target.id !== 'radar-region') return;
    radar.region = e.target.value;
    if (plan.account) setRegion(plan.account.id, radar.region);
    loadRadar();
  });
  document.addEventListener('submit', (e) => {
    if (e.target.id !== 'radar-form') return;
    e.preventDefault();
    const q = $('#radar-q').value.trim();
    if (q) { radar.q = q; if (radar.tab === 'soon') radar.tab = 'rising'; loadRadar(); }
  });
}
