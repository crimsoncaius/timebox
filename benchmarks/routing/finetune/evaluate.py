import json
import resource
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from data import groups
from model import Model, session, short_input


def prob(z):
    e = np.exp(z - z.max(-1, keepdims=True))
    return e / e.sum(-1, keepdims=True)


def evaluate(name, method):
    model = Model(name)
    stem = name + "-" + method
    path = model.file if method == "base" else Path(stem + ".onnx")
    sess = session(str(path))
    sets = json.loads(Path("splits.json").read_text())

    pages = list(groups)
    keys = [item.name for item in sess.get_inputs()]

    def run(row):
        if method in ("frozen", "lora", "dense"):
            ids = short_input(model, row[1])
            logits = sess.run(None, dict(zip(keys, [ids, ids != 50283])))[0]
            return np.array([0.0, logits[0, pages.index(row[0])]])
        return sess.run(["logits"], model.feed(*row[:2]))[0].reshape(2, -1)[:, 0]

    v = np.stack([run(r) for r in sets["validation"]]).astype(float)
    ref = (
        prob(np.load(name + "-validation.npz")["base"])
        if method == "base"
        else np.load(stem + "-validation.npy")
    )
    err = float(abs(prob(v) - ref).max())
    assert err < 0.001, (stem, err)
    y = np.array([r[2] for r in sets["validation"]])
    temp = min(
        np.geomspace(0.05, 20, 241),
        key=lambda t: -np.log(prob(v / t)[np.arange(len(y)), y].clip(1e-15)).mean(),
    )
    conf = prob(v / temp).max(1)
    ok = v.argmax(1) == y
    cutoff = next(
        (
            float(t)
            for t in np.unique(conf)
            if (conf >= t).sum() >= 30 and ok[conf >= t].mean() >= 0.99
        ),
        None,
    )
    result = {
        "model": name,
        "method": method,
        "temp": temp,
        "cutoff": cutoff,
        "validation_accepted": int((conf >= cutoff).sum()) if cutoff else 0,
        "max_error": err,
        "MiB": path.stat().st_size / 2**20,
    }
    preds = {}
    for split in ["test", "transfer"]:
        rows = sets[split]
        times = []
        pairs = {}
        preds[split] = []
        for page, msg, label in rows:
            start = time.perf_counter_ns()
            p = prob(run([page, msg]).astype(float) / temp)
            pred = int(p.argmax())
            accepted = cutoff is not None and bool(p.max() >= cutoff)
            times.append((time.perf_counter_ns() - start) / 1e6)
            pairs.setdefault(msg, []).append(pred == label)
            preds[split].append([page, msg, label, pred, float(p[1]), accepted])
        correct = [r[2] == r[3] for r in preds[split]]
        accepted = [r[2] == r[3] for r in preds[split] if r[-1]]
        result[split] = {
            "n": len(rows),
            "correct": sum(correct),
            "accepted": len(accepted),
            "errors_accepted": accepted.count(False),
            "false_stay": sum(r[2] > r[3] for r in preds[split]),
        }
        if split == "test":
            result.update(
                median_ms=float(np.median(times)),
                p95_ms=float(np.percentile(times, 95)),
                both=sum(all(a) for a in pairs.values()),
            )
    result["peak_MiB"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (
        2**20 if sys.platform == "darwin" else 1024
    )
    Path(stem + "-predictions.json").write_text(json.dumps(preds, indent=2))
    print(json.dumps(result))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        evaluate(*sys.argv[1:])
    else:
        results = []
        for name in ["bekko", "ts17", "ts32", "ts150"]:
            for method in ["base", "supervised", "distilled"]:
                r = json.loads(
                    subprocess.check_output([sys.executable, __file__, name, method])
                )
                print(
                    name, method, r["test"], r["transfer"], r["median_ms"], flush=True
                )
                results.append(r)
                Path("results.json").write_text(json.dumps(results, indent=2))
