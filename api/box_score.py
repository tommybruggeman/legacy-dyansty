"""One game's box score with each starter's projection, game status, weekly position rank and stat breakdown.

Shared by the app server (/matchups/{week}/{matchup_id}) and the website's Weekly Matchups page, so both show the same numbers.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable

from api import cache, home, league, live_stats, nfl_live, projections, teams
from api.front_office import LEAGUE_TZ
from league_ai import projection_calibration

PROJ_TTL = 900
BENCH_ORDER = {"QB": 0, "RB": 1, "WR": 2, "TE": 3, "K": 4, "DEF": 5}


def game(client: Any, ctx: dict[str, Any], week: int, matchup_id: int, team_rows: Iterable[dict[str, Any]] = ()) -> dict[str, Any] | None:
    """ctx needs season, sleeper_id, names (roster id -> owner), slots and sleeper_roster_id. None when there's no such game."""
    final = week <= league.last_scored_week(ctx["sleeper_id"])
    ttl = 86400 if final else league.LIVE_TTL
    team_rows = list(team_rows)
    held = held_players(client, ctx, team_rows)
    ids = teams.matchup_player_ids(ctx["sleeper_id"], week, matchup_id, ttl, held)
    info = teams.player_info(client, ids)
    result = teams.box_score(ctx["sleeper_id"], week, matchup_id, ctx["names"], ctx["slots"], info, ttl, held)
    if result is None:
        return None
    teams_by_roster = {t["roster_id"]: t["team_id"] for t in team_rows}
    for side in result["teams"]:
        side["team_id"] = teams_by_roster.get(side["roster_id"])
    result["my_roster_id"] = ctx.get("sleeper_roster_id")
    result["is_final"] = final
    add_projections(client, ctx, week, final, result, info)
    result["win_chance"] = nfl_live.win_chance(result["teams"], final)
    return result


HELD_TTL = 60


def held_players(client: Any, ctx: dict[str, Any], team_rows: list[dict[str, Any]]) -> dict[int, dict[str, list[str]]] | None:
    """Each roster's taxi and IR players from our own database (the same contracts the team pages read).
    None (fall back to Sleeper's lists) only when there's no league id or the read fails."""
    league_id = ctx.get("league_id")
    if not league_id:
        return None
    try:
        rows = team_rows or cache.cached(("league_teams", league_id), 600, lambda: teams.league_teams(client, league_id))
        state = cache.cached(("held_state", league_id, ctx["season"]), HELD_TTL, lambda: teams.load_team_state(client, league_id, ctx["season"]))
        return teams.held_by_roster(state, rows)
    except Exception:
        return None


def add_round(result: dict[str, Any], carry: dict[int, float]) -> None:
    """Two-week playoff rounds: add each side's points from earlier weeks of the round, giving the projected
    round total and round win odds (only this week's unplayed points are still uncertain)."""
    sides = [{**t, "score": (t.get("score") or 0) + carry.get(t["roster_id"], 0.0),
              "projected": (t.get("projected") if t.get("projected") is not None else t.get("score") or 0) + carry.get(t["roster_id"], 0.0)}
             for t in result["teams"]]
    result["round"] = {"projected": [round(t["projected"], 2) for t in sides], "score": [round(t["score"], 2) for t in sides],
                       "win_chance": nfl_live.win_chance(sides, bool(result.get("is_final")))}


def week_kickoffs(client: Any, season: int, week: int) -> dict[str, datetime]:
    try:
        nfl = cache.cached(("nfl_games", season, week), 600, lambda: client.table("nfl_games").select("gameday,gametime,home_team,away_team")
                           .eq("season", season).eq("week", week).execute().data or [])
    except Exception:
        nfl = []
    return home.kickoffs(nfl)


def week_sides(client: Any, ctx: dict[str, Any], week: int) -> list[dict[str, Any]]:
    """Every team's starters this week with live projections and game status, and each side's projected
    total (the game cards and the projected weekly ranks; app and website share it). ctx needs season and sleeper_id."""
    rows = league.sleeper.get(f"league/{ctx['sleeper_id']}/matchups/{week}", ttl=league.LIVE_TTL) or []
    sides = []
    for row in rows:
        points = row.get("players_points") or {}
        starters = [str(pid) for pid in row.get("starters") or [] if pid and str(pid) != "0"]
        sides.append({"roster_id": row.get("roster_id"), "players": [{"player_id": pid, "points": float(points.get(pid) or 0)} for pid in starters]})
    info = teams.player_info(client, [p["player_id"] for side in sides for p in side["players"]])
    add_projections(client, ctx, week, False, {"teams": sides}, info)
    return sides


def rank_sides(sides: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """roster_id -> what services.matchups_view.apply_projected_ranks needs from week_sides."""
    out = {}
    for side in sides:
        if side.get("roster_id") is None:
            continue
        statuses = [p.get("status") for p in side["players"]]
        out[int(side["roster_id"])] = {"projected": side.get("projected"),
                                       "left": sum(s in ("waiting", "playing") for s in statuses),
                                       "started": sum(s in ("playing", "final") for s in statuses)}
    return out


def add_projections(client: Any, ctx: dict[str, Any], week: int, final: bool, result: dict[str, Any], info: dict[str, dict[str, Any]]) -> None:
    """Each starter's and bench player's projection, game status and weekly position rank, plus each side's
    projected total (starters only). The bench is sorted by pregame projection, highest first.

    A side's projection counts real points for finished games, points so far plus the
    projection for the game time still left for games in progress, and the projection otherwise.
    """
    ids = [p["player_id"] for side in result["teams"] for p in side["players"] + side.get("bench", []) + side.get("reserve", []) if p["player_id"] not in ("", "0")]
    positions = {pid: str(info.get(pid, {}).get("position") or "") for pid in ids}
    nfl_teams = {pid: str(info.get(pid, {}).get("team") or "") for pid in ids}
    season, sid = ctx["season"], ctx["sleeper_id"]
    proj_key = ("proj", sid, season, week)
    proj_job = cache.pool.submit(lambda: cache.cached(proj_key, PROJ_TTL, lambda: projections.week_projections(client, sid, season, week, ids, positions, nfl_teams)))
    rank_job = cache.pool.submit(lambda: projections.week_ranks(sid, season, week, final, positions))
    # week_ranks reads the same stat lines, so this second read comes from the Sleeper cache.
    lines_job = cache.pool.submit(lambda: projections.week_lines("stats", season, week, 86400 if final else 120))
    scoring_job = cache.pool.submit(lambda: projections.league_scoring(sid))
    games_job = cache.pool.submit(lambda: nfl_live.week_games(season, week, final))
    starts = week_kickoffs(client, season, week)
    now = datetime.now(LEAGUE_TZ)
    try:
        proj = proj_job.result()
    except Exception:
        proj = {}
    missing = set(ids) - set(proj)
    if missing:  # cached projections were for other players (another game, the bench): score these and keep them all
        try:
            proj = {**proj, **{pid: None for pid in missing}, **projections.week_projections(client, sid, season, week, missing, positions, nfl_teams)}
            cache.store(proj_key, PROJ_TTL, proj)
        except Exception:
            pass
    # in-game numbers for players already in their game (no "might not play" discount), and projected usage
    active: dict[str, float] = {}
    proj_opps: dict[str, float] = {}
    if not final:
        try:
            akey = ("proj_active", sid, season, week, tuple(sorted(ids)))
            active = cache.cached(akey, PROJ_TTL, lambda: projections.week_projections(client, sid, season, week, ids, positions, nfl_teams, active=True))
            plines = projections.week_lines("projections", season, week, 1800)
            proj_opps = {pid: nfl_live.opportunities((plines.get(pid) or {}).get("stats"), positions.get(pid) or "") for pid in ids}
        except Exception:
            active, proj_opps = {}, {}
    try:
        frozen = projection_calibration.pregame(client, sid, season, week)
    except Exception:
        frozen = {}
    try:
        ranks = rank_job.result()
    except Exception:
        ranks = {}
    try:
        lines, scoring = lines_job.result(), scoring_job.result()
    except Exception:
        lines, scoring = {}, {}
    if not final:  # our watcher's live lines (ESPN feed) run ahead of Sleeper's; use them for the stat line and breakdown
        lines = {**lines, **live_stats.fresh_lines(client, season, week)}
    else:  # finished weeks: our official copy (nflverse) when the daily job has saved it
        lines = {**lines, **live_stats.final_lines(client, season, week)}
    try:
        games = games_job.result()
    except Exception:
        games = {}
    for side in result["teams"]:
        total = 0.0
        for p in side["players"] + side.get("bench", []) + side.get("reserve", []):
            pid = p["player_id"]
            p["pos"] = positions.get(pid) or p.get("slot")
            p["team"] = nfl_teams.get(pid) or None
            p["status"] = "final" if final else home.player_status(home.NFLVERSE_TEAMS.get(p["team"] or "", p["team"] or ""), starts, now)
            nfl_game = games.get(p["team"] or "")
            if nfl_game and not final and p["status"] != "bye":  # ESPN's real game state beats the kickoff-time guess
                p["status"] = {"pre": "waiting", "in": "playing", "post": "final"}.get(nfl_game["state"], p["status"])
            p["game"] = nfl_live.game_line(nfl_game)
            # injury tag (Q, D, OUT, IR...) stays on all week, through kickoff and the final whistle (Tommy, 2026-11-29);
            # a finished week drops it, since today's tag doesn't belong on an old week
            p["injury"] = None if final else (str((info.get(pid) or {}).get("injury_status") or "").strip() or None)
            kick = starts.get(home.NFLVERSE_TEAMS.get(p["team"] or "", p["team"] or ""))
            p["kickoff"] = kick.isoformat() if kick else None
            p["line"] = nfl_live.stat_line((lines.get(pid) or {}).get("stats"), p["pos"]) if p["status"] in ("playing", "final") else []
            p["short_line"] = nfl_live.short_line((lines.get(pid) or {}).get("stats"), p["pos"]) if p["status"] in ("playing", "final") else []
            # once his game starts, show the projection frozen before kickoff (so "projected vs scored" is fair)
            p["proj"] = frozen.get(pid, proj.get(pid)) if p["status"] in ("playing", "final") else proj.get(pid)
            p["rank"] = (ranks.get(pid) or {}).get("label") if p["status"] in ("playing", "final") and p["points"] else None
            p["breakdown"] = projections.breakdown((lines.get(pid) or {}).get("stats"), scoring) if p["status"] in ("playing", "final") else []
            base = active.get(pid, p["proj"]) if p["status"] == "playing" else p["proj"]
            p["live_proj"] = nfl_live.live_projection(p["points"], base, p["status"], p.get("game"), p["pos"],
                                                      (lines.get(pid) or {}).get("stats"), proj_opps.get(pid))
        for p in side["players"]:
            total += p["live_proj"] if p["live_proj"] is not None else p["points"]
        side["projected"] = round(total, 1)
        if "bench" in side:
            # highest pregame projection first (Tommy, 2026-11-15); proj is frozen at kickoff, so the order holds all game
            side["bench"].sort(key=lambda p: (-(p["proj"] if p["proj"] is not None else -1.0), BENCH_ORDER.get(p["pos"] or "", len(BENCH_ORDER))))
        if "reserve" in side:  # taxi first, then IR; each by pregame projection
            side["reserve"].sort(key=lambda p: (p.get("designation") != "taxi", -(p["proj"] if p["proj"] is not None else -1.0)))
