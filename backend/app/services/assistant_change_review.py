from dataclasses import dataclass
from typing import Any


@dataclass
class ChangeReview:
    title: str
    details: list[str]
    confirm_label: str
    guard: Any
