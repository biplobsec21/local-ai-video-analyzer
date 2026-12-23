/* YouTube SEO for one reel: a panel from the right (80% wide). The local AI plans from the transcript, your note on what
   the video is about and the text shown in the reel's own video (topic, intent, audience, vibe, search phrases, questions), looks up what people search on YouTube and Google, then writes titles,
   a description, tags and hashtags. Each part can be written again, with an instruction; everything can be edited
   by hand and is saved with the reel. */
import { $, api, esc, send, toast } from './common.js';
import { openThumbEditor } from '/static/shared/thumb-editor.js';

const dlg = $('#seo');
const RESEARCH_KEY = 'rgSeoResearch';
const INTENT = { learn: 'Learn', how_to: 'How-to', inspiration: 'Inspiration', reminder: 'Reminder', story: 'Story', news: 'News', entertainment: 'Entertainment' };
const STEPS = ['Reading the transcript and the text on screen…', 'Planning, then checking the plan…', 'Looking up what people search on YouTube and Google…',
  'Writing titles, description and tags…', 'Checking it against the rules…', 'Reviewing each sentence against what is said…'];
const KEY_WEIGHT = 10; // seo.KEY_WEIGHT on the server: a failed check this heavy makes the result weak
const svg = (d) => `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
const I = {
  x: svg('<path d="M6 6l12 12M18 6L6 18"/>'),
  spark: svg('<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5L18 18M6 18l2.5-2.5M15.5 8.5L18 6"/>'),
  copy: svg('<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 00-2-2H6a2 2 0 00-2 2v8a2 2 0 002 2h2"/>'),
  check: svg('<path d="M5 12.5l4.5 4.5L19 7.5"/>'),
  alert: svg('<path d="M12 8v5M12 16.5v.5"/><circle cx="12" cy="12" r="9"/>'),
  redo: svg('<path d="M20 11a8 8 0 10-2.3 5.7M20 4v7h-7"/>'),
  up: svg('<path d="M12 19V5m0 0l-6 6m6-6l6 6"/>'),
  img: svg('<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="9" cy="10" r="1.8"/><path d="M21 16l-5-5-8 8"/>'),
};

const st = {
  id: null, name: '', exportPath: null, seo: null, hasText: false, languages: {}, language: 'auto',
  busy: null, step: 0, stepTimer: 0, saveTimer: 0, research: localStorage.getItem(RESEARCH_KEY) !== '0',
  pending: null, pollTimer: 0, // being written in the background ("Write SEO for all reels" on the list)
  about: '', aboutTimer: 0, aboutBusy: false, aboutOptions: [], onScreen: [], // your note on what the video is about; the text read in its own video
  thumb: null, // the reel's thumbnail {url, width, height}
};

export async function openSeo({ id, name, exportPath }) {
  await flushAbout(); // a note typed just before the panel was closed, for the reel it was typed in
  Object.assign(st, { id, name, exportPath, seo: null, busy: 'load', pending: null, about: '', aboutOptions: [], onScreen: [] });
  render();
  dlg.showModal();
  document.documentElement.classList.add('drawer-open');
  try {
    const r = await api(`/projects/${id}/seo`);
    if (st.id !== id) return;
    Object.assign(st, { seo: r.seo, hasText: r.has_text, languages: r.languages, busy: null, pending: r.pending, thumb: r.thumbnail, about: r.about || '', onScreen: r.on_screen || [] });
    if (r.seo?.language) st.language = r.seo.language;
  } catch (e) {
    st.busy = null;
    toast(e.message, { bad: true });
  }
  render();
  watchPending();
}

/* While the SEO is being written in the background, look every 3 s and show it when it's there. */
function watchPending() {
  clearTimeout(st.pollTimer);
  if (!st.pending || !dlg.open) return;
  st.pollTimer = setTimeout(async () => {
    const id = st.id;
    try {
      const r = await api(`/projects/${id}/seo`);
      if (st.id !== id || !dlg.open) return;
      st.pending = r.pending;
      st.hasText = r.has_text;
      if (!r.pending) {
        const fresh = r.seo && r.seo.updated_at !== st.seo?.updated_at; // not when the queue was stopped
        if (fresh && !st.busy && !st.saveTimer) {
          st.seo = r.seo;
          st.onScreen = r.on_screen || [];
          if (r.seo.language) st.language = r.seo.language;
        }
        if (fresh) toast('SEO written in the background');
      }
      rerenderKeepScroll();
    } catch { /* try again next time */ }
    watchPending();
  }, 3000);
}

function pendingHtml() {
  const p = st.pending;
  return `<div class="seo-busy"><span class="spin big"></span><p>Being written in the background…</p>
    <small class="muted">${esc(p.note || (p.status === 'running' ? 'Writing it now' : 'In line with the other reels'))}. It shows here when it's done.</small></div>`;
}

/* ---------- writing ---------- */
async function generate(part) {
  if (st.busy) return;
  const instruction = part === 'all' ? '' : ($(`[data-ask="${part}"]`)?.value || '').trim();
  await flush();
  if (!await flushAbout()) return; // the plan is made with the note
  st.busy = part;
  st.step = part === 'all' ? 0 : 3;
  clearInterval(st.stepTimer);
  st.stepTimer = setInterval(() => {
    const last = part === 'all' ? STEPS.length - 1 : 3;
    if (st.step < last) { st.step += 1; renderBusy(); }
  }, part === 'all' ? 4500 : 6000);
  render();
  const id = st.id;
  try {
    const r = await send(`/projects/${id}/seo`, 'POST', { part, instruction, language: st.language, research: st.research });
    if (st.id !== id) return;
    st.seo = r.seo;
    st.onScreen = r.on_screen || [];
    toast(part === 'all' ? 'SEO written' : `New ${part === 'tags' ? 'tags and hashtags' : part === 'title' ? 'titles' : 'description'} written`);
  } catch (e) {
    toast(e.message, { bad: true });
  } finally {
    clearInterval(st.stepTimer);
    st.busy = null;
    render();
  }
}

/* ---------- edits by hand: saved a moment after the last change ---------- */
function readFields() {
  const s = st.seo;
  if (!s) return;
  const t = $('#seo-title');
  const d = $('#seo-desc');
  if (t) s.title = t.value;
  if (d) s.description = d.value;
}

function saveLater() {
  clearTimeout(st.saveTimer);
  const el = $('#seo-saved');
  if (el) el.textContent = 'Unsaved changes';
  st.saveTimer = setTimeout(flush, 700);
}

async function flush() {
  if (!st.saveTimer || !st.seo) return;
  clearTimeout(st.saveTimer);
  st.saveTimer = 0;
  readFields();
  const s = st.seo;
  try {
    const r = await send(`/projects/${st.id}/seo`, 'PUT', { title: s.title || '', description: s.description || '', tags: s.tags || [], hashtags: s.hashtags || [] });
    // keep what is being typed; take the checks and cleaned lists
    const swapped = JSON.stringify(r.seo.descriptions || []) !== JSON.stringify(s.descriptions || []);
    st.seo = { ...r.seo, title: s.title, description: s.description };
    if (swapped) rerenderKeepScroll(); // an earlier description was picked: the list changed
    else renderChecks();
    const el = $('#seo-saved');
    if (el) el.textContent = 'Saved';
  } catch (e) {
    toast(`Could not save: ${e.message}`, { bad: true });
  }
}

/* The note is saved on its own: it belongs to the reel, with or without SEO. False when it could not be saved. */
function aboutLater() {
  clearTimeout(st.aboutTimer);
  const el = $('#seo-saved');
  if (el) el.textContent = 'Unsaved changes';
  st.aboutTimer = setTimeout(flushAbout, 700);
}

/* Drafts the note from what is said; the best draft goes in the box and is saved like a typed note. */
async function draftAbout() {
  if (st.aboutBusy) return;
  if (st.about.trim() && !confirm('Replace your note with a new draft?')) return;
  st.aboutBusy = true;
  rerenderKeepScroll();
  const id = st.id;
  try {
    const r = await send(`/projects/${id}/seo/about/draft`, 'POST', {});
    if (st.id !== id) return;
    st.about = r.about;
    st.aboutOptions = r.options || [];
    aboutLater();
    toast(r.ranked ? 'Note written: the draft closest to what is said' : 'Note written');
  } catch (e) {
    toast(e.message, { bad: true });
  } finally {
    if (st.id === id) {
      st.aboutBusy = false;
      rerenderKeepScroll();
    }
  }
}

async function flushAbout() {
  if (!st.aboutTimer) return true;
  clearTimeout(st.aboutTimer);
  st.aboutTimer = 0;
  const id = st.id;
  try {
    const r = await send(`/projects/${id}/seo/about`, 'PUT', { about: st.about });
    if (st.id !== id) return false;
    if (st.seo && r.seo && !st.saveTimer) { // the checks are judged against the note too
      Object.assign(st.seo, { checks: r.seo.checks, score: r.seo.score });
      renderChecks();
    }
    const el = $('#seo-saved');
    if (el) el.textContent = 'Saved';
    return true;
  } catch (e) {
    toast(`Could not save the note: ${e.message}`, { bad: true });
    return false;
  }
}

/* ---------- drawing ---------- */
const tagLen = (tags) => tags.reduce((n, t) => n + t.length + (t.includes(' ') ? 2 : 0), 0) + Math.max(0, tags.length - 1);

function render() {
  dlg.innerHTML = `<div class="seo">
    <header class="seo-head">
      <div class="grow">
        <h2 id="seo-title-h">YouTube SEO</h2>
        <p class="muted">${esc(st.name)} · written from what is said in the reel</p>
      </div>
      <span id="seo-saved" class="muted small" aria-live="polite"></span>
      <button class="icon-btn" type="button" data-seo="close" title="Close (Esc)" aria-label="Close">${I.x}</button>
    </header>
    <div class="seo-body">${st.busy === 'load' ? '<div class="seo-loading"><span class="spin"></span></div>' : bodyHtml()}</div>
  </div>`;
}

function bodyHtml() {
  if (st.pending && !st.seo && !st.busy) return pendingHtml();
  if (!st.hasText) {
    return `<div class="seo-empty">${I.alert}<h3>No transcript yet</h3>
      <p class="muted">SEO is written from what is said in the reel. Wait until the narration is transcribed, or check that it has speech.</p></div>`;
  }
  return `<aside class="seo-side">${thumbHtml()}${aboutHtml()}${controlsHtml()}${st.seo ? planHtml(st.seo.strategy) + searchesHtml(st.seo.research) : ''}</aside>
    <section class="seo-main">${st.busy === 'all' ? busyHtml() : st.seo ? resultHtml(st.seo) : introHtml()}</section>`;
}

function thumbHtml() {
  const t = st.thumb;
  return `<div class="seo-card seo-thumb">
    <h3>Thumbnail</h3>
    ${t ? `<button type="button" class="seo-thumb-img ${t.width > t.height ? 'wide' : 'tall'}" data-seo="thumb" title="Edit the thumbnail"><img src="${esc(t.url)}" alt="The reel's thumbnail"></button>`
    : '<p class="muted small">Build one from a frame of the reel or your own picture, with big text. It is sent with the YouTube upload.</p>'}
    <button type="button" class="btn small block" data-seo="thumb">${I.img}${t ? 'Edit thumbnail' : 'Make thumbnail'}</button>
    ${t?.covers?.length ? `<div class="seo-covers">${t.covers.map((c) => `<a class="seo-cover" href="${esc(c.download_url)}" download title="Download the ${esc(c.name)} cover (${c.width} × ${c.height})">
      <img src="${esc(c.url)}" alt="${esc(c.name)} cover" class="${c.width > c.height ? 'wide' : c.width * 1.5 > c.height ? 'four' : 'tall'}"><span>${esc(c.name)}</span></a>`).join('')}</div>
    <p class="muted small">Covers to set when posting there: words in the middle, where the feed and grid crops keep them. Click one to download it.</p>` : ''}
  </div>`;
}

function aboutHtml() {
  const n = st.onScreen.length;
  return `<div class="seo-card">
    <h3><label for="seo-about">What is this video about?</label> <small class="muted">optional</small></h3>
    <textarea id="seo-about" class="seo-input seo-about" rows="3" maxlength="400" placeholder="For example: the meaning of 5 Arabic words from Surah Al-Fatihah we say in every salah">${esc(st.about)}</textarea>
    <div class="seo-about-row">
      <button type="button" class="btn small" data-seo="about-draft" ${st.aboutBusy || !st.hasText ? 'disabled' : ''}
        title="${st.hasText ? 'Drafts it from what is said, the names and the text on screen' : 'Needs the transcript first'}">${st.aboutBusy ? '<span class="spin"></span>Writing…' : `${I.spark}${st.about ? 'Write it again' : 'Write it for me'}`}</button>
      ${st.aboutOptions.length > 1 ? `<select class="seo-about-pick" aria-label="Other drafts">${st.aboutOptions.map((x, i) => `<option value="${i}" ${x === st.about ? 'selected' : ''}>Draft ${i + 1}${i === 0 ? ' (closest to what is said)' : ''}</option>`).join('')}</select>` : ''}
    </div>
    <p class="muted small">Say it when the narration doesn't name its subject. It is used the next time the SEO is written.</p>
    ${n ? `<details class="seo-earlier"><summary>Text read on screen (${n}) <small class="muted">used too</small></summary>
      <ul class="seo-screen">${st.onScreen.map((x) => `<li dir="auto">${esc(x.text)}</li>`).join('')}</ul></details>` : ''}
  </div>`;
}

function controlsHtml() {
  const langs = Object.entries(st.languages);
  return `<div class="seo-card seo-controls">
    <label class="field"><span>Write in</span>
      <select id="seo-lang">
        <option value="auto" ${st.language === 'auto' ? 'selected' : ''}>The narration's language</option>
        ${langs.map(([k, v]) => `<option value="${k}" ${st.language === k ? 'selected' : ''}>${esc(v)}</option>`).join('')}
      </select></label>
    <label class="seo-check"><input type="checkbox" id="seo-research" ${st.research ? 'checked' : ''}>
      <span>Look up what people search on YouTube and Google<small class="muted">Only short search phrases are sent, never the transcript.</small></span></label>
    <button type="button" class="btn primary block" data-gen="all" ${st.busy ? 'disabled' : ''}>${I.spark}${st.seo ? 'Write everything again' : 'Write SEO'}</button>
    ${st.seo ? `<p class="muted small">Plans again from the transcript, your note and the text on screen, looks up searches again, and replaces the title, description and tags${st.seo.edited ? ', including your edits' : ''}.</p>` : ''}
  </div>`;
}

function planHtml(s) {
  if (!s) return '';
  const chips = (items) => items.map((x) => `<span class="seo-chip">${esc(x)}</span>`).join('');
  return `<div class="seo-card">
    <h3>Strategy</h3>
    <p class="seo-topic">${esc(s.topic)}</p>
    <dl class="seo-dl">
      <dt>Intent</dt><dd><span class="seo-pill">${esc(INTENT[s.intent] || s.intent)}</span></dd>
      <dt>Audience</dt><dd>${esc(s.audience)}</dd>
      <dt>Vibe</dt><dd>${esc(s.vibe)}</dd>
      <dt>Main search</dt><dd><b class="seo-kw">${esc(s.primary_keyword)}</b>${kwNote(s)}</dd>
    </dl>
    ${s.secondary_keywords?.length ? `<p class="seo-sub">Related searches</p><div class="seo-chips">${chips(s.secondary_keywords)}</div>` : ''}
    ${s.entities?.length ? `<p class="seo-sub">Named in it</p><div class="seo-chips">${chips(s.entities)}</div>` : ''}
    ${s.questions?.length ? `<p class="seo-sub">Questions it answers</p><ul class="seo-qs">${s.questions.map((q) => `<li>${esc(q)}</li>`).join('')}</ul>` : ''}
    ${s.checkpoints?.length ? `<p class="seo-sub">Checkpoints <small class="muted">each step checked before the next</small></p>
      <ol class="seo-steps">${s.checkpoints.map((c) => `<li class="${c.ok === true ? 'ok' : c.ok === false ? 'no' : 'skip'}">${c.ok === true ? I.check : c.ok === false ? I.alert : '<span class="ic">–</span>'}<span><b>${esc(c.step)}</b><small class="muted">${esc(c.note)}</small></span></li>`).join('')}</ol>` : ''}
  </div>`;
}

/* Is the main search phrase one people type? (settle_keyword on the server compares it with the suggestions) */
function kwNote(s) {
  if (s.keyword_source === 'search') return '<small class="seo-kw-note ok" title="YouTube or Google suggests this phrase">a real search</small>';
  if (s.keyword_source === 'model') {
    return `<small class="seo-kw-note" title="YouTube and Google suggest nothing for this phrase">the AI's guess${s.keyword_alt ? ` · a real one: ${esc(s.keyword_alt)}` : ''}</small>`;
  }
  return '';
}

function searchesHtml(r) {
  if (!r) return `<div class="seo-card"><h3>What people search</h3><p class="muted small">Not looked up. Turn on the search lookup above, then write again.</p></div>`;
  if (!r.ok) return `<div class="seo-card"><h3>What people search</h3><p class="muted small">YouTube and Google couldn't be reached. Is this Mac online?</p></div>`;
  if (!r.queries.length) return `<div class="seo-card"><h3>What people search</h3><p class="muted small">YouTube and Google suggest nothing for these phrases: ${esc((r.seeds || []).join(', '))}.</p></div>`;
  const tags = new Set(st.seo?.tags || []);
  return `<div class="seo-card">
    <h3>What people search <small class="muted">click to add as a tag</small></h3>
    <ul class="seo-searches">${r.queries.map((q) => `<li><button type="button" class="${tags.has(q.text) ? 'on' : ''} ${q.fit >= 0.5 ? 'fit' : ''}" data-addtag="${esc(q.text)}"
        title="${q.fit >= 0.5 ? 'Close to what is said' : 'Related search'}${tags.has(q.text) ? ' · already a tag' : ''}">
        <span>${esc(q.text)}</span>
        <em>${q.youtube ? '<i class="yt">YouTube</i>' : ''}${q.google ? '<i class="gg">Google</i>' : ''}</em></button></li>`).join('')}</ul>
  </div>`;
}

function introHtml() {
  return `<div class="seo-intro">${I.spark}
    <h3>Title, description and tags that match what is said</h3>
    <ol>
      <li><b>Plan.</b> The AI on this Mac reads the transcript: topic, why people watch, who it is for, the vibe, the phrase people search, and the questions it answers.</li>
      <li><b>Research.</b> It looks up what people really type on YouTube and Google right now.</li>
      <li><b>Write.</b> Three titles, a description that answers first (what search results and AI answers show), tags and hashtags.</li>
      <li><b>Check.</b> Every part is checked against YouTube's limits and Shorts practice. Write any part again, with your own instruction.</li>
    </ol>
    <button type="button" class="btn primary big" data-gen="all">${I.spark}Write SEO</button>
  </div>`;
}

function busyHtml() {
  return `<div class="seo-busy"><span class="spin big"></span><p id="seo-step">${esc(STEPS[st.step])}</p>
    <small class="muted">About 20-40 seconds with the AI on this Mac.</small></div>`;
}

function renderBusy() {
  const el = $('#seo-step');
  if (el) el.textContent = STEPS[st.step];
  for (const b of document.querySelectorAll('[data-busy-step]')) b.textContent = STEPS[st.step];
}

function partHead(part, title, extra = '') {
  const busy = st.busy === part;
  const label = { title: 'New titles', description: 'Rewrite', tags: 'New tags' }[part];
  return `<div class="seo-part-head"><h3>${title}</h3>${extra}
      <button type="button" class="btn small ghost" data-copy="${part}">${I.copy}Copy</button></div>
    <div class="seo-ask">
      <input type="text" data-ask="${part}" maxlength="300" placeholder="Ask for something different (optional): ${part === 'title' ? 'shorter, more emotional, a question…' : part === 'description' ? 'add a hadith reference, warmer, other chapter names…' : 'more Bangla searches…'}">
      <button type="button" class="btn small" data-gen="${part}" ${st.busy ? 'disabled' : ''}>${busy ? '<span class="spin"></span>' : I.redo}${label}</button>
    </div>
    ${busy ? `<p class="muted small seo-writing" data-busy-step>${esc(STEPS[st.step])}</p>` : ''}`;
}

function resultHtml(s) {
  const t = s.title || '';
  const tags = s.tags || [];
  const hashtags = s.hashtags || [];
  const others = (s.titles || []).filter((x) => x !== t);
  const export_ = st.exportPath
    ? `<a class="btn" href="/platforms?file=${encodeURIComponent(st.exportPath)}" target="_blank" rel="noopener">${I.up}Upload to YouTube</a>`
    : '<span class="muted small">Export the reel to upload it with this SEO.</span>';
  return `${st.pending ? `<p class="seo-pending"><span class="spin"></span>Being written again in the background: this will be replaced when it's done.</p>` : ''}
    <div class="seo-score" id="seo-checks">${checksHtml(s.checks, s.score)}</div>

    <div class="seo-card seo-part">
      ${partHead('title', 'Title', `<span class="seo-count ${t.length > 100 ? 'bad' : t.length > 70 ? 'warn' : ''}" id="c-title">${t.length}/100</span>`)}
      <input id="seo-title" class="seo-input" type="text" maxlength="100" value="${esc(t)}" aria-label="Title">
      ${others.length ? `<p class="seo-sub">Other options <small class="muted">click to use</small></p>
        <div class="seo-options">${others.map((o) => `<button type="button" data-title="${esc(o)}"><span>${esc(o)}</span><small>${o.length}</small></button>`).join('')}</div>` : ''}
    </div>

    <div class="seo-card seo-part">
      ${partHead('description', 'Description', `<span class="seo-count" id="c-desc">${(s.description || '').length}/5000</span>`)}
      <textarea id="seo-desc" class="seo-input" rows="8" maxlength="5000" aria-label="Description">${esc(s.description || '')}</textarea>
      <p class="muted small">The first line shows in search results and is what AI answers quote. The timestamps are chapters on YouTube's timeline: keep 0:00 first, rename them freely. Hashtags are added at the end when you copy or upload.</p>
      ${(s.descriptions || []).length ? `<details class="seo-earlier"><summary>Earlier descriptions (${s.descriptions.length}) <small class="muted">click one to use it again</small></summary>
        <div class="seo-options">${s.descriptions.map((d, i) => `<button type="button" data-desc="${i}" class="seo-desc-opt"><span>${esc(d.replace(/\s+/g, ' '))}</span><small>${d.length}</small></button>`).join('')}</div></details>` : ''}
    </div>

    <div class="seo-card seo-part">
      ${partHead('tags', 'Tags', `<span class="seo-count ${tagLen(tags) > 500 ? 'bad' : ''}" id="c-tags">${tagLen(tags)}/500</span>`)}
      <div class="seo-tags" id="seo-tags">${tags.map((x, i) => `<span class="seo-tag">${esc(x)}<button type="button" data-rmtag="${i}" aria-label="Remove ${esc(x)}">${I.x}</button></span>`).join('')}
        <input type="text" id="seo-addtag" placeholder="+ tag, then Return" maxlength="60" aria-label="Add a tag"></div>
      <p class="seo-sub">Hashtags <small class="muted">3-5; the first 3 show above the title</small></p>
      <div class="seo-tags" id="seo-hashtags">${hashtags.map((x, i) => `<span class="seo-tag hash">#${esc(x)}<button type="button" data-rmhash="${i}" aria-label="Remove #${esc(x)}">${I.x}</button></span>`).join('')}
        <input type="text" id="seo-addhash" placeholder="+ #hashtag" maxlength="40" aria-label="Add a hashtag"></div>
    </div>

    <div class="seo-foot">
      <button type="button" class="btn" data-copy="all">${I.copy}Copy all</button>
      ${export_}
      <span class="muted small">${s.model ? `Written by ${esc(s.model)}` : ''}${s.edited ? ' · edited by you' : ''}</span>
    </div>`;
}

function checksHtml(checks = [], score = 0) {
  const ok = checks.filter((c) => c.ok).length;
  const key = checks.find((c) => !c.ok && c.weight >= KEY_WEIGHT);
  const sorted = [...checks].sort((a, b) => a.ok - b.ok || (a.ok ? 0 : (b.weight || 1) - (a.weight || 1))); // what to fix first
  return `<div class="seo-score-head"><b>Score ${score} of 100</b>
      <span class="seo-meter ${key ? 'weak' : ''}"><i style="width:${score}%"></i></span>
      <span class="muted small">${ok} of ${checks.length} checks pass</span></div>
    ${key ? `<p class="seo-weak">Weak: few people will find this. ${esc(key.tip)}</p>` : ''}
    <ul class="seo-checks">${sorted.map((c) => `<li class="${c.ok ? 'ok' : 'no'}${c === key ? ' key' : ''}" title="${esc(c.tip)}">${c.ok ? I.check : I.alert}<span>${esc(c.label)}<small class="muted">${esc(c.tip)}</small></span></li>`).join('')}</ul>`;
}

function renderChecks() {
  const el = $('#seo-checks');
  if (el && st.seo) el.innerHTML = checksHtml(st.seo.checks, st.seo.score);
}

function rerenderKeepScroll() {
  const main = $('.seo-main');
  const side = $('.seo-side');
  const a = main?.scrollTop || 0;
  const b = side?.scrollTop || 0;
  render();
  if ($('.seo-main')) $('.seo-main').scrollTop = a;
  if ($('.seo-side')) $('.seo-side').scrollTop = b;
}

/* ---------- copying ---------- */
function fullDescription(s) {
  const h = (s.hashtags || []).map((x) => `#${x}`).join(' ');
  return [s.description || '', h].filter(Boolean).join('\n\n');
}

async function copy(part) {
  readFields();
  const s = st.seo;
  const text = part === 'title' ? s.title
    : part === 'description' ? fullDescription(s)
      : part === 'tags' ? (s.tags || []).join(', ')
        : `TITLE\n${s.title}\n\nDESCRIPTION\n${fullDescription(s)}\n\nTAGS\n${(s.tags || []).join(', ')}`;
  try {
    await navigator.clipboard.writeText(text || '');
    toast(part === 'all' ? 'Title, description and tags copied' : `${part[0].toUpperCase()}${part.slice(1)} copied`);
  } catch {
    toast('Could not copy: the browser blocked the clipboard', { bad: true });
  }
}

/* ---------- events ---------- */
function close() { flush(); flushAbout(); dlg.close(); }

dlg.addEventListener('click', (e) => {
  if (e.target === dlg) { close(); return; }
  const t = e.target.closest('button');
  if (!t) return;
  if (t.dataset.seo === 'close') { close(); return; }
  if (t.dataset.seo === 'thumb') {
    const id = st.id;
    openThumbEditor({ projectId: id, name: st.name, onSaved: (thumb) => {
      if (st.id !== id) return;
      st.thumb = thumb;
      if (dlg.open) rerenderKeepScroll();
      toast(thumb ? 'Thumbnail saved' : 'Thumbnail removed');
    } });
    return;
  }
  if (t.dataset.seo === 'about-draft') { draftAbout(); return; }
  if (t.dataset.gen) { generate(t.dataset.gen); return; }
  if (t.dataset.copy) { copy(t.dataset.copy); return; }
  const s = st.seo;
  if (!s) return;
  readFields();
  if (t.dataset.desc !== undefined) {
    s.description = s.descriptions[Number(t.dataset.desc)];
    rerenderKeepScroll();
    saveLater();
    return;
  }
  if (t.dataset.title !== undefined) {
    s.title = t.dataset.title;
    rerenderKeepScroll();
    saveLater();
    return;
  }
  if (t.dataset.addtag !== undefined) {
    const v = t.dataset.addtag;
    s.tags = s.tags || [];
    if (s.tags.includes(v)) s.tags = s.tags.filter((x) => x !== v);
    else if (tagLen([...s.tags, v]) > 500) { toast('YouTube allows 500 characters of tags: remove one first', { bad: true }); return; }
    else s.tags = [...s.tags, v];
    rerenderKeepScroll();
    saveLater();
    return;
  }
  if (t.dataset.rmtag !== undefined) { s.tags.splice(Number(t.dataset.rmtag), 1); rerenderKeepScroll(); saveLater(); return; }
  if (t.dataset.rmhash !== undefined) { s.hashtags.splice(Number(t.dataset.rmhash), 1); rerenderKeepScroll(); saveLater(); }
});

dlg.addEventListener('input', (e) => {
  const t = e.target;
  if (t.id === 'seo-title') {
    const n = t.value.length;
    const c = $('#c-title');
    c.textContent = `${n}/100`;
    c.className = `seo-count ${n > 100 ? 'bad' : n > 70 ? 'warn' : ''}`;
    saveLater();
  } else if (t.id === 'seo-about') {
    st.about = t.value;
    aboutLater();
  } else if (t.id === 'seo-desc') {
    $('#c-desc').textContent = `${t.value.length}/5000`;
    saveLater();
  }
});

dlg.addEventListener('change', (e) => {
  const t = e.target;
  if (t.id === 'seo-lang') st.language = t.value;
  if (t.classList.contains('seo-about-pick')) {
    st.about = st.aboutOptions[Number(t.value)] || st.about;
    const box = $('#seo-about');
    if (box) box.value = st.about;
    aboutLater();
  }
  if (t.id === 'seo-research') { st.research = t.checked; localStorage.setItem(RESEARCH_KEY, t.checked ? '1' : '0'); }
});

dlg.addEventListener('keydown', (e) => {
  const t = e.target;
  if (e.key === 'Enter' && t.dataset.ask) { e.preventDefault(); generate(t.dataset.ask); return; }
  if ((t.id === 'seo-addtag' || t.id === 'seo-addhash') && (e.key === 'Enter' || e.key === ',')) {
    e.preventDefault();
    const s = st.seo;
    const v = t.value.trim().replace(/^#/, '');
    t.value = '';
    if (!v || !s) return;
    readFields();
    if (t.id === 'seo-addtag') {
      const tag = v.toLowerCase();
      if ((s.tags || []).includes(tag)) return;
      if (tagLen([...(s.tags || []), tag]) > 500) { toast('YouTube allows 500 characters of tags: remove one first', { bad: true }); return; }
      s.tags = [...(s.tags || []), tag];
    } else {
      const h = v.replace(/\s+/g, '').replace(/[^\p{L}\p{N}_]/gu, '');
      if (!h || (s.hashtags || []).some((x) => x.toLowerCase() === h.toLowerCase())) return;
      if ((s.hashtags || []).length >= 5) { toast('Up to 5 hashtags: remove one first', { bad: true }); return; }
      s.hashtags = [...(s.hashtags || []), h];
    }
    rerenderKeepScroll();
    saveLater();
    $(`#${t.id}`)?.focus();
  }
});

dlg.addEventListener('close', () => {
  clearInterval(st.stepTimer);
  clearTimeout(st.pollTimer);
  document.documentElement.classList.remove('drawer-open');
});
