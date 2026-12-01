const { invoke } = window.__TAURI__.core;
const $ = (s) => document.querySelector(s);
const PRESETS = [...$('#vision_model').options].map((o) => o.value).filter((v) => v !== '__custom');

function msg(text, kind = '') {
  const m = $('#msg');
  m.textContent = text;
  m.className = `msg ${kind}`;
  m.classList.toggle('hidden', !text);
}

function fill(s) {
  const preset = PRESETS.includes(s.vision_model);
  $('#vision_model').value = preset ? s.vision_model : '__custom';
  $('#custom_model').value = preset ? '' : s.vision_model;
  $('#custom_model').classList.toggle('hidden', preset);
  $('#frame_count').value = s.frame_count;
  $('#ollama_url').value = s.ollama_url;
  $('#transcribe').checked = s.transcribe;
  $('#whisper_model_dir').value = s.whisper_model_dir;
  $('#library_dir').value = s.library_dir;
  $('#keep_awake').checked = s.keep_awake;
}

function read() {
  const sel = $('#vision_model').value;
  return {
    vision_model: (sel === '__custom' ? $('#custom_model').value : sel).trim(),
    frame_count: Math.min(12, Math.max(2, Number($('#frame_count').value) || 6)),
    ollama_url: $('#ollama_url').value.trim() || 'http://127.0.0.1:11434',
    transcribe: $('#transcribe').checked,
    whisper_model_dir: $('#whisper_model_dir').value.trim(),
    library_dir: $('#library_dir').value.trim(),
    keep_awake: $('#keep_awake').checked,
  };
}

async function pickFolder(field) {
  const opts = { directory: true, multiple: false, defaultPath: $(`#${field}`).value || undefined };
  const dialog = window.__TAURI__.dialog;
  const picked = dialog ? await dialog.open(opts) : await invoke('plugin:dialog|open', { options: opts });
  if (picked) $(`#${field}`).value = picked;
}

$('#vision_model').addEventListener('change', (e) => {
  $('#custom_model').classList.toggle('hidden', e.target.value !== '__custom');
  if (e.target.value === '__custom') $('#custom_model').focus();
});
document.querySelectorAll('[data-pick]').forEach((b) => b.addEventListener('click', () => pickFolder(b.dataset.pick)));
$('#defaults').addEventListener('click', async () => fill(await invoke('default_settings')));
// window.close() doesn't close a native window in Tauri; ask the window itself.
const closeWindow = () => window.__TAURI__.window.getCurrentWindow().close();
$('#cancel').addEventListener('click', closeWindow);
$('#save').addEventListener('click', async () => {
  const settings = read();
  if (!settings.vision_model) return msg('Enter a model name.', 'err');
  $('#save').disabled = true;
  msg('Saving…');
  try {
    await invoke('save_settings', { settings });
    await closeWindow();
  } catch (e) {
    msg(String(e), 'err');
  } finally {
    $('#save').disabled = false;
  }
});

invoke('get_settings').then(fill).catch((e) => msg(String(e), 'err'));
