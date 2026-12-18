/*
 * The sidebar shared by every page, built from tools/registry.js.
 * Settings sits at the bottom, above Collapse: it is not a tool, so it isn't in the registry or on the home page.
 * A page opts in with <body class="with-rail" data-tool="<id>"> and an empty <nav id="rail" class="rail">.
 */
import { TOOLS, toolPath } from '../tools/registry.js';
import { icon } from './icons.js';
import { esc } from './html.js';

const current = document.body.dataset.tool || '';

function link({ href, name, iconName, active }) {
  return `<a class="rail-item" href="${href}" data-tip="${esc(name)}" aria-label="${esc(name)}" ${active ? 'aria-current="page"' : ''}>
    ${icon(iconName)}<span class="rail-text">${esc(name)}</span>
  </a>`;
}

function render() {
  const rail = document.getElementById('rail');
  if (!rail) return;
  rail.innerHTML = `
    ${link({ href: '/', name: 'Home', iconName: 'home', active: current === 'home' })}
    <p class="rail-label">Tools</p>
    ${TOOLS.map((t) => link({ href: toolPath(t), name: t.name, iconName: t.icon, active: t.id === current })).join('')}
    <div class="rail-foot">${link({ href: '/settings', name: 'Settings', iconName: 'settings', active: current === 'settings' })}</div>
    <button class="rail-item rail-toggle" type="button" data-tip="Expand sidebar (⌘\\)">
      ${icon('panel')}<span class="rail-text">Collapse</span>
    </button>`;
  rail.querySelector('.rail-toggle').addEventListener('click', toggle);
  sync();
}

function sync() {
  const collapsed = document.documentElement.classList.contains('rail-collapsed');
  const btn = document.querySelector('#rail .rail-toggle');
  if (!btn) return;
  btn.setAttribute('aria-expanded', String(!collapsed));
  btn.setAttribute('aria-label', collapsed ? 'Expand sidebar' : 'Collapse sidebar');
}

function toggle() {
  const collapsed = document.documentElement.classList.toggle('rail-collapsed');
  localStorage.setItem('railCollapsed', collapsed ? '1' : '0');
  sync();
}

document.addEventListener('keydown', (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key === '\\') { e.preventDefault(); toggle(); }
});

render();
