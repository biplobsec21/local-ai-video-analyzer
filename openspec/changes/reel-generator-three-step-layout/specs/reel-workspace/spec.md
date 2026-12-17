# Spec Delta

## Purpose

Organises the Reel Generator into three steps shown one at a time, adding narrations, fixing each sentence's text and footage, and finishing and exporting, with a step bar to move between steps and reels.

## ADDED Requirements

### Requirement: Three steps, one visible at a time
The Reel Generator SHALL show exactly one of three steps at a time: 1 Narrations, 2 Transcript and footage, 3 Edit and export. A step bar at the top SHALL name the three steps, mark the current one, and let the user move to any step that is available.

#### Scenario: Move between steps
- **WHEN** the user is on step 2 for a reel and chooses "Edit and export" in the step bar
- **THEN** step 3 for the same reel is shown and steps 1 and 2 are hidden

#### Scenario: Steps that need a reel
- **WHEN** no reel is chosen
- **THEN** steps 2 and 3 are shown as unavailable in the step bar, with a hint to pick or add a narration

### Requirement: Step 1 lists and adds narrations
Step 1 SHALL hold the upload drop zone and the list of all reels with their stage, progress and actions (try again, rename, delete, export, show in Finder), updating by itself. Choosing a reel SHALL open it in step 2.

#### Scenario: Open a reel
- **WHEN** the user clicks a reel in the list
- **THEN** step 2 opens for that reel

#### Scenario: Upload from step 1
- **WHEN** the user drops three files on step 1
- **THEN** three reels appear in the list and are transcribed one after another, as before

### Requirement: Step 2 edits each sentence's text and footage together
Step 2 SHALL show one row per sentence with its text (editable), start and end time, a control that plays that sentence of the narration, the clip or clips now shown for it, and its other suggestions with actions to use one, add one at the sentence, or refresh the suggestions. It SHALL offer splitting at the cursor, merging with the next sentence, deleting, adding text, transcribing again, the transcript downloads, and a library search whose results can be used for the selected sentence.

#### Scenario: Fix a word and swap footage in one place
- **WHEN** the user corrects a word in sentence 3 and then uses another suggested clip for sentence 3
- **THEN** both changes are saved, and step 3's preview shows the corrected subtitle over the new clip

#### Scenario: Hear a sentence
- **WHEN** the user presses play on sentence 4
- **THEN** only that sentence of the narration plays, then playback stops

#### Scenario: Use a search result
- **WHEN** the user selects sentence 2, searches the library for "mosque" and uses a result
- **THEN** that result becomes sentence 2's clip

#### Scenario: Reel still being prepared
- **WHEN** the user opens step 2 for a reel that is being transcribed or matched
- **THEN** the step says so and shows the sentences and suggestions by itself when they are ready, without a reload

#### Scenario: Reel without speech
- **WHEN** the reel has no speech
- **THEN** step 2 says so and offers adding text and searching the library for footage

### Requirement: Step 3 finishes and exports the reel
Step 3 SHALL hold the preview player, the timeline with its clip tools (moving cuts, choosing which part of a clip plays, split, move, remove), the look settings, export with its progress, and the list of this reel's earlier exports with their date, file name, whether the file still exists, and show in Finder.

#### Scenario: Export from step 3
- **WHEN** the user exports from step 3
- **THEN** progress and time left appear in step 3, and when it finishes the new file is at the top of the reel's export list

#### Scenario: Earlier exports
- **WHEN** a reel was exported twice before and one file was since moved away
- **THEN** step 3 lists both exports, newest first, and marks the moved one as not found

### Requirement: Switch reels without leaving the step
On steps 2 and 3 the step bar SHALL show the current reel's name and let the user switch to another reel, staying on the same step. Unsaved changes SHALL be saved before switching.

#### Scenario: Switch reel on step 3
- **WHEN** the user on step 3 of reel A switches to reel B
- **THEN** reel A's last change is saved and step 3 opens for reel B

### Requirement: The address remembers reel and step
The page address SHALL identify the step and reel (`#/` for step 1, `#/p/<id>/sentences` for step 2, `#/p/<id>/edit` for step 3), so that reload and the browser's back and forward buttons return to the same step and reel. The earlier address `#/p/<id>` SHALL open step 3.

#### Scenario: Reload keeps the place
- **WHEN** the user reloads the page on step 2 of reel 7
- **THEN** step 2 of reel 7 is shown again

#### Scenario: Back button
- **WHEN** the user goes from step 1 to step 2 to step 3 and presses back twice
- **THEN** step 1 is shown

### Requirement: One reel state across steps 2 and 3
Edits made in step 2 and step 3 SHALL share one saved reel state: autosave, undo and redo SHALL cover changes from both steps, the "changed elsewhere" notice SHALL appear in either, and editing SHALL wait in both while footage suggestions are being made.

#### Scenario: Undo across steps
- **WHEN** the user swaps a clip in step 2, moves to step 3 and presses undo
- **THEN** the clip swap is undone

### Requirement: Steps work on narrow screens
Each step SHALL fit a phone-width window in one column, with the step bar shortened to fit, in light and dark mode.

#### Scenario: Phone width
- **WHEN** the window is 375 pixels wide
- **THEN** the step bar, and each step's content, are usable without sideways scrolling
