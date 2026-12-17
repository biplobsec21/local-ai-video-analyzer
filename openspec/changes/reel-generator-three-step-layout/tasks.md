# Tasks

All checks run on the scratch test server (`footage-analyzer-test`, port 8766, scratch `ANALYZER_DATA_DIR`, added to the parent `launch.json` after backing it up and removed afterwards), in the browser pane, with at most 20 library videos, never the user's 8765 server, real data or drive. Narrations for testing are these three files from the user's Downloads, uploaded through the page (read only, never moved or changed): `~/Downloads/Dua_turnbacktoislamic_1789734010597/[73K_views][1005542272324459].mp4`, `[84K_views][1007893391831309].mp4` and `[90K_views][1001941912762861].mp4` (each about 30 s, video with speech). `reel-generator-database` is applied first. No new packages.

## 1. Page structure and router

- [ ] 1.1 Restructure `index.html`: step bar (`#steps`: three step buttons, reel switcher, saved state, undo/redo), sections `#step-1`/`#step-2`/`#step-3` with the list content in step 1, the narration `<audio>` at page level, dialogs and toast unchanged. Add the step bar and section styles to `reel.css`. Verify: the page loads without console errors and shows step 1 with the drop zone and the list.
- [ ] 1.2 Router in `reel.js`: `#/`, `#/p/<id>/sentences`, `#/p/<id>/edit`, old `#/p/<id>` replaced by `/edit`, unknown id → step 1 with a toast; one section visible at a time; steps 2 and 3 disabled with a hint without a reel. Verify in the browser pane: clicking a reel opens step 2; the step bar moves between steps; reload keeps step and reel; back twice from step 3 returns to step 1; `#/p/<id>` lands on step 3.

## 2. Shared reel state

- [ ] 2.1 Move the reel state loop from `editor.js` into `state.js` (`open`, `close`, `change`, undo/redo, debounced save with version and the 409 notice, `flush`, `poll`, suggestion lock, `subscribe`), wired to the step bar's saved state and undo/redo. Verify: an edit autosaves ("Saved"), undo/redo work, a change made in a second tab gives the "changed elsewhere" notice, and editing waits while suggestions run.

## 3. Step 2: Transcript and footage

- [ ] 3.1 `sentences.js`: one row per sentence with times, editable text, the sentence's clip thumbnails and its other suggestions (Use / Add / Refresh), row selection, and split at cursor, merge, delete, add text, transcribe again and downloads moved from the Transcript tab. Verify with an uploaded test narration: correcting a word saves and the word SRT has it; split and merge keep keywords on their sentences; Use swaps the sentence's clip; Add adds a clip at the sentence start; Refresh gives new suggestions without touching hand-picked clips.
- [ ] 3.2 Library search above the rows, applying Use / Add to the selected sentence, with the hover preview. Verify: select sentence 2, search, Use → sentence 2's clip is the result.
- [ ] 3.3 `preview.playRange(start, end)` and the row play button. Verify: playing sentence 3 starts at its start and stops within a fraction of a second of its end; playing another sentence or leaving the step stops it.
- [ ] 3.4 States: "being transcribed" / "finding footage" fill in by themselves when ready; no-speech reel shows the message with add text and search. Verify by uploading the three test narrations at once and opening the third while it waits, and with a silent scratch file for no speech.

## 4. Step 3: Edit and export

- [ ] 4.1 `edit.js`: preview, timeline (cut and in-point dragging, split, move, remove), Look and export with progress and time left, moved from `editor.js`; pause the preview when step 3 is hidden. Remove `editor.js`. Verify: every clip tool works as before, the preview stops when switching to step 2, and an export completes with progress shown.
- [ ] 4.2 Export history from `GET /api/reel-generator/exports?project_id=`: newest first, date, file name, duration, "not found", Show in Finder; refreshed when an export finishes. Verify: export twice → two entries, newest first; move one file away in the scratch export folder → it shows "not found".
- [ ] 4.3 Cross-step check: correct a word in step 2 and swap its clip, go to step 3 → the preview shows the corrected subtitle over the new clip; press undo in step 3 → the clip swap is undone.

## 5. Reel switcher, narrow screens, docs

- [ ] 5.1 Reel switcher in the step bar: lists all reels, saves pending changes first, keeps the step. Verify: an edit on reel A followed immediately by switching to reel B on step 3 → A's change is saved and step 3 shows B.
- [ ] 5.2 Narrow-screen rules (≤820px) for the step bar, sentence rows and step 3. Verify at 375×812 in light and dark: no sideways scrolling, every step usable; then reset the viewport.
- [ ] 5.3 README: rewrite the Reel Generator how-to around the three steps. Regression on the scratch server: upload, transcribe, suggest, edit, export, cancel, delete, Footage Analyzer and Download Any Content still load, no console errors. Restore the parent `launch.json` and stop the test server.

## Workflow follow-up

- Archive `add-reel-generator`, then `reel-generator-database`, before archiving this change.
