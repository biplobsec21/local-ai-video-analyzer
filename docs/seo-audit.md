# SEO generation audit

Audit of the Reel Generator's YouTube SEO script (`app/reelgen/seo.py`): the prompts, the code around them, and
whether the approach is the right one. Done on 14 December 2026 with the model the app uses
(`qwen3-vl:4b-instruct`, through Ollama).

## Verdict

**The direction is right. The prompts were mostly fine. The weak points were in what the script fed the model and
what it trusted from it.**

- The four steps (plan → look up real searches → write → check) are a sound way to write metadata for search.
- The rules in the prompts match YouTube's published limits and guidance.
- The real problems were around the prompts:
  - The footage's labels were given to the model as context, and they became tags and topics.
  - The main search phrase was the model's guess and was never compared with the real searches that had just been
    looked up.
  - Every word of the model's own plan was treated as "what the video is about".
  - The model retyped Arabic and sometimes corrupted it.
- I fixed these. The details and the before/after results are below.

One limit to keep in mind: metadata helps a video get found in **search**. The Shorts feed, where most Shorts views
come from, ranks on what viewers do (YouTube Studio reports "viewed vs swiped away"; the weights are not public).
This script cannot improve that. The first seconds of the reel do.

## What the script does

| Step | What happens | Model calls |
|---|---|---|
| 1. Plan | The model reads the narration and writes the topic, audience, main search phrase, related phrases, named things, questions and search seeds. | 1 |
| 2. Research | The seeds are looked up in YouTube's and Google's search suggestions. | 0 (10+ small web requests) |
| 3. Write | The model writes 3 titles, a description, tags, hashtags and chapter names in one request. | 1 (plus 1 when chapter names are asked again) |
| 4. Check | A checklist of rules is shown in the panel. | 0 |

On this Mac the old code took 14–16 seconds per reel. The new code took 13–27 seconds in the final runs (one earlier run took 39 seconds).

## What was already good

- **Grounding.** Everything is written from the transcript, and the prompts say so.
- **Real search data.** Using autocomplete suggestions is the best free signal of what people type.
- **Privacy.** Only short search phrases leave the Mac.
- **Limits.** Title 100, description 5,000 and tags 500 characters are YouTube's own limits.
- **Anti-filler rules.** The style rules and the cleanup of hype words work.
- **Research in other languages.** I tested the lookup in Arabic, Urdu, Bangla and English: all returned
  suggestions correctly.

## Findings and fixes

Severity is my judgement of the effect on the published metadata.

| # | Finding | Evidence | Severity | Fix |
|---|---|---|---|---|
| 1 | **Footage labels leaked into the SEO.** The prompt included "Footage shown: mosque, storm…". The model used these as the video's subject. | Your reel 20 (good days after hardship) had the tags `mosque`, `sunrise`, `storm`, `mountain`, `fajr` and the description line "Allah Almighty. Mosque. Sunrise. Storm. Mountain. Fajr. Dua." Reel 9 had `mosque interior`, `storm night`, `mosque architecture`. | High | The footage is no longer given to the model. A named thing the narration never says is dropped. |
| 2 | **The main phrase was never checked against the real searches.** The title, first line, first tag and first hashtag are all built on it. | Reel 9's main phrase was "Trust Allah everything". The lookup had found the real search "trust allah for everything", but the plan kept the guess. | High | After research, a real search that says the same thing (three quarters of the words in common) replaces the guess. The panel shows *a real search* or *the AI's guess*, and a new check reports it. |
| 3 | **The plan's own words were trusted as the topic.** Tags and searches were filtered against the plan, so a mistake in the plan passed every filter. | A test reel about the first Friday of Muharram got "… في رمضان" (in Ramadan) as a related phrase, then three Ramadan tags. | High | A word of the plan now counts only if it is said in the narration (in some spelling), is in the main phrase, or appears in two or more of the plan's phrases. |
| 4 | **The model corrupts Arabic when retyping it.** | In 3 of 4 runs on one Arabic test reel, "تشرح صدورنا" became "تشير صدورنا", "تشرف صدورنا" or "صدرانا", once with wrong vowel marks added. The single run of the old code on that reel was accurate, so I can't say how often the old code did this. | High for dua content | For Arabic, Urdu, Bangla and Hindi narrations of 900 characters or less, the description quotes the narration exactly as transcribed. The model writes only the first line and the closing question. Vowel marks it adds are removed. |
| 5 | **The first title was used, not the best.** | The model writes 3 options; the code took option 1 whatever it was. | Medium | The options are scored on the rules (main phrase early, 20–70 characters, a real search in it, no hype, not another reel's title) and the best one is used. |
| 6 | **No retry when a rule failed.** A weak result was only reported. In bulk runs nobody reads each one. | Design. | Medium | One repair: a failing title or description is written once more with exactly the failed rule asked for, and kept only if it then passes. No extra request when the first result is fine. |
| 7 | **Hashtags were whole sentences joined together.** A hashtag is a topic page; a unique long one leads nowhere. | `#gooddaysafterharddays`, `#duaafterfajrprayer`, a 6-word Arabic one. | Medium | Hashtags are one to three words. Longer ones are dropped and replaced from short tags and named things. |
| 8 | **Search lookup gave up on long phrases.** | "دعاء للراحة في كل خطوات الحياة" returned 0 suggestions; its first two words returned 10. | Medium | A seed with no suggestions is tried again with its first three, then two, words. |
| 9 | **Context window could cut the narration without warning.** Every request used 4,096 tokens. | Measured: 1,236–1,809 prompt tokens for your reels (17–36 s), plus 1,600 reserved for the answer. That fits. By my estimate a narration over about 90 s in English or 60 s in Urdu or Arabic would not: Urdu cost about 1 token per character in the measurement. | Low today, high for longer reels | The window now grows in steps of 4,096 when the prompt needs it. A reload costs about 1 second (measured). |
| 10 | **Chapter names in English under an Arabic description.** | Two test runs. | Medium | Such a name is asked again. If it stays English, no chapters are written. |
| 11 | **No protection against repeating a title across reels.** | Design. A channel of similar reminders will produce the same title twice. | Medium | The writer is shown your other reels' titles on the same subject. A new check flags a repeated title. |
| 12 | **Keyword-list lines and a pasted second copy of the narration** in descriptions. | Reel 20 (list line); one test run (narration twice). | Medium | Both are removed during cleanup. |
| 13 | **Tag count pushed over quality.** The check wanted at least 8 tags; the prompt asked for 10–18. | YouTube: tags play a minimal role, mostly for misspellings. | Low | The prompt asks for 8–15 and puts other spellings first. The check accepts 5 or more. One-word tags stay only when the word is in the main phrase or a real search. |
| 14 | **File-name noise in the prompt.** | The reel name "[73K_views][1005542272324459]" was sent as context. | Low | Bracketed numbers and emojis are stripped from the name; it is left out if no words remain. |
| 15 | **Title case rule not enforced.** | "Good days after hard days: Allah opens doors". | Low | English titles are put in headline case. Other languages are left as written. |
| 16 | **The checklist judged tags without the narration**, so it disagreed with the writer about the same tag. | In a dry run on reel 9, a tag passed when written and then failed in the checklist. | Low | The checklist now gets the narration too. |
| 17 | **A hashtag tip was inaccurate.** It said "the first 3 show above the title". | YouTube Help: up to three hashtags it considers most engaging appear by the title. | Low | Tip corrected. |

## Before and after

### Your reel 20 ("Good days")

The "after" is a dry run: I ran the new code on the reel's transcript and its saved search results, read-only, and
saved nothing. **Your saved SEO is unchanged.**

| | Before (saved in the app) | After (dry run) |
|---|---|---|
| Title | Good days after hard days: Allah opens doors | Allah Opens Doors After Hard Days |
| Tags not about the video | mosque, sunrise, storm, mountain, fajr, duaa | none |
| Description | Narration, then "Allah Almighty. Mosque. Sunrise. Storm. Mountain. Fajr. Dua.", then "What day will you forget your pain?" | Narration in three sentences, then "What day did you feel broken, and what day did you forget it?" |
| Hashtags | #gooddaysafterharddays #allahopensdoors #allahwillopendoors #allahwillsaveyou | #allahopensdoors #AllahAlmighty #gooddays |
| Main phrase | "good days after hard days" (unchecked guess) | Same phrase, marked as the AI's guess; the real search "allah opens doors" is offered and leads the title |

### Your reel 9 ("Trust Allah")

| | Before | After (dry run) |
|---|---|---|
| Tags not about the video | pray to god when sad, dua to allah during storm, mosque interior, storm night, dua after storm, mosque architecture | none |
| Description | Included "He's there in the mosque, in the storm, in your heart" (never said) | Only what is said |
| Hashtags | #trustallah #dua #mosque #stormnight #shorts | #trustallahalways #TrustAllah #AllahKnows #DuaToAllah |

### Test reels (final run through the app)

| Reel | Language | Old checklist | New checklist | Main phrase |
|---|---|---|---|---|
| Dua after Fajr | English | 12 of 12 | 14 of 14 | "dua after Fajr prayer", a real search |
| Dua of trust | Arabic | 12 of 12 | 14 of 14 | Old: "دعاء للهدوء والراحة" (invented). New: "دعاء لطلب التوفيق", a real search |
| First Friday of Muharram | Arabic | 12 of 12 | 14 of 14 | "دعاء ليلة الجمعة من محرم", a real search |

The old checklist passed 12 of 12 while the results had an invented main phrase and English chapter names under
Arabic text. It could not see those problems. The two new checks cover the main phrase and repeated titles.

## Guardrails added afterwards

So these faults can't come back unnoticed:

| Guard | What it does |
|---|---|
| `tests/test_reel_seo.py` | 47 tests, one group per finding above, using the bad answers the model really gave. No model, no network, under a second: `uv run python -m unittest discover -s tests`. |
| `bench/seo_check.py` | Writes SEO with the real model for five sample narrations (English, Arabic, Urdu) and lists every fault. For use after a prompt change and before a model change. 10 of 10 results were clean over two runs on `qwen3-vl:4b-instruct`. |
| Rules version | Each result is saved with the version of the rules (`store.SEO_RULES`, now 2). Older results show **SEO ↻** on the reel list and can be written again in one go; hand-edited SEO is left alone. |
| Occasions | A month, prayer, weekday or feast counts as the subject only when the narration says it, in any script. The tests found that the "two mentions" rule of finding 3 let a twice-repeated wrong month through; this closes it. The main phrase is checked the same way. |
| Spelling | Chapter names and thumbnail texts typed by the model in Arabic, Urdu, Bangla or Hindi are kept only when every word is in the narration. Otherwise the narration's own words are used, or no chapters are written. |
| Faults the check itself found | Its Urdu sample showed three more: the first line repeated the whole narration ("۔" was not treated as a sentence end); a title carried a Hindi-script word inside Urdu text; and when the repeated first line was removed nothing replaced it. All three are fixed and tested: the main phrase now leads a quoted description, and words in a third script are removed. |

### Found when the two real reels were rewritten

Rewriting reels 9 and 20 with the new rules showed three more faults, all fixed and tested:

- **Tags for a song.** Reel 20 got "good days lyrics" and `#gooddayslyrics`: real searches, but for a song named
  "Good Days". "Lyrics" was treated as a harmless add-on. It and similar words (song, trailer, episode…) now count
  only when the narration says them, and a hashtag is never made from a search with an add-on.
- **A title of 77 characters** that the one rewrite didn't shorten. A shorter title is now made when every option
  is too long.
- **Three sentences saying the same thing** at the end of a description. Repeats are now removed sentence by
  sentence, not only line by line.

## What is still weak

- **The model is small.** A 4-billion-parameter vision model is doing the writing. It is the main limit on
  quality, most of all in Arabic. Its output varies from run to run: the same reel gave a good title in one run and
  a redundant one in the next.
- **Chapter names in Arabic** are often the opening words of each part, or vague ("الإفادة والفرج"). YouTube also
  does not say that it shows chapters on Shorts.
- **Named things in Arabic plans** still include ordinary words ("the steps", "tomorrow"). They are shown in the
  panel but no longer become tags.
- **One-off synonyms are dropped.** The rule that stopped "Ramadan" also drops a correct synonym the plan uses
  only once (for example "namaz" for prayer). I chose accuracy over reach here.
- **A niche phrase may have no real search.** The check then says so and offers the nearest real one. That is
  honest, not a failure.

## What was not tested

- **The effect on views or ranking.** Nothing here can measure it. Only published reels can.
- **Bangla and Hindi narrations end to end.** Urdu is now covered by one sample in `bench/seo_check.py` (clean in
  both runs, though its titles read like strings of keywords). Bangla and Hindi follow the same rules but were not
  run.
- **The repair pass with the real model.** It never triggered in the real runs, because nothing failed. I tested it
  with a stand-in writer: it rewrites the failing part, keeps a result that passes, and keeps the first result
  when the rewrite is no better.
- **Repeated titles with the real model.** The check and the scoring are tested; no test reel shared a subject
  with another, so the "titles your other videos already have" prompt line was not exercised.
- **The bigger context window on a long narration.** The calculation is tested; no long narration was run.

## Recommendations

These need your decision. I did none of them.

1. **Write the SEO again for reels 9 and 20** (Write everything again). Their saved SEO still has the footage words.
2. **Try a larger text model.** This Mac has 24 GB of memory and only two small models installed. The app reads
   the model name from the `TEXT_MODEL` setting, so a larger multilingual text model from Ollama's library (for
   example `qwen3:8b` or `gemma3:12b`, neither tested here) can be tried without code changes. This is the change
   most likely to improve wording, chapter names and Arabic.
3. **Check chapters on one published Short.** If YouTube shows no chapters there, the timestamp lines add nothing
   and could be turned off for reels under 60 seconds.
4. **Put effort into the first two seconds of each reel.** For Shorts that decides reach more than any metadata.

## Sources

- [YouTube Help: Add tags to your videos](https://support.google.com/youtube/answer/146402?hl=en): tags play a
  minimal role; title, thumbnail and description matter more; excessive tags are against policy.
- [YouTube Help: Video chapters](https://support.google.com/youtube/answer/9884579?hl=en): at least three
  timestamps in order, the first at 0:00, each chapter at least 10 seconds. It does not mention Shorts.
- [YouTube Help: Hashtags](https://support.google.com/youtube/answer/6390658?hl=en): up to three hashtags appear by
  the title; over 60 and all are ignored; misleading hashtags can get a video removed.
- [TechCrunch: YouTube demystifies the Shorts algorithm](https://techcrunch.com/2023/08/25/youtube-demystifies-the-shorts-algorithm-views-and-answers-other-creator-questions/)
  and [Search Engine Journal](https://searchenginejournal.com/youtube-explains-how-shorts-algorithm-works/494953):
  on how Shorts are recommended. YouTube Studio reports "viewed vs swiped away" for Shorts; thresholds and weights
  are not published.
