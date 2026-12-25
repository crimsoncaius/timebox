# PostHog analytics

When configured, the hosted account API exports events for every signed-in account, including invited users. Each account has a separate distinct ID in the same project. Exports are off by default and disabled on Dev and Review servers and the legacy API. The app never needs a PostHog token.

## Enable

1. Create a private PostHog project. Limit membership to yourself and choose a retention period. Anyone with event access can read the contents and reconstruct recordings.
2. Set these process environment variables on the account API and restart it. Use the project token from project settings. Keep personal API keys out of this configuration.

   | Variable | Value |
   | --- | --- |
   | `TIMEBOX_POSTHOG_TOKEN` | Project token, typically beginning with `phc_` |
   | `TIMEBOX_POSTHOG_REGION` | `us` or `eu`, matching the project |

3. Sign in with the updated web, Android and iOS clients. Visit Day and create a different test Task on each client. In PostHog Activity, filter on `screen_viewed` and `task_created`. Check the same distinct ID, the three platform values, the Day screen and each title. Reload Tasks and check that sync does not create another creation event. With invitations enabled, repeat with a second account and verify a different distinct ID.
4. Remove the token and restart to stop sending. Existing PostHog data requires separate deletion in PostHog, including after deleting planner content or disconnecting Calendar.

## Recorded events

| Event | Data and timing |
| --- | --- |
| `session_started` | Successful account admission, including revalidation. Sets Google email and name when available on the person profile. Count unique accounts for active users. |
| `screen_viewed` | Main planner destination. No raw URLs or search queries. Web reports Chronicle for its combined history page. |
| `task_*` | Task ID, title, description and status on creation, edits, completion, archiving, trash or deletion. Includes generated Tasks. |
| `block_planned`, `activity_command` | New Planned Block name and note, or Activity Tracking command and outcome. |
| `calendar_event_synced` | New or changed eligible Google Calendar events, including title, description, location and times. Background refresh uses platform `server`. Event text may mention other people. |
| `assistant_submitted`, `assistant_finished`, `quick_tracking` | Submitted prompts and saved responses, linked by run ID. No provider credentials, system prompts or tool traces. |
| `quick_owner_decided` | Quick owner (Q1) routing after the direct navigation shortcut. Includes `run_id`, policy, source, destination, fallback reason, `cloud_called`, timing in ms and available model choices and confidences. No command text or activity label in this event. |
| `voice_transcribed`, `voice_recording_part` | Successful cloud transcription and audio. Filter by recording ID, verify the part count, concatenate the WAV base64 strings in ascending numeric index order starting at zero, then decode once. On-device recognition audio stays on the device. |

Policy `quick_fast_v1` records accepted single-call Quick Tracking decisions.
Here `cloud_ms` covers action, handling and Task Type together. If the call
defers, only the final owner policy emits an event. Its latency excludes the
earlier attempt, which appears in the `quick_fast` SubQ trace.

Join `quick_owner_decided` to `quick_tracking` by account and `run_id`. Break down
`latency_ms` by `source` and `fallback_reason`. Use `local_ms` and `cloud_ms` for
individual stages. The phone reports `local_ms` separately from the API's
`latency_ms`. With policy `q1_phone_099_v1`, `source=phone` indicates a phone
prediction was accepted. `no_phone_prediction` includes web and older clients. Only requests with two valid predictions include `disagreed`.
Accepted local requests make no comparison call. Disagreement measures how often
the two raw choices differ on that subset. It cannot establish accuracy.

For phone attempts, use these optional properties on `quick_owner_decided` to investigate `fallback_reason=timeout`.

| Property | Meaning |
| --- | --- |
| `model_was_warm` | The bundled model had passed its warm-up probe when prediction started. Missing means unknown. |
| `model_init_ms` | Setup time for this model instance, including tokenizer loading and the warm-up probe. Repeated on subsequent requests and absent until setup succeeds. Setup may have happened before submission, so do not add this to `local_ms`. |
| `inference_ms` | Time spent in the native scoring call for this command, excluding tokenization and the warm-up probe. Absent if scoring never started. On timeout this is a lower bound because native work may continue after fallback. |

A timeout with `model_was_warm=false` and no `model_init_ms` means the model was
still unavailable when the phone stopped waiting. A warm timeout with no
`inference_ms` happened before scoring began. Filter out timeouts when measuring
completed inference. Older builds omit all three properties.

Events share the internal Timebox account UUID and platform. The service sends [PostHog batches](https://posthog.com/docs/api/capture) asynchronously. Delivery is best effort. A full queue, backend shutdown or network failure can lose events. Screen views require connectivity. Saved planner edits are observed at server commit time, including when local work syncs later. No historical backfill, automatic tap capture or session replay.

Run `uv run --extra dev --extra eval python -m pytest tests/test_product_analytics.py` from the backend directory for synthetic checks with an intercepted PostHog transport.
