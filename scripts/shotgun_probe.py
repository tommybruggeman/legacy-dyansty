"""Read-only: the live Shotgun watch numbers right now (roster ids only, no owner names; public Actions logs).

    python -m scripts.shotgun_probe
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests  # noqa: E402

from api import home, main as app  # noqa: E402

LEGACY = "1361083066197491712"


def run() -> None:
    from supabase import create_client
    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    state = requests.get("https://api.sleeper.app/v1/state/nfl", timeout=30).json()
    season, week = int(state["season"]), int(state["week"])
    now = datetime.now(timezone.utc)
    starts = home.kickoffs(app._nfl_week(client, season, week))
    print(f"season {season} week {week} now {now:%H:%M}Z mode {home.bottom_mode(now, starts)}")
    live = app._league_live(client, {"sleeper_id": LEGACY, "season": season, "names": {}}, week, starts, now)
    alive = home.still_alive(live)
    odds = home.last_odds(live)
    for rid, t in sorted(live.items(), key=lambda kv: kv[1]["score"]):
        print(f"roster {rid}: score {t['score']:.2f} left {t['left']} playing {t['playing']} rest {t['rest']:.1f} "
              f"proj {t['projected']:.1f} reach {home._reach(t):.1f} alive {rid in alive} chance {odds.get(rid)}")
    out = home.shotgun(live, {}, {}, None, 10.0) or {}
    print("locked", out.get("locked"), "last", (out.get("last") or {}).get("roster_id"), "shown", [d["roster_id"] for d in out.get("danger") or []])


if __name__ == "__main__":
    run()
