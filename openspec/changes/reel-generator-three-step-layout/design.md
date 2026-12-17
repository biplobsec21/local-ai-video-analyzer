# Design

## Context

See proposal.md for why. Today, in `app/static/tools/reel-generator/`:

- `index.html` has two top-level views: the list page (`#home`: drop zone, upload progress, `#projects`) and the editor (`#editor`: header with name, saved state, undo/redo, job, export; preview with `#va`/`#vb` layers, subtitles and the `<audio id="narration">` inside the preview; side tabs `tab-footage`/`tab-text`/`tab-look`; the timeline), plus the `exp`, `picker` and `ask` dialogs.
- `reel.js` (268 lines) renders the list with a keyed render and routes `#/` and `#/p/<id>`, toggling the two views.
- `editor.js` (1035 lines) holds everything for one open reel: `openEditor`/`closeEditor`/`loadProject`, the change/undo/redo/save/poll loop with version checks and the 409 notice, the suggestion lock, and the renderers for the preview, timeline, Footage tab (`renderFootage`, `renderResults`, `runSearch`, `useVideo`, `addAtPlayhead`), Transcript tab (`renderText`, split/merge, `shiftKeyed`) and Look tab.
- `preview.js` plays the two video layers in step with the narration; `common.js` holds `api`, toasts, formatting and `timeLeft`.
- The exports API (`GET /api/reel-generator/exports?project_id=`) comes from `reel-generator-database`.
- Plain ES modules, no build step and no framework; this stays so.

## Goals / Non-Goals

**Goals:**
- Three steps on one page with one shared reel state, so moving between steps 2 and 3 never reloads or loses undo history.
- Split `editor.js` along the step boundary into files of a manageable size, moving code rather than rewriting it.
- Addresses that survive reload and work with back/forward.

**Non-Goals:**
- New editing features beyond playing one sentence and the export list; the clip, transcript and look tools behave as now.
- Server, API or export changes.
- Editing more than one reel at a time.

## Decisions

### 1. One page, three sections, toggled with `hidden`

`index.html` gets a step bar (`<nav id="steps">`: three buttons, the reel switcher, saved state, undo/redo) and three sections `#step-1`, `#step-2`, `#step-3`. Exactly one section lacks `hidden`. The list page's content moves into `#step-1`; the editor's side tabs go away: Transcript and Footage content becomes `#step-2`, preview, timeline, Look and export become `#step-3`. Dialogs and the toast stay page-level.

The `<audio id="narration">` moves out of the preview to page level, because step 2 plays sentences while step 3 is hidden; `preview.js` keeps using it when step 3 is shown.

*Alternative:* three routes rendering into one container (re-creating DOM per step). Rejected: the preview's video elements and the timeline are expensive to rebuild, and keeping them mounted but hidden makes switching instant.

### 2. Router: step and reel in the hash

`reel.js` owns routing: `#/` → step 1; `#/p/<id>/sentences` → step 2; `#/p/<id>/edit` → step 3; `#/p/<id>` (old) → `location.replace` to `#/p/<id>/edit`. Unknown ids show step 1 with a toast. Every step change sets `location.hash` (a history entry), so back/forward and reload follow `hashchange`; the router is the only place that shows/hides sections.

Entering step 2 or 3 for a reel that isn't loaded calls `reelState.open(id)`; moving between steps 2 and 3 for the loaded reel only switches sections. Leaving to step 1 keeps the reel loaded (so returning is instant) but stops its polling of the editor-only fields; the list's own polling continues.

### 3. Split `editor.js` into shared state and two step modules

- `state.js`: the reel state object and its loop, moved from `editor.js`: `open(id)`, `close()`, `change(fn)` with undo/redo stacks, debounced `save()` with version and the 409 "changed elsewhere" notice, `flush()` (await a pending save), `poll()` for transcription/suggestion/export progress, the suggestion lock, and a tiny `subscribe(fn)` so step modules re-render on change. Undo/redo buttons live in the step bar and act on this state, so one history spans both steps.
- `sentences.js` (step 2): sentence rows, split/merge/delete/add text, `shiftKeyed`, transcribe again, downloads, suggestions (use/add/refresh, moved from `renderFootage`/`renderResults`/`useVideo`) and library search (`runSearch`), plus the "being prepared" and "no speech" states.
- `edit.js` (step 3): preview setup, timeline (`renderTimeline`, cut/in-point dragging, split/move/remove clip), Look, export start/cancel and the export history.
- `editor.js` is removed once its code has moved; `reel.js` keeps the list (step 1) and the router.

Moving functions keeps their behaviour; only their DOM targets change. Step modules render only while their section is visible and re-render on `subscribe` when shown.

*Alternative:* keep `editor.js` whole and toggle its parts. Rejected: a 1000-line file mixing two steps is what makes the current layout hard to change.

### 4. Step 2 rows

Each sentence row: index, start–end, a play button, the editable text (same contenteditable handling as now), the clip thumbnails used for it (from `timeline` clips whose `segment` is this index; a sentence can have several), and a strip of its other suggestions with Use / Add buttons and a Refresh button for the row. Clicking a row selects it; the library search box sits above the list and its results Use/Add apply to the selected sentence. "Add at the sentence" inserts at the sentence's start time instead of the playhead (step 2 has no playhead); the timeline logic of `addAtPlayhead` is reused with that time.

Playing a sentence: `preview.playRange(start, end)` seeks the narration audio to `start`, plays, and pauses at `end` (checked on `timeupdate` plus a timer for precision). Starting another sentence or leaving the step stops it.

Thumbnails reuse the existing hover preview of library videos.

### 5. Step 3 export history

After the preview and Look, step 3 lists `GET /exports?project_id=<id>` newest first: date, file name, duration, "not found" when `file_exists` is false, and Show in Finder (the existing reveal endpoint with the export's path). It loads on entering step 3 and again when an export job finishes (`poll` sees the job go to done).

### 6. Step bar and reel switcher

The step bar shows: the three step buttons (2 and 3 disabled with a hint when no reel is open), the current reel's name with a dropdown of all reels (from the same list data as step 1), the saved state, undo/redo. Choosing another reel: `await reelState.flush()` (save pending changes; on 409 show the notice and stay), then navigate to the same step for the new id. Steps 2/3 state (selected sentence, scroll) is per reel and not kept.

### 7. Narrow screens

At ≤820px: step buttons show only their numbers plus the current step's name, the reel switcher takes its own row, sentence rows stack (text over clips over suggestions), and step 3 uses the existing stacked preview/timeline/settings order. Light and dark use the existing variables.

## Risks / Trade-offs

- [Moving 1000 lines breaks something subtle (autosave, 409, lock)] → move in small steps with the old behaviour checked after each (tasks list the checks), and keep function bodies unchanged where possible.
- [Hidden step 3 video elements keep decoding] → `edit.js` pauses the preview when step 3 is hidden.
- [Sentence playback overshoots its end on `timeupdate` granularity (~250 ms)] → add a timer for the remaining time; at worst a fraction of the next word is heard.
- [Old bookmarks `#/p/<id>`] → redirected to step 3.
- [Depends on `reel-generator-database`] → the export history is the only dependent part; it is built after that change lands.

## Migration Plan

Front-end only: ship with the change; reload the page. Rollback is reverting the commit; no data is affected.
