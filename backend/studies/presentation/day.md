# Day Ambient presentation study

The standalone HTML study lives on branch `prototype/day-ambient-blocks` in `backend/studies/presentation/day-prototype.html`. The three layouts use the same synthetic examples. Use the arrows or open with `?variant=A`, `?variant=B` or `?variant=C`. Select a block to focus it and choose **View answer** to return. The prototype has no connection to an account. It models the Android surface with HTML. The timeline, steps and details are illustrative.

## Proposed policy

| Request | Presentation |
| --- | --- |
| Show planned or recorded sessions | Use the corresponding lane of the saved block snapshot. Compare both lanes only on request. |
| Show a breakdown by Task Type | Use the grouped snapshot with durations. |
| Show a specific Battle Plan Task | Route to Battle Plan and show the matching Task Card. |
| Give one number, omit cards, or report an empty morning | Answer in text. |
| Ask about the morning when a full-day card includes afternoon work | Use text until a verified time window can be represented. |
| Open tomorrow | Navigate without chat or presentation. |

The first design to try is the block list with tap-to-focus. It keeps the answer legible when the timeline is elsewhere. The time strip emphasizes gaps. Timeline focus relies on all relevant blocks fitting above the answer. The prototype does not decide how long steps should remain visible.

## Evaluation

Run from `backend/` after installing the dev and eval extras.

```sh
uv run --extra dev --extra eval python -m scripts.day_presentation
uv run --extra dev --extra eval python -m pytest -q tests/test_day_presentation.py
```

Each line reports a fresh synthetic conversation. Use `--case morning` to select one. The offline runner supplies routing choices and model output. The application handles routing, specialist ownership, reads, policy execution, selector parsing and event delivery. These cases check integration. They cannot establish model accuracy.

For a **paid** comparison, configure SubQ routing and export `OPENAI_API_KEY`. Add `--model MODEL` to the runner. Run each candidate on the same cases. To compare a saved DSPy policy, set `ASSISTANT_POLICY_PATH` as described in the [presentation study](README.md). The runner pins one chat candidate per run and checks its model ID. It does not evaluate automatic selection between providers. Agent ownership and chat model identity are separate observations.

The grader checks router decisions, navigation, owner, chat model, policy prompt fingerprint, read evidence, explicit snapshot selection and final card shape after resets. A recovered card cannot rescue a bad selector. A proposal, changed Day state or incomplete stream fails the case. A nonempty failures list produces a nonzero exit code. Inspect the individual checks before attributing a failure to the model.

The stream check ends at the API boundary. It does not assert native rendering or grade prose accuracy. Use the existing presentation study for factual checks. The UI examples are hand-authored and the cross-page and navigation tests are backend-only.
