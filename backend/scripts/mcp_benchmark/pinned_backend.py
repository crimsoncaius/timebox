"""Serve the Timebox backend with its wall clock pinned to an anchor that keeps ticking.

The backend reads the clock directly (``app/core/time.py`` and direct ``datetime.now``
calls), so travel must start before the application is imported. Postgres ``now()``
defaults are not shifted; graded fields must not depend on them.
"""

from __future__ import annotations

import argparse
import datetime as dt

import time_machine
import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--anchor", type=dt.datetime.fromisoformat, required=True)
    args = parser.parse_args()
    if args.anchor.tzinfo is None:
        parser.error("--anchor needs a UTC offset")
    with time_machine.travel(args.anchor, tick=True):
        from app.main import app

        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
