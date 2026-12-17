# Proposal

## Why

The Reel Generator has a list page and a separate editor whose side panel splits one job, choosing what each sentence says and shows, across two tabs (Transcript and Footage), while the preview, timeline and look settings compete for the rest of the screen. Working through a batch of narrations means bouncing between the list and the editor. The user wants the work laid out as the three stages it really has, adding narrations, fixing each sentence's text and footage, then finishing and exporting, with one stage on screen at a time.

## What Changes

- The tool becomes three steps shown one at a time, with a step bar at the top: **1 Narrations**, **2 Transcript and footage**, **3 Edit and export**. **BREAKING** (UI only): the separate list page and the editor's Transcript and Footage tabs go away; addresses `#/p/<id>` keep working and open step 3.
- **Step 1, Narrations**: the drop zone and the full reel list with stages, progress and actions (retry, rename, delete, export, Show in Finder), as today. Choosing a reel opens it in step 2.
- **Step 2, Transcript and footage**: one row per sentence with its editable text and times, a button to hear that sentence of the narration, its chosen clip and the other suggestions (use, add, refresh), plus library search. Sentence tools (split at cursor, merge, delete, add text, transcribe again, downloads) move here. While a reel is still being transcribed or matched, this step shows that and fills in by itself.
- **Step 3, Edit and export**: the preview, the timeline with the clip tools (cut dragging, which part plays, split, move, remove), the look settings, export with progress, and the list of this reel's earlier exports (from the export records added by `reel-generator-database`).
- The step bar shows the current reel and lets the user switch to another reel without going back to step 1, staying on the same step.
- The address holds the reel and step (`#/`, `#/p/<id>/sentences`, `#/p/<id>/edit`), so reload and back/forward return to the same place.
- Autosave, undo/redo, the conflict notice and the lock while suggestions run work the same in steps 2 and 3, over one shared reel state.
- No server or export changes beyond reading the export records API.

## Capabilities

### New Capabilities
- `reel-workspace`: How the Reel Generator's screens are organised: the three steps, what each one holds, moving between steps and reels, and what the address remembers.

### Modified Capabilities
_None._ The behaviours in `reel-projects`, `reel-transcription`, `reel-footage-matching`, `reel-editor` and `reel-export` (from the unarchived `add-reel-generator` change) are kept; only where they appear on screen changes, which `reel-workspace` describes. `add-reel-generator` should be archived before this change.

## Impact

- `app/static/tools/reel-generator/`: `index.html` (three step sections and the step bar), `reel.js` (router and step 1), `editor.js` split into shared reel state, step 2 (`sentences.js`) and step 3 (preview, timeline, look, export), `reel.css` (step bar, sentence rows, responsive rules). `preview.js` gains a way to play one sentence of the narration.
- Uses `GET /api/reel-generator/exports?project_id=` from `reel-generator-database`, so that change lands first.
- `README.md`: the Reel Generator how-to is rewritten around the three steps.
- No new packages, no server changes.
