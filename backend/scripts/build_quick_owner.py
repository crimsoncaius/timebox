"""Rebuild the calibrated Q1 graph from our trained head and the pinned TS-Ettin encoder."""

import hashlib
import shutil
import tempfile
import urllib.request
from pathlib import Path

import onnx

ROOT = Path(__file__).resolve().parents[1] / "quick_owner"
REVISION = "17da873b49fbfb6af57f135e6bdb4afc7f2444c8"
URL = f"https://huggingface.co/typestrict/TS-Ettin-150M/resolve/{REVISION}"


def verify(path, expected):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError(f"Unexpected Q1 model artifact: {path.name}")


def download(path, name, digest):
    with urllib.request.urlopen(f"{URL}/{name}", timeout=120) as response, path.open("wb") as stream:
        shutil.copyfileobj(response, stream)
    verify(path, digest)


def build():
    with tempfile.TemporaryDirectory(dir=ROOT) as folder:
        base = Path(folder) / "base.onnx"
        tokenizer = Path(folder) / "tokenizer.json"
        output = Path(folder) / "owner.onnx"
        download(
            base, "onnx/model_int8.onnx", "8d6d171ef9618b0001803960e1840eecd4222a626be817024e55b983db7bb2c9"
        )
        download(
            tokenizer, "tokenizer.json", "858fe1cd418807d6c71c01e24b6d3239a224a1e3c995472fef20841e09eab056"
        )
        model = onnx.load(base, load_external_data=False)
        head = onnx.load(ROOT / "head.onnx", load_external_data=False)
        tap = head.graph.input[0]
        model.graph.value_info.append(tap)
        graph = onnx.utils.Extractor(model).extract_model(["ids", "pad_mask"], [tap.name])
        graph.graph.node.extend(head.graph.node)
        graph.graph.initializer.extend(head.graph.initializer)
        del graph.graph.output[:]
        graph.graph.output.extend(head.graph.output)
        onnx.checker.check_model(graph)
        onnx.save(graph, output)
        verify(output, "38c2d4015ce58fb0f8f9f4b5bfeca468658485d47123dfd3c5136284a5a9a2d9")
        tokenizer.replace(ROOT / tokenizer.name)
        output.replace(ROOT / output.name)


if __name__ == "__main__":
    build()
