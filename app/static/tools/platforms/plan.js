/* Upload planner: the best upload times for the next 7 days, under the channel on the Platforms page.

   The server works out the times (in this Mac's time zone), the Hijri date, the occasions and what to post
   (app/platforms/schedule.py). Clicking a time opens a popup: where it lands around the world, today's occasions and
   the ones coming up, content ideas, what's trending on YouTube this week (live, through the channel's sign-in) and
   the researched trends on other platforms. */
import { esc } from '../../shared/html.js';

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
};
let deps = { toast: () => {}, icon: () => '', glyph: () => '' };

const nf = new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 });
const audKey = () => `pfAudience:${plan.account?.id ?? ''}`;
const audience = () => localStorage.getItem(audKey()) || 'global';

async function api(path) {
  const res = await fetch(API + path);
  let data = null;
  try { data = await res.json(); } catch { /* empty */ }
  if (!res.ok) throw new Error((data && typeof data.detail === 'string' && data.detail) || `${res.status} ${res.statusText}`);
  return data;
}

/* ---------- the card ---------- */
export function planCard() {
  return '<div id="yt-plan" class="card plan" aria-live="polite"></div>';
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
    plan.data = await api(`/schedule?tz=${encodeURIComponent(TZ)}&audience=${encodeURIComponent(audience())}&days=7`);
    plan.error = '';
    plan.loadedAt = Date.now();
  } catch (err) {
    plan.error = err.message;
  }
  renderPlan();
}

function today() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

const OCC_KIND = { islamic: 'occ-islamic', global: 'occ-global', weekly: 'occ-weekly' };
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
  el.innerHTML = `${head}
    <p class="muted plan-sub">Times are in your time zone (<b>${esc(p.timezone.replace(/_/g, ' '))}</b>), for a
      ${esc(p.audience.name)} audience. <b>Click a time</b> to see the occasion, what to post and what’s trending.</p>
    <div class="plan-days">${p.days.map((d, i) => dayRow(d, i)).join('')}</div>
    <p class="muted plan-note">${esc(p.calendar_note)} Upload times are a model of when viewers are active; after a
      few weeks, compare with YouTube Studio → Analytics → Audience → “When your viewers are on YouTube”.</p>`;
}

function dayRow(d, i) {
  const occ = d.occasions.map((o) => `<span class="occ ${OCC_KIND[o.kind] || ''}" title="${esc(o.note)}">${esc(o.name)}</span>`);
  const soon = d.upcoming.find((u) => u.in_days <= Math.max(u.lead, 1));
  if (soon) occ.push(`<span class="occ occ-soon" title="${esc(soon.note)}">${esc(soon.name)} in ${soon.in_days} d</span>`);
  const slots = d.slots.map((s, k) => {
    // 12:00–3:59 AM is the night before, which is how people think of it
    const night = new Date(s.at).getHours() < 4 ? `<small class="night">night of ${esc(prevDayName(d))}</small>` : '';
    return `<button class="pslot ${k === 0 ? 'best' : ''}" type="button" data-pday="${i}" data-pslot="${k}"
        title="${esc(s.why)}">
      <small>${esc(s.label)}</small><b>${esc(s.time)}</b>${night}<i class="pscore" style="--s:${s.score}%"></i></button>`;
  }).join('') || '<span class="muted small">No good time left today</span>';
  const heat = d.heat.map((h, k) => `<button type="button" class="hc" data-pday="${i}" data-heat="${k}"
      style="--s:${h.score}" ${h.past ? 'disabled' : ''} title="${esc(h.time)} · ${h.score}"
      aria-label="${esc(d.label)} ${esc(h.time)}, score ${h.score}"></button>`).join('');
  return `<div class="pday ${d.is_today ? 'today' : ''}">
    <div class="pday-date"><b>${d.is_today ? 'Today' : esc(d.label.split(' ')[0])} <span>${esc(d.label.split(' ').slice(1).join(' '))}</span></b>
      <small>${esc(d.hijri)}</small></div>
    <div class="pday-slots">${slots}</div>
    <div class="pday-occ">${occ.join('') || `<span class="muted small">${esc(d.theme?.title || '')}</span>`}</div>
    <div class="heat-wrap"><div class="heat" role="group" aria-label="Every half hour of ${esc(d.label)}">${heat}</div>
      <div class="heat-axis" aria-hidden="true"><span>12 AM</span><span>6 AM</span><span>12 PM</span><span>6 PM</span><span>12 AM</span></div></div>
  </div>`;
}

/* ---------- the popup ---------- */
async function openSlot(dayIndex, slot) {
  const d = plan.data.days[dayIndex];
  plan.open = { day: dayIndex, slot };
  plan.query = liveQuery(d);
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
        <p class="muted">${esc(d.hijri)}${theme?.sacred ? ' · <b>sacred month</b>' : ''} · ${esc(s.label)}${s.label === 'Your pick' ? '' : ' time'} ·
          score <b>${s.score}</b>/100 · ${esc(s.utc)} UTC</p>
      </div>
      <button id="plan-close" class="icon-btn" type="button" aria-label="Close">${deps.icon('x')}</button>
    </div>
    <div class="pop-body">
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
          <label class="live-en"><input id="live-en" type="checkbox" ${liveLang() ? 'checked' : ''}> English</label>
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
const liveLang = () => (localStorage.getItem('pfLiveLang') ?? 'en');

async function loadLive(key, refresh = false) {
  plan.query = key;
  document.querySelectorAll('#plan-pop .qchip').forEach((b) => b.classList.toggle('on', b.dataset.live === key));
  const box = $('#live');
  if (!box) return;
  const a = plan.account;
  if (!a || a.status !== 'connected') {
    box.innerHTML = '<p class="muted">Connect the channel (or sign in again) to see what’s trending on YouTube.</p>';
    return;
  }
  const cacheKey = `${liveLang()}|${key}`;
  const cached = plan.live[cacheKey];
  if (cached && !refresh) { renderLive(cached); return; }
  box.innerHTML = `<div class="live-grid">${'<div class="lv skel"><div class="thumb"></div><p></p><p></p></div>'.repeat(6)}</div>`;
  const [kind, value] = [key.slice(0, key.indexOf(':')), key.slice(key.indexOf(':') + 1)];
  try {
    const r = await api(`/youtube/accounts/${a.id}/trending?${kind === 'occasion' ? 'occasion' : 'q'}=${encodeURIComponent(value)}&lang=${liveLang()}${refresh ? '&refresh=1' : ''}`);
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
  $('#live-sub').innerHTML = `“${esc(r.query)}”${r.lang ? ' · in English first' : ''} · most viewed, last 7 days · checked ${ago(r.checked_at)}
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
  const i = d.ideas[k];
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
    else if (t.dataset.idea !== undefined) copyIdea(Number(t.dataset.idea));
    else if (t.id === 'plan-close') $('#plan-pop').close();
    else if (t.id === 'plan-refresh') loadPlan(plan.account, true);
    else if (t.id === 'live-refresh') loadLive(plan.query, true);
  });
  document.addEventListener('change', (e) => {
    if (e.target.id === 'live-en') {
      localStorage.setItem('pfLiveLang', e.target.checked ? 'en' : '');
      loadLive(plan.query);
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
