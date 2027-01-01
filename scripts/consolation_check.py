"""This week's playoff and consolation games: each side's score as the app shows it, every starter's points (ours vs
Sleeper's raw line), and the two projection paths (Matchups bracket vs Home/box score). Prints places, sides A/B and
NFL player names only (no owners; the Actions logs are public). Saves nothing.

    python -m scripts.consolation_check
"""
from __future__ import annotations

import sys

from scripts.own_scores_check import _stub_streamlit


def main() -> int:
    _stub_streamlit()
    from api import box_score, game_pairs, league, main as app, playoffs, teams
    from pipeline.nfl_data.common import service_client

    client = service_client()
    s = next(iter(client.table("league_seasons").select("league_id,season,sleeper_league_id").eq("is_active", True)
                  .order("season", desc=True).limit(1).execute().data or []), None)
    league_id, season, sid = s["league_id"], int(s["season"]), str(s["sleeper_league_id"])
    app._sync_own_league(client, league_id, sid)
    week = league.current_week()
    names = {}
    rules = league.playoff_rules(client, league_id)
    view = league.playoff_view(sid, names, week, None, rules, {})
    team_rows = teams.league_teams(client, league_id)
    ctx = {"league_id": league_id, "season": season, "season_id": None, "sleeper_id": sid, "names": names,
           "slots": (league.sleeper.get(f"league/{sid}") or {}).get("roster_positions") or [], "sleeper_roster_id": None}
    rows = {r["roster_id"]: r for r in league.sleeper.get(f"league/{sid}/matchups/{week}", ttl=5) or []}
    raw = {r["roster_id"]: r for r in league.sleeper.raw(f"league/{sid}/matchups/{week}") or []}
    players = league.sleeper.get("players/nfl", ttl=86400) or {}
    # Matchups page projections (same as main._week_projections)
    sides = []
    for row in rows.values():
        pts = row.get("players_points") or {}
        st = [str(p) for p in row.get("starters") or [] if p and str(p) != "0"]
        sides.append({"roster_id": row.get("roster_id"), "players": [{"player_id": p, "points": float(pts.get(p) or 0)} for p in st]})
    info = teams.player_info(client, [p["player_id"] for side in sides for p in side["players"]])
    box_score.add_projections(client, ctx, week, False, {"teams": sides}, info)
    page_proj = {side["roster_id"]: side for side in sides}
    print(f"season {season} week {week}", flush=True)
    for g in [*view.get("games", []), *view.get("losers", [])]:
        ts = [t for t in g["teams"] if t.get("roster_id")]
        print(f"\n== {g['label']} weeks {g['weeks']} state {g['state']}", flush=True)
        box = None
        if len(ts) == 2:
            try:
                box = box_score.game(client, ctx, week, game_pairs.pair_id(ts[0]["roster_id"], ts[1]["roster_id"]), team_rows)
            except Exception as exc:
                print(f"  box error {type(exc).__name__}", flush=True)
        for side, t in zip("AB", ts):
            rid = t["roster_id"]
            row, rrow = rows.get(rid) or {}, raw.get(rid) or {}
            bside = next((b for b in (box or {}).get("teams", []) if b["roster_id"] == rid), {})
            print(f"  side {side}: game score {t['score']} legs {t['legs']} | week row {row.get('points')} | "
                  f"proj page {page_proj.get(rid, {}).get('projected')} box {bside.get('projected')}", flush=True)
            pp = {p["player_id"]: p for p in page_proj.get(rid, {}).get("players", [])}
            bp = {p["player_id"]: p for p in bside.get("players", [])}
            ours = row.get("players_points") or {}
            theirs = rrow.get("players_points") or {}
            for pid in row.get("starters") or []:
                pid = str(pid)
                name = (players.get(pid) or {}).get("full_name") or pid
                print(f"    {name:24} ours {ours.get(pid)} sleeper {theirs.get(pid)} | proj page "
                      f"{(pp.get(pid) or {}).get('proj')} box {(bp.get(pid) or {}).get('proj')} status {(bp.get(pid) or {}).get('status')}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
