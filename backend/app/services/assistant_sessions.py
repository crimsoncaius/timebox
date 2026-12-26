"""Per-worker handles for Assistant runs; the database is the source of truth.

Run ownership, stop requests and liveness are leased in the database (ADR 0023),
so any worker or replica can accept a stop for a run another worker streams.
This process keeps only the asyncio task of the runs it generates and a cache
of conversation context, which every new run reloads from storage, so a cache
miss is harmless and another worker's acknowledgement is never missed.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from fastapi import HTTPException
from langchain_core.messages import HumanMessage

from app.services import assistant_runs, assistant_storage
from app.services.account_context import current_owner
from app.services.accounts import AccessDenied


def cache_key(key: str) -> str | tuple[UUID, str]:
    owner = current_owner.get()
    return (owner, key) if owner is not None else key


def exchanges(messages) -> int:
    # Replayed tool calls add messages, so count questions rather than halving.
    return sum(isinstance(m, HumanMessage) for m in messages)


@dataclass
class Conversation:
    messages: list = field(default_factory=list)
    touched: float = field(default_factory=time.monotonic)
    run_id: str | None = None
    task: asyncio.Task | None = None
    stop_requested: bool = False
    detached: bool = False
    snapshots: dict = field(default_factory=dict)
    capabilities: list[str] = field(default_factory=list)
    exchange_count: int = 0

    def refresh(self, context):
        self.capabilities, self.messages, self.snapshots = context
        self.exchange_count = exchanges(self.messages)

    def cancel(self):
        self.stop_requested = True
        if self.task and not self.task.cancelling():
            self.task.cancel()


class Conversations:
    def __init__(self, worker_id=None):
        self.items: dict[str | tuple[UUID, str], Conversation] = {}
        self.worker_id = worker_id or assistant_runs.worker_identity()

    async def create(self, capabilities=None, previous_conversation_id=None) -> str:
        self.prune()
        key = str(uuid4())
        stopping = await asyncio.to_thread(assistant_storage.create, key, capabilities or [], previous_conversation_id)
        if previous_conversation_id:
            self._closed(previous_conversation_id, stopping)
        self.items[cache_key(key)] = Conversation(capabilities=capabilities or [])
        return key

    def prune(self):
        # Eviction bounds RAM only; it never expires a stored conversation.
        for key, item in list(self.items.items()):
            if item.run_id is None and time.monotonic() - item.touched >= 3600:
                del self.items[key]
        if len(self.items) >= 100:
            idle = [(key, item) for key, item in self.items.items() if item.run_id is None]
            if idle:
                del self.items[min(idle, key=lambda pair: pair[1].touched)[0]]
            else:
                raise HTTPException(429, "Too many active responses. Try again later.")

    def get(self, key) -> Conversation:
        item = self.items.get(cache_key(key))
        if item is None:
            self.prune()
            item = Conversation()
            item.refresh(assistant_storage.load(key))
            self.items[cache_key(key)] = item
        return item

    def reserve(self, key, run_id) -> Conversation:
        """Reserve locally; ``assistant_storage.begin`` with this worker as owner
        then excludes runs on other workers."""
        from app.services.command_receipts import claim_token
        if claim_token.get():
            # Detached handles belong to the attempt. Stop is fenced in storage.
            return Conversation(run_id=run_id, detached=True)
        item = self.items.get(cache_key(key))
        if item is None:
            self.prune()
            item = self.items[cache_key(key)] = Conversation()
        if item.run_id is not None:
            raise HTTPException(409, "A response is already running. Stop it or wait.")
        item.detached = False
        item.stop_requested = False
        item.run_id = run_id
        item.touched = time.monotonic()
        return item

    def watch(self, key, run_id, task) -> asyncio.Task:
        """Heartbeat a run this worker generates; cancel it when any worker asks."""
        watcher = asyncio.create_task(self._watch(run_id, task))
        task.add_done_callback(lambda _: watcher.cancel())
        return watcher

    async def _watch(self, run_id, task):
        while not task.done():
            await asyncio.sleep(assistant_runs.HEARTBEAT_SECONDS)
            if task.done():
                return
            try:
                keep = await asyncio.to_thread(assistant_runs.heartbeat, run_id, self.worker_id)
            except AccessDenied:
                keep = False
            except Exception:
                continue  # A transient failure is covered by the lease.
            if not keep:
                task.cancel()
                return

    async def stop(self, key, run_id):
        item = self.items.get(cache_key(key))
        settle_owner = self.worker_id
        if item and item.run_id == run_id:
            item.cancel()
            if item.task:
                # Let the active producer drain its in-flight checkpoint and
                # settle the stop, just as it would on a different worker.
                settle_owner = None
        target = await asyncio.to_thread(assistant_storage.stop, key, run_id, owner=settle_owner)
        if target and (not item or item.run_id != run_id):
            owner = current_owner.get()
            for identity, active in self.items.items():
                if (identity[0] if isinstance(identity, tuple) else None) == owner and active.run_id == run_id:
                    active.cancel()
                    break

    async def acknowledge(self, key, run_id):
        await asyncio.to_thread(assistant_storage.acknowledge, key, run_id)
        context = await asyncio.to_thread(assistant_storage.load, key)
        item = self.items.get(cache_key(key))
        if item and item.run_id is None:
            item.refresh(context)
            item.touched = time.monotonic()

    async def delete(self, key):
        # Compatibility endpoint: New conversation closes, never erases history.
        stopping = await asyncio.to_thread(assistant_storage.close, key)
        self._closed(key, stopping)

    def _closed(self, key, stopping):
        # Another client can resume and send as soon as close commits. Never
        # cancel a newer local run that arrived while this worker was awaiting it.
        identity = cache_key(key)
        item = self.items.get(identity)
        if item and (item.run_id is None or item.stop_requested or item.run_id in stopping):
            del self.items[identity]
            item.cancel()


conversations = Conversations()
