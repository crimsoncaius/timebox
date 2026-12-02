"""Concurrent execution of one admitted read round (ADR 0023).

Each read opens its own database session in a worker thread, so independent
reads can overlap on a pooled database. SQLite runs them one at a time: the
in-memory test database shares a single connection and file databases
serialize Assistant evidence writes. Results keep request order.
"""

from __future__ import annotations

import asyncio

from app.core.config import get_settings

READ_FAILED = "This read failed. Its data could not be verified; other reads may still succeed."


def read_concurrency() -> int:
    from app.db.session import get_engine

    if get_engine().dialect.name == "sqlite":
        return 1
    return max(1, get_settings().assistant_read_concurrency)


async def run_round(calls, tools, on_error, *, limit: int | None = None) -> list:
    """Invoke every call, at most `limit` at once, returning results in request order.

    A failed read becomes its own error result; cancellation (a BaseException)
    cancels the whole round.
    """
    gate = asyncio.Semaphore(limit or read_concurrency())

    async def one(call):
        async with gate:
            try:
                return await tools[call["name"]].ainvoke(call)
            except Exception:
                return await on_error(call, READ_FAILED)

    return list(await asyncio.gather(*(one(call) for call in calls)))


class ReadOrder:
    """Releases read data events in the order the model requested the calls.

    Concurrent reads finish in any order; their snapshot_read/read_error events
    are held until every earlier call in the round has produced its result.
    """

    def __init__(self):
        self.order: list[str] = []
        self.ready: dict[str, list] = {}
        self.released = 0

    def start(self, call_ids):
        leftover = self.flush()
        self.order, self.ready, self.released = list(call_ids), {}, 0
        return leftover

    def add(self, call_id, items):
        if call_id not in self.order[self.released:]:
            return items
        self.ready.setdefault(call_id, []).extend(items)
        released = []
        while self.released < len(self.order) and self.order[self.released] in self.ready:
            released.extend(self.ready.pop(self.order[self.released]))
            self.released += 1
        return released

    def flush(self):
        released = [item for call_id in self.order[self.released:] for item in self.ready.pop(call_id, [])]
        self.order, self.ready, self.released = [], {}, 0
        return released
