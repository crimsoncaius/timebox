"""A planner has one local dispatcher. The database limits live commands across dispatchers.

The database owns the queue. A local worker can also stream live progress to
its original observer. A different process can replay the terminal frames.
"""

from __future__ import annotations

import asyncio
import contextvars
import datetime as dt
import json
import logging
from contextlib import suppress

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.time import as_utc
from app.db.session import get_engine
from app.models.account import Account
from app.services import command_receipts as store
from app.services.account_context import current_owner
from app.services.accounts import AccessDenied

log = logging.getLogger(__name__)
_workers: dict[tuple, asyncio.Task] = {}
_observers: dict[tuple, asyncio.Queue] = {}
_woken: dict[tuple, asyncio.Event] = {}


def identity():
    return asyncio.get_running_loop(), current_owner.get()


def wake():
    key = identity()
    if key in _workers and not _workers[key].done():
        # Acceptance can race an empty queue query already in flight.
        _woken[key].set()
        return
    _woken[key] = asyncio.Event()
    context = contextvars.Context()
    context.run(current_owner.set, key[1])
    task = asyncio.create_task(drain(), context=context)
    _workers[key] = task

    def release(done):
        if _workers.get(key) is done:
            _workers.pop(key)
            _woken.pop(key, None)

    task.add_done_callback(release)


async def _claimed(job):
    store.claim_token.set(job.owner)
    store.active_command.set(job)
    await run(job)


async def drain():
    signal = _woken.setdefault(identity(), asyncio.Event())
    active = set()
    try:
        while True:
            signal.clear()
            for task in list(active):
                if task.done():
                    active.remove(task)
                    task.result()
            job = await asyncio.to_thread(store.claim)
            if job is not None:
                if job.status == "running":
                    task = asyncio.create_task(_claimed(job))
                    active.add(task)
                    task.add_done_callback(lambda _: signal.set())
                continue
            if signal.is_set():
                continue
            if not active:
                break
            await signal.wait()
    except asyncio.CancelledError:
        for task in active:
            task.cancel()
        raise
    except AccessDenied:
        return
    except Exception:
        log.error("Assistant command processing interrupted. Retrying on the next scan.")
    finally:
        if active:
            await asyncio.gather(*active, return_exceptions=True)


async def heartbeat(job, task, frames):
    loop = asyncio.get_running_loop()
    last_progress = loop.time()
    count = 0
    while True:
        await asyncio.sleep(2)
        if len(frames) != count:
            count, last_progress = len(frames), loop.time()
        elif loop.time() - last_progress >= 300:
            # A stalled provider may have charged already. Do not replay.
            log.warning("Assistant command made no progress for five minutes.")
            task.cancel()
            return
        try:
            if not await asyncio.to_thread(store.renew, job):
                task.cancel()
                return
        except AccessDenied:
            task.cancel()
            return
        except SQLAlchemyError:
            continue


async def execute(job, frames):
    # The HTTP and worker entry points share all existing domain guards.
    from app.api.routes import assistant

    body = job.request["body"]
    if not job.conversation_id:
        quick = assistant.quick_tracking.QuickRequest.model_validate(body)
        if quick.reference_at is None:
            quick.reference_at = as_utc(job.accepted_at)
        await assistant.quick_tracking.interpret(quick)
        return
    response = await assistant.run_message(
        job.conversation_id,
        assistant.MessageRequest.model_validate(body),
        job.request["protocol"],
        dt.datetime.fromisoformat(job.request["capture"]["captured_at"])
        if job.request.get("capture")
        else as_utc(job.accepted_at),
        job.cursor,
    )
    observer = _observers.get((*identity(), job.run_id))
    async for frame in response.body_iterator:
        if frame.startswith(":"):
            continue
        frames.append(frame)
        if observer is not None and not frame.startswith(
            ("event: completed", "event: stopped", "event: failed")
        ):
            observer.put_nowait(frame)


async def run(job):
    frames = []
    task = asyncio.create_task(execute(job, frames))
    watcher = asyncio.create_task(heartbeat(job, task, frames))
    error = None
    transient = False
    clock = asyncio.get_running_loop().time
    started = clock()
    try:
        async with asyncio.timeout(store.ACTIVE_LIMIT - job.request.get("active_seconds", 0)):
            await task
    except asyncio.CancelledError:
        if asyncio.current_task().cancelling():
            raise
    except HTTPException as exc:
        error = exc.detail if isinstance(exc.detail, str) else store.LOST
        # An invalid Quick interpretation needs an explicit Retry on the
        # originating device. Never turn a second model answer into a live timer.
        transient = bool(job.conversation_id) and exc.status_code in (502, 503, 504)
    except TimeoutError:
        error = store.LIMIT_MESSAGE
    except (SQLAlchemyError, ConnectionError):
        # Like a failed interpretation, an uncertain Quick save needs a
        # status check and explicit device retry. finish reconciles it first.
        transient = bool(job.conversation_id)
    except Exception:
        error = store.LOST
    finally:
        watcher.cancel()
        with suppress(asyncio.CancelledError):
            await watcher
    await asyncio.to_thread(store.finish, job, frames, error, transient=transient, elapsed=clock() - started)
    observer = _observers.get((*identity(), job.run_id))
    if observer is not None:
        observer.put_nowait(None)


async def stream(job):
    key = (*identity(), job.run_id)
    # Only the initial subscriber gets live events. Other observers replay the
    # authoritative result, even when they reconnect through a different worker.
    queue = asyncio.Queue()
    if job.status == "queued":
        _observers.setdefault(key, queue)
    sent = 0
    last = asyncio.get_running_loop().time()
    try:
        while job.status in store.PENDING:
            try:
                frame = await asyncio.wait_for(queue.get(), timeout=0.5)
                if frame:
                    sent += 1
                    yield frame
                    continue
            except TimeoutError:
                now = asyncio.get_running_loop().time()
                if now - last > 10:
                    yield ": keep-alive\n\n"
                    last = now
            job = await asyncio.to_thread(store.get, job.run_id)
            if job.status == "queued":
                wake()
        if not job.events and job.status == "completed":
            # A process died after committing but before publishing. Replay only
            # persisted facts. Full cards and proposals remain in the transcript.
            saved = await asyncio.to_thread(store.receipts, job.run_id)
            recovered = [("started", {})]
            if saved["answer"]:
                recovered.append(("text_delta", {"text": saved["answer"]}))
            if saved["tracking_result"]:
                recovered.append(("tracking_result", saved["tracking_result"]))
            recovered.append(("completed", {}))
            for sequence, (kind, values) in enumerate(recovered, 1):
                data = dict(run_id=job.run_id, sequence=sequence, **values)
                yield f"event: {kind}\ndata: {json.dumps(data)}\n\n"
            return
        for frame in (job.events or [])[sent:]:
            sent += 1
            yield frame
        if not job.events or not job.events[-1].startswith(
            ("event: completed", "event: stopped", "event: failed")
        ):
            # A crash between the domain commit and publishing frames cannot
            # turn an unconfirmed result into a second write.
            data = {"run_id": job.run_id, "sequence": sent + 1, "message": job.error or store.LOST}
            kind = "stopped" if job.status == "stopped" else "failed"
            yield f"event: {kind}\ndata: {json.dumps(data)}\n\n"
    finally:
        if _observers.get(key) is queue:
            del _observers[key]


async def quick_result(job):
    while job.status in store.PENDING:
        await asyncio.sleep(0.15)
        job = await asyncio.to_thread(store.get, job.run_id)
        if job.status == "queued":
            wake()
    receipt = await asyncio.to_thread(store.receipts, job.run_id)
    if receipt["quick_result"]:
        return receipt["quick_result"]
    raise HTTPException(409, job.error or "Command stopped.")


def active_accounts():
    with get_engine().connect() as connection:
        return connection.scalars(select(Account.id).where(Account.status == "active")).all()


async def recover(*, accounts=False):
    """Recover work even if the originating client never reconnects."""
    try:
        while True:
            try:
                owners = await asyncio.to_thread(active_accounts) if accounts else [None]
                for owner in owners:
                    token = current_owner.set(owner)
                    try:
                        wake()
                    finally:
                        current_owner.reset(token)
            except SQLAlchemyError:
                log.error("Assistant command recovery will retry on the next scan")
            await asyncio.sleep(10)
    finally:
        tasks = [task for (loop, _), task in _workers.items() if loop == asyncio.get_running_loop()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
