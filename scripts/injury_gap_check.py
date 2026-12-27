"""Why nfl_players.injury_status (what the app shows) doesn't match our held status (nfl_player_status).
Runs the reconcile step's reads and reports what it would change; writes only Bijan Robinson's row (the correct
status, the same write the watcher makes) so a failing write shows its error. NFL player names only.

    python -m scripts.injury_gap_check
"""
from __future__ import annotations

import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api import player_news, player_status as ps  # noqa: E402

TRY = "9509"  # Bijan Robinson


def main() -> int:
    from supabase import create_client
    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    held = {str(r["sleeper_id"]): r for r in ps._all(client, "nfl_player_status", ",".join(ps.COLUMNS), "sleeper_id")}
    final = {sid: (ps._text(r.get("status")) or ps.HEALTHY, ps._text(r.get("body_part"))) for sid, r in held.items()}
    try:
        act = player_news.active(client)
        print(f"away flags: {len(act)}")
    except Exception:
        traceback.print_exc()
    want = {sid: (None if s == ps.HEALTHY else s) for sid, (s, _) in final.items()}
    have: dict = {}
    try:
        start = 0
        while True:
            rows = (client.table("nfl_players").select("sleeper_id,injury_status").not_.is_("injury_status", "null")
                    .order("sleeper_id").range(start, start + 999).execute().data or [])
            have.update({str(r["sleeper_id"]): ps._text(r.get("injury_status")) or None for r in rows})
            if len(rows) < 1000:
                break
            start += 1000
    except Exception:
        traceback.print_exc()
        return 1
    fix = {sid: None for sid in have if want.get(sid) is None}
    fix.update({sid: s for sid, s in want.items() if s and have.get(sid) != s})
    print(f"held hurt: {sum(1 for v in want.values() if v)}; app non-null: {len(have)}; reconcile would change {len(fix)}")
    print(f"app values sample: {sorted(set(map(repr, have.values())))[:15]}")
    print(f"Bijan: want {want.get(TRY)!r} have {have.get(TRY)!r} in fix {TRY in fix}")
    try:
        res = client.table("nfl_players").update({"injury_status": want.get(TRY), "injury_body_part": final.get(TRY, ('', ''))[1] or None}).eq("sleeper_id", TRY).execute()
        print(f"update ok, rows returned: {len(res.data or [])}")
    except Exception as exc:
        print(f"update FAILED: {type(exc).__name__}: {exc}")
    after = client.table("nfl_players").select("injury_status,injury_body_part").eq("sleeper_id", TRY).execute().data
    print(f"Bijan after: {after}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
