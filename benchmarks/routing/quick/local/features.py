"""Build a local Q1 cache. No provider calls or planner data."""

import csv
import hashlib
import json
import random
import sys
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from train_owner import EXTRA, corrected, norm  # noqa: E402

HERE = Path(__file__).resolve().parent
TOPICS = "tutoring|scales|rehearsal|design work|cleaning|ceramics|lunch|cycling|commuting|music|gardening|marketing|reading|email|yoga|client review|soccer|breakfast|the workshop|driving|my run|admin|stretching|the lab|sleep|work|dinner|meditation|shopping|planning|boxing|workouts|travel|research".split(
    "|"
)


def augment():
    rng = random.Random(211)
    for owner, patterns in EXTRA.items():
        for pattern in patterns.split("|"):
            for topic in "Origami Sailing Saxophone Drumming Calligraphy Ballet Accounting Hiking".split():
                yield pattern.replace("X", topic), owner
    for line in (HERE / "augment.txt").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        owner, *patterns = line.split(" | ")
        for pattern in patterns:
            for a in rng.sample(TOPICS, 8 if "X" in pattern else 1):
                b = rng.choice([t for t in TOPICS if t != a])
                yield pattern.replace("X", a).replace("Y", b), owner


def encoder(root):
    if ort.__version__ != "1.23.2":
        raise ValueError("Use ONNX Runtime 1.23.2")
    tok = Tokenizer.from_file(str(root / "shared-tokenizer.json"))
    tok.no_padding()
    tok.no_truncation()
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 4
    opts.inter_op_num_threads = 1
    model = ort.InferenceSession(str(root / "ts150-prefix.onnx"), opts, providers=["CPUExecutionProvider"])

    def encode(text):
        ids = [50281, *tok.encode(text, add_special_tokens=False).ids, 50282]
        if len(ids) > 24:
            raise ValueError(f"Message too long: {text}")
        tokens = np.array([ids + [50283] * (64 - len(ids))], dtype=np.int64)
        mask = tokens != 50283
        return model.run(None, dict(ids=tokens, pad_mask=mask))[0][0, :24], mask[0, :24]

    return encode


def prepare(root, out):
    raw = (root / "train.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != "bdb8dface5bed7ccd1ea5abd7e25c2d76446158293d84bee477ec94a45df18a0":
        raise ValueError("Wrong v4 corpus")
    corpus = json.loads(raw)
    held = set()
    for split in ("development", "holdout"):
        held.update(
            norm(json.loads(row)["message"])
            for row in (HERE.parent / f"{split}.jsonl").read_text().splitlines()
        )
    with (HERE.parent / "context.csv").open() as file:
        held.update(norm(row["message"]) for row in csv.DictReader(file))
    held.update(norm(line.split("|", 1)[1]) for line in (HERE / "fresh.psv").read_text().splitlines())
    seen = set()
    records = []
    # Only exact destination supervision transfers. Quick owns single tracking commands on Day.
    for i, (text, h, valid) in enumerate(corpus):
        k = norm(text)
        if valid or k in held or k in seen:
            continue
        if "owner" in h:
            owner = corrected(text, h["owner"])
        elif "destination" in h and h["destination"] == h["stay"]:
            owner = h["destination"]
            if owner == "day" and text.startswith(("Start the clock for ", "I want to record time for ")):
                owner = "continue"
        else:
            continue
        records.append((text, owner, i))
        seen.add(k)
    for text, owner in augment():
        k = norm(text)
        if k not in seen and k not in held:
            seen.add(k)
            records.append((text, owner, None))
    encode = encoder(root)
    with np.load(root / "shared.npz") as cache:
        x, m = cache["x"], cache["mask"]
    np.testing.assert_allclose(encode(corpus[0][0])[0], x[0], atol=0.002)
    print(len(records), "including", sum(i is None for _, _, i in records), "new", flush=True)
    pairs = [encode(t) if i is None else (x[i], m[i]) for t, _, i in records]
    dev = [json.loads(s) for s in (HERE.parent / "development.jsonl").read_text().splitlines()]
    pairs.extend(encode(r["message"]) for r in dev)
    v, mask = zip(*pairs, strict=True)
    out.mkdir(exist_ok=True, parents=True)
    np.savez(out / "cache.npz", x=np.stack(v), mask=np.stack(mask))
    (out / "train.json").write_text(json.dumps(records))


if __name__ == "__main__":
    prepare(*map(Path, sys.argv[1:]))
