# Spec Delta

## Purpose

Renders a finished project into a standard MP4 reel on this Mac: chosen footage without its sound, the main audio, the chosen effects and burned-in animated subtitles.

## ADDED Requirements

### Requirement: Export produces a standard MP4
Exporting SHALL produce an MP4 with H.264 video and AAC audio at the project's size, 30 frames per second, playable in common players and accepted by social platforms. Its length SHALL equal the main audio's length (within one frame).

#### Scenario: Export a 9:16 reel
- **WHEN** the user exports a 52-second project set to 9:16
- **THEN** a 1080×1920 H.264/AAC MP4 of 52 seconds is created

### Requirement: Footage sound is removed in the export
The exported file SHALL contain only the project's main audio. No sound from any footage clip SHALL be included.

#### Scenario: Clips with sound
- **WHEN** a project uses clips that have their own audio tracks
- **THEN** the exported audio is identical in content to the main audio and has no clip sound mixed in

### Requirement: Export matches the editor
The export SHALL use the same clips, in-points, timing, effects and subtitle text, grouping, timing and style as the editor preview.

#### Scenario: Subtitles burned in
- **WHEN** the project is exported
- **THEN** the video shows the animated word-by-word subtitles with the chosen style at the same times as in the preview

#### Scenario: Effects applied
- **WHEN** crossfade transitions and the warm look are selected
- **THEN** the export has crossfades between clips and the warm colour look

### Requirement: Export runs in the background with progress
Export SHALL run as a background job showing progress and remaining time. It SHALL be possible to cancel it, and the app SHALL stay usable meanwhile. Several export requests SHALL queue and run one at a time.

#### Scenario: Cancel export
- **WHEN** the user cancels an export at 40%
- **THEN** the job stops, the partial file is removed, and the project returns to ready to edit

#### Scenario: Export several projects
- **WHEN** the user exports three projects
- **THEN** they render one after another, each showing its own progress

### Requirement: User chooses where the reel is saved
The user SHALL be able to choose the output folder with the app's folder picker (remembered between exports). The default file name SHALL be the project name. An existing file SHALL NOT be overwritten; a numbered name SHALL be used instead. When done, the app SHALL show the file and offer to reveal it in Finder.

#### Scenario: Name already taken
- **WHEN** `Makkah night.mp4` already exists in the output folder
- **THEN** the reel is saved as `Makkah night (2).mp4`

### Requirement: Missing footage or tools are reported before rendering
Before rendering, the system SHALL check that every clip's file exists and that a video tool able to burn subtitles is installed. If not, it SHALL NOT start, and SHALL name the missing clips or explain how to install the tool.

#### Scenario: Drive unplugged
- **WHEN** some chosen clips are on a drive that is not connected
- **THEN** export does not start and the user sees which clips are missing, and can reconnect the drive or swap those clips

#### Scenario: Subtitle renderer missing
- **WHEN** the installed ffmpeg cannot render animated subtitles
- **THEN** export does not start and the user is told to install the full ffmpeg build (`brew install ffmpeg-full`)
