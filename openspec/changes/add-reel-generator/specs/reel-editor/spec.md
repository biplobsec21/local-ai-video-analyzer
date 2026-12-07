# Spec Delta

## Purpose

Gives the user one editor panel that loads a project's main audio, chosen footage and timed subtitles together, lets them adjust timing and the look, and plays the reel as it will be exported.

## ADDED Requirements

### Requirement: Editor loads all project resources
Opening a transcribed project SHALL show the editor with a preview player and a timeline of three tracks: the main audio (with waveform), the footage clips, and the subtitles, all on one time scale matching the main audio's length.

#### Scenario: Open a ready project
- **WHEN** the user opens a project whose footage suggestions are ready
- **THEN** the editor shows the audio waveform, one footage clip per segment lined up with its segment, and the subtitle blocks with their text

### Requirement: Footage fills the whole reel
The footage track SHALL cover the reel from start to end with no black gaps. Each clip SHALL by default span its segment's time; gaps between segments SHALL be covered by extending a neighbouring clip. A clip shorter than its span SHALL be filled by slowing it down to a limit and otherwise by looping it.

#### Scenario: Pause between segments
- **WHEN** there is a 1.2-second pause between segment 2 and segment 3
- **THEN** a neighbouring clip extends over the pause and the preview shows no black frames

#### Scenario: Short clip
- **WHEN** a 2-second clip is assigned to a 6-second segment
- **THEN** the preview fills the 6 seconds with that clip without a black gap

### Requirement: User can adjust clips on the timeline
The user SHALL be able to move clip boundaries, choose which part of a source clip is used (in-point), reorder clips, split a clip, remove a clip (the neighbour fills its time), and add a clip from suggestions or search at the playhead.

#### Scenario: Trim the in-point
- **WHEN** the user drags a clip's in-point to start 3 seconds into the source video
- **THEN** preview and export use the source from 3 seconds onward for that clip

#### Scenario: Remove a clip
- **WHEN** the user removes the clip of segment 5
- **THEN** the neighbouring clip extends over segment 5's time

### Requirement: Footage is always silent
Footage clips SHALL be muted in the editor preview and SHALL never add sound to the reel. The only sound SHALL be the project's main audio.

#### Scenario: Clip with its own sound
- **WHEN** a chosen clip has a loud soundtrack
- **THEN** only the narration is heard in the preview

### Requirement: Subtitles are animated word by word
The subtitle track SHALL show the transcript in short groups of words (default up to 3, breaking at pauses and sentence ends), with the word being spoken highlighted and briefly enlarged ("pop") and each group fading in. The preview SHALL match the exported subtitles in text, grouping and timing.

#### Scenario: Word highlight follows speech
- **WHEN** the preview plays a group "Welcome to Makkah"
- **THEN** "Welcome", "to" and "Makkah" are highlighted in turn at their word times

#### Scenario: Edited text in subtitles
- **WHEN** the user corrects a word in the transcript
- **THEN** the subtitle preview shows the corrected word at once

### Requirement: Settings control the look
The editor SHALL provide project settings for aspect ratio, clip fit, subtitle style, transitions, motion and colour look, applied to both preview and export, with saved defaults for new projects.

#### Scenario: Available settings
- **WHEN** the user opens the settings panel
- **THEN** it offers aspect 9:16 1080×1920 (default), 1:1 1080×1080 or 16:9 1920×1080; fit as fill and crop (default) or fit with blurred background; subtitle font, size, text and highlight colour, outline, position, words per group and pop on/off; transition cut (default) or crossfade with duration; motion none or gentle zoom (Ken Burns); and look none, warm, cool, vivid or black and white

#### Scenario: Change subtitle style
- **WHEN** the user sets the highlight colour to green and position to middle
- **THEN** the preview shows green highlights in the middle of the frame, and the export matches

#### Scenario: Defaults for new projects
- **WHEN** the user saves the current settings as default and uploads a new file
- **THEN** the new project starts with those settings

### Requirement: Reel plays in the panel
The user SHALL be able to play, pause, seek and scrub the reel in the editor, with footage, subtitles and audio in sync, before exporting. Clicking a segment or clip SHALL move the playhead to it.

#### Scenario: Seek and play
- **WHEN** the user clicks the subtitle block of segment 6 and presses play
- **THEN** playback starts at segment 6 with the matching clip, subtitle and narration in sync

### Requirement: Editor changes can be undone
The editor SHALL support undo and redo of timeline, transcript and settings changes made in the current session.

#### Scenario: Undo a removed clip
- **WHEN** the user removes a clip and then presses undo
- **THEN** the clip is back in its place with its previous timing
