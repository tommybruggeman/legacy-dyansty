"""Check an ESPN league import end to end, read only: python -m scripts.espn_league_check <ESPN league id> [season] [weeks]

Reads a public ESPN league (or a private one with ESPN_S2 / ESPN_SWID set) through league_source exactly as the app
does, and prints numbers only (no names): teams, lineup slots, how many rostered players map to our player ids, how
many starters fill, and whether our scoring engine with the imported rules gives ESPN's points, player by player and
team by team, on recent finished weeks. Saves nothing.
"""
from __future__ import annotations

import os
import sys
from collections import Counter

import league_source
from league_source import espn
from scoring import engine


def main(argv: list[str]) -> int:
    league_id = argv[0] if argv else "1086064"
    season = int(argv[1]) if len(argv) > 1 else 2026
    weeks = int(argv[2]) if len(argv) > 2 else 3
    sid = espn.source_id(league_id, season)
    league_source.remember_cookies(sid, {"espn_s2": os.getenv("ESPN_S2", ""), "SWID": os.getenv("ESPN_SWID", "")})

    info = league_source.answer(f"league/{sid}")
    users = league_source.answer(f"league/{sid}/users")
    rosters = league_source.answer(f"league/{sid}/rosters")
    raw = league_source.raw_league(sid)
    rules, missing = espn.scoring_rules(((raw.get("settings") or {}).get("scoringSettings") or {}).get("scoringItems") or [])
    entries = [e for t in raw.get("teams") or [] for e in ((t.get("roster") or {}).get("entries") or [])]
    pid = league_source.player_id()
    unmapped = Counter(espn.POSITION.get(int(((e.get("playerPoolEntry") or {}).get("player") or {}).get("defaultPositionId") or 0), "?")
                       for e in entries if not pid(e))
    print(f"teams {len(rosters)} users {len(users)} slots {info['roster_positions']}")
    print(f"playoffs from week {info['settings']['playoff_week_start']}, {info['settings']['playoff_teams']} teams; latest week {info['settings']['leg']}")
    print(f"scoring rules carried {len(rules)}, not carried {len(missing)}: {missing}")
    print(f"rostered players {len(entries)}, mapped {len(entries) - sum(unmapped.values())}, unmapped by position {dict(unmapped)}")
    empty = sum(s == "0" for r in rosters for s in r["starters"])
    print(f"current starters: {sum(len(r['starters']) for r in rosters)} slots, {empty} empty")

    latest = int(info["settings"]["leg"] or 0)
    for week in range(max(1, latest - weeks), latest):
        raw_week = league_source.raw_week(sid, week)
        rows = league_source.answer(f"league/{sid}/matchups/{week}")
        lines = espn.player_lines(raw_week, week, pid)
        same = total = 0
        worst: list[float] = []
        for p, line in lines.items():
            ours = engine.player_points(line["stats"], rules, line["pos"])
            total += 1
            off = abs(ours - line["espn_points"])
            same += off <= 0.05
            if off > 0.05:
                worst.append(round(ours - line["espn_points"], 2))
                ids = sorted(k for k, v in (line.get("raw") or {}).items() if v)
                print(f"  miss {line['pos']} ours-espn {round(ours - line['espn_points'], 2)} stat ids {ids}")
        team_same = team_total = 0
        for r in rows:
            if r["matchup_id"] is None:
                continue
            ours = round(sum(engine.player_points(lines[s]["stats"], rules, lines[s]["pos"]) for s in r["starters"] if s in lines), 2)
            team_total += 1
            team_same += abs(ours - r["points"]) <= 0.05
        print(f"week {week}: players scored like ESPN {same}/{total}; team totals like ESPN {team_same}/{team_total}; "
              f"misses (ours - ESPN) {sorted(worst)[:12]}")
    history(sid)
    return 0


def history(sid: str) -> None:
    """What League History would build for this league, through the same Sleeper-shaped reads the History job uses
    (pipeline.league_history.run). Counts only: nothing is written."""
    from pipeline.league_history import run
    from pipeline.league_history.build import OwnerMap, build_draft_events, build_season_results, build_transaction_events, build_matchups
    chain = run.league_chain(sid)
    print(f"history: {len(chain)} season(s) reachable: {[c.get('season') for c in chain]}")
    for sl in chain:
        s = sl["league_id"]
        users = run._get(f"{run.SLEEPER}/league/{s}/users") or []
        rosters = run._get(f"{run.SLEEPER}/league/{s}/rosters") or []
        owners = OwnerMap(users, rosters, [])
        kinds: Counter = Counter()
        games = 0
        for week in range(1, run.MAX_WEEKS + 1):
            txs = run._get(f"{run.SLEEPER}/league/{s}/transactions/{week}") or []
            kinds.update(e["kind"] for e in build_transaction_events("check", int(sl["season"]), txs, owners, {}, {}))
            ms = run._get(f"{run.SLEEPER}/league/{s}/matchups/{week}") or []
            games += len(build_matchups("check", int(sl["season"]), week, ms, owners))
        picks = 0
        for d in run._get(f"{run.SLEEPER}/league/{s}/drafts") or []:
            got = run._get(f"{run.SLEEPER}/draft/{d['draft_id']}/picks") or []
            picks += len(build_draft_events("check", int(sl["season"]), d, got, owners, {}))
            print(f"  {sl['season']} draft {d.get('type')}: {len(got)} picks, {sum(1 for p in got if p.get('player_id'))} players matched")
        bracket = run._get(f"{run.SLEEPER}/league/{s}/winners_bracket") or []
        places = build_season_results("check", int(sl["season"]), bracket, [], owners, {})
        print(f"  {sl['season']}: moves {dict(kinds)}, matchup rows {games}, draft events {picks}, "
              f"final places {len(places)} (champion known: {any(p['playoff_place'] == 1 for p in places)})")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
