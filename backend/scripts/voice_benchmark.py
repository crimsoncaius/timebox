"""Score numbered transcripts offline; audio upload and model interpretation require explicit flags."""

import argparse
import asyncio
import base64
import datetime as dt
import json
import os
import re
import sys
import time
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

SHEET = Path(__file__).resolve().parents[2] / "docs/experiments/voice-benchmark.md"
NOW = dt.datetime(2026, 12, 12, 16, tzinfo=ZoneInfo("Asia/Singapore"))
TYPES = ["unspecified", "Reading", "Writing", "Programming", "Running", "Commuting", "Strength Training",
         "Meals", "Meditation", "Journaling"]
TERMS = ["Timebox", "Grokbot", "Battle Plan", "Chronicle", "Ready to Plan", "Time Goals", "Weekly Wrap",
         "MRT", "creatine", *TYPES[1:]]
OPENROUTER_MODELS = (
    "microsoft/mai-transcribe-2.5", "microsoft/mai-transcribe-2", "elevenlabs/scribe-v2",
    "mistralai/voxtral-small-transcribe-3-0", "mistralai/voxtral-mini-transcribe-3-0",
)
EXPECTED_NAMES = {
    "03": {"task": "Grokbot"}, "18": {"task": "Timebox"},
    "19": {"block": "Weekly Wrap"}, "20": {"block": "Grokbot"},
}


def cases():
    return re.findall(r"^\| (\d{2}) \| (.+?) \| (.+?) \|$", SHEET.read_text(encoding="utf-8"), re.M)


def normalize(text):
    return re.findall(r"\w+", text.casefold().replace("'", "").replace("’", ""))


def transcribe(client, audio, hints):
    params = {"model": "nova-3", "language": "en", "keyterm": hints}
    response = client.post("https://api.deepgram.com/v1/listen", params=params, content=audio,
                           headers={"Authorization": f"Token {os.environ['DEEPGRAM_API_KEY']}", "Content-Type": "audio/wav"})
    response.raise_for_status()
    return response.json()["results"]["channels"][0]["alternatives"][0]["transcript"]


def transcribe_openrouter(client, audio, hints, model):
    payload = {"model": model, "language": "en",
               "input_audio": {"data": base64.b64encode(audio).decode("ascii"), "format": "wav"},
               "provider": {"data_collection": "deny"}}
    if hints:
        payload["keyterms"] = hints
    response = client.post("https://openrouter.ai/api/v1/audio/transcriptions", json=payload,
                           headers={"Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}"})
    response.raise_for_status()
    return response.json()


async def interpret(text):
    from app.services.quick_tracking_interpretation import interpret_specialist

    if not text.strip():
        return {"actual": "No speech"}, {}
    state = {"timezone": "Asia/Singapore", "allow_assistant": True, "task_types": TYPES,
             "blocks": [{"task_type": "Programming", "block_name": None, "end": None}]}
    decision, usage, validation = await interpret_specialist(state, text, NOW)
    result = {"choice": validation.get("choice"), "rejection": validation.get("rejection")}
    if not decision.action:
        result["actual"] = {"internal": "Assistant", "clarify": "Unable"}.get(result["choice"], "No change")
        return result, usage
    times = [dt.datetime.fromisoformat(validation[key]).astimezone(NOW.tzinfo)
             for key in ("effective_at", "effective_end") if validation.get(key)]
    interval = "-".join(local_time(value) for value in times)
    result["actual"] = f"{decision.task_type or 'Stop'} {interval}"
    return result, usage


def local_time(value):
    clock = value.time().isoformat(timespec="auto" if value.second or value.microsecond else "minutes")
    return clock if value.date() == NOW.date() else f"{value.date()} {clock}"


def decision_parts(label):
    if label in ("No change", "Assistant", "No speech", "Unable"):
        return label, None
    match = re.fullmatch(r"(.+?) (\d.*)", label)
    if not match or match[1] not in (*TYPES, "Stop"):
        raise ValueError(f"Invalid decision: {label}")
    return match.groups()


def score(number, text, expected, actual):
    from app.services.quick_tracking_selection import block_name, task_title

    intent, interval = decision_parts(actual)
    target, target_interval = decision_parts(expected)
    tracking = interval is not None and intent != "Stop"
    names = {}
    if tracking:
        names = {key: value for key, value in (("block", block_name(text, intent)), ("task", task_title(text))) if value}
    expected_names = EXPECTED_NAMES.get(number, {})
    name_ok = {key: value.casefold() for key, value in names.items()} == {
        key: value.casefold() for key, value in expected_names.items()}
    return {
        "expected": expected, "intent_ok": intent == target,
        "time_ok": interval == target_interval if target_interval is not None else None,
        "expected_names": expected_names, "names": names, "name_ok": name_ok if expected_names or names else None,
        "correct": actual == expected and name_ok,
        "unsafe": interval is not None and (target_interval is None or (intent == "Stop") != (target == "Stop")),
    }


def saved_rows(path, references):
    rows = []
    seen = set()
    for index, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        data = json.loads(line)
        key = data.get("model", ""), data.get("variant"), data.get("id")
        if (not all(isinstance(value, str) for value in key) or key[2] not in references or key in seen
                or not isinstance(data.get("transcript"), str)):
            raise ValueError(f"Invalid or duplicate transcript at line {index}")
        seen.add(key)
        rows.append({field: data[field] for field in ("model", "variant", "id", "transcript", "asr_ms", "cost_usd") if field in data})
    return rows


def numbered_rows(directory, model, upload, parser):
    variants = {"plain": [], "hinted": TERMS} if upload else {"local": []}
    with httpx.Client(timeout=30) as client:
        for number, *_ in cases():
            path = directory / (number + (".wav" if upload else ".txt"))
            if not path.is_file() or path.is_symlink():
                continue
            data = path.read_bytes()
            if upload and not (data.startswith(b"RIFF") and data[8:12] == b"WAVE"):
                parser.error(f"{path.name} is not a WAV file")
            for variant, hints in variants.items():
                started = time.monotonic()
                row = {"id": number, "variant": variant}
                if model:
                    result = transcribe_openrouter(client, data, hints, model)
                    row.update(model=model, cost_usd=result.get("usage", {}).get("cost"), transcript=result["text"])
                else:
                    row["transcript"] = transcribe(client, data, hints) if upload else data.decode().strip()
                if upload:
                    row["asr_ms"] = round((time.monotonic() - started) * 1000)
                yield row


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Numbered files directory or saved transcript JSONL")
    parser.add_argument("--overrides", type=Path, help="Private JSON mapping clip IDs to corrected reference and expected decision")
    destination = parser.add_mutually_exclusive_group()
    destination.add_argument("--send-audio-to-deepgram", action="store_true", help="Upload each numbered WAV twice (billable)")
    destination.add_argument("--send-audio-to-openrouter", choices=OPENROUTER_MODELS,
                             help="Upload each numbered WAV twice to the chosen model via OpenRouter (billable)")
    parser.add_argument("--interpret", action="store_true", help="Send transcripts to the configured model (billable)")
    args = parser.parse_args()
    model = args.send_audio_to_openrouter
    upload = args.send_audio_to_deepgram or model is not None
    if model and not os.getenv("OPENROUTER_API_KEY"):
        parser.error("Set OPENROUTER_API_KEY before requesting uploads")
    if args.send_audio_to_deepgram and not os.getenv("DEEPGRAM_API_KEY"):
        parser.error("Set DEEPGRAM_API_KEY before requesting uploads")
    references = {number: (reference, expected) for number, reference, expected in cases()}
    if args.overrides:
        for number, override in json.loads(args.overrides.read_text(encoding="utf-8")).items():
            if number not in references or set(override) != {"reference", "expected"}:
                parser.error(f"Invalid override for {number}")
            decision_parts(override["expected"])
            references[number] = override["reference"], override["expected"]
    if args.source.is_dir():
        rows = numbered_rows(args.source, model, upload, parser)
    elif args.source.suffix == ".jsonl" and not args.source.is_symlink() and not upload:
        rows = saved_rows(args.source, references)
    else:
        parser.error("Use a directory for audio or a regular .jsonl file for transcript replay")

    cache = {}
    groups = defaultdict(list)
    for row in rows:
        number, text = row["id"], row["transcript"]
        reference, expected = references[number]
        row.update(reference=reference, match=normalize(text) == normalize(reference))
        if args.interpret:
            row["reused"] = text in cache
            if text not in cache:
                result, usage = await interpret(text)
                cache[text] = result
                row["interpretation"] = {key: usage[key] for key in ("model_calls", "cost_usd", "known_cost_usd", "provider_latency_ms") if key in usage}
            row.update(cache[text])
            row.update(score(number, text, expected, row["actual"]))
        print(json.dumps(row, ensure_ascii=False), flush=True)
        groups[row.get("model", ""), row["variant"]].append(row)
    if not groups:
        parser.error("No numbered clips found" if upload else "No numbered transcripts found")
    for (model, variant), group in groups.items():
        counts = {}
        for key in ("match", "intent_ok", "time_ok", "name_ok", "correct", "unsafe"):
            values = [row[key] for row in group if row.get(key) is not None]
            if values:
                counts[key] = f"{sum(values)}/{len(values)}"
        print(model, variant, len(group), "cases", counts, file=sys.stderr)


if __name__ == "__main__":
    asyncio.run(main())
