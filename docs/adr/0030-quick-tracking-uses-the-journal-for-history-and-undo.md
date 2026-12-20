# Quick Tracking uses the activity journal for history and Undo

## Shared interpretation (2026-12-20)

Web and Android now use the Ambient Tracking Agent for one structured activity
and timing decision. This supersedes the parallel activity and timing models
in ADR 0014. SubQ can route the request while the agent works. A handoff
discards the tracking decision. The web command bar only applies tracking
commands. Older request formats and previously saved interpretations remain
valid without a second interpreter.

## Journal and recovery

This decision updates the Android Quick Tracking sections of [ADR 0014](0014-assistant-proposes-tracking-client-applies.md). The microphone starts on arrival, and the overlay also accepts a typed command. Both inputs use the same interpretation and journal path. Switching to typing cancels the current speech capture. The Assistant conversation has a separate mic that fills the composer draft for explicit Send.

A request can identify one activity, a Block Name, and a Battle Plan Task. Interpret names from explicit wording and link only an unambiguous exact title eligible for Actual time. The Block Name remains independent of the linked Battle Plan Task. Earlier-day requests require an explicit start and end in the Reporting Time Zone. The journal admits a closed interval only where the timeline is vacant, preserving the Current Activity and other Actual Blocks. An open-ended start, switch, or stop can reach back to Today.

After a local save, Android offers a short, accessibility-adjusted Undo. The same journal applies it against the affected revision and retains the interpretation and original review receipt. Offline confirmations keep the durable operation and its Undo in journal order. A conflict asks the user to inspect Day.

The retry window is configurable with a default of 15 minutes because recovery reuses the original effective time and can replace recorded activity from that time forward. The originating installation, same Reporting Day, preview, and confirmation rules of [ADR 0022](0022-quick-tracking-failure-recovery.md) still govern retries. An earlier-day interval is a timing choice made in a current command.
