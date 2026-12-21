/* Trending on YouTube: the topics in one channel's Trends section (Platforms), and how ready the library is for each. */
import { esc } from '/static/shared/html.js';
import { regionOf, setRegion } from '/static/shared/trend-region.js';

const CHANNEL = 'topics.channel';
const t = { channels: null, channel: 0, view: 'rising', data: null, error: '', loading: false, asked: 0 };

const box = () => document.querySelector('#trends');
const num = (n) => Number(n || 0).toLocaleString();
const big = new Intl.NumberFormat([], { notation: 'compact', maximumFractionDigits: 1 });
const count = (n, one) => `${num(n)} ${one}${n === 1 ? '' : 's'}`;
const ago = (at) => {
  const min = Math.round((Date.now() / 1000 - at) / 60);
  return min < 1 ? 'just now' : min < 60 ? `${count(min, 'minute')} ago` : `${count(Math.round(min / 60), 'hour')} ago`;
};
const READY = { ready: 'Ready', few: 'A few', none: 'Nothing yet' };
const VIEWS = { rising: ['Rising fast', 'Posted in the last 3 days, by views an hour.'], viral: ['Most viewed', 'Posted in the last 7 days, by views.'] };

async function api(path) {
  let r;
  try { r = await fetch(`/api/topics/trends${path}`); } catch { throw new Error('The app is not running.'); }
  const d = await r.json().catch(() => null);
  if (r.status === 404 && d?.detail === 'Not Found') throw new Error('Restart the app to see trends here: the one that is running is older than this page.');
  if (!r.ok) throw new Error(typeof d?.detail === 'string' ? d.detail : `Error ${r.status}`);
  return d;
}

export const trendsBox = () => `<section id="trends" class="sec" aria-label="Trending on YouTube">${html()}</section>`;
function draw() { if (box()) box().innerHTML = html(); }

/* Called each time the topics are shown. YouTube is asked only when there is no list yet for this channel's country: the
   server keeps each one for 6 hours. */
export async function loadTrends({ refresh = false } = {}) {
  if (!box()) return;
  const mine = ++t.asked;
  t.error = '';
  try {
    if (!t.channels) t.channels = (await api('/channels')).channels.filter((c) => c.connected || c.expired); // not the ones that were removed
    if (mine !== t.asked) return;
    const has = (id) => t.channels.some((c) => c.id === id);
    t.channel = [t.channel, Number(localStorage.getItem(CHANNEL)), Number(localStorage.getItem('pfYtAccount'))].find(has) || t.channels[0]?.id || 0;
    const c = t.channels.find((x) => x.id === t.channel);
    if (!c) return;
    if (!c.connected) throw new Error(`Sign in to ${c.name} again in Platforms to see its trends.`);
    const region = regionOf(c.id);
    if (t.data && (t.data.region.id !== region || t.data.channel !== c.id)) t.data = null;
    t.loading = true;
    draw();
    const d = await api(`?channel=${c.id}&region=${encodeURIComponent(region)}${refresh ? '&refresh=true' : ''}`);
    if (mine === t.asked) t.data = { ...d, channel: c.id };
  } catch (e) {
    if (mine === t.asked) { t.error = e.message; t.data = null; }
  } finally {
    if (mine === t.asked) { t.loading = false; draw(); }
  }
}

function html() {
  if (t.channels && !t.channels.length) {
    return '<div class="sec-head"><h2>Trending on YouTube</h2></div><p class="muted">Connect a YouTube channel in <a href="/platforms">Platforms</a> to see what is trending.</p>';
  }
  const d = t.data;
  const region = d?.region.id || regionOf(t.channel);
  return `<div class="sec-head"><h2>Trending on YouTube</h2>
      ${t.channel ? `<a class="link" href="/platforms?site=youtube#trends" data-trends-open>Open this channel’s Trends</a>` : ''}</div>
    ${t.channel ? `<div class="filters tr-bar">
      <select data-trend="channel" aria-label="Channel">${t.channels.map((c) => `<option value="${c.id}" ${c.id === t.channel ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}</select>
      ${d ? `<label class="tr-in"><span class="muted">Viewers in</span> <select data-trend="region">${d.regions.map((r) => `<option value="${esc(r.id)}" ${r.id === region ? 'selected' : ''}>${esc(r.name)}</option>`).join('')}</select></label>
        ${Object.entries(VIEWS).map(([k, [name]]) => `<button type="button" class="toggle" data-trend-view="${k}" aria-pressed="${t.view === k}">${name}</button>`).join('')}
        <span class="tr-in"><span class="muted small">${t.loading ? 'Checking…' : `Checked ${ago(d.checked_at)}.`}</span>
          <button type="button" class="link small" data-trend-refresh ${t.loading ? 'disabled' : ''}>Check again</button></span>` : ''}</div>` : ''}
    ${t.error ? `<p class="thin">${esc(t.error)} <button type="button" class="link" data-trend-retry>Try again</button></p>` : d ? list(d[t.view]) : '<p class="thinking"><span class="spin"></span>Asking YouTube what is trending…</p>'}`;
}

function list(v) {
  const amount = (x) => (t.view === 'rising' ? `${big.format(x)} views an hour` : `${big.format(x)} views`);
  const link = (s, text) => `<a href="${esc(s.url)}" target="_blank" rel="noopener" title="${esc(s.title)}">${text}</a>`;
  const card = (x) => {
    const n = x.plan.talks + x.plan.posts;
    return `<article class="trend">
      ${link(x.top, `<span class="pic">${x.top.thumbnail ? `<img src="${esc(x.top.thumbnail)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : ''}</span>`)
    .replace('<a ', `<a class="tr-pic" aria-label="Watch the top Short about ${esc(x.name)} on YouTube" `)}
      <button type="button" class="tr-main" data-topic="${esc(x.id)}" ${n ? 'data-ready' : ''}><b>${esc(x.name)}</b>
        <span>${count(x.shorts, 'Short')}, ${amount(x.amount)}</span>
        <span>${n ? `You have ${count(n, 'video')} not used yet` : 'You have no unused video about it'}</span>
        <span class="ready ${x.plan.state}">${READY[x.plan.state]}</span></button></article>`;
  };
  return `<p class="muted note tr-note">${VIEWS[t.view][1]} Click a topic to see your own unused videos about it.</p>
    ${v.topics.length ? `<div class="trends">${v.topics.map(card).join('')}</div>`
    : `<p class="thin">${v.looked ? `None of these ${v.looked} Shorts names a topic in its title.` : 'YouTube has nothing for this country now. Try another one, such as “Worldwide, English”.'}</p>`}
    ${v.words.length ? `<div class="recent tr-words"><span class="muted">Also in several titles</span>${v.words.map((w) => `<button type="button" class="pill" data-q="${esc(w)}">${esc(w)}</button>`).join('')}</div>` : ''}
    ${v.other.length ? `<details class="tr-other"><summary>${count(v.other.length, 'more Short')} without a topic in the title</summary>
      <ul>${v.other.map((s) => `<li>${link(s, esc(s.title.replace(/#[^\s#]+/g, ' ').replace(/\s+/g, ' ').trim()))} <span class="muted small">${big.format(s.views)} views${s.channel ? `, ${esc(s.channel)}` : ''}</span></li>`).join('')}</ul></details>` : ''}`;
}

/* These two answer whether the event was theirs. */
export function trendsClick(e) {
  const view = e.target.closest('[data-trend-view]');
  if (view) { t.view = view.dataset.trendView; draw(); box().querySelector(`[data-trend-view="${t.view}"]`).focus(); return true; }
  if (e.target.closest('[data-trend-refresh]')) { loadTrends({ refresh: true }); return true; }
  if (e.target.closest('[data-trend-retry]')) { t.channels = null; loadTrends(); return true; }
  if (e.target.closest('[data-trends-open]')) localStorage.setItem('pfYtAccount', String(t.channel)); // Platforms opens on this channel
  return false;
}
export function trendsPick(e) {
  const what = e.target.dataset.trend;
  if (!what) return false;
  if (what === 'channel') {
    t.channel = Number(e.target.value);
    localStorage.setItem(CHANNEL, String(t.channel));
  } else setRegion(t.channel, e.target.value);
  loadTrends().then(() => box()?.querySelector(`[data-trend="${what}"]`)?.focus());
  return true;
}
