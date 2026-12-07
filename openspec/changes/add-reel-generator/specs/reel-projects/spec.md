# Spec Delta

## Purpose

Provides the Reel Generator tool inside the app and the reel projects it works on: each uploaded narration becomes a saved project that moves through transcribe, suggest, edit and export.

## ADDED Requirements

### Requirement: Reel Generator is a tool of the app
The app SHALL offer a third tool named "Reel Generator" in the sidebar and on the home page, next to Footage Analyzer and Download Any Content, opening at `/reel-generator`. The other tools SHALL keep working unchanged.

#### Scenario: Tool appears in navigation
- **WHEN** the user opens the app home page
- **THEN** a "Reel Generator" card and sidebar entry are shown, and choosing either opens `/reel-generator`

#### Scenario: Existing tools unaffected
- **WHEN** the user opens Footage Analyzer or Download Any Content after the change
- **THEN** they load and behave as before

### Requirement: Upload creates one project per file
The tool SHALL accept one or many audio or video files in one upload and SHALL create one reel project per file, with that file as the project's main audio. Files that are neither audio nor video SHALL be rejected with a message naming them.

#### Scenario: Bulk upload
- **WHEN** the user uploads three narration files at once
- **THEN** three projects appear in the project list, each named after its file and marked as waiting to be transcribed

#### Scenario: Unsupported file
- **WHEN** the upload includes a `.pdf` file together with two `.mp3` files
- **THEN** two projects are created and the user is told the `.pdf` was skipped because it is not audio or video

#### Scenario: Video upload used for its audio
- **WHEN** the user uploads an `.mp4` narration
- **THEN** the project uses only the sound of that file as the main audio, and its picture is not used in the reel

### Requirement: Project list shows each project's stage
The tool SHALL list all projects, newest first, each showing its name, duration, and stage: waiting, transcribing, transcribed, suggesting, ready to edit, exporting, exported, or failed with the reason.

#### Scenario: Progress through stages
- **WHEN** a project is transcribed and its footage suggestions finish
- **THEN** its stage in the list changes from transcribing to suggesting to ready to edit without reloading the page

#### Scenario: Failure is explained
- **WHEN** transcription of a project fails
- **THEN** the list shows the project as failed with a readable reason and offers to try again

### Requirement: Projects are saved and can be reopened
Every change to a project (transcript corrections, chosen clips, timing, settings) SHALL be saved automatically and SHALL survive an app restart. The user SHALL be able to open, rename and delete a project.

#### Scenario: Reopen after restart
- **WHEN** the user edits a project, restarts the app, and opens the project again
- **THEN** the transcript, chosen clips, timings and settings are as they left them

#### Scenario: Delete a project
- **WHEN** the user deletes a project and confirms
- **THEN** the project and its uploaded audio and working files are removed, while library footage files and already exported reels outside the project folder are not touched

### Requirement: Library is only read
The Reel Generator SHALL NOT change, move or delete library videos or their analysis. It SHALL only read them.

#### Scenario: Using a clip does not change the library
- **WHEN** a library clip is used in a reel and the reel is exported
- **THEN** the clip's file, tags and analysis in the library are unchanged
