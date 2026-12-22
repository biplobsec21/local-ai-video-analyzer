/* The folders as a tree that opens and closes: in the list at the side, and inside a folder among its videos. */
import { esc } from '../../shared/html.js';
import { icon, svg } from '../platforms/util.js';

const KEY = 'exOpen';
const open = new Set(JSON.parse(localStorage.getItem(KEY) || '[]')); // folders that are open
const keep = () => localStorage.setItem(KEY, JSON.stringify([...open]));
export const isOpen = (path) => open.has(path);
export function setOpen(paths, on) {
  for (const p of paths) if (on) open.add(p); else open.delete(p);
  keep();
}

const above = (path) => path.slice(0, path.lastIndexOf('/'));
const within = (path, folder) => path.startsWith(`${folder}/`);
/* A place such as the home folder, Downloads or a whole drive: never shown as one folder. */
const wide = (path) => path.split('/').length < (path.startsWith('/Volumes/') ? 4 : 5);

/* The app's folders ({path, parent, name, …}) in the order of the tree, each with its depth and kids (paths). Folders
   that lie side by side in one that isn't listed itself get that one above them (group: only some of it is listed). */
export function tree(folders) {
  const by = new Map(folders.map((f) => [f.path, { ...f, kids: [] }]));
  const tops = new Map();
  for (const f of folders) if (!f.parent) tops.set(above(f.path), [...(tops.get(above(f.path)) || []), f.path]);
  const groups = [...tops].filter(([p, inside]) => inside.length > 1 && !by.has(p) && !wide(p)).map(([p]) => p);
  for (const p of groups) {
    if (groups.some((q) => within(q, p)) || folders.some((f) => within(p, f.path))) continue; // only the nearest one
    const inside = tops.get(p);
    by.set(p, { path: p, parent: null, name: p.split('/').pop(), root: false, group: true, away: inside.every((x) => by.get(x).away), kids: [] });
    for (const x of inside) by.get(x).parent = p;
  }
  for (const f of by.values()) if (f.parent) by.get(f.parent)?.kids.push(f.path);
  const order = (a, b) => by.get(a).name.localeCompare(by.get(b).name, undefined, { numeric: true });
  const list = [];
  const walk = (path, depth) => {
    const f = by.get(path);
    f.kids.sort(order);
    list.push(Object.assign(f, { depth }));
    for (const k of f.kids) walk(k, depth + 1);
  };
  [...by.values()].filter((f) => !f.parent).map((f) => f.path).sort(order).forEach((p) => walk(p, 0));
  return { list, by };
}
/* The folders above this one, nearest first. */
export function parents(t, path) {
  const out = [];
  for (let p = t.by.get(path)?.parent; p; p = t.by.get(p)?.parent) out.push(p);
  return out;
}

const chevron = svg('<path d="M9 6l6 6-6 6"/>');
/* The button at the right end of a folder that has folders in it. */
export const foldButton = (f) => `<button type="button" class="fold" data-fold="${esc(f.path)}" data-k="fold-${esc(f.path)}" aria-expanded="${isOpen(f.path)}"
  aria-label="${isOpen(f.path) ? 'Close' : 'Open'} ${esc(f.name)}" title="${isOpen(f.path) ? 'Close' : `Open: ${f.kids.length} folders inside`}">${chevron}</button>`;

/* A folder's videos: the folders in it first, each one opening in place, then the videos that lie in it directly.
   Returns { html, order } (order: every checksum in it, in the order shown, also those in closed folders). */
export function nested(t, path, items, { row, uploaded, max, all }) {
  const node = t.by.get(path);
  const order = [];
  let html = '';
  for (const k of node.kids) {
    const inside = items.filter((it) => it.files.some((x) => x.folder === k || within(x.folder, k)));
    if (!inside.length) continue;
    const f = t.by.get(k);
    const shown = all || isOpen(k);
    const deep = nested(t, k, inside, { row, uploaded, max, all });
    order.push(...deep.order);
    const on = inside.filter(uploaded).length;
    html += `<section class="fgroup ${shown ? 'open' : ''}"><button type="button" class="fhead" data-fold="${esc(k)}" data-k="fh-${esc(k)}" aria-expanded="${shown}" ${all ? 'disabled' : ''}>
        ${icon('folder')}<b>${esc(f.name)}</b><small>${inside.length} video${inside.length === 1 ? '' : 's'}${on ? ` · ${on === inside.length ? 'all' : on} uploaded` : ''}</small>
        <span class="fo-bar" aria-hidden="true"><i style="width:${(on / inside.length) * 100}%"></i></span>${chevron}</button>
      ${shown ? `<div class="fbody">${deep.html}</div>` : ''}</section>`;
  }
  const own = items.filter((it) => it.files.some((x) => x.folder === path));
  order.push(...own.map((it) => it.checksum));
  if (own.length) html += `<ul class="xlist">${own.slice(0, max).map(row).join('')}</ul>`;
  if (own.length > max) html += `<div class="more"><button class="btn" type="button" data-more>Show more of ${own.length - max}</button></div>`;
  return { html, order: [...new Set(order)] };
}
