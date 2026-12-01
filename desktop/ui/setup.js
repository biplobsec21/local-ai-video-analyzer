/* First-run checks, one-click setup, then hand over to the engine's UI. */
const { invoke } = window.__TAURI__.core;
const { listen } = window.__TAURI__.event;
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

let status = null;
let busy = false;

function show(id) {
  for (const s of ['starting', 'setup', 'failed']) $(`#${s}`).classList.toggle('hidden', s !== id);
}

function msg(text, kind = '') {
  const m = $('#msg');
  m.textContent = text;
  m.className = `msg ${kind}`;
  m.classList.toggle('hidden', !text);
}

function logLine(line) {
  const log = $('#log');
  log.classList.remove('hidden');
  log.textContent += `${line}\n`;
  log.scrollTop = log.scrollHeight;
}

const gb = (n) => (n / 1e9 >= 1 ? `${(n / 1e9).toFixed(2)} GB` : `${Math.round(n / 1e6)} MB`);

function renderChecks() {
  $('#checks').innerHTML = status.checks.map((c) => `
    <li data-id="${c.id}">
      <span class="dot ${c.ok ? 'ok' : c.required ? 'miss' : 'opt'}"></span>
      <div class="grow">
        <div class="name">${esc(c.label)}</div>
        <div class="detail">${esc(c.detail)}</div>
        <div class="bar hidden"><i></i></div>
      </div>
      ${c.ok ? '' : `<span class="tag">${c.required ? 'needed' : 'optional'}</span>`}
    </li>`).join('');
  $('#skip').textContent = status.ready ? 'Skip for now' : 'Open the app anyway';
  $('#no-brew').classList.toggle('hidden', status.brew || !missingTools().length);
}

const isOk = (id) => status.checks.find((c) => c.id === id)?.ok;
function missingTools() {
  return ['ffmpeg', 'ollama', 'whisper', 'exiftool'].filter((id) => !isOk(id));
}

async function check() {
  status = await invoke('check_setup');
  renderChecks();
  return status;
}

async function startEngine() {
  show('starting');
  $('#starting-text').textContent = 'Starting Footage Analyzer…';
  try {
    const url = await invoke('start_engine');
    location.replace(url);
  } catch (e) {
    $('#fail-text').textContent = String(e);
    show('failed');
  }
}

async function setUp() {
  if (busy) return;
  busy = true;
  $('#go').disabled = true;
  $('#recheck').disabled = true;
  msg('');
  try {
    if (missingTools().length) {
      if (!status.brew) throw new Error('Homebrew is not installed. Install it from https://brew.sh, then click “Check again”.');
      msg('Installing tools with Homebrew (a few minutes)…');
      await invoke('install_tools');
      await check();
    }
    msg('Starting Ollama…');
    await invoke('start_ollama');
    await check();
    if (!isOk('vision')) {
      msg(`Downloading the vision model ${status.settings.vision_model}…`);
      await invoke('pull_model');
    }
    const speech = $('#opt-speech').checked;
    const bangla = $('#opt-bangla').checked;
    if ((speech && (!isOk('turbo') || !isOk('vad'))) || (bangla && !isOk('large'))) {
      msg('Downloading the speech models…');
      await invoke('download_models', { includeLarge: bangla });
    }
    await check();
    if (status.ready) {
      msg('All set!', 'ok');
      await startEngine();
    } else {
      msg('Some needed items are still missing. Check the list above and the log below.', 'err');
    }
  } catch (e) {
    msg(String(e.message || e), 'err');
    await check().catch(() => {});
  } finally {
    busy = false;
    $('#go').disabled = false;
    $('#recheck').disabled = false;
  }
}

listen('setup-log', (e) => logLine(e.payload));
listen('setup-progress', (e) => {
  const { id, label, done, total } = e.payload;
  const row = document.querySelector(`li[data-id="${id}"]`);
  if (!row) return;
  const bar = row.querySelector('.bar');
  bar.classList.remove('hidden');
  bar.firstElementChild.style.width = total ? `${(100 * done) / total}%` : '0';
  row.querySelector('.detail').textContent = `Downloading ${label}: ${gb(done)}${total ? ` of ${gb(total)}` : ''}`;
});

$('#go').addEventListener('click', setUp);
$('#recheck').addEventListener('click', async () => {
  msg('');
  await check();
  if (status.ready) startEngine();
});
$('#skip').addEventListener('click', startEngine);
$('#retry').addEventListener('click', boot);
$('#show-log').addEventListener('click', () => invoke('open_location', { what: 'log' }));
for (const b of ['#settings', '#fail-settings']) $(b).addEventListener('click', () => invoke('show_settings'));

async function boot() {
  show('starting');
  $('#starting-text').textContent = 'Checking your setup…';
  try {
    await check();
  } catch (e) {
    $('#fail-text').textContent = String(e);
    show('failed');
    return;
  }
  const allOk = status.checks.every((c) => c.ok);
  if (status.ready && (!status.first_run || allOk)) {
    startEngine();
  } else if (status.first_run && status.ready) {
    show('setup'); // first launch: offer the optional speech models too
  } else if (status.checks.every((c) => c.ok || !c.required || c.id === 'ollama-running' || c.id === 'vision')) {
    // Only Ollama isn't running (its model list is unknown until it is): try starting it first.
    try {
      await invoke('start_ollama');
      await check();
    } catch { /* show the checklist */ }
    if (status.ready) startEngine();
    else show('setup');
  } else {
    show('setup');
  }
}

boot();
