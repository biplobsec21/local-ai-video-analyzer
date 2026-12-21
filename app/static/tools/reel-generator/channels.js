/* Where each reel is: the channels it was uploaded to (Platforms knows), as tags on its card and as a filter above the
   list. */
import { esc } from './common.js';
import { glyph } from '../platforms/util.js';

const SITE = { youtube: 'YouTube', facebook: 'Facebook', instagram: 'Instagram', tiktok: 'TikTok' };
const STATE = { // what it says, its colour
  public: ['Public', 'ok'], unlisted: ['Unlisted', ''], private: ['Private', ''], scheduled: ['Scheduled', 'info'], processing: ['Processing', 'info'],
  draft: ['Draft', ''], queued: ['Waiting to upload', 'info'], uploading: ['Uploading', 'info'], failed: ['Upload failed', 'bad'], rejected: ['Rejected', 'bad'],
};
const BAD = new Set(['failed', 'rejected']);
const BEST = ['public', 'scheduled', 'uploading', 'queued', 'processing', 'unlisted', 'private', 'draft', 'rejected', 'failed']; // which one a tag tells
const EVERY = 30000; // ms between two looks

const known = { list: [], at: 0, reels: new Map() }; // channels, and reel id -> its uploads
const picked = { id: null, side: 'on' }; // a channel's id, 'none' (on no channel) or null; and whether to show what is on it

const stateOf = (u) => (u.status !== 'done' ? u.status : u.state || (u.publish_at * 1000 > Date.now() ? 'scheduled' : u.privacy) || 'private');

export async function load() {
  if (Date.now() - known.at < EVERY) return;
  known.at = Date.now();
  try {
    const r = await fetch('/api/platforms/map');
    if (!r.ok) return;
    const m = await r.json();
    known.reels = new Map(m.reels.filter((x) => x.uploads.length).map((x) => [x.project_id, x.uploads.map((u) => ({ ...u, state: stateOf(u) }))]));
    const list = new Map(m.channels.map((c) => [c.id, { id: c.id, name: c.title || c.handle || SITE[c.platform], platform: c.platform, picture: c.thumbnail, connected: c.status === 'connected' }]));
    for (const u of [...known.reels.values()].flat()) { // Instagram accounts aren't in the map's own list
      if (!list.has(u.account_id)) list.set(u.account_id, { id: u.account_id, name: u.account || SITE[u.platform], platform: u.platform, connected: true });
    }
    const sites = Object.keys(SITE);
    known.list = [...list.values()].sort((a, b) => sites.indexOf(a.platform) - sites.indexOf(b.platform) || a.name.localeCompare(b.name));
    if (Number(picked.id) && !list.has(picked.id)) picked.id = null;
    if ([...known.reels.values()].flat().some((u) => ['queued', 'uploading'].includes(u.state))) known.at -= EVERY - 5000; // soon again
  } catch { /* Platforms isn't there: no tags */ }
}

/* A reel's uploads, one for each channel: the best one when it is there more than once, with the others as `more`. */
export function placesOf(id) {
  const by = new Map();
  const rank = (u) => (BEST.indexOf(u.state) + 1) || BEST.length;
  for (const u of [...(known.reels.get(id) || [])].sort((a, b) => rank(a) - rank(b) || b.at - a.at)) {
    const had = by.get(u.account_id);
    if (!had) by.set(u.account_id, { ...u, more: [] });
    else if (!BAD.has(u.state)) had.more.push(u); // a try that failed isn't there
  }
  const order = known.list.map((c) => c.id);
  return [...by.values()].sort((a, b) => order.indexOf(a.account_id) - order.indexOf(b.account_id));
}
const isOn = (id, channel) => placesOf(id).some((u) => !BAD.has(u.state) && (!channel || u.account_id === channel));

const chan = (id) => known.list.find((c) => c.id === id);
const face = (c) => `<span class="lb-face" data-site="${c.platform}"><b aria-hidden="true">${esc([...c.name][0] || '')}</b>${c.picture ? `<img src="${esc(c.picture)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : ''}${glyph(c.platform)}</span>`;

/* ---------- the tags on a card ---------- */
const day = (at) => new Date(at * 1000).toLocaleDateString([], { day: 'numeric', month: 'short' });
export function tagsHTML(p, sayNone) {
  const places = placesOf(p.id);
  if (!places.length) return sayNone && known.at ? '<span class="lb-nowhere">Not uploaded yet</span>' : '';
  return places.map((u) => {
    const c = chan(u.account_id);
    const [name, tone] = STATE[u.state] || [u.state, ''];
    const when = u.state === 'scheduled' && u.publish_at ? ` ${day(u.publish_at)}` : '';
    const views = u.state === 'public' && u.views != null ? `, ${Number(u.views).toLocaleString()} view${u.views === 1 ? '' : 's'}` : '';
    const at = u.state === 'scheduled' && u.publish_at ? `, goes public ${new Date(u.publish_at * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}` : '';
    const inside = `${face(c)}<span class="lb-chan">${esc(c.name)}</span><span class="lb-state ${tone}">${name}${when}</span>${u.more.length ? `<span class="lb-times">×${u.more.length + 1}</span>` : ''}`;
    const title = esc(`${c.name} on ${SITE[c.platform]}: ${name.toLowerCase()}${at}${views}${u.error ? `. ${u.error}` : ''}${u.title ? `\n“${u.title}”` : ''}${u.more.length ? `\nIt is on this channel ${u.more.length + 1} times; also: ${u.more.map((x) => (STATE[x.state]?.[0] || x.state).toLowerCase()).join(', ')}` : ''}`);
    return u.url && !BAD.has(u.state) ? `<a class="lb-tag" href="${esc(u.url)}" target="_blank" rel="noopener" title="${title}">${inside}</a>`
      : `<a class="lb-tag" href="/platforms?site=${c.platform === 'youtube' ? 'youtube' : 'facebook'}" title="${title}">${inside}</a>`;
  }).join('');
}

/* ---------- the filter above the list ---------- */
export const isPicked = () => picked.id !== null;
/* The channel whose missing reels are looked at: Upload goes to it. */
export const wanted = () => (Number(picked.id) && picked.side === 'off' ? chan(picked.id) : null);
export function pick(id, projects = []) {
  picked.id = !id || id === 'all' ? null : id === 'none' ? id : Number(id);
  picked.side = Number(picked.id) && projects.length && !projects.some((p) => isOn(p.id, picked.id)) ? 'off' : 'on';
}
export const setSide = (side) => { picked.side = side; };
export function fits(id) {
  if (picked.id === null) return true;
  if (picked.id === 'none') return !isOn(id);
  return isOn(id, picked.id) === (picked.side === 'on');
}
export const noneText = () => (picked.id === 'none' ? 'Every reel is on a channel' : picked.side === 'on' ? `No reel here is on ${esc(chan(picked.id).name)} yet` : `Every reel here is on ${esc(chan(picked.id).name)}`);

export function stripHTML(projects) {
  if (!projects.length || !known.list.length) return '';
  const all = projects.length;
  const on = (c) => projects.filter((p) => isOn(p.id, c)).length;
  const tile = (id, pic, name, line, share) => `<button type="button" class="lb-tile ${pic ? '' : 'plain'}" data-channel="${id}" aria-pressed="${id === 'all' ? picked.id === null : picked.id === id}">
    ${pic}<span class="lb-name">${esc(name)}</span><small>${line}</small>${share == null ? '' : `<span class="lb-bar" aria-hidden="true"><span style="width:${share ? Math.max(3, (share / all) * 100) : 0}%"></span></span>`}</button>`;
  const shown = known.list.map((c) => ({ c, n: on(c.id) })).filter((x) => x.c.connected || x.n).sort((a, b) => b.n - a.n); // the ones in use first
  const somewhere = on(0);
  return tile('all', '', 'All reels', `${somewhere} of ${all} uploaded`, somewhere)
    + tile('none', '', 'Not uploaded yet', `${all - somewhere} reel${all - somewhere === 1 ? '' : 's'}`, null)
    + shown.map(({ c, n }) => tile(c.id, face(c), c.name, n ? `${n} reel${n === 1 ? '' : 's'} on ${SITE[c.platform]}` : 'No reels yet', n)).join('');
}
export function sideHTML(projects) {
  if (!Number(picked.id)) return '';
  const n = projects.filter((p) => isOn(p.id, picked.id)).length;
  const b = (side, text, count) => `<button type="button" data-side="${side}" aria-pressed="${picked.side === side}">${text} <small>${count}</small></button>`;
  const many = picked.side === 'off' && n < projects.length ? `<a class="lb-many" href="/exported-items?channel=${picked.id}">Upload several at once in Exported Items</a>` : '';
  return `<div class="lb-switch">${b('on', 'On it', n)}${b('off', 'Not on it yet', projects.length - n)}</div>${many}`;
}
