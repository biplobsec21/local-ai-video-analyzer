# Spec Delta

## Purpose

Keeps a durable, queryable record of every reel (its sentences and clips as they are now) and of every exported file (exactly what went into it), linked to the footage library and downloads by file fingerprint, so later features such as SEO content can read them without depending on the editor.

## ADDED Requirements

### Requirement: Reel content is stored per sentence and per clip
The system SHALL store each reel's sentences and timeline clips as individual records, not as one block of data on the reel. The editor, list page and export SHALL behave as before.

#### Scenario: What is stored
- **WHEN** a reel is saved
- **THEN** each sentence record holds its position, start and end time, text, edited flag, word timings, and AI keywords and category, and each clip record holds its position, start and end time, in-point, sentence (if any), whether it was picked by hand, its library video and that video's fingerprint

#### Scenario: Corrected text is queryable
- **WHEN** the user corrects a word in sentence 2 of a reel and the change is saved
- **THEN** the stored record for sentence 2 holds the corrected text and is marked as edited, and the other sentences are unchanged

#### Scenario: Clips are queryable
- **WHEN** a reel's timeline has three clips
- **THEN** there are three clip records for that reel, in timeline order, each naming its library video and fingerprint

#### Scenario: Editor unchanged
- **WHEN** the user opens, edits, reloads and exports a reel after this change
- **THEN** the transcript, clips, timings and settings appear and save exactly as they did before

### Requirement: Footage links survive the library being re-imported
Each clip SHALL keep the fingerprint of its library video (size plus sampled bytes, the same as Footage Analyzer and Download Any Content). When a reel is loaded or exported and a clip's library video is missing or no longer has that fingerprint, the system SHALL use the analyzed library video that has the fingerprint, if there is one.

#### Scenario: Video re-imported under a new id
- **WHEN** a library video used in a reel is removed from the library and imported again, getting a new id
- **THEN** the reel's clip points to the re-imported video and the reel still previews and exports with it

#### Scenario: Video really gone
- **WHEN** no library video has the clip's fingerprint
- **THEN** the clip is reported as missing, as before

### Requirement: Every successful export is recorded
When an export finishes successfully the system SHALL record it with: the file's path and name, its fingerprint, size, duration, width, height and frame rate, the reel's name, language and full text, the look settings, the reel version it was made from, and the time. Failed and canceled exports SHALL NOT create export records.

#### Scenario: Export recorded
- **WHEN** the user exports a reel to `Makkah night.mp4`
- **THEN** an export record exists with that path, the file's fingerprint, size and duration, 1080×1920, the reel's language and full text, and its look settings

#### Scenario: Canceled export not recorded
- **WHEN** the user cancels an export
- **THEN** no export record is created

#### Scenario: Two exports of one reel
- **WHEN** the user exports a reel, edits it and exports it again
- **THEN** there are two export records for that reel, each with the text and settings of its own moment

### Requirement: Export records are frozen
Each export record SHALL keep its own copy of the sentences and clips that went into the file, including each clip's library file name, category, subcategory, tags and description at export time. Later edits to the reel and later changes to the library SHALL NOT change an export record.

#### Scenario: Edit after export
- **WHEN** the user corrects a word after exporting
- **THEN** the export record still has the text as it was exported, and the reel has the corrected text

#### Scenario: Library tags change after export
- **WHEN** a library video's tags are changed after it was used in an export
- **THEN** that export's clip record still shows the tags it had at export time

### Requirement: Export records outlive the reel
Deleting a reel SHALL remove the reel, its sentences, clips, suggestions, jobs and its own folder, but SHALL keep its export records (with their frozen sentences and clips), with the link to the reel left empty.

#### Scenario: Delete an exported reel
- **WHEN** the user deletes a reel that was exported twice
- **THEN** the reel disappears from the list, and both export records are still listed with their files, text and clips

### Requirement: Records join the library and downloads by fingerprint
Clip records and export clip records SHALL carry the library video's fingerprint, and export records SHALL carry the exported file's fingerprint, so that `reels.db` can be joined with `library.db` and `downloads.db` on fingerprints, and an exported file can be identified after it was moved or renamed.

#### Scenario: Footage traced to its download
- **WHEN** an exported reel used a clip that was downloaded with Download Any Content and analyzed in Footage Analyzer
- **THEN** joining the export's clips with `downloads.db` files on fingerprint returns that clip's original post

#### Scenario: Exported file moved
- **WHEN** the user moves an exported MP4 to another folder
- **THEN** the file's fingerprint still matches its export record

### Requirement: One ready row per reel and per export
The database SHALL provide a read-only view with one row per reel (current state) and one with one row per export (frozen state), each giving the name, language, full text, duration, number of sentences and clips, and the distinct categories and tags of the footage used, plus for exports the file path and fingerprint.

#### Scenario: Read export summary
- **WHEN** a script selects from the per-export view
- **THEN** each export appears once with its full text, language and the categories and tags of its footage

### Requirement: Exports can be read through the API
The API SHALL list export records newest first, optionally for one reel, with paging, and SHALL return one export with its frozen sentences and clips. Each export SHALL say whether its file still exists at the recorded path. These endpoints SHALL only read.

#### Scenario: List exports of a reel
- **WHEN** a client requests the exports of reel 7
- **THEN** it gets that reel's export records, newest first, each with its file path, whether the file exists, its date, duration and language

#### Scenario: Export detail
- **WHEN** a client requests one export
- **THEN** it gets the record with its sentences (text, times) and clips (library video, fingerprint, category, tags, timing)

### Requirement: Upgrading keeps existing reels
On first start after this change the system SHALL back up `reels.db`, move every existing reel's sentences, keywords and clips into the new records, and record each earlier successful export whose job is in the database as an export marked as backfilled. Reels SHALL look and behave the same afterwards. The upgrade SHALL run once; if it fails, the database SHALL be left as it was and the reason reported.

#### Scenario: Existing reel after upgrade
- **WHEN** the app starts with a `reels.db` from before this change containing an edited reel
- **THEN** a backup copy of the old database exists, and the reel opens with the same sentences, corrections, clips and settings

#### Scenario: Earlier export backfilled
- **WHEN** a reel had been exported before the upgrade
- **THEN** an export record exists for that file, marked as backfilled, with the reel's content at upgrade time

#### Scenario: Upgrade runs once
- **WHEN** the app is restarted again after a successful upgrade
- **THEN** no further backup is made and the data is unchanged
