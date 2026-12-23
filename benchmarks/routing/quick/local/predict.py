"""Single local classifier. Only the user message is passed to TS-Ettin."""

import json
import sys
import time
from pathlib import Path

import torch
from features import encoder
from fit import OwnerHead


def predict(root, out):
    torch.set_num_threads(4)
    checkpoint = torch.load(out / "token-29.pt", map_location="cpu", weights_only=True)
    net = OwnerHead(checkpoint["method"])
    net.load_state_dict(checkpoint["weights"])
    net.eval()
    encode = encoder(root)
    with (out / "local.jsonl").open("w") as stream, torch.inference_mode():
        for uid, text in json.loads((out / "messages.json").read_text()).items():
            start = time.perf_counter()
            x, mask = encode(text)
            prob = net(torch.from_numpy(x[None]), torch.from_numpy(mask[None])).softmax(-1)[0]
            choice = checkpoint["labels"][int(prob.argmax())]
            print(
                json.dumps(
                    dict(
                        id=uid,
                        choice=choice,
                        confidence=float(prob.max()),
                        probabilities=dict(zip(checkpoint["labels"], prob.tolist(), strict=True)),
                        ms=(time.perf_counter() - start) * 1000,
                    )
                ),
                file=stream,
            )


if __name__ == "__main__":
    predict(*map(Path, sys.argv[1:]))
