import io
import sys

import onnx
import torch
from encoder import Tail
from model import Model


def export(name, method):
    stem = name + "-" + method
    tail = Tail(Model(name)).eval()
    trained = torch.load(stem + ".pt", map_location="cpu", weights_only=True)
    assert set(trained) == set(dict(tail.named_parameters()))
    tail.load_state_dict(trained, strict=False)
    pre = onnx.load(name + "-prefix.onnx")
    n = 24 if name == "bekko" else 64
    buf = io.BytesIO()
    opset = next(x.version for x in pre.opset_import if x.domain == "")
    torch.onnx.export(
        tail,
        (torch.randn(1, n, tail.h), torch.ones(1, n, dtype=torch.bool)),
        buf,
        dynamo=False,
        opset_version=opset,
        input_names=["hidden", "valid"],
        output_names=["scores"],
    )
    sub = onnx.compose.add_prefix(onnx.load_from_string(buf.getvalue()), "tail/")
    rename = {
        "tail/hidden": pre.graph.output[0].name,
        "tail/valid": pre.graph.input[1].name,
    }
    for node in sub.graph.node:
        for i, k in enumerate(node.input):
            node.input[i] = rename.get(k, k)
    pre.graph.node.extend(sub.graph.node)
    pre.graph.initializer.extend(sub.graph.initializer)
    pre.graph.output[0].CopyFrom(sub.graph.output[0])
    onnx.checker.check_model(pre)
    onnx.save(pre, stem + ".onnx")


if __name__ == "__main__":
    for method in ["frozen", "lora", "dense"]:
        export(sys.argv[1], method)
