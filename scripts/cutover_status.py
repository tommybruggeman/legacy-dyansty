"""Week 15 switch-over readiness for the real league, names-free (check: cutover_status).

Prints only flags, counts and week numbers: the league switch row, our own week state, whether the Rams kickoff-lock
SQL is in, the go-live watcher's last sign of life, and how many owners have signed in / can get alerts.

    python -m scripts.cutover_status
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

from supabase import create_client

LEGACY_SLEEPER_ID = "1361083066197491712"


def main() -> None:
    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    now = datetime.now(timezone.utc)
    seasons = client.table("league_seasons").select("league_id,season").eq("sleeper_league_id", LEGACY_SLEEPER_ID).execute().data or []
    live = max(seasons, key=lambda s: s.get("season") or 0)
    lid, season = live["league_id"], live["season"]
    print(f"Real league season {season}")

    sw = client.table("league_app_transactions").select("*").eq("league_id", lid).execute().data or []
    row = sw[0] if sw else {}
    print("Switch:", {k: row.get(k) for k in ("enabled", "armed", "own_from_week", "went_live_at", "updated_at")} if row else "no row (never turned on)")

    try:
        from api import game_week
        st = game_week.state(client, season)
        print("Week state:", {k: (st or {}).get(k) for k in ("current", "last_final")})
    except Exception as exc:
        print(f"Week state unavailable: {type(exc).__name__}")

    try:
        client.rpc("nfl_team_code_private", {"p_team": "LA"}).execute()
        print("Rams lock SQL (6): applied")
    except Exception as exc:
        print(f"Rams lock SQL (6): NOT applied ({type(exc).__name__})")

    try:
        test = client.table("leagues").select("id").eq("is_test", True).execute().data or []
        ids = [t["id"] for t in test]
        trows = client.table("league_app_transactions").select("enabled,own_from_week").in_("league_id", ids).execute().data if ids else []
        print(f"Test leagues: {len(ids)}, switch on: {sum(1 for t in trows if t.get('enabled'))}")
    except Exception as exc:
        print(f"Test leagues unavailable: {type(exc).__name__}")

    teams = client.table("league_teams").select("id").eq("league_id", lid).execute().data or []
    members = client.table("league_memberships").select("user_id,league_team_id").eq("league_id", lid).execute().data or []
    owners = {m["user_id"] for m in members if m.get("league_team_id")}
    covered = {m["league_team_id"] for m in members if m.get("league_team_id")}
    print(f"Teams {len(teams)}, teams with an app account {len(covered)}, owner accounts {len(owners)}")

    signed: dict[str, str | None] = {}
    page = 1
    while True:
        got = client.auth.admin.list_users(page=page, per_page=200)
        if not got:
            break
        for u in got:
            signed[str(u.id)] = getattr(u, "last_sign_in_at", None)
        if len(got) < 200:
            break
        page += 1
    never = [u for u in owners if not signed.get(u)]
    def age(u: str) -> float:
        v = signed.get(u)
        return (now - datetime.fromisoformat(str(v).replace("Z", "+00:00"))).days if v else 9999
    print(f"Owner accounts never signed in: {len(never)}; signed in within 7 days: {sum(1 for u in owners if age(u) <= 7)}")
    try:
        tok = client.table("push_tokens").select("user_id").in_("user_id", list(owners)).execute().data or []
        print(f"Owners with alerts on (push token): {len({t['user_id'] for t in tok})} of {len(owners)}")
    except Exception as exc:
        print(f"Push tokens unavailable: {type(exc).__name__}")
    try:
        faab = client.table("faab_ledger").select("league_team_id").eq("league_id", lid).execute().data or []
        print(f"FAAB ledger rows for real league: {len(faab)}")
    except Exception as exc:
        print(f"FAAB ledger unavailable: {type(exc).__name__}")


if __name__ == "__main__":
    main()
