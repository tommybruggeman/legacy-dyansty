"""Diagnostic: team defense lines (ours: nflverse team stats + ESPN final score) vs Sleeper's public DEF stats.
NFL team codes and numbers only (no league data). Saves nothing."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline.nfl_data.common import fetch_text  # noqa: E402
from scoring import espn_feed, nflverse_lines  # noqa: E402
from scoring.shadow import _fetch, stat_lines  # noqa: E402

KEYS = ("pts_allow", "ff", "def_st_ff", "fum_rec", "def_st_fum_rec", "def_td", "def_st_td", "int", "sack", "safe", "blk_kick", "yds_allow")


def main() -> None:
    season = 2026
    team_rows = nflverse_lines.read_rows(fetch_text(nflverse_lines.TEAM_URL.format(season=season)))
    cols = sorted(team_rows[0].keys()) if team_rows else []
    print("nflverse team columns:", [c for c in cols if any(w in c for w in ("def", "fumble", "special", "td", "return"))])
    for week in (10, 14, 15):
        board = _fetch(f"{espn_feed.ESPN}/scoreboard?seasontype=2&week={week}&dates={season}") or {}
        ours = nflverse_lines.def_lines(team_rows, week, espn_feed.points_allowed(board))
        theirs = {p: l for p, l in stat_lines(season, week).items() if l.get("pos") == "DEF"}
        by_team = {nflverse_lines.team_code(str(r.get("team") or "")): r for r in team_rows
                   if str(r.get("season_type") or "REG") == "REG" and int(float(r.get("week") or 0)) == week}
        print(f"== week {week}: ours {len(ours)} theirs {len(theirs)}")
        for team in sorted(set(ours) | set(theirs)):
            a, b = (ours.get(team) or {}).get("stats") or {}, (theirs.get(team) or {}).get("stats") or {}
            diff = {k: (a.get(k), b.get(k)) for k in KEYS if float(a.get(k) or 0) != float(b.get(k) or 0)}
            if not diff:
                continue
            opp = by_team.get(nflverse_lines.team_code(str((by_team.get(team) or {}).get("opponent_team") or ""))) or {}
            opp_nonoff = {c: opp.get(c) for c in ("def_tds", "fumble_recovery_tds", "special_teams_tds") if float(opp.get(c) or 0)}
            sl_extra = {k: v for k, v in b.items() if k.startswith(("pts_allow", "def_", "ff", "fum")) and v}
            print(f"  {team}: (ours, sleeper) {diff} | opponent non-offense TDs {opp_nonoff} | sleeper keys {sl_extra}")


if __name__ == "__main__":
    main()
