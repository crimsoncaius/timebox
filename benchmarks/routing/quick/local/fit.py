"""Compare word-level and mean-pooling heads using the same examples and encoder."""

import json
import sys
from pathlib import Path

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

HERE = Path(__file__).resolve().parent


class OwnerHead(nn.Module):
    def __init__(self, method):
        super().__init__()
        self.method = method
        self.proj = nn.Linear(768, 192)
        self.out = nn.Sequential(nn.Dropout(0.15), nn.Linear(192 if method == "mean" else 384, 13))

    def forward(self, x, mask):
        weights = mask.unsqueeze(-1)

        def average(values):
            return (values * weights).sum(1) / weights.sum(1)

        if self.method == "mean":
            hidden = F.gelu(self.proj(F.layer_norm(average(x), (768,))))
        else:
            tokens = F.gelu(self.proj(F.layer_norm(x, (768,))))
            peaks = tokens.masked_fill(~weights, -1e4).amax(1)
            hidden = torch.cat([peaks, average(tokens)], 1)
        return self.out(hidden)


def fit(out, methods=("mean", "token")):
    torch.set_num_threads(4)
    records = json.loads((out / "train.json").read_text())
    labels = sorted({label for _, label, _ in records})
    y = torch.tensor([labels.index(lab) for _, lab, _ in records])
    dev = [json.loads(line) for line in (HERE.parent / "development.jsonl").read_text().splitlines()]
    n = len(records)
    with np.load(out / "cache.npz") as cache:
        x, mask = torch.from_numpy(cache["x"]), torch.from_numpy(cache["mask"])
    assert len(x) == n + len(dev) and len(labels) == 13
    runs = []
    for method in methods:
        for seed in [17, 29, 53]:
            torch.manual_seed(seed)
            model = OwnerHead(method)
            opt = torch.optim.AdamW(model.parameters(), lr=0.002)
            w = y.bincount().float().rsqrt()
            for _ in range(18):
                model.train()
                for idx in torch.randperm(n).split(96):
                    loss = F.cross_entropy(model(x[idx], mask[idx]), y[idx], weight=w)
                    opt.zero_grad()
                    loss.backward()
                    opt.step()
            model.eval()
            with torch.no_grad():
                logits = model(x[n:], mask[n:])
                pred = [labels[i] for i in logits.argmax(-1)]
                right = sum(
                    p in [r["owner"], *r.get("acceptable", [])] for p, r in zip(pred, dev, strict=True)
                )
            print(method, seed, right, flush=True)
            runs.append(dict(method=method, seed=seed, correct=right))
            torch.save(
                dict(labels=labels, weights=model.state_dict(), method=method), out / f"{method}-{seed}.pt"
            )
    (out / "development.json").write_text(json.dumps(runs, indent=2) + "\n")


if __name__ == "__main__":
    fit(Path(sys.argv[1]))
