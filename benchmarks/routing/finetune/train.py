import json
import sys
from pathlib import Path

import numpy as np
import onnx
import torch
import torch.nn.functional as F
from model import Model
from onnx import numpy_helper as nh


def prepare(model):
    g = onnx.load(model.file)
    params = {a.name: a for a in g.graph.initializer}

    def tensor(k):
        return torch.tensor(nh.to_array(params[k]), dtype=torch.float32)

    if model.bek:
        keys = [
            "encoder.backbone.layers.6.mlp_norm.weight",
            "onnx::MatMul_3110",
            "onnx::MatMul_3111",
            "encoder.backbone.final_norm.weight",
            "heads.heads.choice.weight",
        ]
        return g, keys, list(map(tensor, keys))
    keys = ["scorer.0.weight", "scorer.0.bias", "scorer.2.bias", "scorer.4.bias"]
    weights = list(map(tensor, keys))
    nodes = list(g.graph.node)
    replacements = []
    for i, n in enumerate(nodes):
        if n.op_type != "MatMulInteger" or "/scorer/" not in n.output[0]:
            continue
        prefix = n.input[1].removesuffix("_quantized")
        keys.append(prefix + "_trained")
        weights.append(
            (tensor(n.input[1]) - tensor(prefix + "_zero_point"))
            * tensor(prefix + "_scale")
        )
        assert [a.op_type for a in nodes[i - 2 : i + 3]] == [
            "DynamicQuantizeLinear",
            "Mul",
            "MatMulInteger",
            "Cast",
            "Mul",
        ]
        replacements.append(
            (
                i,
                onnx.helper.make_node(
                    "MatMul",
                    [nodes[i - 2].input[0], keys[-1]],
                    [nodes[i + 2].output[0]],
                ),
            )
        )
    assert len(replacements) == 2
    for i, node in reversed(replacements):
        nodes[i - 2 : i + 3] = [node]
    del g.graph.node[:]
    g.graph.node.extend(nodes)
    return g, keys, weights


def score(x, w, mask):
    if len(w) == 5:
        norm, up, down, final, choice = w
        gate, value = (F.layer_norm(x, (256,), norm) @ up).chunk(2, -1)
        h = x + (F.gelu(gate) * value) @ down
        s = F.linear(F.layer_norm(h, (256,), final), choice).squeeze(-1)
        return (s * mask).sum(-1) / mask.sum(-1)
    norm, b, b2, b4, m2, m4 = w
    return (
        F.gelu(F.layer_norm(x, (x.size(-1),), norm, b) @ m2 + b2) @ m4 + b4
    ).squeeze(-1)


def train(name):
    model = Model(name)
    g, keys, initial = prepare(model)

    def load(split):
        d = np.load(name + "-" + split + ".npz")
        return [torch.from_numpy(d[k]) for k in ["x", "y", "mask", "base"]]

    x, y, mask, _ = load("train")
    vx, vy, _, base = load("validation")
    rows = json.loads(Path("splits.json").read_text())["train"]
    teacher = [json.loads(l) for l in Path("teacher.jsonl").read_text().splitlines()]
    assert [r[:2] for r in teacher] == [r[:2] for r in rows]
    p = torch.tensor([[1 - r[2], r[2]] for r in teacher])
    soft = (p.clamp_min(1e-10).log() / 2).softmax(-1)
    diff = (score(vx, initial, mask).softmax(-1) - base.softmax(-1)).abs()
    print(
        name,
        "teacher",
        float((p.argmax(1) == y).float().mean()),
        "base probability error mean/max",
        diff.mean().item(),
        diff.max().item(),
        flush=True,
    )
    if model.bek:
        assert diff.max() < 0.001
    for method, a in [("supervised", 0), ("distilled", 0.35)]:
        history = []
        best = float("inf")
        for seed in [17, 29, 43]:
            rng = torch.Generator().manual_seed(seed)
            w = [v.clone().requires_grad_() for v in initial]
            opt = torch.optim.AdamW(w, lr=0.0005)
            for epoch in range(1, 13):
                for ix in torch.randperm(len(y), generator=rng).split(32):
                    z = score(x[ix], w, mask)
                    loss = (1 - a) * F.cross_entropy(z, y[ix]) + 4 * a * F.kl_div(
                        (z / 2).log_softmax(-1), soft[ix], reduction="batchmean"
                    )
                    opt.zero_grad()
                    loss.backward()
                    opt.step()
                with torch.no_grad():
                    val = score(vx, w, mask)
                    nll = F.cross_entropy(val, vy).item()
                    history.append(
                        {
                            "seed": seed,
                            "epoch": epoch,
                            "nll": nll,
                            "accuracy": float((val.argmax(1) == vy).float().mean()),
                        }
                    )
                    if nll < best:
                        best = nll
                        chosen = [v.detach().clone() for v in w]
                        selected = history[-1]
        print(name, method, selected, flush=True)
        stem = name + "-" + method
        Path(stem + ".json").write_text(
            json.dumps({"selected": selected, "history": history}, indent=2)
        )
        keep = [v for v in g.graph.initializer if v.name not in keys]
        del g.graph.initializer[:]
        g.graph.initializer.extend(
            keep + [nh.from_array(v.numpy(), k) for k, v in zip(keys, chosen)]
        )
        onnx.checker.check_model(g)
        onnx.save(g, stem + ".onnx")
        np.save(stem + "-validation.npy", score(vx, chosen, mask).softmax(-1).numpy())


if __name__ == "__main__":
    torch.set_num_threads(4)
    for arg in sys.argv[1:]:
        train(arg)
