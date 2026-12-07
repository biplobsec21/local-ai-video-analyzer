# Spec Delta

## Purpose

Finds footage in the analyzed library that fits what each part of the narration is about, using a local AI model, and lets the user search the library to choose or swap clips.

## ADDED Requirements

### Requirement: Local AI extracts visual keywords per segment
After transcription, the system SHALL ask the local AI text model, for each segment, for short visual keywords and a library category that would illustrate it, taking nearby segments into account. No transcript text SHALL be sent to an online service.

#### Scenario: Keywords for a segment
- **WHEN** a segment says "Pilgrims walk around the Kaaba at night"
- **THEN** the segment gets keywords such as "kaaba", "pilgrims", "crowd", "night" and a fitting category

#### Scenario: AI model not running
- **WHEN** the local AI service is not reachable
- **THEN** the project waits with the message that the AI model is not running and continues by itself once it is back, and the user can still search and pick clips by hand meanwhile

### Requirement: Only analyzed library footage is suggested
Suggestions SHALL come only from library videos whose analysis is done and whose file still exists. Videos that are pending, failed, or whose file is missing SHALL NOT be suggested.

#### Scenario: Unanalyzed video excluded
- **WHEN** a library video matching the keywords is still waiting for analysis
- **THEN** it is not among the suggestions

### Requirement: Suggestions are ranked by match to the segment
For each segment the system SHALL rank analyzed videos by how well their tags, objects, atmosphere, category, subcategory, scene and description match the segment's keywords, and SHALL show the best matches (at least five where available), each with thumbnail, duration and the matched terms.

#### Scenario: Ranked suggestions
- **WHEN** suggestions are ready for a segment about the Kaaba at night
- **THEN** clips tagged "kaaba" and "night" rank above clips tagged only "mosque", and each shows which terms matched

#### Scenario: Nothing matches
- **WHEN** no analyzed clip matches any keyword of a segment
- **THEN** the segment is marked "no match" and the user is offered library search

### Requirement: A first clip is chosen automatically
When suggestions are ready, each segment SHALL get its top suggestion as the chosen clip, avoiding the same clip in neighbouring segments where another good match exists. The user SHALL be able to replace any chosen clip.

#### Scenario: Avoid repeating clips
- **WHEN** two neighbouring segments have the same top suggestion and other matching clips exist
- **THEN** the second segment gets a different clip

#### Scenario: Swap a clip
- **WHEN** the user picks another suggestion for a segment
- **THEN** the timeline uses the newly picked clip for that segment

### Requirement: User can search the library for footage
The user SHALL be able to search analyzed library videos by free text (matching name, folder, category, scene, description, transcript and tags) and by category, preview a result, and assign it to any segment or add it to the timeline.

#### Scenario: Manual search and assign
- **WHEN** the user searches "sunset drone" and assigns a result to segment 4
- **THEN** segment 4 uses that clip and the search results stay available for further picks

#### Scenario: Preview before choosing
- **WHEN** the user previews a search result or suggestion
- **THEN** the clip plays muted in place without changing the timeline

### Requirement: Suggestions can be refreshed
The user SHALL be able to ask for new suggestions for one segment or the whole project, for example after correcting the transcript or analyzing more footage. Clips the user picked by hand SHALL be kept unless the user asks to replace them too.

#### Scenario: Refresh keeps manual picks
- **WHEN** the user refreshes suggestions for the whole project after picking a clip by hand for segment 2
- **THEN** segment 2 keeps the hand-picked clip and the other segments get updated suggestions
