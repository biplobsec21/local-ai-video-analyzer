/* Home: one card per tool, from tools/registry.js. */
import { TOOLS, toolPath } from '../tools/registry.js';
import { icon } from '../shared/icons.js';
import { esc } from '../shared/html.js';

document.getElementById('tool-cards').innerHTML = TOOLS.map((t) => `
  <a class="tool-card${t.soon ? ' soon' : ''}" href="${toolPath(t)}">
    <span class="tile">${icon(t.icon)}</span>
    <div class="tool-card-body">
      <h2>${esc(t.name)}${t.soon ? ' <span class="chip">Coming soon</span>' : ''}</h2>
      <p>${esc(t.description)}</p>
    </div>
    <span class="tool-card-go">Open ${icon('arrow')}</span>
  </a>`).join('');
