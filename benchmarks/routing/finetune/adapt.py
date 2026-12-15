import json
import sys
from pathlib import Path

import numpy as np
import torch
from data import groups
from encoder import Tail
from model import Model
from torch.nn import functional as F


def train(name):
    torch.set_num_threads(4)
    device = "mps"
    torch.manual_seed(17)
    model = Tail(Model(name)).to(device)
    cache = np.load(name + "-cache.npz")
    x = torch.tensor(cache["x"], device=device)
    mask = torch.tensor(cache["mask"], device=device)
    ids = {s: i for i, s in enumerate(cache["msgs"])}
    sets = json.loads(Path("splits.json").read_text())

    def rows(split):
        return torch.tensor(
            [[ids[m], list(groups).index(p), y] for p, m, y in sets[split]],
            device=device,
        ).T

    train_ids, pages, labels = rows("train")
    v, vp, vy = rows("validation")
    with torch.no_grad():
        h = torch.cat(
            [
                model.features(b, mask[i * 128 : i * 128 + len(b)])
                for i, b in enumerate(x.split(128))
            ]
        )
    start = {k: t.detach().clone() for k, t in model.head.state_dict().items()}
    for method in ["frozen", "lora", "dense"]:
        if method == "dense":
            torch.manual_seed(17)
            model = Tail(Model(name)).to(device)
            n = len({m for _, m, _ in sets["train"]})
            dense = torch.ones((n, len(groups)), device=device)
            dense[train_ids, pages] = labels.float()
        model.head.load_state_dict(start)
        torch.manual_seed(17)
        opt = torch.optim.AdamW(
            [
                {"params": model.head.parameters(), "lr": 0.002},
                {"params": model.layers.parameters(), "lr": 0.0006},
            ]
        )

        def run(ix, pg, model=model, method=method):
            z = model.head(h[ix]) if method == "frozen" else model(x[ix], mask[ix])
            return z.gather(1, pg[:, None]).flatten()

        best = 1e6
        history = []
        stem = name + "-" + method
        for epoch in range(1, 11):
            model.train()
            for ix in torch.randperm(n if method == "dense" else len(labels)).split(
                128
            ):
                ix = ix.to(device)
                if method == "dense":
                    z = model(x[ix], mask[ix])
                    loss = F.binary_cross_entropy_with_logits(
                        z, dense[ix], weight=1 - 0.88888889 * dense[ix]
                    )
                else:
                    z = run(train_ids[ix], pages[ix])
                    loss = F.binary_cross_entropy_with_logits(z, labels[ix].float())
                opt.zero_grad()
                loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                opt.step()
            model.eval()
            with torch.no_grad():
                val = run(v, vp)
                loss = F.binary_cross_entropy_with_logits(val, vy.float()).item()
                acc = float(((val > 0) == vy).float().mean())
                history.append([epoch, loss, acc])
                print(stem, epoch, loss, acc, flush=True)
                if loss < best:
                    best = loss
                    torch.save(
                        {k: t.detach().cpu() for k, t in model.named_parameters()},
                        stem + ".pt",
                    )
                    np.save(
                        stem + "-validation.npy",
                        torch.stack([-val, val], 1).div(2).softmax(1).cpu().numpy(),
                    )
        Path(stem + ".json").write_text(json.dumps(history))


if __name__ == "__main__":
    train(sys.argv[1])
