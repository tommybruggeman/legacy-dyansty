"""Runs api.player_status.refresh exactly as the watcher does, with every write blocked (counted, not sent), and
prints any error with its traceback. NFL player names only; saves nothing.

    python -m scripts.injury_gap_check
"""
from __future__ import annotations

import os
import sys
import time
import traceback
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api import player_status as ps  # noqa: E402
from pipeline.nfl_data.common import fetch_json  # noqa: E402

WRITES: Counter = Counter()
SET: dict = {}


class _Done:
    def __init__(self, data):
        self.data = data

    def execute(self):
        return self

    def __getattr__(self, _):
        return lambda *a, **k: self


class _Table:
    def __init__(self, real, name):
        self.real, self.name = real, name

    def __getattr__(self, attr):
        if attr in {"update", "upsert", "insert", "delete"}:
            def blocked(body=None, *a, **k):
                WRITES[(self.name, attr)] += 1
                if self.name == "nfl_players" and attr == "update":
                    SET.setdefault(body.get("injury_status"), 0)
                    SET[body.get("injury_status")] += 1
                rows = body if isinstance(body, list) else [body] if body else []
                return _Done(rows)
            return blocked
        return getattr(self.real, attr)


class Client:
    def __init__(self, real):
        self.real = real

    def table(self, name):
        return _Table(self.real.table(name), name)

    def __getattr__(self, attr):
        return getattr(self.real, attr)


def main() -> int:
    from supabase import create_client
    real = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    client = real if os.environ.get("APPLY") == "1" else Client(real)
    t = time.monotonic()
    try:
        changes = ps.refresh(client, lambda url: fetch_json(url, timeout=20))
        print(f"refresh finished in {time.monotonic() - t:.1f}s, {len(changes)} changes")
    except Exception:
        print(f"refresh FAILED after {time.monotonic() - t:.1f}s")
        traceback.print_exc()
    print("writes it tried:", dict(WRITES))
    print("nfl_players statuses it tried to set:", SET)
    print("python", sys.version.split()[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
