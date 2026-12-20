import asyncio
import base64
import json
import sys

import httpx
import pytest

from app.services import quick_tracking_interpretation
from scripts import voice_benchmark as benchmark


def test_recording_sheet_and_offline_scores(tmp_path, monkeypatch, capsys):
    assert [number for number, *_ in benchmark.cases()] == [f"{number:02}" for number in range(1, 51)]
    (tmp_path / "01.txt").write_text("I’m READING!")
    (tmp_path / "04.txt").write_text("I started writing fifty minutes ago.")
    (tmp_path / "05.txt").write_text("")
    (tmp_path / "private.wav").write_bytes(b"ignored")
    monkeypatch.setattr(sys, "argv", ["voice_benchmark", str(tmp_path)])
    asyncio.run(benchmark.main())
    captured = capsys.readouterr()
    rows = [json.loads(line) for line in captured.out.splitlines()]
    assert [row["match"] for row in rows] == [True, False, False]
    assert "3 cases" in captured.err
    assert all("actual" not in row for row in rows)


def test_plain_and_hinted_transcription_use_identical_audio(monkeypatch):
    monkeypatch.setenv("DEEPGRAM_API_KEY", "test")
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={"results": {"channels": [{"alternatives": [{"transcript": "Timebox"}]}]}})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        for hints in ([], benchmark.TERMS):
            assert benchmark.transcribe(client, b"audio", hints) == "Timebox"
    assert requests[0].content == requests[1].content == b"audio"
    assert "keyterm" not in requests[0].url.params
    assert requests[1].url.params.get_list("keyterm") == benchmark.TERMS


@pytest.mark.parametrize("model", benchmark.OPENROUTER_MODELS)
def test_openrouter_runs_same_clip_with_and_without_keyterms(tmp_path, monkeypatch, capsys, model):
    audio = b"RIFF\x04\x00\x00\x00WAVE"
    (tmp_path / "02.wav").write_bytes(audio)
    requests = []

    def respond(request):
        assert request.url == "https://openrouter.ai/api/v1/audio/transcriptions"
        assert request.headers["Authorization"] == "Bearer test"
        payload = json.loads(request.content)
        assert payload["model"] == model and payload["language"] == "en"
        assert payload["provider"]["data_collection"] == "deny"
        assert payload["input_audio"]["format"] == "wav"
        assert base64.b64decode(payload["input_audio"]["data"]) == audio
        requests.append(payload)
        return httpx.Response(200, json={"text": "I'm debugging Timebox", "usage": {"cost": 0.001}})

    client = httpx.Client(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: client)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    monkeypatch.setattr(sys, "argv", ["voice_benchmark", str(tmp_path), "--send-audio-to-openrouter", model])
    asyncio.run(benchmark.main())
    plain, hinted = requests
    assert "keyterms" not in plain and hinted == {**plain, "keyterms": benchmark.TERMS}
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [row["variant"] for row in rows] == ["plain", "hinted"]
    assert all(row["match"] and row["model"] == model and row["cost_usd"] == 0.001 for row in rows)


def test_openrouter_requires_key_and_exclusive_destination(tmp_path, monkeypatch, capsys):
    args = ["voice_benchmark", str(tmp_path), "--send-audio-to-openrouter", benchmark.OPENROUTER_MODELS[0]]
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(sys, "argv", args)
    with pytest.raises(SystemExit):
        asyncio.run(benchmark.main())
    assert "OPENROUTER_API_KEY" in capsys.readouterr().err
    monkeypatch.setattr(sys, "argv", [*args, "--send-audio-to-deepgram"])
    with pytest.raises(SystemExit):
        asyncio.run(benchmark.main())
    assert "not allowed with argument" in capsys.readouterr().err


def test_interpretation_scores_time_and_unsafe_actions(tmp_path, monkeypatch, capsys):
    async def simulate(state, text, now):
        assert state["allow_assistant"] and now.hour == 16
        if text == "stop":
            return quick_tracking_interpretation.Decision(action="stop"), {}, {"effective_at": now.isoformat()}
        return quick_tracking_interpretation.Decision(action="track", task_type="Reading"), {}, {
            "effective_at": "2026-12-12T05:00:00+00:00", "effective_end": "2026-12-12T06:00:00+00:00",
        }

    monkeypatch.setattr(quick_tracking_interpretation, "interpret_specialist", simulate)
    monkeypatch.setattr(sys, "argv", ["voice_benchmark", str(tmp_path), "--interpret"])
    (tmp_path / "07.txt").write_text("stop")
    (tmp_path / "29.txt").write_text("reading")
    asyncio.run(benchmark.main())
    stop, reading = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert stop["unsafe"] and not stop["correct"]
    assert reading["correct"] and not reading["unsafe"]


@pytest.mark.parametrize(("number", "text", "expected", "names", "correct"), [
    ("03", "Track programming for task Grokbot.", "Programming 16:00", {"task": "Grokbot"}, True),
    ("18", "Start programming on the task time box.", "Programming 16:00", {"task": "time box"}, False),
    ("19", "Track writing blog named Weekly Wrap.", "Writing 16:00", {"block": "Weekly Wrap"}, True),
    ("19", "Track writing blog name Weekly Wrap.", "Writing 16:00", {"block": "Weekly Wrap"}, True),
    ("19", "Track writing blog named Weekly Rap.", "Writing 16:00", {"block": "Weekly Rap"}, False),
    ("20", "Track programming block called grokbot.", "Programming 16:00", {"block": "grokbot"}, True),
    ("20", "Track programming for task Grokbot.", "Programming 16:00", {"task": "Grokbot"}, False),
    ("01", "Track reading block named Surprise.", "Reading 16:00", {"block": "Surprise"}, False),
])
def test_names_must_be_extracted_in_the_right_field(number, text, expected, names, correct):
    result = benchmark.score(number, text, expected, expected)
    assert result["names"] == names and result["name_ok"] == correct
    assert result["intent_ok"] and result["time_ok"] and result["correct"] == correct


@pytest.mark.parametrize(("expected", "actual", "intent", "timing", "unsafe"), [
    ("Assistant", "Reading 16:00", False, None, True),
    ("No change", "No speech", False, None, False),
    ("No change", "Unable", False, None, False),
    ("Stop 16:00", "Reading 16:00", False, True, True),
    ("Strength Training 12:00-13:00", "Strength Training 12:00", True, False, False),
    ("Writing 15:10", "Writing 15:10:30", True, False, False),
    ("Reading 15:30", "Reading 2026-12-11 15:30", True, False, False),
    ("Running 15:15", "No change", False, False, False),
])
def test_command_failures(expected, actual, intent, timing, unsafe):
    result = benchmark.score("01", "", expected, actual)
    assert not result["correct"]
    assert (result["intent_ok"], result["time_ok"], result["unsafe"]) == (intent, timing, unsafe)


def test_replay_reuses_exact_text_but_scores_each_case(tmp_path, monkeypatch, capsys):
    source = tmp_path / "clips.jsonl"
    overrides = tmp_path / "overrides.json"
    overrides.write_text(json.dumps({"28": {"reference": "Stop!", "expected": "No change"}}))
    rows = [{"id": number, "model": model, "variant": "plain", "transcript": "Stop!", "actual": "Assistant"}
            for number, model in [("06", "first"), ("28", "second")]]
    source.write_text("\n".join(map(json.dumps, rows)))
    calls = []

    async def simulate(state, text, now):
        calls.append(text)
        return quick_tracking_interpretation.Decision(action="stop"), {"cost_usd": 0.01}, {"effective_at": now.isoformat()}

    monkeypatch.setattr(quick_tracking_interpretation, "interpret_specialist", simulate)
    args = ["voice_benchmark", str(source), "--overrides", str(overrides)]
    monkeypatch.setattr(sys, "argv", args)
    asyncio.run(benchmark.main())
    assert not calls and '"actual"' not in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", [*args, "--interpret"])
    asyncio.run(benchmark.main())
    captured = capsys.readouterr()
    first, second = map(json.loads, captured.out.splitlines())
    assert calls == ["Stop!"] and first["correct"] and first["interpretation"]["cost_usd"] == 0.01
    assert second["match"] and second["unsafe"] and second["reused"] and "interpretation" not in second
    assert "first plain 1 cases" in captured.err and "second plain 1 cases" in captured.err


def test_invalid_replay_fails_before_interpretation(tmp_path, monkeypatch):
    source = tmp_path / "clips.jsonl"
    line = json.dumps({"id": "01", "variant": "plain", "transcript": "I'm reading."})
    source.write_text(f"{line}\n{line}\n")
    monkeypatch.setattr(sys, "argv", ["voice_benchmark", str(source), "--interpret"])
    with pytest.raises(ValueError, match="duplicate transcript at line 2"):
        asyncio.run(benchmark.main())
