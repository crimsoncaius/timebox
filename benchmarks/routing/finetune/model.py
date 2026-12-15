import json
import os
from pathlib import Path

import numpy as np
import onnx
import onnxruntime as ort
from data import instruction, options, state
from tokenizers import Tokenizer

root = Path(os.environ["WEIGHTS"])


def session(path):
    opt = ort.SessionOptions()
    opt.intra_op_num_threads = opt.inter_op_num_threads = 1
    opt.log_severity_level = 3
    return ort.InferenceSession(path, opt, providers=["CPUExecutionProvider"])


class Model:
    def __init__(self, name):
        self.name = name
        self.bek = name == "bekko"
        self.file = next(root.glob(name + "-*.onnx"))
        self.tokenizer = Tokenizer.from_file(str(root / (name + "-tokenizer.json")))
        self.tokenizer.no_padding()
        self.tap = (
            "/encoder/Add_67_output_0" if self.bek else "/GatherElements_output_0"
        )
        if not self.bek:
            self.config = json.loads((root / (name + "-config.json")).read_text())[
                "dinah"
            ]

    def ids(self, text):
        return self.tokenizer.encode(text, add_special_tokens=False).ids

    def feed(self, page, msg):
        text = state(page, msg)
        if self.bek:
            p = [
                50281,
                *self.ids("Instruction: "),
                *self.ids(instruction),
                *self.ids("\n"),
                *self.ids("State: "),
                *self.ids(json.dumps(text)),
                50282,
            ]
            docs = [
                [*self.ids("Candidate: " + k + ": " + v), 50282]
                for k, v in zip(["stay", "route"], options)
            ]
            w = max(map(len, docs))
            d = np.array([row + [50283] * (w - len(row)) for row in docs])
            return {
                "prefix_ids": np.array([p]),
                "prefix_mask": np.ones((1, len(p)), bool),
                "doc_ids": d,
                "doc_mask": d != 50283,
                "owners": np.zeros(2, np.int64),
            }
        tokens = [50281, *self.ids(instruction), 50282, *self.ids(text), 50282]
        pos = []
        for option in options:
            pos.append(len(tokens))
            tokens.extend([self.config["opt_token_id"], *self.ids(option)])
        padded = np.array(
            [tokens + [50283] * (-len(tokens) % self.config["pad_multiple"])]
        )
        return {
            "ids": padded,
            "pad_mask": padded != 50283,
            "opt_positions": np.array([pos]),
            "opt_mask": np.ones((1, 2), bool),
            "qtype": np.array([1]),
        }


def capture(name):
    model = Model(name)
    graph = onnx.load(model.file)
    graph.graph.output.append(
        onnx.helper.make_tensor_value_info(
            model.tap, onnx.TensorProto.FLOAT, [None, None, None]
        )
    )
    sess = session(graph.SerializeToString())
    for split, rows in json.loads(Path("splits.json").read_text()).items():
        xs = []
        base = []
        labels = []
        for page, msg, y in rows:
            feed = model.feed(page, msg)
            logits, x = sess.run(["logits", model.tap], feed)
            base.append(logits.reshape(2, -1)[:, 0])
            xs.append(x if model.bek else x[0])
            labels.append(y)
        np.savez(
            name + "-" + split + ".npz",
            x=np.stack(xs),
            base=np.stack(base),
            y=np.array(labels),
            mask=feed.get("doc_mask", np.ones(1)),
        )
        print(name, split, len(xs), xs[0].shape, flush=True)


if __name__ == "__main__":
    import sys

    capture(sys.argv[1])


def short_input(model, msg):
    ids = [50281, *model.ids(msg), 50282]
    assert len(ids) <= 24
    return np.array(
        [ids + [50283] * ((24 if model.bek else 64) - len(ids))], dtype=np.int64
    )
