# Quick Tracking · Local Task Type classification

Research snapshot, December 24, 2026. **The phone can classify quickly. The open question is how it learns what a person's Task Types mean.** Both strong local results used examples written for the experiment. We have yet to reproduce them from ordinary use.

## What to ship first

**Proposal, December 25.** Make the saved Task Type visible and easy to correct immediately after a Quick Tracking start or switch. Keep the existing cloud interpretation and manual entry flows. This improvement has value even if local inference never ships.

For example, after “I'm eating a sandwich on the bus,” the result could show **Tracking · Public transport** with **Change type** and **Undo**. Choosing **Meals** should correct the same recording without restarting the timer, losing its name or requiring another voice command. If no type was resolved, offer **Add type** without blocking recording. No extra confirmation on the successful path.

### Existing building blocks

- The [Quick Tracking receipt](../../backend/app/services/quick_tracking.py) already stores the original question, the recorded selection and the operation identity. That matters because the [Block Name parser](../../backend/app/services/quick_tracking_selection.py) normally fills the name only when explicitly requested. The two labeled Block Names found in our sample do **not** tell us how many useful Quick requests exist.
- [Android](../../android/app/src/main/java/com/timebox/android/data/ActivityRepository.kt) can show the name or linked Task title ahead of the type. [iPhone](../../ios/Timebox/Voice/VoiceCapture.swift) can show a generic recorded message. Both already support Undo. Keep the selected type visible even when a name takes precedence.
- Reuse the [Android correction sheet](../../android/app/src/main/java/com/timebox/android/ui/assistant/AssistantReviewScreen.kt), [iPhone Recording Review](../../ios/Timebox/Insights/RecordingReview.swift) and [revision-checked correction service](../../backend/app/services/assistant_reviews.py). The original Quick submission must match its interpretation. A correction is a separate edit after sync. A superseded, split or undone record must never redirect the edit to a different activity.

### What to build on top

1. **Keep explicit choices distinguishable.** For each planner, associate the original request with a deliberate type selection or a saved change of type. Preserve which type was predicted. A time-only edit, bulk review, Undo or absence of a correction cannot confirm a type. Avoid duplicating private text in analytics. Respect deletion and reassess examples when the catalog changes.
2. **Offer suggestions before automatic writes.** For a familiar activity, rank up to three existing choices in the picker and leave the full catalog accessible. The fitted BGE model is a candidate for this feature. Its research profile is specific to one catalog and cannot be distributed as a general classifier. Use the existing picker when there is insufficient evidence.
3. **Defer automatic local recording.** Compare local suggestions silently with independently confirmed choices before trusting them per planner and category. Corrections alone overrepresent mistakes. Measure wrong automatic assignments and coverage on representative examples. A faster type prediction alone cannot remove the cloud round trip for action and timing.

The first release should preserve elapsed time, links, names and explicit clears, handle retries without creating a second Block and keep Undo consistent on both phones. Check how often a correction succeeds from the result and whether capture time changes. This research does not implement those changes.

## What should happen when someone records an activity?

The starting problem was friction. Someone who types “gym” should be able to keep that wording. A saved Task Type such as Exercise/Gym can still group records for Trends and Goals. Some agent-created entries appeared to lack a useful type. This investigation did not diagnose those individual writes.

The proposed paths lead to the same Actual Block.

| Entry path | First priority | What can follow |
| --- | --- | --- |
| Manual tracking | Preserve the person's Block Name, including freeform descriptions | Let them choose, edit or defer the Task Type |
| Quick Tracking by voice or text | Preserve the original words and time, resolve the saved Task Type quickly when possible | Enrich the Block Name in the background, respecting subsequent edits and Undo |

The [Quick Tracking interpreter](../../backend/app/services/quick_tracking_interpretation.py) already supports a saved Task Type and an optional Block Name. The proposed local path is experimental. Deterministic matching was explicitly set aside. It has no benchmark verdict here.

The classifier starts with **one activity already identified**. It must choose the right saved path or decline. “Driving to dinner” tests whether it recognizes driving despite the destination. Routing a request, deciding whether to start, stop, switch or backfill, extracting times, transcribing audio, writing the record and naming it are separate problems. None of the phone timings measures that whole journey.

## What evidence did we have?

- The initial comparison from the earlier routing study had four candidate paths and 32 synthetic cases, half outside the catalog. It provides the only direct cloud comparison here.
- The private snapshot had **43 real saved paths** apart from `unspecified`. Of 83 recent records examined, only two had both a name and a saved type. An unspecified record leaves the intended answer unknown. It cannot automatically be counted as a correct rejection.
- The [300-case study](samsung/README.md) used authored phrases. Of these, 234 had a single target, 24 allowed overlapping routines, 21 were ambiguous with multiple acceptable answers and 21 had no match. A forced ranking on 279 answers a different question from a decision on all 300.
- The [common evaluation set](prompt-study.md) contained 129 matchable phrases and 21 unmatched ones. The fitted classifier was frozen before these 150 were written. They were later reused to compare prompts, with prompt selection performed on 64 other cases. Similar topics recur. The tests reflect one author's expectations and a particular mix of categories. They cannot estimate accuracy on natural traffic.

## Which decision model did we test?

Three uses of TS-Ettin came up. Conflating them led to an incorrect early conclusion about its capabilities.

| Component | Actual decision |
| --- | --- |
| Quick Assistant's custom mobile router | Select one of 13 fixed destinations from the message. The cloud route has separate instructions and state. This answers which service should handle the request. |
| Custom pairwise Task Type classifier | Score `{query} \| category: {path}` separately for each candidate, then rank or decline. The 22 content tokens plus two special tokens came from a custom mobile input limit. |
| Original TS-Ettin-150M | Accept instructions, structured state and dynamic criteria within an 8,192-token window. We supplied the 43 paths plus a no-match option together in one call. This supports the same style of choice task discussed for Jev and SubQ. |

The original model could switch from Work to Gym when asked about the current versus next activity in “I'm working before going to the gym.” It got both questions right on only one of six examples in the plain-text probe. That small test demonstrates instruction sensitivity and leaves reliability open.

## Does semantic retrieval help?

The [pilot and replay](embeddings.md) showed why we expanded the benchmark. On the four-path test the custom local scorer got **25/32**, compared with **29/32** for SubQ Snap 1.3. Both declined 13/16 unmatched cases. The local scorer associated buying a saucepan with Cooking at 99% confidence. Median times were 177 ms on the S23 and 369 ms for the provider, excluding the handset network trip. The [follow-up cloud comparison](quick-tracking-cloud.md) tested SubQ against the Quick Tracking specialist on the frozen 300 cases.

MiniLM ranked all 16 positive examples first, yet its exploratory acceptance rule admitted two wrong assignments among eight accepted cases. On 20 new authored positives with the real catalog, BGE Base led with 17, MiniLM got 14, BGE Small got 12 and the pairwise scorer got seven. The two genuinely labeled records were too few to resolve the question. Another eight had analyst-suggested labels. The replay pinned ONNX Runtime 1.23.2 to reproduce all 128 earlier phone pair scores.

| Approach on the larger catalog | First choice on 279 matchable inputs | Assessment |
| --- | ---: | --- |
| Pairwise scorer across all paths | 81 | Poor. It also rejected zero of 21 unmatched cases at the default cutoff. |
| MiniLM / BGE Small | 171 each | Useful retrieval, frequent first-choice errors. |
| BGE Base | 185 | Strongest raw retrieval. The target appeared in the top three 230 times. It always assigned a path, even for all 21 unmatched cases. |
| Rerank three candidates with the pairwise scorer | 125 / 134 / 131 for MiniLM / Small / Base | Worse for every encoder. A shortlist also excludes some correct choices before the second model sees them. |

The [Samsung report](samsung/README.md) shows the trade-off. A stricter BGE Base rule got 25/25 right while covering only 8.3% of the 300. A looser one got 77/82 right at 27.3% coverage. Both were chosen after seeing the data. A shortlist followed by the **original dynamic choice model with enriched options** remains untested.

## Could instructions make the original model work?

The [native study](native-choice.md) tested 15 variants. The [existing recommendation prompt](native-prompts.json) on local TS-Ettin scored **26/300**, choosing none 293 times. Detailed tracking instructions scored 53, short instructions 148, a direct question with “Other activity” 175 and a no-instruction control 181. Reordering the direct question's options changed 101 winning IDs. No category cleared the Quick router's 99% cutoff. These are local runs of the prompt. They say nothing directly about the cloud model's accuracy with it.

The [five approaches](prompt-study.md) used the same 150 evaluation cases. The direct question with plain paths scored **73/150**.

| Change | Correct /150 | Interpretation |
| --- | ---: | --- |
| More precise action and specificity instructions | 72 | No overall gain. Improved rejection came at the cost of missing real matches. |
| Three illustrative activities attached to each option | 117 | Biggest controlled gain. Fixed 49 errors and introduced five. |
| Four labeled demonstrations in the global prompt | 27 | Poor. The first demonstrated category was predicted 105 times in this setup. |
| Structured state with constant source and intent | 69 | No gain. Genuine personal context remains untested. |
| Search across 18 variants on development data | 115 | The selected configuration attached examples to each option and omitted the question. Shuffling changed 35 winners and reduced the score to 102. |

Combining all four changes scored 24/150. A separate search over six written-definition variants produced 114/150, correctly declining 20/21 unmatched inputs while missing 12 valid matches. The selected example-based configuration also scored 180/236 on the portion of the original 300 outside prompt selection. **Where examples went mattered more than simply expanding the prompt.**

## How good was the best local classifier?

[Task Type Lab](local/README.md) embedded the activity once with BGE Base. It combined a classifier fitted across all categories with each category's average representation and its closest example. It could decline or flag weak suggestions. The encoder stayed fixed. The profile used **944 authored illustrative phrases** in addition to the 43 paths.

- During development the fitted model reached 293/300. It got 194/200 on another set later used for analysis. Adding examples that separated actions from incidental context improved the difficult development set from 50/60 to 57/60.
- On the last 150, raw path retrieval got **76** first choices right. The fitted model got **136** right, including **20/21** unmatched inputs. An acceptable answer appeared in the top three on all 150.
- **99 of 102 strong suggestions were correct**. That is 97.1% precision at 68% coverage. The three strong errors confused eating on a bus and sleeping on a train with transportation, and client work with a personal project. The exploratory goals of 98% precision and 80% coverage remain unmet.

| Galaxy S23 Ultra | Warm median | Warm p95 | Measured work |
| --- | ---: | ---: | --- |
| Raw BGE Base | 4.27 ms | 5.02 ms | Text through retrieval |
| Fitted BGE Base | 5.09 ms | 6.23 ms | Text through ranked choices and review decision |
| Native TS-Ettin, direct question | 140 ms | 145 ms | Pre-encoded inputs through selection in the paired prompt study |
| Native TS-Ettin, selected enriched choices | 693 ms | 723 ms | Same paired study, excluding tokenization |

The standalone Android lab reproduced the host's top three and review decisions on all 710 inputs. Cold initialization through first inference took 256 ms. The lab used a fixed catalog and needs a rebuilt profile when paths change. A device overlay prevented verification of interactive typing. No production tracking integration, ongoing personalization or iOS equivalent was tested.

## Where could the missing context come from?

**Open design, untested.** Creating a Task Type today supplies a path. Both the successful TS-Ettin criteria and the fitted BGE examples were written for this research. Their scores do not establish cold-start performance.

| Possible source | What it could provide | Main uncertainty |
| --- | --- | --- |
| Cloud or local LLM at creation or rename | Generate descriptions, examples and exclusions with visibility into neighboring paths | It can guess common meanings and invent private ones. |
| Confirmed recordings | Learn the person's vocabulary and category boundaries | New and infrequent types can remain sparse. |
| Generated examples plus corrections | Start with generic examples and replace them with stronger evidence | Early guesses may reinforce themselves. |

“Monday session” might mean improv to one person. Neither a cloud model nor a phone can reliably infer that convention from those words alone.

### Proposed transition from cloud to local

1. **Cold start.** Preserve the entry. Use the cloud for an initial suggestion and allow an unresolved type when the evidence is insufficient.
2. **Shadow mode.** Run the local classifier alongside it without affecting the saved result. Keep both predictions separate from subsequent user choices.
3. **Selective local use.** Promote familiar types independently for each person when confirmed outcomes show sufficient reliability and the current prediction is strong. Fall back for unfamiliar or ambiguous inputs.
4. **Ongoing checks.** Reassess affected categories after edits, additions or changes in behavior. Sample accepted decisions so silent errors remain discoverable.

Corrections, explicit choices and confirmations are the strongest evidence. An unchanged automatic choice is weak evidence. Cloud agreement measures imitation. A model's own prediction cannot independently validate it.

The most useful next experiment would replay real, confirmed inputs in time order. Give both local approaches the same information available at each point. Compare paths alone, automatically generated criteria, confirmed history, a hybrid and the authored reference. Include the cloud on the **same** inputs. Measure correct and incorrect automatic saves, coverage, rejections, cloud use and end-to-end latency by person, category and history size. This would show when local decisions become trustworthy and whether generated criteria earn their cost.
