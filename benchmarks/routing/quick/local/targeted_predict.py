"""Save logits for the original and targeted heads with the same encoder inputs."""

import json
import sys
from pathlib import Path

import numpy as np
import torch
from features import encoder
from fit import OwnerHead
from torch import nn


class Heads(nn.Module):
    def __init__(self, folder):
        super().__init__()
        self.heads = nn.ModuleList()
        for seed in (17, 29, 53):
            ckpt = torch.load(folder / f"token-{seed}.pt", map_location="cpu", weights_only=True)
            if self.heads and self.labels != ckpt["labels"]:
                raise ValueError("Label order changed")
            self.labels = ckpt["labels"]
            net = OwnerHead("token")
            net.load_state_dict(ckpt["weights"])
            self.heads.append(net)

    def forward(self, x, mask):
        return torch.stack([net(x, mask) for net in self.heads]).mean(0)


@torch.inference_mode()
def predict(root, base, out):
    torch.set_num_threads(4)
    models = {"original": Heads(base).eval(), "targeted": Heads(out).eval()}
    messages = json.loads((out / "messages.json").read_text())
    encode = encoder(root)
    values, masks = zip(*(encode(t) for t in messages.values()), strict=True)
    x = torch.from_numpy(np.stack(values))
    mask = torch.from_numpy(np.stack(masks))
    data = {uid: {"id": uid} for uid in messages}
    labels = models["original"].labels
    for name, model in models.items():
        if model.labels != labels or labels != sorted(labels):
            raise ValueError("Expected the same sorted owner codes")
        for suffix, head in (("29", model.heads[1]), ("mean", model)):
            logits = head(x, mask).tolist()
            for uid, vector in zip(messages, logits, strict=True):
                data[uid][f"{name}_{suffix}"] = vector
    with (out / "logits.jsonl").open("w") as file:
        for row in data.values():
            print(json.dumps(row, separators=(",", ":")), file=file)


if __name__ == "__main__":
    predict(*map(Path, sys.argv[1:]))
