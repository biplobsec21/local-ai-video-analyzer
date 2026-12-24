/* Platforms → Facebook → "Write a post": words on the Page, with photos or a link, now or at a time (app/platforms/posts.py).
   A panel from the right like "Post a reel" (fbpost.js), with the post as people will see it on the left. Posts wait in
   the same queue as reels, so one on its way shows in that card; the ones sent from here are listed in the Posts card.
   Controls use data-fw-* and fw- names. */
import { esc } from '../../shared/html.js';
import { openPost } from './fbpost.js';
import { $, API, ago, api, ask, bytes, ext, glyph, icon, paint, plural, send, toast, when } from './util.js';

const MOST = 10; // photos in a post
const TEXT_MAX = 63206;
const AHEAD_MIN = 15 * 60 * 1000;
const AHEAD_MAX = 29 * 86400 * 1000; // Meta: within 29 days
const SHOWN = 5; // posts listed at first
const WITH = [['none', 'Just text'], ['photos', 'Photos'], ['link', 'A link']];

const w = {
  page: null,
  pages: [],
  text: '',
  with: 'none', // none | photos | link
  photos: [], // [{ id, name, size, width, height }]
  adding: 0, // photos on their way to the app
  link: '',
  when: 'now', // now | scheduled
  at: '', // ISO
  sending: false,
  posts: null, // { page, items }: sent from here
  all: false,
};
let deps = { pages: () => [], page: () => null, hidden: () => false, onSent: () => {} };

const photoUrl = (id) => `${API}/facebook/posts/photos/${id}`;
const localInput = (iso) => {
  const d = new Date(iso);
  const z = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${z(d.getMonth() + 1)}-${z(d.getDate())}T${z(d.getHours())}:${z(d.getMinutes())}`;
};
function host(link) {
  try {
    const u = new URL(link.trim());
    return /^https?:$/.test(u.protocol) && u.hostname.includes('.') ? u.hostname.replace(/^www\./, '') : '';
  } catch { return ''; }
}
const hasDraft = () => Boolean(w.text.trim() || w.photos.length || w.link.trim());

/* ---------- the panel ---------- */
export function openWrite() {
  const d = $('#fb-write');
  w.pages = deps.pages().filter((a) => a.status === 'connected');
  w.page = w.pages.find((a) => a.id === deps.page()?.id) || w.pages[0] || null;
  if (!w.page) { toast('Connect a Page in Settings first.', true); return; }
  render();
  if (!d.open) d.showModal();
  $('#fw-text').focus();
}

function render() {
  $('#fw-form').innerHTML = `
    <header class="dr-head">
      <div class="dr-title">
        <h2 id="fw-title-h">Write a post</h2>
        <label class="to">${pagePic('to-pic')}<span class="sr">Post to</span>
          <select id="fw-page" aria-label="Page to post to">${w.pages.map((a) => `<option value="${a.id}" ${a.id === w.page.id ? 'selected' : ''}>${esc(a.title || a.handle)}</option>`).join('')}</select>
        </label>
      </div>
      <button id="fw-close" class="icon-btn" type="button" title="Close (Esc). Your draft is kept." aria-label="Close">${icon('x')}</button>
    </header>
    <div class="dr-body fw-body">
      <section class="dr-video" aria-labelledby="fw-h-look">
        <h3 id="fw-h-look" class="sec">How it looks</h3>
        <div id="fw-look"></div>
        <p class="hint">Facebook may cut long text with “See more” and arrange photos its own way.</p>
      </section>
      <section class="dr-details" aria-label="The post">
        <h3 class="sec"><span class="num">1</span>Text</h3>
        <label class="field"><span class="sr">Text</span>
          <textarea id="fw-text" rows="8" maxlength="${TEXT_MAX}" placeholder="What do you want to say? #Hashtags and links work here too.">${esc(w.text)}</textarea></label>
        <h3 class="sec"><span class="num">2</span>Add to it</h3>
        <div class="seg fw-with" role="radiogroup" aria-label="Add to the post">${WITH.map(([v, n]) => `<label><input type="radio" name="fw-with" value="${v}" ${w.with === v ? 'checked' : ''}><span>${n}</span></label>`).join('')}</div>
        <div id="fw-add">${addPane()}</div>
        <p class="fw-video muted small">Posting a video? <button id="fw-to-video" class="linkish" type="button">Post a reel or video</button></p>
        <h3 class="sec"><span class="num">3</span>When</h3>
        <fieldset class="field"><legend class="sr">When it goes on the Page</legend>
          <div class="opts two">${[['now', 'Post now', 'Goes on the Page as soon as it’s sent'], ['scheduled', 'Schedule', 'Facebook posts it at a time you pick']].map(([v, n, d]) => `<label class="opt-card"><input type="radio" name="fw-when" value="${v}" ${w.when === v ? 'checked' : ''}>
            <span><b>${n}</b><small>${d}</small></span></label>`).join('')}</div>
        </fieldset>
        <div id="fw-when">${whenPane()}</div>
        <p class="note">${icon('lock')}<span>Posts go up <b>public</b> on the Facebook Page only, not on Instagram.</span></p>
      </section>
    </div>
    <footer class="dr-foot">
      <div id="fw-ready" class="ready" aria-live="polite"></div>
      <p id="fw-msg" class="msg" role="alert" hidden></p>
      <div class="dr-acts">
        <button id="fw-clear" class="btn ghost" type="button" hidden>Discard draft</button>
        <button id="fw-later" class="btn" type="button">Close</button>
        <button id="fw-go" class="btn primary" type="submit" title="Post (⌘ Return)">${icon('up')} <span id="fw-go-label"></span></button>
      </div>
    </footer>`;
  update();
}

const pagePic = (cls) => (w.page?.thumbnail ? `<img class="${cls}" src="${esc(w.page.thumbnail)}" alt="" referrerpolicy="no-referrer">`
  : `<span class="${cls} mark" data-site="facebook">${glyph('facebook')}</span>`);

function addPane() {
  if (w.with === 'link') {
    return `<label class="field"><span>Web address <span class="opt">Facebook shows the page’s picture and title</span></span>
      <input id="fw-link" type="url" maxlength="2000" value="${esc(w.link)}" placeholder="https://" autocomplete="off" spellcheck="false"></label>`;
  }
  if (w.with !== 'photos') return '';
  const room = MOST - w.photos.length;
  return `<div class="fw-photos">
      ${w.photos.map((p, i) => `<figure class="fw-photo"><img src="${photoUrl(p.id)}" alt="Photo ${i + 1}: ${esc(p.name)}">
        <span class="fw-photo-acts">${i ? `<button type="button" class="icon-btn" data-fw-first="${i}" title="Put it first" aria-label="Put photo ${i + 1} first">${icon('left')}</button>` : ''}
          <button type="button" class="icon-btn" data-fw-drop="${i}" title="Remove" aria-label="Remove photo ${i + 1}">${icon('x')}</button></span></figure>`).join('')}
      ${'<span class="fw-photo wait" aria-label="Adding a photo"><span class="spin"></span></span>'.repeat(w.adding)}</div>
    ${room > w.adding ? `<button id="fw-pick" class="pick" type="button">${icon('img')}<span><b>${w.photos.length ? 'Add more photos' : 'Choose photos'}</b>
      <small class="muted">Or drop or paste them here. Up to ${MOST}, JPEG, PNG, WebP or iPhone photos</small></span></button>` : `<p class="hint">That’s all ${MOST} photos a post takes.</p>`}`;
}

function whenPane() {
  if (w.when !== 'scheduled') return '';
  return `<label class="field"><span>Posts at <b class="req" aria-hidden="true">*</b></span>
      <input id="fw-at" type="datetime-local" value="${w.at ? localInput(w.at) : ''}" min="${localInput(Date.now() + AHEAD_MIN)}" max="${localInput(Date.now() + AHEAD_MAX)}"></label>
    <p class="muted small">Sent now; Facebook posts it at this time, even when this Mac is off (15 minutes to 29 days ahead).</p>`;
}

/* The post as it will look on the Page. */
function lookPane() {
  const text = w.text.trim();
  const shots = w.with === 'photos' ? w.photos : [];
  const site = w.with === 'link' ? host(w.link) : '';
  const linked = esc(text).replace(/(^|\s)(#[\p{L}\p{N}_]+|https?:\/\/[^\s<]+)/gu, '$1<span class="fw-blue">$2</span>');
  return `<article class="fw-card">
    <header>${pagePic('fw-pic')}<span><b>${esc(w.page?.title || 'Your Page')}</b><small>${w.when === 'scheduled' && w.at ? esc(when(w.at)) : 'Just now'} · ${icon('globe')}</small></span></header>
    ${text ? `<p class="fw-text ${!shots.length && !site && text.length <= 85 ? 'big' : ''}" dir="auto">${linked}</p>` : shots.length || site ? '' : '<p class="fw-text empty">Your text shows here.</p>'}
    ${shots.length ? `<div class="fw-grid n${Math.min(shots.length, 5)}">${shots.slice(0, 5).map((p, i) => `<span><img src="${photoUrl(p.id)}" alt="">${i === 4 && shots.length > 5 ? `<i>+${shots.length - 5}</i>` : ''}</span>`).join('')}</div>` : ''}
    ${site ? `<div class="fw-site">${icon('link')}<span><small>${esc(site)}</small><b>The page’s picture and title show here</b></span></div>` : ''}
  </article>`;
}

function read() {
  if ($('#fw-text')) w.text = $('#fw-text').value;
  if ($('#fw-link')) w.link = $('#fw-link').value;
}

function missing() {
  const out = [];
  const photos = w.with === 'photos';
  if (w.adding) out.push('the photos still being added');
  if (photos && !w.photos.length && !w.adding) out.push('a photo');
  if (w.with === 'link' && !host(w.link)) out.push('a web address that starts with https://');
  if (w.with === 'none' && !w.text.trim()) out.push('some text');
  if (w.when === 'scheduled') {
    const t = Date.parse(w.at);
    if (!t) out.push('a time');
    else if (t < Date.now() + AHEAD_MIN) out.push('a time at least 15 minutes ahead');
    else if (t > Date.now() + AHEAD_MAX) out.push('a time within 29 days');
  }
  return out;
}

function update() {
  read();
  if (!$('#fw-ready')) return;
  paint($('#fw-look'), lookPane());
  const m = missing();
  paint($('#fw-ready'), m.length ? `<span class="muted">Still needed: ${esc(m.join(', '))}</span>`
    : `<span class="ok-line">${icon('check')} Ready${w.when === 'scheduled' ? `: posts ${esc(when(w.at))}` : ''}</span>`);
  $('#fw-go-label').textContent = w.sending ? 'Adding…' : w.when === 'scheduled' ? 'Schedule post' : 'Post';
  $('#fw-go').disabled = w.sending || m.length > 0;
  $('#fw-clear').hidden = !hasDraft();
}
function paintAdd() { read(); paint($('#fw-add'), addPane()); update(); }
function close() { read(); $('#fb-write').close(); }
const say = (text) => { const m = $('#fw-msg'); if (m) { m.textContent = text; m.hidden = !text; } };

/* ---------- photos ---------- */
async function addPhotos(list) {
  const files = [...list].filter((f) => f.type.startsWith('image/') || /\.(jpe?g|png|webp|heic)$/i.test(f.name));
  if (!files.length) { if (list.length) toast('Only photos can go here. For a video, use “Post a reel or video”.', true); return; }
  read();
  if (w.with !== 'photos') { w.with = 'photos'; render(); }
  const take = files.slice(0, Math.max(0, MOST - w.photos.length - w.adding));
  if (take.length < files.length) toast(`A post takes up to ${MOST} photos: ${plural(files.length - take.length, 'photo')} left out.`, true);
  if (!take.length) return;
  w.adding += take.length;
  paintAdd();
  const form = new FormData();
  take.forEach((f) => form.append('files', f));
  try {
    const r = await api('/facebook/posts/photos', { method: 'POST', body: form });
    w.photos.push(...r.photos);
    if (r.skipped.length) toast(`Not added: ${r.skipped.map((s) => `${s.name} (${s.reason})`).join(', ')}`, true);
  } catch (err) { toast(needsRestart(err), true); }
  w.adding -= take.length;
  paintAdd();
}
const needsRestart = (err) => ([404, 405].includes(err.status) && /^\d/.test(err.message) || err.message === 'Not Found'
  ? 'Restart the app once to switch on writing posts.' : err.message);

/* ---------- sending ---------- */
async function go() {
  read();
  if (missing().length || w.sending) return;
  w.sending = true;
  say('');
  update();
  try {
    const u = await send(`/facebook/accounts/${w.page.id}/posts`, 'POST', {
      text: w.text.trim(), photos: w.with === 'photos' ? w.photos.map((p) => p.id) : [], link: w.with === 'link' ? w.link.trim() : '',
      when: w.when, publish_at: w.when === 'scheduled' ? new Date(w.at).toISOString() : null });
    Object.assign(w, { text: '', with: 'none', photos: [], link: '', when: 'now', at: '', sending: false });
    $('#fb-write').close();
    toast(`Sending “${u.title}”`);
    deps.onSent();
  } catch (err) {
    w.sending = false;
    update();
    say(needsRestart(err));
  }
}

/* ---------- the posts sent from here ---------- */
export async function loadPosts() {
  const page = deps.page();
  if (!page) return;
  let items = [];
  try { items = (await api(`/facebook/accounts/${page.id}/posts`)).items; } catch { /* the app wasn't restarted since this was added */ }
  if (deps.page()?.id !== page.id) return;
  w.posts = { page: page.id, items: items.filter((u) => u.status === 'done') };
  renderPosts();
}

export function renderPosts() {
  const el = $('#fb-posts');
  if (!el) return;
  const list = w.posts?.page === deps.page()?.id && !deps.hidden() ? w.posts.items : [];
  el.hidden = !list.length;
  if (!list.length) { paint(el, ''); return; }
  const at = (u) => (u.publish_at || u.finished_at || u.created_at) * 1000;
  const later = (u) => Boolean(u.publish_at) && at(u) > Date.now();
  const coming = list.filter(later).sort((a, b) => at(a) - at(b));
  const rows = [...coming, ...list.filter((u) => !later(u)).sort((a, b) => at(b) - at(a))];
  const shown = w.all ? rows : rows.slice(0, Math.max(SHOWN, coming.length));
  paint(el, `<div class="card-title"><div><h3 id="fb-posts-h">Posts</h3>
      <p class="muted small">Text, photo and link posts sent from here${coming.length ? ` · <b>${coming.length} scheduled</b>` : ''}</p></div></div>
    <ul class="fw-list">${shown.map((u) => {
    const photos = u.post?.photos || [];
    const soon = later(u);
    const kind = photos.length ? plural(photos.length, 'photo') : u.post?.link ? `Link · ${host(u.post.link)}` : 'Text';
    return `<li class="fw-row" data-fw-id="${u.id}">
      <span class="fw-thumb">${photos.length ? `<img src="${photoUrl(photos[0])}" alt="" loading="lazy">` : icon(u.post?.link ? 'link' : 'text')}</span>
      <span class="vtext"><b dir="auto">${esc(u.title)}</b><small>${esc(kind)} · ${soon ? `posts ${esc(when(at(u)))}` : esc(ago(at(u) / 1000))}</small></span>
      <span class="pill ${soon ? 'info' : 'ok'}">${icon(soon ? 'clock' : 'globe')}${soon ? 'Scheduled' : 'Posted'}</span>
      <span class="fw-acts">${soon ? `${ext(u.studio_url, 'Business Suite', 'btn small quiet')}<button class="btn small" type="button" data-fw-cancel data-k="fwc-${u.id}">Cancel post</button>` : ext(u.url, 'Open', 'btn small')}
        <button class="icon-btn" type="button" data-fw-hide data-k="fwx-${u.id}" title="Take it off this list (it stays on Facebook)" aria-label="Take “${esc(u.title)}” off this list">${icon('x')}</button></span></li>`;
  }).join('')}</ul>
    ${rows.length > shown.length || w.all ? `<div class="more"><button id="fw-all" class="btn small" type="button">${w.all ? 'Show fewer' : `Show all ${rows.length}`}</button></div>` : ''}`);
}

async function cancelPost(id) {
  const u = w.posts.items.find((x) => x.id === id);
  if (!(await ask('Cancel this scheduled post?', `“${u.title}” will be deleted from Facebook and won’t be posted.`, 'Cancel post'))) return;
  try { await api(`/facebook/posts/${id}/scheduled`, { method: 'DELETE' }); toast('Canceled: it won’t be posted'); } catch (err) { toast(err.message, true); }
  deps.onSent();
  loadPosts();
}
async function hidePost(id) {
  try { await api(`/uploads/${id}`, { method: 'DELETE' }); toast('Taken off the list'); } catch (err) { toast(err.message, true); }
  loadPosts();
}

/* ---------- events ---------- */
export function bindWrite(d) {
  deps = { ...deps, ...d };
  const dlg = $('#fb-write');
  const file = $('#fw-file');
  file.addEventListener('change', () => { const list = [...file.files]; file.value = ''; addPhotos(list); });
  dlg.addEventListener('click', (e) => {
    if (e.target === dlg) { close(); return; }
    const t = e.target.closest('button');
    if (!t) return;
    if (t.id === 'fw-close' || t.id === 'fw-later') close();
    else if (t.id === 'fw-pick') file.click();
    else if (t.id === 'fw-to-video') { close(); openPost({ page: w.page.id }); }
    else if (t.id === 'fw-clear') { Object.assign(w, { text: '', with: 'none', photos: [], link: '', at: '' }); render(); }
    else if (t.dataset.fwDrop) { w.photos.splice(Number(t.dataset.fwDrop), 1); paintAdd(); }
    else if (t.dataset.fwFirst) { w.photos.unshift(...w.photos.splice(Number(t.dataset.fwFirst), 1)); paintAdd(); }
  });
  dlg.addEventListener('input', (e) => { if (['fw-text', 'fw-link'].includes(e.target.id)) { say(''); update(); } });
  dlg.addEventListener('change', (e) => {
    if (e.target.name === 'fw-with') { read(); w.with = e.target.value; paintAdd(); $('#fw-link')?.focus(); }
    else if (e.target.name === 'fw-when') { w.when = e.target.value; paint($('#fw-when'), whenPane()); update(); }
    else if (e.target.id === 'fw-at') { w.at = e.target.value ? new Date(e.target.value).toISOString() : ''; update(); }
    else if (e.target.id === 'fw-page') { read(); w.page = w.pages.find((a) => a.id === Number(e.target.value)) || w.page; render(); }
  });
  dlg.addEventListener('dragover', (e) => { if ([...e.dataTransfer.types].includes('Files')) { e.preventDefault(); dlg.classList.add('drop'); } });
  dlg.addEventListener('dragleave', (e) => { if (!dlg.contains(e.relatedTarget)) dlg.classList.remove('drop'); });
  dlg.addEventListener('drop', (e) => { if (!e.dataTransfer.files.length) return; e.preventDefault(); dlg.classList.remove('drop'); addPhotos(e.dataTransfer.files); });
  dlg.addEventListener('paste', (e) => { if (e.clipboardData.files.length) { e.preventDefault(); addPhotos(e.clipboardData.files); } });
  dlg.addEventListener('submit', (e) => { e.preventDefault(); go(); });
  dlg.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); go(); } });
  dlg.addEventListener('cancel', () => read());
  document.addEventListener('click', (e) => {
    const t = e.target.closest('button');
    if (!t) return;
    const id = Number(t.closest('[data-fw-id]')?.dataset.fwId);
    if (t.dataset.fbWrite !== undefined) openWrite();
    else if (t.dataset.fwCancel !== undefined) cancelPost(id);
    else if (t.dataset.fwHide !== undefined) hidePost(id);
    else if (t.id === 'fw-all') { w.all = !w.all; renderPosts(); }
  });
}
