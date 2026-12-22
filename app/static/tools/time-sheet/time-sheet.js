/* Time Sheet: every video on every connected channel and Page, and every upload from here, by the day and time it went
   (or goes) public: a month to find the days, the chosen day as a timeline, and a panel from the right for one video,
   where a scheduled YouTube time can be changed (retime.js, as on Platforms). Everything comes from this Mac's copy
   (GET /api/platforms/timesheet: the last sync and the uploads list); only Change time calls YouTube. A time that passed
   after the last sync ("due") makes the page sync that channel or Page once (read only) and show what it says; so does a
   sync that is some minutes old when the page is opened or come back to, for times that were set in YouTube Studio. */
import { esc } from '../../shared/html.js';
import {
  $, api, ago, bindSide, count, ext, glyph, icon, openExternal, openSide, plural, renderSide, secs, send, sideKind, toast, when,
} from '../platforms/util.js';
import { bindRetime, retimeButton, retimeFor, retimeSection } from '../platforms/retime.js';

const SITES = { youtube: 'YouTube', facebook: 'Facebook', instagram: 'Instagram' };
/* Each status: its label, the pill's colour, its icon, and the group the filter puts it in. */
const ST = {
  scheduled: ['Scheduled', 'info', 'clock', 'sch'],
  due: ['Time passed, checking', 'info', 'refresh', 'sch'],
  late: ['Time passed, still private', 'warn', 'warn', 'sch'],
  queued: ['Waiting to upload', '', 'up', 'sch'],
  uploading: ['Uploading', 'info', 'up', 'sch'],
  published: ['Published', 'ok', 'check', 'pub'],
  private: ['Private', '', 'lock', 'oth'],
  processing: ['Processing', 'info', 'refresh', 'oth'],
  failed: ['Upload failed', 'bad', 'warn', 'oth'],
  rejected: ['Rejected', 'bad', 'warn', 'oth'],
};
/* The days are posting times: when each went (or goes) public. A private one has none, so it is left off unless asked
   for (Private & other), and then it is on the day it was uploaded. */
const SHOW = [['all', 'Posted & scheduled'], ['sch', 'Scheduled'], ['pub', 'Published'], ['oth', 'Private & other']];
const onTimeline = (it) => it.status !== 'private';
const PER_CELL = 3;

const saved = JSON.parse(localStorage.getItem('tsFilters') || '{}');
const S = {
  data: null, error: '', loading: false,
  site: saved.site || 'all',        // all | youtube | facebook
  only: saved.only || null,         // the one account id shown, or null for all of them
  show: saved.show || 'all',        // all | sch | pub | oth
  lane: saved.lane ?? 'all',        // the day's timeline: every channel and Page ('all'), or one account id
  day: '', month: null,             // the chosen day (YYYY-MM-DD) and the month shown (a Date on its 1st)
  cur: null,                        // the item in the side panel (its key)
};
const keep = () => localStorage.setItem('tsFilters', JSON.stringify({ site: S.site, only: S.only, show: S.show, lane: S.lane }));

/* ---------- days and times (this Mac's time zone) ---------- */
const pad = (n) => String(n).padStart(2, '0');
const keyOf = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const dayOf = (at) => keyOf(new Date(at * 1000));
const dateOf = (key) => { const [y, m, d] = key.split('-').map(Number); return new Date(y, m - 1, d); };
const todayKey = () => keyOf(new Date());
const addDays = (key, n) => { const d = dateOf(key); d.setDate(d.getDate() + n); return keyOf(d); };
const clock = (at) => new Date(at * 1000).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit', hour12: true });
// in a day of the month: 8pm, 8:30pm
const clockShort = (at) => { const d = new Date(at * 1000); const h = d.getHours() % 12 || 12; const m = d.getMinutes();
  return `${h}${m ? `:${pad(m)}` : ''}${d.getHours() < 12 ? 'am' : 'pm'}`; };
const longDay = (key) => dateOf(key).toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' });
const shortDay = (key) => {
  const t = todayKey();
  if (key === t) return 'Today';
  if (key === addDays(t, 1)) return 'Tomorrow';
  if (key === addDays(t, -1)) return 'Yesterday';
  return dateOf(key).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });
};
function inTime(at) {
  const s = at - Date.now() / 1000;
  if (s <= 0) return ago(at);
  if (s < 3600) return `in ${Math.max(1, Math.round(s / 60))} min`;
  if (s < 86400) return `in ${Math.round(s / 3600)} h`;
  return `in ${plural(Math.round(s / 86400), 'day')}`;
}
// the week starts where this Mac's language says (1 Monday … 7 Sunday)
const FIRST = (() => { try { return new Intl.Locale(navigator.language).weekInfo?.firstDay ?? 1; } catch { return 1; } })() % 7;

/* ---------- what is shown ---------- */
const accountOf = (it) => S.data?.accounts.find((a) => a.id === it.account_id);
const shownAccount = (a) => (S.site === 'all' || a.platform === S.site) && (!S.only || a.id === S.only);
const checkOnly = () => { if (S.only && !S.data?.accounts.some((a) => a.id === S.only && (S.site === 'all' || a.platform === S.site))) S.only = null; }; // removed, or on another platform
const passesAccount = (it) => { const a = accountOf(it); return a && shownAccount(a); };
const passes = (it) => passesAccount(it) && (S.show === 'all' ? onTimeline(it) : ST[it.status]?.[3] === S.show);
const byDay = () => {
  const m = new Map();
  for (const it of S.data?.items || []) if (passes(it)) {
    const k = dayOf(it.at);
    if (!m.has(k)) m.set(k, []);
    m.get(k).push(it);
  }
  return m;
};
const titleOf = (it) => it.title?.trim() || (it.platform === 'facebook' ? 'Reel with no caption' : 'Untitled');
const kindOf = (it) => (it.kind === 'story' ? 'Story' : it.platform === 'instagram' ? (it.kind === 'post' ? 'Post' : it.kind === 'video' ? 'Video' : 'Reel') : it.platform === 'facebook' ? (it.kind === 'video' ? 'Video' : 'Reel')
  : it.duration && it.duration <= 180 ? 'Short' : it.duration ? 'Video' : '');
const avatar = (a, cls = 'ts-av') => (a?.thumbnail
  ? `<img class="${cls}" src="${esc(a.thumbnail)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.replaceWith(Object.assign(document.createElement('span'),{className:'${cls} none'}))">`
  : `<span class="${cls} none"></span>`);
const pill = (it) => { const s = ST[it.status] || [it.status, '', 'clock']; return `<span class="pill ${s[1]}">${icon(s[2])}${esc(s[0])}</span>`; };

/* ---------- loading ---------- */
async function load(quiet = false) {
  if (S.loading) return;
  S.loading = true;
  if (!quiet && !S.data) paintAll();
  try {
    S.data = await api('/timesheet');
    checkOnly();
    S.error = '';
  } catch (err) {
    S.error = err.message;
    if (quiet) toast(err.message, true);
  }
  S.loading = false;
  paintAll();
  if (S.cur) renderSide();
  if (!S.error) { freshen(); checkDue(); }
}

/* A time that passed after the last sync: YouTube or Facebook has most likely made it public, but this Mac's copy can't
   know until a sync. Each such channel or Page is synced once for those items (it only reads), then the sheet reloads. */
const checked = new Set(); // item keys a sync was started for
const checking = new Set(); // account ids being synced now
const tried = new Map(); // account id -> when this page last synced it (ms), also when that failed
const STALE = 10 * 60; // s: an older sync isn't trusted for the times
const canSync = (a) => a.status === 'connected' && ['youtube', 'facebook'].includes(a.platform) && !checking.has(a.id); // (Instagram goes with its Page)

/* Reads these channels and Pages again, showing each as soon as it is done. Returns what went wrong. */
async function syncAccounts(accs) {
  const errors = [];
  accs.forEach((a) => { checking.add(a.id); tried.set(a.id, Date.now()); });
  paintSynced();
  if (S.cur) renderSide();
  const done = async (a) => {
    const path = `/${a.platform}/accounts/${a.id}/sync`;
    for (let n = 0; n < 300; n += 1) { // up to 10 minutes: they are read one after another
      await new Promise((r) => { setTimeout(r, 2000); });
      const s = await api(path);
      if (!s.running) { if (s.history?.[0]?.error) errors.push([a.title, s.history[0].error]); return; }
    }
  };
  await Promise.all(accs.map(async (a) => {
    try {
      await send(`/${a.platform}/accounts/${a.id}/sync`, 'POST');
      await done(a);
      for (const ig of S.data.accounts.filter((x) => x.platform === 'instagram' && x.link_id === a.id && x.status === 'connected')) await done(ig);
    } catch (err) { errors.push([a.title, err.message]); }
    checking.delete(a.id);
    await load(true);
  }));
  await load(true); // (one that came while another was loading was skipped)
  const why = new Map(); // the same reason is said once
  for (const [name, text] of errors) why.set(text, [...(why.get(text) || []), name]);
  return [...why].map(([text, names]) => `Couldn’t read ${[...new Set(names)].join(', ')}: ${text}`);
}
const times = () => new Map(S.data.items.map((i) => [i.video_id || i.key, `${i.status} ${Math.round(i.at / 60)}`]));
/* Every channel and Page (all), or only those whose last sync is old. */
async function freshen(all = false) {
  const old = (a) => (a.synced_at || 0) < Date.now() / 1000 - STALE && (tried.get(a.id) || 0) < Date.now() - STALE * 1000;
  const accs = (S.data?.accounts || []).filter((a) => canSync(a) && (all || old(a)));
  if (!accs.length) return;
  const was = times();
  const errors = await syncAccounts(accs);
  const n = [...times()].filter(([k, v]) => was.get(k) !== v).length;
  if (errors.length) toast(errors.join(' · '), true);
  else if (n) toast(`Synced: ${plural(n, 'video')} changed`);
  else if (all) toast('Synced: every time was right');
}
function paintSynced() {
  const accs = (S.data?.accounts || []).filter((a) => a.status === 'connected');
  const oldest = Math.min(...accs.map((a) => a.synced_at || 0));
  $('#ts-synced').innerHTML = !accs.length ? '' : checking.size ? `<span class="spin"></span> Syncing: ${plural(checking.size, 'channel')} to go`
    : oldest ? `Synced ${esc(ago(oldest))}` : 'Not every channel was synced yet: press Sync';
  $('#ts-sync').disabled = !accs.length || checking.size > 0;
}
async function checkDue() {
  const due = S.data.items.filter((i) => i.status === 'due' && !checked.has(i.key));
  const accs = [...new Set(due.map((i) => i.account_id))].map((id) => S.data.accounts.find((a) => a.id === id))
    .filter((a) => a && canSync(a));
  due.forEach((i) => checked.add(i.key));
  if (!accs.length) return;
  toast(`Checking ${accs.map((a) => a.title).join(', ')}: times passed since the last sync`);
  const errors = await syncAccounts(accs);
  if (errors.length) toast(errors.join(' · '), true);
}

/* ---------- drawing ---------- */
function paintAll() {
  const m = S.month;
  $('#ts-month').textContent = m.toLocaleDateString(undefined, { month: 'long', year: 'numeric' });
  paintSynced();
  paintStats();
  paintFilters();
  paintGrid();
  paintDay();
}

function paintStats() {
  const el = $('#ts-stats');
  if (!S.data) { el.innerHTML = ''; return; }
  const now = Date.now() / 1000;
  const mine = S.data.items.filter(passesAccount);
  const ahead = mine.filter((i) => i.at > now && ST[i.status]?.[3] === 'sch');
  const week = ahead.filter((i) => i.at < now + 7 * 86400).length;
  const next = ahead[0];
  const m = S.month;
  const inMonth = (i) => { const d = new Date(i.at * 1000); return d.getFullYear() === m.getFullYear() && d.getMonth() === m.getMonth(); };
  const pub = mine.filter((i) => i.status === 'published' && inMonth(i)).length;
  const look = mine.filter((i) => ['late', 'failed', 'rejected'].includes(i.status));
  const monthName = m.toLocaleDateString(undefined, { month: 'long' });
  el.innerHTML = `
    <button class="ts-stat" type="button" data-show="sch" data-k="st-ahead">
      <span class="ts-stat-ic sch">${icon('clock')}</span>
      <span><small>Coming up</small><b>${count(ahead.length)}</b><em>${week ? `${week} in the next 7 days` : 'Nothing in the next 7 days'}</em></span></button>
    <button class="ts-stat wide" type="button" ${next ? `data-item="${esc(next.key)}"` : 'disabled'} data-k="st-next">
      <span class="ts-stat-ic" data-site="${next?.platform || ''}">${next ? glyph(next.platform) : icon('clock')}</span>
      <span><small>Next to go out</small>${next ? `<b class="ts-next-t">${esc(shortDay(dayOf(next.at)))}, ${esc(clock(next.at))}
        <i>${esc(inTime(next.at))}</i></b><em>${esc(titleOf(next))} · ${esc(accountOf(next)?.title || '')}</em>`
        : '<b>—</b><em>Nothing scheduled</em>'}</span></button>
    <button class="ts-stat" type="button" data-show="pub" data-k="st-pub">
      <span class="ts-stat-ic pub">${icon('check')}</span>
      <span><small>Published in ${esc(monthName)}</small><b>${count(pub)}</b><em>on the channels shown</em></span></button>
    <button class="ts-stat ${look.length ? 'look' : ''}" type="button" ${look.length ? `data-item="${esc(look[look.length - 1].key)}"` : 'disabled'} data-k="st-look">
      <span class="ts-stat-ic ${look.length ? 'bad' : 'pub'}">${icon(look.length ? 'warn' : 'check')}</span>
      <span><small>Needs a look</small><b>${count(look.length)}</b><em>${look.length ? 'Late or failed: open the latest' : 'Everything on time'}</em></span></button>`;
}

function paintFilters() {
  const el = $('#ts-filters');
  if (!S.data) { el.innerHTML = ''; return; }
  const accs = S.data.accounts;
  const sites = [...new Set(accs.map((a) => a.platform))];
  const m = S.month;
  const inMonth = (i) => { const d = new Date(i.at * 1000); return d.getFullYear() === m.getFullYear() && d.getMonth() === m.getMonth(); };
  const month = S.data.items.filter((i) => passesAccount(i) && inMonth(i));
  const n = (g) => (g === 'all' ? month.filter(onTimeline).length : month.filter((i) => ST[i.status]?.[3] === g).length);
  el.innerHTML = `
    <div class="ts-seg" role="group" aria-label="Platform">
      ${[['all', 'All'], ...sites.map((s) => [s, SITES[s] || s])].map(([v, l]) => `<button type="button" data-site-f="${v}" data-k="sf-${v}"
        aria-pressed="${S.site === v}" ${v === 'all' ? '' : `data-site="${v}"`}>${v === 'all' ? '' : glyph(v)}${esc(l)}</button>`).join('')}
    </div>
    <div class="ts-accs" role="group" aria-label="Channels and Pages">
      ${accs.filter((a) => S.site === 'all' || a.platform === S.site).map((a) => `<button type="button" class="ts-acc" data-acc="${a.id}" data-k="acc-${a.id}"
        aria-pressed="${S.only === a.id}" title="${esc(S.only === a.id ? 'Show every channel again' : `Show only ${a.title} (${SITES[a.platform] || a.platform})`)}" data-site="${a.platform}">
        ${avatar(a)}<i class="ts-acc-site">${glyph(a.platform)}</i><span>${esc(a.title || a.handle || 'Account')}</span></button>`).join('')}
      ${S.only ? '<button type="button" class="ts-acc-all" data-acc="all" data-k="acc-all">Show all channels</button>' : ''}
    </div>
    <div class="chips ts-show" role="group" aria-label="Show">
      ${SHOW.map(([v, l]) => `<button type="button" class="chip-btn" data-show="${v}" data-k="sh-${v}" aria-pressed="${S.show === v}">${esc(l)} <em>${n(v)}</em></button>`).join('')}
    </div>`;
}

/* The few a day shows: the first of each platform that day, then the rest by time, so one platform's many posts
   (a busy Facebook day) never hide another's (Instagram) behind “+N more”. Kept in time order. */
function pick(list, n) {
  const seen = new Set();
  const first = list.filter((x) => !seen.has(x.platform) && seen.add(x.platform));
  const out = new Set(first.slice(0, n));
  for (const x of list) { if (out.size >= n) break; out.add(x); }
  return list.filter((x) => out.has(x));
}
/* How many each platform has that day, next to the date: one number when there is one platform. */
function tally(list) {
  const by = new Map();
  for (const x of list) by.set(x.platform, (by.get(x.platform) || 0) + 1);
  if (by.size < 2) return list.length ? `<em class="ts-n">${list.length}</em>` : '';
  const order = Object.keys(SITES);
  return `<small class="ts-sites">${[...by].sort(([a], [b]) => order.indexOf(a) - order.indexOf(b)).map(([p, c]) => `<i data-site="${p}" title="${esc(`${c} on ${SITES[p] || p}`)}">${glyph(p)}${c}</i>`).join('')}</small>`;
}

function paintGrid() {
  const m = S.month;
  const names = [...Array(7)].map((_, i) => new Date(2024, 0, 7 + FIRST + i)); // 7 Jan 2024 was a Sunday
  $('#ts-week').innerHTML = names.map((d) => `<span>${esc(d.toLocaleDateString(undefined, { weekday: 'short' }))}</span>`).join('');
  const start = new Date(m.getFullYear(), m.getMonth(), 1);
  start.setDate(1 - ((start.getDay() - FIRST + 7) % 7));
  const end = new Date(m.getFullYear(), m.getMonth() + 1, 0);
  const days = Math.ceil(((end - start) / 86400000 + 1) / 7) * 7;
  const map = byDay();
  const today = todayKey();
  let html = '';
  for (let i = 0; i < days; i += 1) {
    const d = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i);
    const k = keyOf(d);
    const list = map.get(k) || [];
    const other = d.getMonth() !== m.getMonth();
    const sch = list.filter((x) => ST[x.status]?.[3] === 'sch').length;
    const sites = Object.keys(SITES).filter((p) => list.some((x) => x.platform === p));
    const label = `${longDay(k)}${list.length ? `, ${plural(list.length, 'item')}${sch ? `, ${sch} scheduled` : ''}${sites.length > 1
      ? ` (${sites.map((p) => `${list.filter((x) => x.platform === p).length} ${SITES[p] || p}`).join(', ')})` : ''}` : ', nothing'}`;
    if (i % 7 === 0) html += '<div class="ts-row" role="row">';
    html += `<div class="ts-cell ${other ? 'other' : ''} ${k === today ? 'today' : ''} ${k === S.day ? 'on' : ''} ${k < today ? 'past' : ''}" role="gridcell" data-day="${k}">
      <button type="button" class="ts-date" data-day="${k}" data-k="d-${k}" aria-label="${esc(label)}" aria-pressed="${k === S.day}">
        <span>${d.getDate()}</span>${tally(list)}</button>
      <div class="ts-evs">${pick(list, PER_CELL).map((x) => `<button type="button" class="ts-ev ${ST[x.status]?.[3] || 'oth'}"
          data-item="${esc(x.key)}" data-site="${x.platform}" data-k="ev-${esc(x.key)}" title="${esc(`${clock(x.at)} · ${titleOf(x)} · ${accountOf(x)?.title || ''} · ${ST[x.status]?.[0] || x.status}`)}">
          ${glyph(x.platform)}<b>${esc(clockShort(x.at))}</b><span>${esc(titleOf(x))}</span></button>`).join('')}
        ${list.length > PER_CELL ? `<button type="button" class="ts-more" data-day="${k}" data-k="more-${k}">+${list.length - PER_CELL} more</button>` : ''}
      </div>
      <div class="ts-dots" aria-hidden="true">${pick(list, 5).map((x) => `<i class="${ST[x.status]?.[3] || 'oth'}" data-site="${x.platform}"></i>`).join('')}</div>
    </div>`;
    if (i % 7 === 6) html += '</div>';
  }
  $('#ts-grid').innerHTML = html;
}

function paintDay() {
  const el = $('#ts-day');
  if (S.error && !S.data) {
    el.innerHTML = `<div class="blank small-blank">${icon('warn')}<h3>Couldn’t load the time sheet</h3><p>${esc(S.error)}</p>
      <button class="btn small" type="button" id="ts-retry">Try again</button></div>`;
    return;
  }
  if (!S.data) { el.innerHTML = '<div class="blank small-blank"><span class="spin"></span><p>Loading…</p></div>'; return; }
  if (!S.data.accounts.length) {
    el.innerHTML = `<div class="blank small-blank">${icon('link')}<h3>No channel or Page connected</h3>
      <p>Connect YouTube or Facebook in Settings, then sync it on Platforms.</p><a class="btn small primary" href="/settings">Open Settings</a></div>`;
    return;
  }
  const map = byDay();
  const day = map.get(S.day) || [];
  // one channel or Page at a time, or all of them: a pill each, with how many it has on this day
  const laneAcc = S.lane === 'all' ? null : S.data.accounts.find((a) => a.id === S.lane && shownAccount(a));
  const inLane = (x) => !laneAcc || x.account_id === laneAcc.id;
  const list = day.filter(inLane);
  const now = Date.now() / 1000;
  const isToday = S.day === todayKey();
  const sch = list.filter((x) => ST[x.status]?.[3] === 'sch').length;
  const pub = list.filter((x) => x.status === 'published').length;
  const keys = [...map.keys()].filter((k) => map.get(k).some(inLane)).sort();
  const before = keys.filter((k) => k < S.day).pop();
  const after = keys.find((k) => k > S.day);
  let rows = '';
  let marked = !isToday;
  for (const x of list) {
    if (!marked && x.at > now) { rows += nowLine(); marked = true; }
    const a = accountOf(x);
    const s = ST[x.status] || [x.status, '', 'clock', 'oth'];
    rows += `<li class="ts-it ${s[3]} ${x.key === S.cur ? 'on' : ''}" data-site="${x.platform}">
      <span class="ts-time"><b>${esc(clock(x.at))}</b><small>${esc(x.at > now ? inTime(x.at) : '')}</small></span>
      <span class="ts-rail" aria-hidden="true"><i></i></span>
      <button type="button" class="ts-card" data-item="${esc(x.key)}" data-k="it-${esc(x.key)}">
        <span class="ts-thumb ${x.platform === 'facebook' || x.platform === 'instagram' ? 'tall' : ''}">${x.thumbnail
          ? `<img src="${esc(x.thumbnail)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.remove()">` : ''}${glyph(x.platform)}</span>
        <span class="ts-card-text"><b>${esc(titleOf(x))}</b>
          <span class="ts-meta">${avatar(a, 'ts-av sm')}<span>${esc(a?.title || '')}</span>${kindOf(x) ? `<span>· ${esc(kindOf(x))}${x.duration ? ` ${esc(secs(x.duration))}` : ''}</span>` : ''}</span>
          <span class="pill ${s[1]}">${icon(s[2])}${esc(s[0])}</span></span>
        ${icon('next')}</button></li>`;
  }
  if (!marked && list.length) rows += nowLine();
  const nav = (k, dir) => (k ? `<button type="button" class="btn small ghost" data-day="${k}" data-k="jump-${dir}">${dir === 'prev' ? '← ' : ''}${esc(shortDay(k))}${dir === 'next' ? ' →' : ''}</button>` : '');
  el.innerHTML = `
    <header class="ts-day-head">
      <button type="button" class="icon-btn" data-day="${addDays(S.day, -1)}" aria-label="Day before" title="Day before (←)"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M15 6l-6 6 6 6"/></svg></button>
      <div class="grow"><h2>${esc(isToday ? `Today, ${dateOf(S.day).toLocaleDateString(undefined, { day: 'numeric', month: 'long' })}` : longDay(S.day))}</h2>
        <p class="muted small">${list.length ? dayLine(list, sch, pub) : 'Nothing on this day'}</p></div>
      <button type="button" class="icon-btn" data-day="${addDays(S.day, 1)}" aria-label="Day after" title="Day after (→)"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg></button>
    </header>
    ${lanes(day, laneAcc)}
    ${list.length ? `<ol class="ts-list">${rows}</ol>`
    : `<div class="blank small-blank ts-empty">${icon('clock')}<h3>A free day</h3>
        <p>${laneAcc ? `Nothing from ${esc(laneAcc.title || 'this account')} on this day.`
    : S.show === 'all' && S.site === 'all' && !S.only ? 'Nothing went out or is scheduled on this day.' : 'Nothing here with these filters.'}</p>
        <div class="ts-jump">${nav(before, 'prev')}${nav(after, 'next')}</div></div>`}
    ${list.length && (before || after) ? `<div class="ts-jump foot">${nav(before, 'prev')}${nav(after, 'next')}</div>` : ''}`;
}
function dayLine(list, sch, pub) {
  const priv = list.filter((x) => x.status === 'private').length;
  const other = list.length - sch - pub - priv;
  return [pub && `${count(pub)} published`, sch && `${count(sch)} scheduled`, other && `${count(other)} other`,
    priv && `${count(priv)} private, by the day uploaded`].filter(Boolean).join(' · ');
}

function lanes(day, laneAcc) {
  const counts = new Map();
  for (const x of day) counts.set(x.account_id, (counts.get(x.account_id) || 0) + 1);
  const accs = S.data.accounts.filter((a) => counts.has(a.id) || a.id === laneAcc?.id);
  if (accs.length < 2 && !laneAcc) return '';
  const lane = (a) => `<button type="button" class="ts-lane" data-lane="${a.id}" data-k="ln-${a.id}" data-site="${a.platform}"
      aria-pressed="${a.id === laneAcc?.id}" title="${esc(`${a.title} (${SITES[a.platform] || a.platform})`)}">
      <span class="ts-lane-av">${avatar(a, 'ts-av sm')}<i class="ts-acc-site">${glyph(a.platform)}</i></span>
      <span class="ts-lane-n">${esc(a.title || a.handle || 'Account')}</span><em>${count(counts.get(a.id) || 0)}</em></button>`;
  return `<div class="ts-lanes" role="group" aria-label="Channel or Page on this day">
    <button type="button" class="ts-lane all" data-lane="all" data-k="ln-all" aria-pressed="${!laneAcc}">All <em>${count(day.length)}</em></button>
    ${accs.map(lane).join('')}</div>`;
}
const nowLine = () => `<li class="ts-now" aria-label="Now"><span class="ts-time"><b>Now</b></span><span class="ts-rail"><i></i></span><span class="ts-now-line"></span></li>`;

/* ---------- the side panel ---------- */
const retimeVideo = (it) => ({ id: it.video_id, publish_at: it.publish_at, state: it.status === 'scheduled' ? 'scheduled' : it.state, studio_url: it.studio_url });

sideKind('item', (key) => {
  const it = S.data?.items.find((x) => x.key === key);
  if (!it) return null;
  const a = accountOf(it);
  const yt = it.platform === 'youtube';
  const s = ST[it.status] || [it.status, '', 'clock'];
  const r = retimeVideo(it);
  retimeFor(it.video_id);
  const future = it.at > Date.now() / 1000;
  const whenLabel = { scheduled: 'Goes public', due: 'Was to go public', late: 'Was to go public', published: 'Went public', queued: 'Goes out', uploading: 'Goes out',
    failed: 'Was to go out' }[it.status] || 'Uploaded';
  const acts = [];
  const ig = it.platform === 'instagram';
  const where = SITES[it.platform] || it.platform;
  if (it.url && (ig || !['scheduled', 'due', 'late', 'queued', 'uploading', 'failed'].includes(it.status))) acts.push(ext(it.url, yt ? 'Watch' : ig ? 'Open Instagram' : 'Open on Facebook'));
  // (a scheduled reel's Change time is that same Business Suite page)
  if (it.platform === 'facebook' && it.status === 'scheduled' && it.studio_url) acts.push(ext(it.studio_url, `${icon('clock')} Change time`, 'btn small primary'));
  else if (it.studio_url) acts.push(ext(it.studio_url, yt ? 'Edit in Studio' : 'Business Suite'));
  if (yt) acts.push(retimeButton(r));
  let note = '';
  if (it.by_this_mac && it.status === 'scheduled') note = `<p class="callout">${icon('clock')}<span>${ig ? 'Instagram' : 'Facebook'} can’t schedule ${it.kind === 'story' ? 'stories' : 'posts'} from apps: this Mac ${ig ? 'sends it half an hour before and ' : ''}posts it at this time, so leave the app running then. To move it, cancel it on Platforms → Facebook and post it again.</span></p>`;
  else if (it.platform === 'facebook' && it.status === 'scheduled') note = '<p class="callout">' + icon('clock') + '<span>Facebook doesn’t let apps move a scheduled reel. <b>Change time</b> opens the Page’s scheduled posts in Business Suite; sync the Page on Platforms afterwards.</span></p>';
  else if (it.status === 'due') note = `<p class="callout">${icon('refresh')}<span>Its time came after the last sync, so this Mac doesn’t know yet whether ${where} made it public. ${checking.has(it.account_id) ? 'Checking now…' : 'Sync it on Platforms to check.'}</span></p>`;
  else if (it.status === 'late') note = `<p class="callout warn">${icon('warn')}<span>Its time came, but ${where} still has it private. Make it public in ${yt ? 'YouTube Studio' : 'Business Suite'}, or sync on Platforms if it already is.</span></p>`;
  else if (['queued', 'uploading'].includes(it.status)) note = `<p class="callout">${icon('up')}<span>Still being sent from this Mac. ${yt ? 'Its time can be changed here once it is on YouTube.' : ''}</span></p>`;
  else if (['failed', 'rejected'].includes(it.status)) note = `<p class="callout bad">${icon('warn')}<span>${esc(it.problem || 'It didn’t reach the platform.')} See it on Platforms.</span></p>`;
  const facts = [
    [yt ? 'Channel' : ig ? 'Account' : 'Page', `<span class="ts-who">${avatar(a, 'ts-av sm')}${esc(a?.title || '')}</span>`],
    ['Platform', `<span class="ts-who" data-site="${it.platform}"><i class="ts-glyph">${glyph(it.platform)}</i>${esc(SITES[it.platform] || it.platform)}${kindOf(it) ? ` · ${esc(kindOf(it))}` : ''}</span>`],
    ['Status', pill(it)],
    [whenLabel, `${esc(when(it.at * 1000))}<small>${esc(future ? inTime(it.at) : ago(it.at))}</small>`],
    it.uploaded_at && it.status !== 'published' && Math.abs(it.uploaded_at - it.at) > 60 ? ['Uploaded', esc(when(it.uploaded_at * 1000))] : null,
    it.duration ? ['Length', esc(secs(it.duration))] : null,
    it.views != null && it.status === 'published' ? ['Views', `${count(it.views)}<small>${count(it.likes)} likes · ${count(it.comments)} comments</small>`]
      : it.likes != null && it.status === 'published' ? ['Likes', `${count(it.likes)}<small>${count(it.comments)} comments</small>`] : null,
    it.file_name ? ['File', `${esc(it.file_name)}${it.sent_at ? `<small>Sent from here ${esc(ago(it.sent_at))}</small>` : ''}`] : null,
  ].filter(Boolean);
  return {
    title: titleOf(it),
    body: `
      <div class="side-pic ts-pic ${it.platform === 'facebook' ? 'tall' : ''}" data-site="${it.platform}">${it.thumbnail
        ? `<img src="${esc(it.thumbnail)}" alt="" referrerpolicy="no-referrer" onerror="this.remove()">` : ''}<span class="mark">${glyph(it.platform)}</span></div>
      <section class="ts-when ${s[3] || ''}">
        <span class="ts-when-ic">${icon(s[2])}</span>
        <div><small>${esc(whenLabel)}</small><b>${esc(when(it.at * 1000))}</b><em>${esc(future ? inTime(it.at) : ago(it.at))}</em></div>
      </section>
      ${note}
      <div class="side-acts">${acts.join('')}</div>
      ${yt ? retimeSection(r, a) : ''}
      <section><h3>Details</h3><dl class="facts">${facts.map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${v}</dd></div>`).join('')}</dl></section>
      <section><button type="button" class="link" data-open-pf="${it.account_id}">Open ${yt ? 'this channel' : ig ? 'its Page' : 'this Page'} on Platforms ${icon('next')}</button></section>`,
  };
});

function openItem(key) {
  const it = S.data?.items.find((x) => x.key === key);
  if (!it) return;
  S.cur = key;
  const k = dayOf(it.at);
  if (k !== S.day) select(k, false);
  paintDay();
  openSide('item', key);
}

/* ---------- moving around ---------- */
function select(key, paint = true) {
  S.day = key;
  const d = dateOf(key);
  if (!S.month || d.getMonth() !== S.month.getMonth() || d.getFullYear() !== S.month.getFullYear()) S.month = new Date(d.getFullYear(), d.getMonth(), 1);
  const url = new URL(location.href);
  if (key === todayKey()) url.searchParams.delete('day'); else url.searchParams.set('day', key);
  history.replaceState(null, '', url.pathname + url.search);
  if (paint) paintAll();
}
function stepMonth(n) {
  const m = new Date(S.month.getFullYear(), S.month.getMonth() + n, 1);
  // keep the same day of the month where it exists
  const last = new Date(m.getFullYear(), m.getMonth() + 1, 0).getDate();
  select(keyOf(new Date(m.getFullYear(), m.getMonth(), Math.min(dateOf(S.day).getDate(), last))));
}

// with the day under the month (a narrow window), a day picked in the month is scrolled to
const showDay = () => { if ($('#ts-day').offsetTop > $('.ts-cal').offsetTop + 40) $('#ts-day').scrollIntoView({ behavior: 'smooth', block: 'start' }); };

async function connect() {
  try {
    const d = await send('/youtube/connect', 'POST');
    if (!d.opened) window.open(d.url, '_blank', 'noopener');
    toast('Google’s sign-in is open in your browser. Choose the channel and allow editing, then come back here.');
    S.waitSignIn = true;
  } catch (err) {
    toast(err.message, true);
  }
}

function bind() {
  bindSide();
  bindRetime({
    account: () => { const it = S.data?.items.find((x) => x.key === S.cur); return it && accountOf(it); },
    connect,
    onChanged: (videoId, d) => {
      const it = S.data?.items.find((x) => x.key === S.cur);
      if (it) { Object.assign(it, { at: d.at, publish_at: d.publish_at }); S.data.items.sort((p, q) => p.at - q.at); select(dayOf(d.at)); renderSide(); }
      load(true);
    },
  });
  $('#side').addEventListener('close', () => { S.cur = null; paintDay(); });
  document.addEventListener('click', (e) => {
    const a = e.target.closest('a[data-ext], a[data-ext-raw]');
    if (a) { e.preventDefault(); openExternal(a.href); return; }
    const t = e.target.closest('button');
    if (!t) {
      const cell = e.target.closest('.ts-cell');
      if (cell) { select(cell.dataset.day); showDay(); }
      return;
    }
    if (t.id === 'ts-prev') stepMonth(-1);
    else if (t.id === 'ts-next') stepMonth(1);
    else if (t.id === 'ts-today') select(todayKey());
    else if (t.id === 'ts-retry') load(true);
    else if (t.id === 'ts-sync') freshen(true);
    else if (t.dataset.lane) { S.lane = t.dataset.lane === 'all' ? 'all' : Number(t.dataset.lane); keep(); paintDay(); }
    else if (t.dataset.item) openItem(t.dataset.item);
    else if (t.dataset.day) { const inMonth = t.closest('.ts-cal'); select(t.dataset.day); if (inMonth) showDay(); } // (select redraws the month)
    else if (t.dataset.siteF) { S.site = t.dataset.siteF; checkOnly(); keep(); paintAll(); }
    else if (t.dataset.acc) {
      const id = Number(t.dataset.acc) || null; // the one shown, clicked again: all of them
      S.only = S.only === id ? null : id;
      keep(); paintAll();
    } else if (t.dataset.show) { S.show = S.show === t.dataset.show && t.closest('.ts-stats') ? 'all' : t.dataset.show; keep(); paintAll(); }
    else if (t.dataset.openPf) {
      const acc = S.data.accounts.find((x) => x.id === Number(t.dataset.openPf));
      const page = acc?.platform === 'instagram' ? S.data.accounts.find((x) => x.id === acc.link_id) || acc : acc;
      if (page) localStorage.setItem(page.platform === 'youtube' ? 'pfYtAccount' : 'pfFbPage', String(page.id));
      location.href = `/platforms?site=${page?.platform === 'youtube' ? 'youtube' : 'facebook'}`;
    }
  });
  document.addEventListener('keydown', (e) => {
    if (document.querySelector('dialog[open]') || e.metaKey || e.ctrlKey || e.altKey || e.target.closest('input, textarea, select')) return;
    if (e.key === 'ArrowLeft') { select(addDays(S.day, -1)); e.preventDefault(); }
    else if (e.key === 'ArrowRight') { select(addDays(S.day, 1)); e.preventDefault(); }
    else if (e.key.toLowerCase() === 't') select(todayKey());
  });
  // back from Google's sign-in, or from another tab: what changed is shown
  window.addEventListener('focus', () => { if (S.data) load(true); });
  setInterval(() => {
    if (document.hidden || document.querySelector('dialog[open]')) return;
    paintAll(); // "in 5 min", Now
    // a time passed while the page was open: ask again, so it becomes "due" and gets checked
    const ago5 = Date.now() / 1000 - 300;
    if (S.data?.items.some((i) => i.status === 'scheduled' && !i.by_this_mac && i.at < ago5 && !checked.has(i.key))) load(true);
  }, 60_000);
}

const asked = new URLSearchParams(location.search).get('day');
select(/^\d{4}-\d\d-\d\d$/.test(asked || '') ? asked : todayKey(), false);
bind();
load();
