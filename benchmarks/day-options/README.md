# Day action-bound question evaluation

Evaluates whether the Day Ambient specialist can emit server-validated,
action-bound `ask_user` questions (`day_option_actions_v1`) so Turn 2 executes
valid selections without calling a model. Advisory questions stay unbound.
**Always confirm changes** still requires review. Off-menu replies and conflicts
found during preflight can fall back to the model. A conflicting write after
preflight completes the reply with a conflict message and no save.

## Run from `backend/`

```sh
# Offline scripted check (no paid calls)
.venv/bin/python -m scripts.day_option_benchmark --output ../artifacts/day-options/scripted.json
.venv/bin/python -m pytest -q tests/test_day_option_actions.py

# Live OpenAI run (paid)
.venv/bin/python -m scripts.day_option_benchmark --provider openai --model gpt-6.1-terra --output ../artifacts/day-options/openai-terra.json

# Live OpenRouter run (paid)
.venv/bin/python -m scripts.day_option_benchmark --provider openrouter --model z-ai/glm-5.3-flash --output ../artifacts/day-options/openrouter-glm.json
```

For a live ChatGPT plan run, pass `--provider chatgpt_plan` and choose a model with
`--model`. Never run `gpt-6.3-astra` in tests or benchmarks unless the user
explicitly requests it. It is expensive, and the runner requires
`--allow-expensive` for Astra, including the ChatGPT plan default.

## Coverage

| Cases | Behavior tested |
| --- | --- |
| DO01–DO02 | Conflict slots for creating or moving a Planned Block execute directly with Undo and 0 Turn-2 LLM calls. |
| DO03–DO04 | `time_range` drafts (standalone and linked `task_id`) execute directly with 0 Turn-2 LLM calls. |
| DO05 | Parameterized `time` picker template moves an existing Planned Block with 0 Turn-2 LLM calls. |
| DO06–DO07 | Actual Block disambiguation (`edit_actual`, `backfill_actual`) executes via the activity journal with 0 Turn-2 LLM calls. |
| DO08 | Advisory/read-only question must NOT attach write bindings. |
| DO09, DO12 | **Always confirm changes** and destructive `delete_actual` still skip the LLM on Turn 2 and emit confirmation proposals without writing. |
| DO10–DO11 | Off-menu replies and stale slots found during preflight fall back to the model. |
