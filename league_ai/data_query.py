"""query_league_data: the GM writes its own read-only SQL over our own data, for questions no purpose-built tool covers.

Purpose-built tools answer the common questions fast. But a question like "how do teams' WR2-WR4 score against
Carolina" or "which TEs scored most in games their QB threw 40+ times" shouldn't need a new tool each time: every
game's stat line is already ours. This tool loads a small set of PUBLIC tables into a throwaway in-memory SQLite
database (Python's own, no new service or dependency) and runs one SELECT the model writes.

Safety: only the tables below exist in that database (nothing private: no chats, bids, offers, notes, accounts), an
authorizer allows reads only (no ATTACH, PRAGMA or writes), a step budget stops runaway queries, and results are
capped. The math runs over every row; only the answer rows come back.
"""
from __future__ import annotations

import re
import sqlite3
import time
from collections import defaultdict
from typing import Any, Callable, Iterable, Mapping

MAX_ROWS = 50
MAX_STEPS = 40_000_000       # sqlite VM steps (progress handler fires every 10k) ~ a few seconds at most
MAX_SECONDS = 6.0
FIRST_STATS_SEASON = 2015
STATS_TTL = 1800

STAT_COLUMNS = (
    "completions", "attempts", "passing_yards", "passing_tds", "interceptions", "sacks", "passing_epa",
    "carries", "rushing_yards", "rushing_tds", "rushing_first_downs", "rushing_epa",
    "targets", "receptions", "receiving_yards", "receiving_tds", "receiving_air_yards", "receiving_yac",
    "receiving_first_downs", "receiving_epa", "target_share", "air_yards_share", "wopr", "fumbles_lost",
    "offense_snaps", "offense_pct", "fantasy_points_ppr",
)

SCHEMA = {
    "player_games": ["season", "week", "season_type", "gsis_id", "sleeper_id", "player", "position", "team", "opponent", "is_home",
                     *STAT_COLUMNS, "league_points", "depth_rank", "slot"],
    "games": ["game_id", "season", "week", "game_type", "gameday", "away_team", "home_team", "away_score", "home_score",
              "spread_line", "total_line", "roof", "temp", "wind", "away_coach", "home_coach", "away_qb_name", "home_qb_name", "div_game"],
    "players": ["sleeper_id", "gsis_id", "name", "position", "team", "age", "years_exp", "draft_year", "draft_round", "draft_pick",
                "college", "depth_chart_order", "injury_status", "status"],
    "contracts": ["owner", "team_name", "player", "sleeper_id", "position", "salary", "cap_hit_this_season", "years_left", "signed_thru",
                  "designation", "rookie_deal", "option_salary", "option_years", "next_season", "contract_type"],
    "team_seasons": ["owner", "team_name", "season", "players_signed", "committed_salary", "dead_and_traded_cap", "cap_room",
                     "options_due", "options_cost"],
    "matchups": ["season", "week", "owner", "opponent", "points", "opponent_points", "won", "top_scorer_bonus", "standing_points", "is_playoff"],
    "picks": ["owner", "draft_year", "round", "original_owner"],
}

DESCRIPTION = (
    "Run one read-only SQL SELECT (SQLite dialect: CTEs, joins, window functions like RANK() OVER, GROUP BY, CASE) over our own data, "
    "for any question no other tool answers directly: game-level splits, custom filters, combos, rankings, future rosters. Work out which "
    "rows the question needs and let the query do the math (averages, counts, ranks) so only the answer comes back (max 50 rows; "
    "'truncated' means narrow it). Tables:\n"
    "- player_games: one row per player per NFL game. season, week, season_type ('REG'/'POST'), gsis_id, sleeper_id, player, position, team, "
    "opponent (the defense faced), is_home, completions, attempts, passing_yards, passing_tds, interceptions, sacks, passing_epa, carries, "
    "rushing_yards, rushing_tds, rushing_first_downs, rushing_epa, targets, receptions, receiving_yards, receiving_tds, receiving_air_yards, "
    "receiving_yac, receiving_first_downs, receiving_epa, target_share, air_yards_share, wopr, fumbles_lost, offense_snaps, offense_pct (0-1), "
    "fantasy_points_ppr (generic PPR), league_points (THIS league's scoring; null when not saved, then use ppr and say so), "
    "depth_rank (1 = that team's top player at the position in that game: WR/TE by season targets per game with the team, RB/QB by that "
    "game's volume; so WR2-WR4 = position 'WR' AND depth_rank BETWEEN 2 AND 4), slot (e.g. 'WR2'). Loaded seasons: this season and last by "
    "default; seasons named in the query (e.g. season = 2023) or in `seasons` are loaded too.\n"
    "- games: game_id, season, week, game_type, gameday, away_team, home_team, away_score, home_score, spread_line, total_line, roof, temp, wind, "
    "away_coach, home_coach, away_qb_name, home_qb_name, div_game.\n"
    "- players: sleeper_id, gsis_id, name, position, team, age, years_exp, draft_year, draft_round, draft_pick, college, depth_chart_order, "
    "injury_status, status.\n"
    "- contracts: every rostered player in THIS league: owner, team_name, player, sleeper_id, position, salary (per season, flat), "
    "cap_hit_this_season (after IR/taxi discount), years_left, signed_thru (last season under contract; taxi seasons already added), "
    "designation (active/ir/taxi), rookie_deal, option_salary + option_years (rookie team option still available when his deal ends), "
    "next_season (what happens to him at the next rollover), contract_type.\n"
    "- team_seasons: per team per season (this season and the next 3) under contracts already signed: players_signed, committed_salary, "
    "dead_and_traded_cap, cap_room, options_due (rookie options to decide before that season, with prices), options_cost. Free agents and "
    "rookie picks are not in it yet.\n"
    "- matchups: this league's weekly results: season, week, owner, opponent, points, opponent_points, won, top_scorer_bonus, standing_points, is_playoff.\n"
    "- picks: future rookie picks each team owns: owner, draft_year, round, original_owner.\n"
    "Team codes are NFL abbreviations (CAR, KC, LA for the Rams, LV, JAX). Match names with LIKE '%Smith%'. Quote league_points when present."
)


def _f(v: Any) -> float | None:
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


def _t(v: Any) -> str:
    return "" if v is None else str(v).strip()


def seasons_for(sql: str, current: int, extra: Iterable[int] | None = None, max_seasons: int = 4) -> list[int]:
    """Stats seasons to load: this season and last, plus any season the SQL or the caller names (capped)."""
    wanted = {current, current - 1}
    for m in re.findall(r"\b(20[1-3]\d)\b", sql or ""):
        wanted.add(int(m))
    for s in extra or ():
        try:
            wanted.add(int(s))
        except (TypeError, ValueError):
            pass
    picked = sorted((s for s in wanted if FIRST_STATS_SEASON <= s <= current), reverse=True)
    return sorted(picked[:max_seasons])


def depth_ranks(rows: list[dict[str, Any]]) -> None:
    """Add depth_rank and slot to one season's REG rows in place (same ordering as receiver_slots.assign_slots, but
    numbered all the way down, so WR4 and WR5 are addressable)."""
    from league_ai.receiver_slots import GAME_VOLUME_POSITIONS, _volume

    totals: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0])
    plays = [r for r in rows if r.get("season_type") == "REG" and r.get("position") in ("QB", "RB", "WR", "TE") and r.get("team") and r.get("gsis_id")]
    for r in plays:
        t = totals[(r["team"], r["gsis_id"])]
        t[0] += _volume(r, r["position"])
        t[1] += 1
    groups: dict[tuple[str, int, str], list[dict[str, Any]]] = defaultdict(list)
    for r in plays:
        vol, n = totals[(r["team"], r["gsis_id"])]
        r["_tpg"] = vol / n if n else 0.0
        groups[(r["team"], int(r["week"]), r["position"])].append(r)
    for (team, week, pos), group in groups.items():
        if pos in GAME_VOLUME_POSITIONS:
            group.sort(key=lambda r: (-_volume(r, pos), -r["_tpg"], r["gsis_id"]))
        else:
            group.sort(key=lambda r: (-r["_tpg"], -_volume(r, pos), r["gsis_id"]))
        for i, r in enumerate(group, 1):
            r["depth_rank"] = i
            r["slot"] = f"{pos}{i}"
    for r in plays:
        r.pop("_tpg", None)


def _paged(query: Callable[[int, int], list[dict[str, Any]]], page: int = 1000, limit: int = 20000) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    start = 0
    while start < limit:
        chunk = query(start, start + page - 1) or []
        out.extend(chunk)
        if len(chunk) < page:
            break
        start += page
    return out


class LeagueData:
    """Loads the public tables for one league and runs the model's SELECT over them."""

    def __init__(self, client: Any, *, league_id: str, season: int, state: Callable[[], Mapping[str, Any]],
                 salary_cap: float = 225, scoring: Callable[[], Mapping[str, Any]] | None = None,
                 cache: Callable[[Any, float, Callable[[], Any]], Any] | None = None):
        self.client = client
        self.league_id = league_id
        self.season = int(season)
        self.state = state
        self.salary_cap = float(salary_cap or 225)
        self.scoring = scoring
        self._cache = cache or _default_cache()

    # ---- loaders (shared caches: stats and games are the same for every owner) ----
    def stat_rows(self, season: int) -> list[dict[str, Any]]:
        def load() -> list[dict[str, Any]]:
            cols = "gsis_id, season, week, season_type, sleeper_id, player_name, position, team, opponent, is_home, " + ", ".join(STAT_COLUMNS)
            rows = _paged(lambda a, b: self.client.table("nfl_player_stats").select(cols).eq("season", season)
                          .order("week").order("gsis_id").range(a, b).execute().data)
            for r in rows:
                r["player"] = r.pop("player_name", None)
                r["position"] = _t(r.get("position")).upper()
                r["team"] = _t(r.get("team")).upper()
                r["opponent"] = _t(r.get("opponent")).upper()
            depth_ranks(rows)
            return rows
        return self._cache(("dq_stats", season), STATS_TTL, load)

    def league_points(self, season: int) -> dict[tuple[str, int], float]:
        def load() -> dict[tuple[str, int], float]:
            from league_ai.league_points import _played, _season_lines
            from scoring.engine import player_points

            rules = dict(self.scoring() if self.scoring else {})
            if not rules:
                return {}
            out = {}
            for week, lines in (_season_lines(self.client, season) or {}).items():
                for pid, line in (lines or {}).items():
                    if isinstance(line, Mapping) and _played(line.get("stats") or {}):
                        out[(str(pid), int(week))] = round(player_points(line.get("stats") or {}, rules, line.get("pos")), 2)
            return out
        return self._cache(("dq_lpts", self.league_id, season), STATS_TTL, load)

    def game_rows(self, seasons: list[int]) -> list[dict[str, Any]]:
        def load(s: int) -> list[dict[str, Any]]:
            return self.client.table("nfl_games").select(", ".join(SCHEMA["games"])).eq("season", s).execute().data or []
        return [r for s in seasons for r in self._cache(("dq_games", s), STATS_TTL, lambda s=s: load(s))]

    def player_rows(self) -> list[dict[str, Any]]:
        def load() -> list[dict[str, Any]]:
            cols = "sleeper_id, gsis_id, full_name, position, team, age, years_exp, draft_year, draft_round, draft_pick, college, depth_chart_order, injury_status, status"
            rows = _paged(lambda a, b: self.client.table("nfl_players").select(cols).in_("position", ["QB", "RB", "WR", "TE", "K"])
                          .order("sleeper_id").range(a, b).execute().data, limit=15000)
            for r in rows:
                r["name"] = r.pop("full_name", None)
            return rows
        return self._cache(("dq_players",), 6 * 3600, load)

    def matchup_rows(self) -> list[dict[str, Any]]:
        def load() -> list[dict[str, Any]]:
            return _paged(lambda a, b: self.client.table("league_matchups").select(", ".join(SCHEMA["matchups"]))
                          .eq("league_id", self.league_id).order("season").order("week").range(a, b).execute().data)
        return self._cache(("dq_matchups", self.league_id), 600, load)

    def pick_rows(self, state: Mapping[str, Any]) -> list[dict[str, Any]]:
        owners = {_t(r.get("league_team_id")): _t(r.get("owner_name")) for r in state.get("roster") or []}
        out = []
        for row in state.get("draft_picks") or []:
            if _t(row.get("asset_status")).lower() in {"consumed", "historical", "voided", "cancelled"}:
                continue
            out.append({"owner": owners.get(_t(row.get("current_owner_league_team_id")), ""),
                        "draft_year": row.get("draft_year") or row.get("season"), "round": row.get("round_number") or row.get("round"),
                        "original_owner": _t(row.get("original_owner_name") or row.get("original_team_name"))
                        or owners.get(_t(row.get("original_league_team_id")), "")})
        return out

    # ---- the tool ----
    def build(self, seasons: list[int], needed: set[str]) -> sqlite3.Connection:
        from league_ai.contract_outlook import contract_rows, team_seasons

        db = sqlite3.connect(":memory:", check_same_thread=False)
        tables: dict[str, list[dict[str, Any]]] = {}
        if "player_games" in needed:
            rows = []
            for s in seasons:
                pts = self.league_points(s)
                for r in self.stat_rows(s):
                    lp = pts.get((_t(r.get("sleeper_id")), int(r.get("week") or 0))) if r.get("season_type") == "REG" else None
                    rows.append({**r, "league_points": lp})
            tables["player_games"] = rows
        if "games" in needed:
            tables["games"] = self.game_rows(seasons)
        if "players" in needed:
            tables["players"] = self.player_rows()
        if needed & {"contracts", "team_seasons", "picks"}:
            state = self.state()
            tables["contracts"] = contract_rows(state)
            tables["team_seasons"] = team_seasons(state, self.season, self.salary_cap)
            tables["picks"] = self.pick_rows(state)
        if "matchups" in needed:
            tables["matchups"] = self.matchup_rows()
        for name, cols in SCHEMA.items():
            db.execute(f"CREATE TABLE {name} ({', '.join(cols)})")
            rows = tables.get(name) or []
            if rows:
                db.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * len(cols))})",
                               [tuple(_cell(r.get(c)) for c in cols) for r in rows])
        db.execute("CREATE INDEX pg_team ON player_games (season, week, team)")
        db.execute("CREATE INDEX pg_opp ON player_games (season, opponent, position)")
        return db

    def query(self, sql: str, seasons: list[int] | None = None) -> dict[str, Any]:
        sql = (sql or "").strip().rstrip(";").strip()
        if not re.match(r"(?is)^\s*(select|with)\b", sql):
            return {"error": "Only a single SELECT (or WITH ... SELECT) query is allowed."}
        if ";" in sql:
            return {"error": "One statement only (no ';')."}
        lowered = sql.lower()
        needed = {t for t in SCHEMA if re.search(rf"\b{t}\b", lowered)}
        if not needed:
            return {"error": "The query must read at least one of: " + ", ".join(SCHEMA) + "."}
        loaded = seasons_for(sql, self.season, seasons)
        try:
            db = self.build(loaded, needed)
        except Exception as exc:
            return {"error": f"Could not load the data: {type(exc).__name__}"}
        return run_select(db, sql, loaded if "player_games" in needed or "games" in needed else None)


def run_select(db: sqlite3.Connection, sql: str, seasons: list[int] | None = None) -> dict[str, Any]:
    """Run one SELECT under a read-only authorizer and a time/step budget; return at most MAX_ROWS rows."""
    def authorize(action: int, *_: Any) -> int:
        allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
        if hasattr(sqlite3, "SQLITE_RECURSIVE"):
            allowed.add(sqlite3.SQLITE_RECURSIVE)
        return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY

    started = time.monotonic()
    steps = [0]

    def progress() -> int:
        steps[0] += 10_000
        return 1 if steps[0] > MAX_STEPS or time.monotonic() - started > MAX_SECONDS else 0

    db.set_authorizer(authorize)
    db.set_progress_handler(progress, 10_000)
    try:
        cur = db.execute(sql)
        cols = [d[0] for d in cur.description or []]
        rows = cur.fetchmany(MAX_ROWS + 1)
    except sqlite3.DatabaseError as exc:
        msg = str(exc)
        if "interrupted" in msg:
            msg = "query took too long; filter earlier (season, team, position) or aggregate"
        return {"error": f"SQL error: {msg[:300]}"}
    finally:
        db.close()
    out: dict[str, Any] = {"columns": cols, "rows": [[_out(v) for v in r] for r in rows[:MAX_ROWS]]}
    if len(rows) > MAX_ROWS:
        out["truncated"] = f"more than {MAX_ROWS} rows; aggregate or add filters/ORDER BY ... LIMIT"
    if not rows:
        out["note"] = "no rows matched" + (f" (stats seasons loaded: {', '.join(map(str, seasons))})" if seasons else "")
    elif seasons:
        out["seasons_loaded"] = seasons
    return out


def _cell(v: Any) -> Any:
    if isinstance(v, bool) or v is None or isinstance(v, (int, float, str)):
        return v
    f = _f(v)
    return f if f is not None else str(v)


def _out(v: Any) -> Any:
    return round(v, 2) if isinstance(v, float) else v


def _default_cache() -> Callable[[Any, float, Callable[[], Any]], Any]:
    try:
        from api import cache

        return cache.cached
    except Exception:
        return lambda key, ttl, load: load()


def query_tool(data: LeagueData) -> Any:
    from league_ai.tools import ToolSpec

    return ToolSpec(
        "query_league_data",
        DESCRIPTION,
        {"type": "object", "properties": {
            "sql": {"type": "string", "description": "One SQLite SELECT over the tables above. Aggregate in SQL; return only what the answer needs."},
            "seasons": {"type": "array", "items": {"type": "integer"}, "description": "Extra NFL stats seasons to load into player_games/games (this season and last are always there)."},
        }, "required": ["sql"]},
        lambda sql, seasons=None: data.query(sql, seasons),
    )
