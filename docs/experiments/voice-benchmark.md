# Timebox voice recording sheet

Start with **01–12**. Use your phone’s recorder, not the Quick Tracking mic: real commands can change your day. Read only the middle column, at your usual speed and volume. Don't read the numbers. Leave a couple of seconds between lines if making one continuous recording. Pause naturally before “since” in 08. Don't redo a take just because you hesitated. If you say different words, note what you actually said.

One quiet take is enough to start. For a second pass, use the same lines with normal background noise, away from other people's conversations. Keep audio and transcripts outside the repo. No need to send any audio to a transcription service to make these recordings.

| ID | Say this | Expected decision |
| --- | --- | --- |
| 01 | I'm reading. | Reading 16:00 |
| 02 | I'm debugging Timebox. | Programming 16:00 |
| 03 | Track programming for the task Grokbot. | Programming 16:00 |
| 04 | I started writing fifteen minutes ago. | Writing 15:45 |
| 05 | I started writing fifty minutes ago. | Writing 15:10 |
| 06 | Stop tracking. | Stop 16:00 |
| 07 | Don't stop tracking. | No change |
| 08 | I've been reading since three thirty PM. | Reading 15:30 |
| 09 | Start tracking reading, actually writing, ten minutes ago. | Writing 15:50 |
| 10 | I started running at three thirty PM, sorry, three fifteen PM. | Running 15:15 |
| 11 | What am I tracking? | Assistant |
| 12 | Open Battle Plan. | Assistant |
| 13 | I'm on the MRT, commuting to work. | Commuting 16:00 |
| 14 | I'm doing strength training. | Strength Training 16:00 |
| 15 | I just started lunch. | Meals 16:00 |
| 16 | Switch to meditation. | Meditation 16:00 |
| 17 | Track journaling now. | Journaling 16:00 |
| 18 | Start programming on the task Timebox. | Programming 16:00 |
| 19 | Track writing, block named Weekly Wrap. | Writing 16:00 |
| 20 | Track programming, block called Grokbot. | Programming 16:00 |
| 21 | I began reading five minutes ago. | Reading 15:55 |
| 22 | Start tracking commuting from twenty minutes ago. | Commuting 15:40 |
| 23 | I've been meditating for half an hour. | Meditation 15:30 |
| 24 | I started running an hour and a half ago. | Running 14:30 |
| 25 | I finished ten minutes ago, stop tracking. | Stop 15:50 |
| 26 | Start tracking writing at two oh five PM. | Writing 14:05 |
| 27 | Start tracking writing at two fifty PM. | Writing 14:50 |
| 28 | I've been coding since eleven forty AM. | Programming 11:40 |
| 29 | Track reading from one PM to two PM. | Reading 13:00-14:00 |
| 30 | Record running from nine fifteen AM to nine fifty AM. | Running 09:15-09:50 |
| 31 | Stop tracking at three forty five PM. | Stop 15:45 |
| 32 | Track strength training from noon to one PM. | Strength Training 12:00-13:00 |
| 33 | Start tracking, um, reading. | Reading 16:00 |
| 34 | I'm, I'm writing now. | Writing 16:00 |
| 35 | Track running, no, I mean commuting. | Commuting 16:00 |
| 36 | Stop tracking five, sorry, fifteen minutes ago. | Stop 15:45 |
| 37 | Start writing at two PM, actually make that three PM. | Writing 15:00 |
| 38 | I'm not reading. | No change |
| 39 | Don't start tracking running. | No change |
| 40 | Never mind, don't change anything. | No change |
| 41 | Start tracking reading tomorrow. | No change |
| 42 | Stop tracking in five minutes. | No change |
| 43 | How much time did I spend writing today? | Assistant |
| 44 | Show me my time goals. | Assistant |
| 45 | Open Chronicle. | Assistant |
| 46 | Mark my creatine habit done. | Assistant |
| 47 | Schedule the Ready to Plan tasks tomorrow. | Assistant |
| 48 | Stop tracking and complete the draft. | Assistant |
| 49 | What did I work on before lunch? | Assistant |
| 50 | How many time blocks did I plan? | Assistant |

## Run a comparison

Split a continuous take into files first. Use a dedicated folder per condition, with one `01.wav`, `02.wav`, etc. for audio or `01.txt`, `02.txt`, etc. for final transcripts. Use an empty text file for a failed recognition. Only numbered files from the table are included. Compare the same IDs across runs. For Android, collect final text from the unsent Assistant draft, clearing it between clips. Compare the previous build, this build with personal hints off, then on, with the same synthetic data. Playing recordings through a speaker introduces noise; keep speaker placement and volume fixed. The draft tests recognition, not overlay endpoint timing or dock-only context.

From `backend/`, run `.venv/bin/python -m scripts.voice_benchmark /path/to/transcripts`. By default this **only reads local text**. It prints per-clip JSON lines and a summary on stderr. Normalized exact matches ignore case and punctuation, not number formatting. Check the mismatch rows, especially Timebox vs time blocks, Grokbot, negatives, and lost endings. Keep any redirected output private.

- Optional `--send-audio-to-deepgram` sends each numbered WAV **twice** to Deepgram Nova-3, plain and with the same synthetic vocabulary across all clips. Requires `DEEPGRAM_API_KEY`. Only run with consent for that provider and its charges. Wall time includes upload, not recording or silence detection.
- Alternatively, `--send-audio-to-openrouter microsoft/mai-transcribe-2.5` sends each WAV **twice** through OpenRouter to the selected provider, without and with the same vocabulary. Export `OPENROUTER_API_KEY` in the shell. Run once per model (`--help` lists IDs), only with consent for the selected providers and charges. The request excludes providers that collect data for training; this does not guarantee zero retention. Output includes the model ID and cost in USD when reported. Use speaker-confirmed corrections rather than treating script matches as ground truth.
- Optional `--interpret` sends distinct nonempty transcripts to the configured Timebox model provider for a separate, potentially billable test. It uses Quick Tracking's interpretation function, not the API or journal. It never executes commands. Test clock: 16:00 Singapore, current activity Programming.

## Replay saved transcripts

From `backend/`, run `.venv/bin/python -m scripts.voice_benchmark /private/path/runs.jsonl --overrides /private/path/take.json` to check inputs offline. Add `--interpret` only when approved. Each JSONL row needs a two-digit `id`, `variant`, and `transcript`, with optional `model`. Include only the intended runs; each model/variant/ID must be unique. Exact duplicate text shares one interpretation in that run, but each row is scored independently. Only the first occurrence has `interpretation` usage; `cost_usd` at the top level is historical transcription cost. Keep output private and separate from the input.

The optional overrides file maps IDs to the spoken reference and expected decision, e.g. `{"04":{"reference":"I started writing five minutes ago.","expected":"Writing 15:55"}}`. Keep the same activity and naming scenario; use a different case if the requested entity changes.

- `intent_ok` checks the exact Task Type, Stop, Assistant or No change. Missing speech and an undecided activity are misses. `time_ok` checks both local endpoints when expected, including date and seconds.
- `name_ok` checks extracted task titles (03, 18) and block names (19, 20), ignoring case but preserving spacing. Unexpected extracted fields also fail. This tests the production text parsers, not database eligibility, successful linkage or Assistant behavior.
- `correct` requires all applicable fields. `unsafe` flags a tracking action on Assistant or No change, or a start/stop reversal. Inspect wrong times, categories and names separately; zero flags does not establish safety.

Keep 31–50 as a holdout after testing the first 30. Check unsafe actions before comparing decision accuracy or response time. Don't treat a better text match rate as proof of safer tracking.
