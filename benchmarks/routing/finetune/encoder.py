import json
from pathlib import Path

import numpy as np
import onnx
import torch
from data import groups
from model import Model, session, short_input
from onnx import numpy_helper as nh
from torch import nn
from torch.nn import functional as F


def prefix(model):
    tap = "/encoder/Add_20_output_0" if model.bek else "/bert/layers.18/Add_1_output_0"
    inputs = ["prefix_ids", "prefix_mask"] if model.bek else ["ids", "pad_mask"]
    g = onnx.load(model.file)
    g.graph.value_info.append(
        onnx.helper.make_tensor_value_info(
            tap,
            onnx.TensorProto.FLOAT,
            [1, 24 if model.bek else 64, 256 if model.bek else 768],
        )
    )
    graph = onnx.utils.Extractor(g).extract_model(inputs, [tap])
    onnx.checker.check_model(graph)
    onnx.save(graph, model.name + "-prefix.onnx")
    return graph


def cache(name):
    model = Model(name)
    graph = prefix(model)
    sess = session(graph.SerializeToString())
    keys = [v.name for v in graph.graph.input]
    sets = json.loads(Path("splits.json").read_text())
    msgs = list(
        dict.fromkeys(m for split in ["train", "validation"] for _, m, _ in sets[split])
    )
    xs = []
    masks = []
    for i, msg in enumerate(msgs):
        ids = short_input(model, msg)
        mask = ids != 50283
        xs.append(sess.run(None, dict(zip(keys, [ids, mask])))[0][0, :24])
        masks.append(mask[0, :24])
        if i % 500 == 0:
            print(name, i, flush=True)
    np.savez(name + "-cache.npz", msgs=msgs, x=xs, mask=masks)


if __name__ == "__main__":
    import sys

    cache(sys.argv[1])


class Matrix(nn.Module):
    def __init__(self, weight):
        super().__init__()
        self.register_buffer("base", weight)
        self.a = nn.Parameter(torch.randn(weight.size(0), 8) * 0.02)
        self.b = nn.Parameter(torch.zeros(8, weight.size(1)))

    def forward(self, x):
        return x @ (self.base + 2 * (self.a @ self.b))


class Block(nn.Module):
    def __init__(self, weights, norms):
        super().__init__()
        self.qkv, self.out, self.up, self.down = map(Matrix, weights)
        self.register_buffer("n1", norms[0])
        self.register_buffer("n2", norms[1])
        self.h = len(self.n1)
        phase = torch.arange(24)[:, None] * 160000 ** (-torch.arange(32) / 32)
        phase = phase.repeat(1, 2)
        self.register_buffer("cos", phase.cos())
        self.register_buffer("sin", phase.sin())

    def rotate(self, x):
        a, b = x.chunk(2, -1)
        return x * self.cos + torch.cat([-b, a], -1) * self.sin

    def forward(self, x, mask):
        q, k, v = (
            self.qkv(F.layer_norm(x, (self.h,), self.n1))
            .reshape(-1, 24, 3, self.h // 64, 64)
            .permute(2, 0, 3, 1, 4)
            .unbind(0)
        )
        s = (self.rotate(q) @ self.rotate(k).transpose(-1, -2)) / 8
        a = s.masked_fill(~mask[:, None, None, :], -1e4).softmax(-1) @ v
        x = x + self.out(a.transpose(1, 2).reshape(-1, 24, self.h))
        gate, val = self.up(F.layer_norm(x, (self.h,), self.n2)).chunk(2, -1)
        return x + self.down(F.gelu(gate) * val)


class Tail(nn.Module):
    def __init__(self, model):
        super().__init__()
        g = onnx.load(model.file)
        params = {a.name: a for a in g.graph.initializer}

        def get(k):
            return torch.tensor(nh.to_array(params[k]), dtype=torch.float32)

        def matrix(k):
            if model.bek:
                return get(k)
            key = k.removesuffix("_quantized")
            return (get(k) - get(key + "_zero_point")) * get(key + "_scale")

        prefix = "encoder.backbone." if model.bek else "bert."
        keys = list(
            dict.fromkeys(
                n.input[1]
                for n in g.graph.node
                if n.op_type in ["MatMul", "MatMulInteger"]
                and n.input[1].startswith("onnx::MatMul")
                and "/scorer/" not in n.output[0]
            )
        )
        depth = 7 if model.bek else 22
        assert len(keys) == 4 * depth
        self.layers = nn.ModuleList()
        for i in range(depth - 3, depth):
            norms = [
                get(f"{prefix}layers.{i}.{kind}_norm.weight")
                for kind in ["attn", "mlp"]
            ]
            self.layers.append(
                Block([matrix(k) for k in keys[i * 4 : i * 4 + 4]], norms)
            )
        self.register_buffer("norm", get(prefix + "final_norm.weight"))
        self.h = len(self.norm)
        self.head = nn.Sequential(
            nn.LayerNorm(self.h),
            nn.Linear(self.h, 128),
            nn.GELU(),
            nn.Dropout(0.15),
            nn.Linear(128, len(groups)),
        )

    def features(self, x, mask):
        for layer in self.layers:
            x = layer(x, mask)
        x = F.layer_norm(x, (self.h,), self.norm)
        return (x * mask[:, :, None]).sum(1) / mask.sum(1, keepdim=True)

    def forward(self, x, mask):
        return self.head(self.features(x[:, :24], mask[:, :24]))
