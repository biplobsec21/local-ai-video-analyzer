# Spec Delta

## Purpose

Turns each project's main audio into a timed transcript (segments and word timings) on this Mac, which drives footage suggestions, clip timing and animated subtitles.

## ADDED Requirements

### Requirement: Uploads are transcribed in a background queue
Each new project SHALL be transcribed automatically, one at a time, in a background queue that keeps running while the user works elsewhere in the app. Transcription SHALL run locally; audio SHALL NOT be sent to any online service.

#### Scenario: Bulk uploads queue up
- **WHEN** five files are uploaded at once
- **THEN** they are transcribed one after another and each project's stage updates as it finishes

#### Scenario: Restart mid-queue
- **WHEN** the app is restarted while projects are waiting or being transcribed
- **THEN** after the restart the unfinished projects are transcribed without the user uploading them again

### Requirement: Transcript has segment timestamps
A finished transcript SHALL contain the detected language and an ordered list of segments, each with start time, end time (seconds) and text, covering the speech in the whole file. Segment times SHALL NOT overlap and SHALL lie within the audio length.

#### Scenario: Timestamped segments
- **WHEN** a 45-second narration with speech is transcribed
- **THEN** the transcript lists segments in time order, each with start and end inside 0–45 s and its spoken text

#### Scenario: No speech
- **WHEN** the uploaded file has no speech (music or silence only)
- **THEN** the project is marked as having no speech, and the user can still add footage and text by hand

### Requirement: Transcript has word timings
Each segment SHALL include its words with start and end times, so subtitles can highlight word by word. Words SHALL stay in spoken order, including right-to-left languages such as Arabic and Urdu.

#### Scenario: Word timings for subtitles
- **WHEN** a segment "Welcome to the holy city" is transcribed
- **THEN** it holds five words, each with its own start and end time inside the segment

#### Scenario: Bangla narration
- **WHEN** a Bangla narration is transcribed
- **THEN** the more accurate Bangla model is used, as in Footage Analyzer, and words keep their order

### Requirement: Transcript can be corrected by hand
The user SHALL be able to edit segment text, split and merge segments, and adjust segment and word times. Corrections SHALL be saved and SHALL NOT be overwritten unless the user explicitly asks to transcribe again.

#### Scenario: Fix a misheard word
- **WHEN** the user changes "Makka" to "Makkah" in a segment
- **THEN** the subtitle preview and export show "Makkah", and the change remains after reopening the project

#### Scenario: Transcribe again
- **WHEN** the user chooses "Transcribe again" and confirms that corrections will be lost
- **THEN** the project returns to the queue and the old transcript is replaced when it finishes

### Requirement: Transcript can be exported
The user SHALL be able to download the transcript as SRT (segments), word-level SRT, and plain text with `[HH:MM:SS --> HH:MM:SS]` lines.

#### Scenario: Download SRT
- **WHEN** the user downloads the SRT of a transcribed project
- **THEN** the file holds one numbered cue per segment with its times and text, reflecting any corrections
