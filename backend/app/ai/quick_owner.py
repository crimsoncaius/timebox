"""CPU-only Quick owner inference. The model never supplies action arguments."""

import asyncio
import hashlib
import logging
import math
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from threading import Lock

from app.ai.decisions import Answer

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[2] / "quick_owner"
LABELS = (
    "battle_plan",
    "change_history",
    "chronicle",
    "clarify",
    "continue",
    "day",
    "goals",
    "habits",
    "internal",
    "recurring",
    "settings",
    "task_types",
    "trends",
)
TIMEOUT_SECONDS = 0.15
_slot = Lock()


@dataclass(frozen=True)
class Prediction:
    answer: Answer | None = None
    reason: str | None = None


def _verify(name, expected):
    path = ROOT / name
    with path.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != expected:
            raise ValueError("Unexpected Quick owner model")
    return str(path)


@cache
def load():
    """Initialize once per API process. A missing or incompatible model leaves Snap available."""
    try:
        model = _verify("owner.onnx", "38c2d4015ce58fb0f8f9f4b5bfeca468658485d47123dfd3c5136284a5a9a2d9")
        vocabulary = _verify(
            "tokenizer.json", "858fe1cd418807d6c71c01e24b6d3239a224a1e3c995472fef20841e09eab056"
        )
        import onnxruntime as ort
        from tokenizers import Tokenizer

        tokenizer = Tokenizer.from_file(vocabulary)
        tokenizer.no_padding()
        tokenizer.no_truncation()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        session = ort.InferenceSession(model, options, providers=["CPUExecutionProvider"])
        # Initialize CPU kernels before accepting requests with a short inference deadline.
        if _run(tokenizer, session, "Track reading").answer is None:
            raise ValueError("Invalid Quick owner output")
        return tokenizer, session
    except Exception as exc:
        log.warning("Quick owner inference unavailable (%s)", type(exc).__name__)
        return None


def _predict(message):
    # The worker retains the slot through cancellation or timeout. Never queue behind another inference.
    if not _slot.acquire(blocking=False):
        return Prediction(reason="busy")
    try:
        runtime = load()
        if runtime is None:
            return Prediction(reason="unavailable")
        return _run(*runtime, message)
    finally:
        _slot.release()


def _run(tokenizer, session, message):
    import numpy as np

    content = tokenizer.encode(message, add_special_tokens=False).ids
    if not content or len(content) > 22 or any(i in (50281, 50282, 50283) for i in content):
        return Prediction(reason="unsupported")
    ids = np.array([[50281, *content, 50282] + [50283] * (62 - len(content))], dtype=np.int64)
    scores = session.run(["owner_probabilities"], {"ids": ids, "pad_mask": ids != 50283})[0]
    if (
        scores.shape != (1, len(LABELS))
        or not np.all((scores >= 0) & (scores <= 1))
        or not math.isclose(float(scores.sum()), 1, abs_tol=1e-5)
    ):
        return Prediction(reason="invalid")
    index = int(scores.argmax())
    # Temperature scaling already lives in the exported ONNX graph.
    return Prediction(Answer(LABELS[index], float(scores[0, index])))


async def predict(message):
    try:
        async with asyncio.timeout(TIMEOUT_SECONDS):
            return await asyncio.to_thread(_predict, message)
    except TimeoutError:
        return Prediction(reason="timeout")
    except Exception:
        return Prediction(reason="error")
