"""Read-only: why a player's injury tag is missing. Compares ESPN's feed now, our nfl_player_status row and
nfl_players.injury_status (what the app shows). NFL player names only. Saves nothing.

    python -m scripts.injury_gap_check
"""
from __future__ import annotations

import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api import player_status as ps  # noqa: E402
from pipeline.nfl_data.common import fetch_json, normalize_name  # noqa: E402

WATCH = ["Bijan Robinson", "Saquon Barkley"]


def main() -> int:
    from supabase import create_client
    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    held = {str(r["sleeper_id"]): r for r in ps._all(client, "nfl_player_status", ",".join(ps.COLUMNS), "sleeper_id")}
    print(f"status rows: {len(held)}; latest checked_at: {max((r.get('checked_at') or '') for r in held.values())}")
    print(f"latest since: {max((r.get('since') or '') for r in held.values())}")
    ch = client.table("nfl_status_changes").select("changed_at").order("changed_at", desc=True).limit(3).execute().data or []
    print("latest logged changes:", [c["changed_at"] for c in ch])
    entries, report_ok = ps.fetch_feed(lambda url: fetch_json(url, timeout=30))
    if entries is None:
        print("feed down")
        return 1
    print(f"feed: {len(entries)} players, report {'ok' if report_ok else 'DOWN'}; feed_ok={ps.feed_ok(entries, held)}")
    known = {ps._text(r.get("espn_id")): sid for sid, r in held.items() if r.get("espn_id")}
    ids = ps.match_ids(client, entries, known)
    dup = Counter(ids.values())
    print(f"matched {len(ids)}; sleeper ids hit by 2+ espn ids: {sum(1 for n in dup.values() if n > 1)}")
    players = {str(r["sleeper_id"]): r for r in ps._all(client, "nfl_players", "sleeper_id,full_name,position,team,injury_status", "sleeper_id")}
    by_sid: dict[str, list[str]] = {}
    for e, s in ids.items():
        by_sid.setdefault(s, []).append(e)
    for name in WATCH:
        print(f"\n== {name}")
        for e, info in entries.items():
            if normalize_name(info.get("name")) == normalize_name(name):
                print(f"  espn {e}: feed {info['status']} ({info.get('body_part')}) date {info.get('date')} team {info.get('team')} -> sid {ids.get(e)}")
        for sid, p in players.items():
            if normalize_name(p.get("full_name")) == normalize_name(name):
                h = held.get(sid) or {}
                print(f"  sid {sid} ({p.get('team')}): app {p.get('injury_status')!r}; held {h.get('status')!r} pending {h.get('pending')!r} "
                      f"espn_id {h.get('espn_id')!r} checked {h.get('checked_at')}; espn ids mapped here {by_sid.get(sid)}")
    print("\n== feed says hurt, app shows something else (skill positions)")
    n = 0
    for e, info in sorted(entries.items(), key=lambda kv: kv[1].get("name") or ""):
        if info["status"] == ps.HEALTHY:
            continue
        sid = ids.get(e)
        app = ps._text((players.get(sid) or {}).get("injury_status")) if sid else None
        if not sid or ps.label(app) != info["status"]:
            n += 1
            h = held.get(sid or "") or {}
            print(f"  {info.get('name')} {info.get('position')} {info.get('team')}: feed {info['status']} | app {app!r} | held {h.get('status')!r} "
                  f"pending {h.get('pending')!r} | sid {sid} | espn {e} | held espn {h.get('espn_id')!r}")
    print(f"total: {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
