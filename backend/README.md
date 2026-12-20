# Timebox backend

FastAPI + SQLAlchemy + Postgres.

See the repo root [README.md](../README.md) for setup.

## Local agent playground

Run `uv run --locked python -m scripts.playground` from the backend directory and
open http://127.0.0.1:8765. Keep this single-process developer tool on loopback.
It uses the test client and temporary database harness. It never attaches to a
running Timebox server or records Android traffic.

The opening example simulates three overlapping routing calls from Day to
Habits. **Scripted · Read Day** simulates an immediate stay decision followed by a
scripted model using real Day tools. Both examples run offline. Their
timings measure local execution. For live runs, set `OPENAI_API_KEY` or
`OPENROUTER_API_KEY` in the environment or backend/.env and restart.
OpenAI takes precedence. Set `SUBQ_API_KEY` to enable automatic routing and Task Type recommendations with SubQ Snap 1.3.
Overrides use the active provider. With automatic routing, inspect each
decision for the request, choices, raw answer, confidence and timing. A stay
discards speculative destination and action results. A redirect uses the
action result only after validating the destination. Forced routes bypass all three
decisions and invoke the chosen agent. Pending review commands retain their
own handling.

**My planner** reads the configured `DATABASE_URL` in a read-only transaction.
For an account database also export `PLAYGROUND_ACCOUNT_ID` as a UUID in the
shell before launch. Only selected planner tables are copied into temporary
SQLite. No account credentials, Google connection or saved chats are copied.
Day can save eligible changes inside the temporary copy. Other pages use
confirmation mode. The playground never confirms a review. Live calls can send
planner context to configured providers and incur charges. Keep the tab private.
Clear runs or close the tab to discard in-memory traces.

Use **Edit inputs** to change the model, extra system instructions, route,
displayed date, selected IDs, screen fields or prior messages. History supplies
text context only. For example, enter
`[{"role":"user","content":"Plan a walk"},{"role":"assistant","content":"When?"}]`.
**Replay** reruns the same inputs against a fresh copy with the current server clock.
It does not freeze planner changes, provider responses or relative dates.
Compare runs by selecting both in the toolbar.

Elapsed time starts at message submission, after copying data and opening the
conversation. Expand steps for milliseconds, model messages, tool schemas,
results, router confidence and errors. First model token includes tool deltas
and speculative calls. The inspector shows observable decisions. SQLite serializes
reads, so timings can differ from PostgreSQL. Enter USD rates before running
to estimate chat and router charges. Cached input is priced separately.
Missing usage, different fallback models and interrupted calls can leave costs
unknown. Estimates exclude auxiliary services such as task type recommendations.
