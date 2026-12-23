"""Fit development candidates on frozen TS-Ettin prefix features, with an optional timer residual."""

import hashlib
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np
import onnxruntime as ort
import torch
from tokenizers import Tokenizer
from torch import nn

HERE = Path(__file__).parent
DAY = r"^(Leave room|Split the|Fix my actual|Move the|When does|What |Put |Extend |Reserve |Plan |Add |Reschedule )"
EXTRA = {
    "clarify": "Do it again|That one there|Make this longer|Can you correct it|No the earlier one|Which was that|What about it|Same as before|Go back to that|Edit the last thing|Use the other option|What about tomorrow|That didn't work|Do both of those|I meant the later one|That's wrong|Please fix it|Redo the previous one",
    "internal": "Tell a story about X|How do people learn X|Write me a song about X|Suggest a gift for someone who likes X|Give advice on X|Explain X to me|What is X|Can you compose an email about X",
    "continue": "Start my X stopwatch|I worked on X for 33 minutes|Just switched to X|I am doing X now|Stop my X timer now|Track the last 8 minutes of X|Clock out of X now|I'm on X right now|Record X from 9 to 11|I started X 12 minutes ago",
    "habits": "Tick the X habit for me|I finished X|X is finished|I got X done|Done with X|I completed X|Just did X|All done with X|I've finished X|Mark X habit complete|I did my X habit|Uncheck X for me",
    "battle_plan": "Complete my X task|Add a new X task|Mark the task for X done|Set my X task deadline|Create a task about X|Add X to my list of tasks",
    "day": "Plan X after breakfast|Am I available before X|Change my recorded X entry|Shorten the planned X block|Find time for X|Move my X appointment",
}


def norm(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


def corrected(text, label):
    core = re.sub(r"^(Hey, |Please |Can you |Could you |I need you to )", "", text)
    if label == "continue" and re.match(DAY, core):
        return "day"
    if label == "habits" and re.match("^Edit my .* routine$", core):
        return "recurring"
    return label


def train(root, out):
    if ort.__version__ != "1.23.2":
        raise ValueError("Use the pinned CPU runtime")
    torch.manual_seed(17)
    torch.set_num_threads(4)
    raw = (root / "train.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != "bdb8dface5bed7ccd1ea5abd7e25c2d76446158293d84bee477ec94a45df18a0":
        raise ValueError("Wrong v4 training data")
    corpus = json.loads(raw)
    labels = json.loads((root / "shared-int8.json").read_text())["heads"]["owner"]
    inputs = json.loads((out / "inputs.json").read_text())
    excluded = {norm(s["message"]) for s in inputs.values()}
    # Exclude all evaluation text, including the untouched splits, without inspecting targets.
    import csv

    with (HERE / "context.csv").open() as file:
        excluded.update(norm(r["message"]) for r in csv.DictReader(file))
    for split in ("development", "holdout"):
        excluded.update(
            norm(json.loads(s)["message"]) for s in (HERE / f"{split}.jsonl").read_text().splitlines()
        )
    cache = np.load(root / "shared.npz")
    x, mask = cache["x"], cache["mask"]
    vectors = {}
    data = {}
    changes = Counter()
    for i, (text, h, valid) in enumerate(corpus):
        if not valid and "owner" in h and norm(text) not in excluded:
            vectors[text] = x[i, mask[i]].mean(0)
            label = corrected(text, h["owner"])
            if label != h["owner"]:
                changes[label] += 1
            data[text] = label
    del x, mask
    tok = Tokenizer.from_file(str(root / "shared-tokenizer.json"))
    tok.no_padding()
    tok.no_truncation()
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 4
    opts.inter_op_num_threads = 1
    encoder = ort.InferenceSession(str(root / "ts150-prefix.onnx"), opts, providers=["CPUExecutionProvider"])

    def encode(text):
        ids = [50281, *tok.encode(text, add_special_tokens=False).ids, 50282]
        assert len(ids) <= 24
        ids = np.array([ids + [50283] * (64 - len(ids))], dtype=np.int64)
        outputs = encoder.run(None, dict(ids=ids, pad_mask=ids != 50283))[0]
        return outputs[0, ids[0] != 50283].mean(0)

    first = next(iter(data))
    np.testing.assert_allclose(encode(first), vectors[first], atol=0.002)
    # Train a residual on matched completions vs explicit controls.
    examples = []
    for topic in "Origami Sailing Saxophone Drumming Calligraphy Ballet Accounting Hiking".split():
        for label, patterns in EXTRA.items():
            for pattern in patterns.split("|"):
                text = pattern.replace("X", topic)
                if norm(text) in excluded:
                    continue
                data[text] = label
                if "X" in pattern:
                    examples.append((text, topic, label))
    for text in data:
        if text not in vectors:
            vectors[text] = encode(text)

    def features(array):
        return nn.functional.layer_norm(torch.tensor(np.stack(array)), (768,))

    train_x = features(list(vectors[t] for t in data))
    targets = torch.tensor([labels.index(label) for label in data.values()])
    net = nn.Sequential(nn.Linear(768, 192), nn.GELU(), nn.Dropout(0.15), nn.Linear(192, len(labels)))
    opt = torch.optim.AdamW(net.parameters(), lr=0.002)
    weights = targets.bincount().float().rsqrt()
    for _ in range(18):
        for ix in torch.randperm(len(targets)).split(96):
            loss = nn.functional.cross_entropy(net(train_x[ix]), targets[ix], weight=weights)
            opt.zero_grad()
            loss.backward()
            opt.step()
    net.eval()

    def overlap(text, label):
        return float(bool(set(norm(text).split()) & set(norm(label).split())))

    # The residual receives message features only when the timer overlaps the utterance.
    pairs = [(t, name, y) for t, name, y in examples]
    context_x = features([vectors[t] for t, _, _ in pairs])
    context_y = torch.tensor(
        [
            labels.index(
                "continue" if y == "habits" and not re.search(r"\b(tick|uncheck|habit)\b", t, re.I) else y
            )
            for t, _, y in pairs
        ]
    )
    residual = nn.Linear(768, len(labels))
    opt = torch.optim.AdamW(residual.parameters(), lr=0.002)
    frozen = net(context_x).detach()
    for _ in range(50):
        loss = nn.functional.cross_entropy(frozen + residual(context_x), context_y)
        opt.zero_grad()
        loss.backward()
        opt.step()
    print(len(data), changes, len(pairs), flush=True)
    torch.save(dict(message=net.state_dict(), timer=residual.state_dict(), labels=labels), out / "heads.pt")
    with torch.no_grad(), (out / "local.jsonl").open("w") as a, (out / "timer.jsonl").open("w") as b:
        for uid, state in inputs.items():
            text = state["message"]
            start = time.perf_counter()
            v = features([encode(text)])
            z = net(v)
            timer = state.get("current_activity", {}).get("label", "")
            adjusted = z + overlap(text, timer) * residual(v)
            ms = (time.perf_counter() - start) * 1000
            for f, logits in [(a, z), (b, adjusted)]:
                p = logits.softmax(1)
                print(
                    json.dumps(
                        dict(id=uid, choice=labels[int(p.argmax())], confidence=float(p.max()), ms=ms)
                    ),
                    file=f,
                )


if __name__ == "__main__":
    train(*map(Path, sys.argv[1:]))
