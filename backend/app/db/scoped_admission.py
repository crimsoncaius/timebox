"""Shared writer admission plus exclusive per-scope advisory locks (ADR 0023).

Assistant bookkeeping (attempt capture, proposal lifecycle, run leases) only
touches Assistant rows of one conversation. It holds *shared* writer admission,
so activity cutover still drains it, and an exclusive advisory lock per scope
(a conversation), so two writers of the same conversation never interleave
their row locks. Scope locks are always taken before writer admission and
admission holders never wait on a scope, so the two cannot deadlock.

A holder may escalate shared admission to exclusive for a review-sensitive
critical section (ADR 0019's writer-admission boundary). SQLite is
single-process: it keeps the one process-wide lock and ignores scopes.
"""

from __future__ import annotations

import time
import zlib
from contextlib import contextmanager

from sqlalchemy import text

from app.db.activity_admission import _key as WRITER_KEY
from app.db.activity_admission import admission

# Two-int advisory keys: (SCOPE_CLASS, hash). The single-bigint writer key
# 157144 occupies (0, 157144), so this class never collides with it.
SCOPE_CLASS = 157145
# A failed escalation tries this long to return to shared admission, so error
# handling still runs admitted.
FALLBACK_SECONDS = 5


def conversation_scope(conversation_id) -> str:
    return f"assistant-conversation:{conversation_id}"


def scope_key(name: str) -> int:
    value = zlib.crc32(name.encode("utf-8"))
    # Collisions only add serialization; they never weaken exclusion.
    return value - (1 << 32) if value >= (1 << 31) else value


def _acquire(connection, sql, params, deadline, message):
    while not connection.scalar(text(sql), params):
        if time.monotonic() >= deadline:
            raise TimeoutError(message)
        time.sleep(min(0.025, max(0, deadline - time.monotonic())))


class Admitted:
    def __init__(self, connection, postgres):
        self.connection = connection
        self.postgres = postgres
        self.mode = None  # "shared" | "exclusive" | None (writer admission)
        self.keys: list[int] = []

    def escalate(self, timeout):
        """Trade shared for exclusive writer admission, keeping the scope locks.

        The caller must not be inside a transaction (call right after commit).
        On timeout it returns to shared admission when it can and raises.
        """
        if not self.postgres or self.mode == "exclusive":
            return
        connection = self.connection
        connection.execute(text("SELECT pg_advisory_unlock_shared(:key)"), {"key": WRITER_KEY})
        self.mode = None
        try:
            _acquire(connection, "SELECT pg_try_advisory_lock(:key)", {"key": WRITER_KEY},
                     time.monotonic() + timeout, "Writer admission escalation timed out")
            self.mode = "exclusive"
        except TimeoutError:
            try:
                _acquire(connection, "SELECT pg_try_advisory_lock_shared(:key)", {"key": WRITER_KEY},
                         time.monotonic() + FALLBACK_SECONDS, "Writer admission timed out")
                self.mode = "shared"
            except TimeoutError:
                pass
            raise
        finally:
            connection.commit()

    def release(self):
        connection = self.connection
        if self.mode == "shared":
            connection.execute(text("SELECT pg_advisory_unlock_shared(:key)"), {"key": WRITER_KEY})
        elif self.mode == "exclusive":
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": WRITER_KEY})
        self.mode = None
        for key in reversed(self.keys):
            connection.execute(text("SELECT pg_advisory_unlock(:c, :k)"), {"c": SCOPE_CLASS, "k": key})
        self.keys = []
        connection.commit()


@contextmanager
def scoped_admission(engine, scopes, *, timeout):
    if engine.dialect.name != "postgresql":
        with admission(engine, timeout=timeout) as connection:
            yield Admitted(connection, postgres=False)
        return
    keys = sorted({scope_key(scope) for scope in scopes})
    deadline = time.monotonic() + timeout
    with engine.connect() as connection:
        admitted = Admitted(connection, postgres=True)
        try:
            for key in keys:
                _acquire(connection, "SELECT pg_try_advisory_lock(:c, :k)", {"c": SCOPE_CLASS, "k": key},
                         deadline, "Assistant scope admission timed out")
                admitted.keys.append(key)
            _acquire(connection, "SELECT pg_try_advisory_lock_shared(:key)", {"key": WRITER_KEY},
                     deadline, "Writer admission timed out")
            admitted.mode = "shared"
            connection.commit()
            yield admitted
        finally:
            connection.rollback()
            # A disconnected session has already released its advisory locks.
            if not connection.invalidated:
                admitted.release()
