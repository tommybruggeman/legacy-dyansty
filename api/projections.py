"""Our own weekly projections and weekly position ranks.

Sleeper publishes a projected stat line and a real stat line for every NFL
player each week. Both are scored here with this league's own scoring rules
(league/{id} scoring_settings), so the numbers match how Legacy scores.
Projections are then tilted by the same matchup context the Front Office
uses (defense vs position, Vegas total), capped at +/-20%, and by the fitted weather and game situation effects
(league_ai.game_conditions).
"""
from __future__ import annotations

from typing import Any, Iterable

from api import cache, sleeper
from league_ai.first_downs import adjust_with_card as adjust_first_downs
from league_ai.game_conditions import multiplier as condition_multiplier, week_conditions
from league_ai.projection_calibration import calibrate as calibrate_points, calibration as projection_calibration
from league_ai.nfl_data import add_weather, defense_vs_position, season_games, team_code, total_multiplier, week_matchups

ROOT = "https://api.sleeper.app"
POSITIONS = ("QB", "RB", "WR", "TE", "K", "DEF")
_QUERY = "season_type=regular&" + "&".join(f"position[]={p}" for p in POSITIONS)


def score(stats: dict[str, Any] | None, scoring: dict[str, Any], position: str | None = None) -> float:
    """Points for one stat line under the league's scoring rules, by our own engine (scoring.engine), which also fills
    in bonus and bucket stats a line leaves out (a projected kicker's 50+ yard field goals, a defense's points-allowed bucket)."""
    from scoring.engine import player_points

    return player_points(stats, scoring, position)


# Sleeper stat keys -> short labels for a score breakdown. Keys not listed still
# count; they show under a tidied version of the key.
LABELS = {
    "pass_yd": "pass yds", "pass_td": "pass TD", "pass_int": "INT", "pass_2pt": "pass 2pt", "pass_cmp": "completions",
    "pass_att": "pass att", "pass_inc": "incompletions", "pass_sack": "sacks taken",
    "rush_yd": "rush yds", "rush_td": "rush TD", "rush_att": "carries", "rush_2pt": "rush 2pt",
    "rec": "catches", "rec_yd": "rec yds", "rec_td": "rec TD", "rec_2pt": "rec 2pt", "rec_tgt": "targets",
    "fum_lost": "fumbles lost", "fum": "fumbles", "fum_rec_td": "fumble return TD",
    "xpm": "XP made", "xpmiss": "XP missed", "fgmiss": "FG missed",
    "fgm_0_19": "FG 0-19", "fgm_20_29": "FG 20-29", "fgm_30_39": "FG 30-39", "fgm_40_49": "FG 40-49", "fgm_50p": "FG 50+",
    "def_td": "D/ST TD", "sack": "sacks", "int": "INTs", "fum_rec": "fumble recoveries", "safe": "safeties", "blk_kick": "blocked kicks",
    "pts_allow_0": "0 pts allowed", "pts_allow_1_6": "1-6 pts allowed", "pts_allow_7_13": "7-13 pts allowed",
    "pts_allow_14_20": "14-20 pts allowed", "pts_allow_21_27": "21-27 pts allowed", "pts_allow_28_34": "28-34 pts allowed",
    "pts_allow_35p": "35+ pts allowed", "st_td": "return TD", "kr_td": "kick return TD", "pr_td": "punt return TD",
}


def breakdown(stats: dict[str, Any] | None, scoring: dict[str, Any]) -> list[dict[str, Any]]:
    """Where one stat line's points came from: [{label, value, points}], biggest first, zero rows dropped."""
    rows = []
    for key, weight in scoring.items():
        value = (stats or {}).get(key)
        try:
            pts = float(value) * float(weight) if value is not None else 0.0
        except (TypeError, ValueError):
            continue
        if abs(pts) < 0.005:
            continue
        value = float(value)
        rows.append({
            "label": LABELS.get(key) or key.replace("_", " "),
            "value": int(value) if value.is_integer() else round(value, 1),
            "points": round(pts, 2),
        })
    rows.sort(key=lambda r: -abs(r["points"]))
    return rows


def _rows(payload: Any) -> dict[str, dict[str, Any]]:
    """player_id -> {stats, pos, team}, from either Sleeper response shape (list of rows or id -> stats)."""
    out: dict[str, dict[str, Any]] = {}
    if isinstance(payload, list):
        for row in payload:
            pid = str(row.get("player_id") or "")
            if not pid:
                continue
            player = row.get("player") or {}
            out[pid] = {"stats": row.get("stats") or {}, "pos": str(player.get("position") or row.get("position") or "").upper(),
                        "team": team_code(row.get("team") or player.get("team"))}
    elif isinstance(payload, dict):
        for pid, stats in payload.items():
            out[str(pid)] = {"stats": stats or {}, "pos": "", "team": ""}
    return out


def week_lines(kind: str, season: int, week: int, ttl: int) -> dict[str, dict[str, Any]]:
    """kind is 'stats' or 'projections'. Empty on any failure."""
    try:
        return _rows(sleeper.get_url(f"{ROOT}/{kind}/nfl/{season}/{week}?{_QUERY}", ttl=ttl))
    except Exception:
        return {}


# Sleeper league id -> (client, our league id), filled by every page that resolves the owner's league, so code that
# only knows the Sleeper id still scores with the rules saved in our Settings.
_LEAGUES: dict[str, tuple[Any, str]] = {}


def remember_league(client: Any, league_id: str, sleeper_id: str) -> None:
    _LEAGUES[str(sleeper_id)] = (client, str(league_id))


def league_scoring(sleeper_id: str) -> dict[str, Any]:
    """This league's points per stat: the rules saved in our Settings (Commissioner > Rules and scoring), which the
    scoring engine, projections, ranks and the GM all share. Sleeper's copy only if none are saved."""
    known = _LEAGUES.get(str(sleeper_id))
    if known:
        from league_ai.league_points import league_scoring as saved_scoring
        client, league_id = known
        saved = cache.cached(("saved_scoring", league_id), 300, lambda: saved_scoring(client, league_id))
        if saved:
            return saved
    try:
        return (sleeper.get(f"league/{sleeper_id}", ttl=3600) or {}).get("scoring_settings") or {}
    except Exception:
        return {}


def ranks(lines: dict[str, dict[str, Any]], scoring: dict[str, Any], positions: dict[str, str] | None = None) -> dict[str, dict[str, Any]]:
    """player_id -> {rank, pos, points}: position rank among everyone who scored that week."""
    by_pos: dict[str, list[tuple[str, float]]] = {}
    for pid, line in lines.items():
        pos = line.get("pos") or (positions or {}).get(pid, "")
        if not pos or not line.get("stats"):
            continue
        pts = score(line["stats"], scoring, pos)
        if pts == 0 and not line["stats"].get("gp") and not line["stats"].get("off_snp"):
            continue
        by_pos.setdefault(pos, []).append((pid, pts))
    out: dict[str, dict[str, Any]] = {}
    for pos, rows in by_pos.items():
        rows.sort(key=lambda r: r[1], reverse=True)
        for rank, (pid, pts) in enumerate(rows, start=1):
            out[pid] = {"rank": rank, "pos": pos, "label": f"{pos}{rank}", "points": pts}
    return out


def week_ranks(sleeper_id: str, season: int, week: int, final: bool, positions: dict[str, str] | None = None) -> dict[str, dict[str, Any]]:
    def load() -> dict[str, dict[str, Any]]:
        return ranks(week_lines("stats", season, week, 86400 if final else 120), league_scoring(sleeper_id), positions)
    # A finished week's ranks never change, so every player page shares one scoring pass.
    return cache.cached(("week_ranks", sleeper_id, season, week), 21600, load) if final else load()


def week_projections(client: Any, sleeper_id: str, season: int, week: int, ids: Iterable[str], positions: dict[str, str], teams: dict[str, str],
                     calibrate: bool = True, active: bool = False) -> dict[str, float]:
    """player_id -> projected league points this week, matchup-adjusted and calibrated by position
    (league_ai.projection_calibration; calibrate=False gives the uncalibrated number the calibration learns from).

    active=True: the number for a player who is already in his game. The pregame line also prices in the chance he
    doesn't play (a scratch scores 0); once he's on the field that's gone, so this uses the line fitted only on
    players who played."""
    proj_lines = week_lines("projections", season, week, 1800)
    scoring = league_scoring(sleeper_id)
    try:
        games = add_weather(week_matchups(season_games(client, season), week), season, week)
    except Exception:
        games = {}
    try:
        dvp = defense_vs_position(client, season)
    except Exception:
        dvp = {}
    try:   # weather and game situations, fitted on 2021-2025 (league_ai.game_conditions); forecast for games not played yet
        cond = week_conditions(season_games(client, season), week, games) if games else {}
    except Exception:
        cond = {}
    try:   # players ruled out since the feed's line last moved: 0 for them, part of their work to teammates (league_ai.vacated)
        proj_lines = ruled_out_lines(client, proj_lines, games)
    except Exception:
        pass
    cal = projection_calibration(client, sleeper_id, season) if calibrate else {}
    adj = cal.get("adjust") or {}
    adjust = adj.get("players") or {} if int(adj.get("season") or 0) == int(season) and int(adj.get("week") or 0) == int(week) else {}
    out: dict[str, float] = {}
    for pid in ids:
        line = proj_lines.get(pid)
        if not line:
            continue
        pos = positions.get(pid) or line.get("pos") or ""
        base = score(adjust_first_downs(cal.get("first_downs"), pid, pos, line["stats"]), scoring, pos)   # our own first downs
        team = team_code(teams.get(pid) or line.get("team"))
        game = games.get(team)
        if game is None and games:
            out[pid] = 0.0  # on bye
            continue
        factor = total_multiplier(pos, game, dvp.get((game["opponent"], pos)) if game else None, conditions=True) if pos in ("QB", "RB", "WR", "TE") else 1.0
        factor *= condition_multiplier(pos, cond.get(team) or {})
        # learned from every finished week: how far projections at this position have run over or under real scores
        # plus this week's nudges from the signals that have proven they help (league_ai.projection_learning)
        nudge = float(adjust.get(pid, 1.0)) if adjust else 1.0
        cal_lines = (cal.get("lines_played") or cal.get("lines")) if active else cal.get("lines")
        out[pid] = round(calibrate_points(base * factor, pos, cal.get("factors") or {}, cal_lines) * nudge, 1)
    return out


def live_out_ids(client: Any) -> dict[str, str]:
    """sleeper_id -> NFL team for every player our live status feed has Out / IR / PUP / NFI / suspended (1-minute cache)."""
    from league_ai.vacated import OUT

    def load() -> dict[str, str]:
        rows = client.table("nfl_players").select("sleeper_id, team, injury_status").in_("injury_status", sorted(OUT)).limit(5000).execute().data or []
        return {str(r["sleeper_id"]): team_code(r.get("team")) or "" for r in rows if r.get("sleeper_id")}
    return cache.cached(("live_out_ids",), 60, load)


def ruled_out_lines(client: Any, lines: dict[str, dict[str, Any]], games: dict[str, dict[str, Any]], today: Any = None) -> dict[str, dict[str, Any]]:
    """The week's projection lines with every player ruled out for his game (kickoff within a few days) zeroed and part
    of his work moved to his teammates at the position."""
    from league_ai.vacated import counts_this_game, redistribute

    out = [pid for pid, team in live_out_ids(client).items()
           if pid in lines and counts_this_game((games.get(team_code(lines[pid].get("team")) or team) or {}).get("gameday"), today)]
    if not out:
        return lines
    changed, _ = redistribute(lines, out)
    return {**lines, **changed}


def played(stats: dict[str, Any] | None) -> bool:
    """A real game: Sleeper marks games played (gp) and offensive snaps (off_snp)."""
    return bool(stats) and bool(stats.get("gp") or stats.get("off_snp"))


def season_averages(sleeper_id: str, season: int, through_week: int) -> tuple[dict[str, float], dict[str, int]]:
    """player_id -> points per game played in weeks 1..through_week, in this league's scoring (and games played).

    Same scoring as week_projections, so a projection and an average can be compared directly.
    """
    def load() -> tuple[dict[str, float], dict[str, int]]:
        scoring = league_scoring(sleeper_id)
        totals: dict[str, float] = {}
        games: dict[str, int] = {}
        for week in range(1, through_week + 1):
            for pid, line in week_lines("stats", season, week, 86400).items():
                if played(line.get("stats")):
                    totals[pid] = totals.get(pid, 0.0) + score(line["stats"], scoring, line.get("pos"))
                    games[pid] = games.get(pid, 0) + 1
        return {pid: round(t / games[pid], 2) for pid, t in totals.items()}, games
    return cache.cached(("season_avg", sleeper_id, season, through_week), 21600, load)
