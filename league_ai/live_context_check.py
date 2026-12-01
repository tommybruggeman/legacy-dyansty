"""Free check of the GM's live week on real data (no model calls). Prints only counts, sizes and yes/no checks, never
owner names or scores (the repository and its Actions logs are public).

    python -m league_ai.live_context_check
"""
from __future__ import annotations

import os
import time


def main() -> int:
    from supabase import create_client

    from api import game_week, league as league_api
    from league_ai import live_week, playoff_odds, runtime

    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    seasons = client.table("league_seasons").select("league_id, season, sleeper_league_id").eq("is_active", True).execute().data or []
    for s in seasons:
        lid, season, sid = str(s["league_id"]), int(s["season"]), str(s.get("sleeper_league_id") or "")
        if not sid or sid.startswith("mirror-"):
            continue
        game_week.remember(client)
        t0 = time.monotonic()
        state = live_week.week_state(client, season) or {}
        start = runtime.playoff_start(None, client, lid) or 15
        res = live_week.results(client, lid, sid, season, start) or {"rows": []}
        weeks = sorted({r["week"] for r in res["rows"]})
        table = live_week.standings_table(res["rows"])
        old = runtime.season_table(client, lid, season)
        print(f"LIVE_CHECK season={season} current={state.get('current')} last_final={state.get('last_final')} playoff_start={start} "
              f"result_weeks={weeks[:1]}..{weeks[-1:]} n_weeks={len(weeks)} teams={len(table)} "
              f"games_per_team={sorted({r['Games'] for r in table})} nightly_copy_games={sorted({r['Games'] for r in old})} "
              f"({time.monotonic() - t0:.1f}s)", flush=True)
        names = live_week.owners_by_roster(client, lid)
        app = league_api.standings(sid, names, None)["rows"]
        same = [(r["wins"], r["losses"], r["standing_points"]) for r in sorted(app, key=lambda r: r["name"])] == \
               [(r["Wins"], r["Losses"], r["Standing Points"]) for r in sorted(table, key=lambda r: r["Team"])]
        print(f"LIVE_CHECK standings_match_app_page={same} app_weeks_played={league_api.standings(sid, names, None)['weeks_played']}", flush=True)
        for week in [w for w in {int(state.get("last_final") or 0), int(state.get("current") or 0)} if w]:
            t0 = time.monotonic()
            board = live_week.scoreboard(client, lid, sid, season, week) or {}
            sides = [x for g in board.get("games") or [] for x in g["sides"]]
            print(f"LIVE_CHECK week={week} final={board.get('final')} started={board.get('started')} games={len(board.get('games') or [])} "
                  f"sides_with_starters={sum(1 for x in sides if x['starters'])} starters_with_lines={sum(1 for x in sides for p in x['starters'] if p.get('line'))} "
                  f"projected_sides={sum(1 for x in sides if x.get('projected') is not None)} nfl_games={len(board.get('nfl') or [])} "
                  f"nfl_states={sorted({g.get('state') for g in board.get('nfl') or []})} ({time.monotonic() - t0:.1f}s)", flush=True)
        block = live_week.context_block(client, lid, sid, season, state.get("current"), standings=table)
        print(f"LIVE_CHECK context_chars={len(block)} approx_tokens={len(block) // 4} lines={block.count(chr(10)) + 1 if block else 0} "
              f"has_final={'is FINAL' in block} has_live={'IN PROGRESS' in block or 'kicked off' in block} has_standings={'Standings' in block}", flush=True)
        live = live_week.odds_live(live_week.scoreboard(client, lid, sid, season, int(state.get("current") or 0)))
        print(f"LIVE_CHECK odds_live_teams={len(live)} rows_for_odds={len(res['rows'])} "
              f"spread={playoff_odds.week_spread(res['rows'])}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
