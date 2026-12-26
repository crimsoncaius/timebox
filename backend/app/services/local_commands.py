"""Reconcile device-only submissions before granting a background receipt."""

from __future__ import annotations

import datetime as dt
import re

from fastapi import HTTPException

from app.ai import providers
from app.core.time import utc_now
from app.models.activity import ActivityState
from app.services.account_context import current_owner
from app.services.notification_policy import zone


def anchor(db, now):
    state = db.get(ActivityState, 1)
    return dict(
        owner=str(current_owner.get() or "local"),
        timezone=zone(db).key,
        provider=providers.chat_provider(),
        cursor=state.cursor if state else 0,
        server_time=now.isoformat(),
    )


def validate(db, capture, body):
    """Always check under the receipt lock. A retry never grants unattended write access."""
    now = utc_now()
    live = anchor(db, now)
    saved = capture["anchor"]
    if saved.get("owner") != live["owner"]:
        raise HTTPException(403, "Reconnect to the original account.")

    def review(reason):
        raise HTTPException(409, reason)

    if capture.get("version") != 1:
        review("This saved version needs review. Edit the original command to continue.")
    if saved.get("provider") != live["provider"] or live["provider"] == "phone":
        review("The AI connection changed. Reconnect or choose a provider before sending.")
    if saved.get("timezone") != live["timezone"]:
        review("Your reporting time zone changed. Review the date and time.")
    captured = dt.datetime.fromisoformat(capture["captured_at"])
    checked = dt.datetime.fromisoformat(capture["checked_at"])
    anchor_time = dt.datetime.fromisoformat(saved["server_time"])
    if (
        abs(checked - now) > dt.timedelta(minutes=2)
        or captured > now + dt.timedelta(seconds=5)
        or captured < anchor_time - dt.timedelta(seconds=5)
        or captured > checked + dt.timedelta(seconds=5)
    ):
        review("Check your device clock and confirm the intended time.")
    text = body["message"].casefold()
    tz = zone(db)
    rollover = captured.astimezone(tz).date() != now.astimezone(tz).date()
    elapsed = now - captured
    reading = re.match(r"(what|where|when|how|show|list|do i|is there)\b", text)
    if reading and (
        rollover or (elapsed > dt.timedelta(minutes=15) and re.search(r"\b(now|currently|next)\b", text))
    ):
        raise HTTPException(410, "This question is out of date. Edit it to ask again.")
    changed = live["cursor"] != saved["cursor"]
    if capture.get("quick") or re.search(
        r"\b(start|stop|track|timer|log|pause|switch|resume|finish|clock)\b", text
    ):
        if changed or rollover:
            review("Activity changed or a new day began. Verify the original tracking time.")
    if re.search(r"\b(delete|remove|trash|archive|erase|clear)\b", text):
        if changed or not capture.get("reviewed"):
            review("Verify the current item before requesting its removal.")
    if rollover and (
        not re.match(r"(add|make|create|remember)\b", text)
        or re.search(
            r"\b(today|tomorrow|yesterday|next|tonight|at|in|on|by|due|plan|schedule|remind)\b|\d", text
        )
    ):
        review("The reporting day changed. Specify the intended date before sending.")
    # "Show my plan" and "What is on my schedule?" are still useful
    # after a short outage. Preserve review for compound requests.
    if elapsed > dt.timedelta(minutes=1) and (
        re.search(r"\b(move|reschedule|remind|postpone|delay)\b", text)
        or re.search(r"\b(then|and|please) (plan|schedule)\b", text)
        or not reading
        and re.search(r"\b(schedule|plan|later|now|after|in \d+)\b|\d{1,2}(:\d\d|\s*[ap]m)", text)
    ):
        review("The requested time may have passed. Review the schedule before sending.")
    if body.get("reply_to") and changed:
        review("The original question may have changed. Check the conversation.")
