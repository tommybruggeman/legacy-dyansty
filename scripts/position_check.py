"""Lineup-slot positions for every player under contract in the real league, checked three ways (check: position_check).

Compares our nfl_players.position (what lineup slots use) with the position on the league's roster rows (what the
app shows), Sleeper's live player list and ESPN's NFL rosters. Prints NFL player names only for players that
disagree, never owners. Saves nothing.

    python -m scripts.position_check
"""
from __future__ import annotations

import os

import requests
from supabase import create_client

from pipeline.nfl_data import espn_rosters
from pipeline.nfl_data.common import normalize_name

LEGACY_SLEEPER_ID = "1361083066197491712"
WATCH = ("dylan sampson",)


def _get(url: str, timeout: int = 60):
    r = requests.get(url, timeout=timeout)
    r.raise_for_status()
    return r.json()


def main() -> None:
    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    seasons = client.table("league_seasons").select("league_id,season").eq("sleeper_league_id", LEGACY_SLEEPER_ID).execute().data or []
    live = max(seasons, key=lambda s: s.get("season") or 0)
    lid, season = live["league_id"], live["season"]

    ids: set[str] = set()
    start = 0
    while True:
        page = (client.table("contract_agreements").select("player_id").eq("league_id", lid).eq("status", "active")
                .is_("superseded_by_contract_id", "null").range(start, start + 999).execute().data or [])
        ids |= {str(r["player_id"]) for r in page if r.get("player_id")}
        if len(page) < 1000:
            break
        start += 1000
    print(f"Players under contract: {len(ids)}")

    ours = {}
    lst = sorted(ids)
    for i in range(0, len(lst), 200):
        for r in client.table("nfl_players").select("sleeper_id,full_name,position,team").in_("sleeper_id", lst[i:i + 200]).execute().data or []:
            ours[str(r["sleeper_id"])] = r

    shown = {}
    try:
        from services.team_roster_state import load_team_state
        st = load_team_state(client, lid, season)
        shown = {str(r.get("sleeper_player_id")): r.get("pos") for r in st.get("roster", [])}
        print(f"Roster rows read: {len(shown)}")
    except Exception as exc:
        print(f"Roster rows unavailable with the service key ({type(exc).__name__}); comparing feeds only")

    try:
        sl = _get("https://api.sleeper.app/v1/players/nfl", 120)
    except Exception as exc:
        sl = {}
        print(f"Sleeper list unavailable ({type(exc).__name__})")
    try:
        espn, ok = espn_rosters.fetch_espn_players(_get)
        print(f"ESPN rosters: {ok} teams, {len(espn)} players")
    except Exception as exc:
        espn = []
        print(f"ESPN unavailable ({type(exc).__name__})")
    espn_pos: dict[str, set[str]] = {}
    for p in espn:
        espn_pos.setdefault(normalize_name(p.get("name")), set()).add(str(p.get("position")))

    bad = 0
    for pid in lst:
        r = ours.get(pid) or {}
        name = r.get("full_name") or (sl.get(pid) or {}).get("full_name") or pid
        mine = r.get("position")
        app = shown.get(pid)
        slp = (sl.get(pid) or {}).get("position")
        esp = sorted(espn_pos.get(normalize_name(name), set()))
        issues = []
        if not r:
            issues.append("missing from nfl_players")
        if app and mine and app != mine:
            issues.append(f"app shows {app}")
        if slp and mine and slp != mine:
            issues.append(f"Sleeper {slp}")
        if esp and mine and mine not in esp and mine not in ("DEF", "K"):
            issues.append(f"ESPN {'/'.join(esp)}")
        if issues or str(name).lower() in WATCH:
            bad += bool(issues)
            print(f"  {name}: ours {mine} | app {app} | Sleeper {slp} | ESPN {'/'.join(esp) or '-'} | {'; '.join(issues) or 'ok'}")
    print(f"Players with a position mismatch: {bad}")


if __name__ == "__main__":
    main()
