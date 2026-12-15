import json
from pathlib import Path

import requests
from data import instruction, options, state

path = Path("teacher.jsonl")
with requests.Session() as s, path.open("a+") as f:
    f.seek(0)
    for i, (page, msg, y) in enumerate(
        json.loads(Path("splits.json").read_text())["train"]
    ):
        line = f.readline()
        if line:
            assert json.loads(line)[:2] == [page, msg]
            continue
        q = {
            "type": "choice",
            "instructions": instruction,
            "criteria": dict(zip(["stay", "route"], options)),
        }
        r = s.post(
            "http://127.0.0.1:19662/v1/systemone",
            json={"state": state(page, msg), "questions": {"decision": q}},
            timeout=25,
        )
        r.raise_for_status()
        p = r.json()["answers"]["decision"]["probabilities"]
        assert abs(sum(p.values()) - 1) < 1e-4
        print(json.dumps([page, msg, p["route"]]), file=f, flush=True)
