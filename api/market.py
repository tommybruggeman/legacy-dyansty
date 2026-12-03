"""Market tab: free agents to browse, every player in the league, and contracts about to expire.

Bidding and the rookie draft stay on the website, so this is read only.
Free agents are ranked by season points, with points per game from the
website's Free Agent page (services.free_agents.load_ranking_ppg) shown too.
Owners can save players as transfer targets (table market_targets).
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Any, Iterable, Callable

from services.free_agents import load_ranking_ppg

POSITIONS = ("QB", "RB", "WR", "TE", "K")
LIST_SIZE = 150
CACHE_SECONDS = 3600

# Player pool and PPG are the same for every owner and change at most
# nightly, so one copy per server instance is plenty.
_cache: dict[Any, tuple[float, Any]] = {}


def _cached(key: Any, load: Callable[[], Any]) -> Any:
    now = time.monotonic()
    hit = _cache.get(key)
    if hit and hit[0] > now:
        return hit[1]
    value = load()
    _cache[key] = (now + CACHE_SECONDS, value)
    return value


def clear() -> None:
    _cache.clear()


def _text(value: Any) -> str:
    return str(value or "").strip()


def _load_pool(client: Any, page_size: int = 1000) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    start = 0
    while True:
        batch = (
            client.table("nfl_players")
            .select("sleeper_id,full_name,position,team,age,injury_status,years_exp")
            .in_("position", list(POSITIONS))
            .eq("active", True)
            .range(start, start + page_size - 1)
            .execute()
            .data
            or []
        )
        rows.extend(batch)
        if len(batch) < page_size:
            return rows
        start += page_size


def player_pool(client: Any) -> list[dict[str, Any]]:
    return _cached("pool", lambda: _load_pool(client))


def ranking(client: Any, season: int) -> Any:
    return _cached(("ppg", season), lambda: load_ranking_ppg(client, active_season=season))


def season_points(ppg: Any, pid: str) -> float | None:
    """Points in the ranking season: PPG times games played."""
    rate, games = ppg.ranking_ppg.get(pid), getattr(ppg, "ranking_games", {}).get(pid)
    return round(rate * games, 1) if rate is not None and games else None


def rank_key(r: dict[str, Any]) -> tuple:
    return (r["points"] is None, -(r["points"] or 0), r["rank_ppg"] is None, -(r["rank_ppg"] or 0), r["name"])


def free_agents(
    pool: list[dict[str, Any]],
    state: dict[str, Any],
    ppg: Any,
    limit: int = LIST_SIZE,
    rostered: Iterable[str] = (),
) -> dict[str, Any]:
    """Everyone in the player pool who isn't under contract or on a Sleeper roster in this league."""
    signed = {_text(r.get("sleeper_player_id")) for r in state.get("roster", [])} | {_text(p) for p in rostered}
    rows = []
    for player in pool:
        pid = _text(player.get("sleeper_id"))
        if not pid or pid in signed:
            continue
        rows.append({
            "player_id": pid,
            "name": _text(player.get("full_name")) or pid,
            "pos": _text(player.get("position")),
            "nfl_team": _text(player.get("team")) or "FA",
            "injury": _text(player.get("injury_status")) or None,
            "rookie": player.get("years_exp") == 0,
            "ppg": ppg.current_ppg.get(pid),
            "last_ppg": ppg.last_ppg.get(pid),
            "rank_ppg": ppg.ranking_ppg.get(pid),
            "points": season_points(ppg, pid),
        })
    rows.sort(key=rank_key)
    return {
        "season": ppg.active_season,
        "last_season": ppg.last_season,
        "season_started": ppg.active_season_started,
        "players": rows[:limit],
    }


FA_IN_SEARCH = 500


def _contract(row: dict[str, Any]) -> tuple[float, int]:
    return round(float(row.get("contract_cap_hit") or row.get("cap_hit") or 0), 2), int(row.get("contract_years_left") or 0)


def all_players(
    pool: list[dict[str, Any]],
    state: dict[str, Any],
    ppg: Any,
    league_teams: list[dict[str, Any]],
    sleeper_rosters: list[dict[str, Any]],
    my_team_id: str | None,
    fa_limit: int = FA_IN_SEARCH,
    keep_ids: Iterable[str] = (),
    kickers: bool = True,
    own_rosters: bool = False,
) -> dict[str, Any]:
    """Every rostered player plus the best free agents, for league-wide search and filters.

    own_rosters: the league runs in the app (league_app_transactions.enabled), so our contracts alone say who is
    rostered and taxi/IR come from them; Sleeper rosters, which no longer change, are ignored.

    Sleeper rosters say who is rostered (taxi and IR included) and on which team;
    contract rows add salary, years left and rookie deals. Free agents are the
    same pool as free_agents(), cut to the top `fa_limit` by points, plus any
    in `keep_ids` (saved targets) so the Saved chip always finds them. A league
    without a kicker slot (kickers=False) leaves kickers out and off the filters.
    """
    by_roster = {t["roster_id"]: t for t in league_teams if t.get("roster_id") is not None}
    by_team = {t["team_id"]: t for t in league_teams}
    sleeper_team: dict[str, dict[str, Any]] = {}
    designation: dict[str, str] = {}
    for roster in ([] if own_rosters else sleeper_rosters):
        team = by_roster.get(roster.get("roster_id"))
        for key in ("players", "taxi", "reserve"):
            for pid in roster.get(key) or []:
                pid = _text(pid)
                if not pid:
                    continue
                if team:
                    sleeper_team[pid] = team
                if key != "players":
                    designation[pid] = "taxi" if key == "taxi" else "ir"
    contracts = {_text(r.get("sleeper_player_id")): r for r in state.get("roster", []) if _text(r.get("sleeper_player_id"))}
    if own_rosters:
        from services.team_roster_state import roster_designation
        designation = {pid: d for pid, r in contracts.items() if (d := roster_designation(r))}
    players = {_text(p.get("sleeper_id")): p for p in pool if _text(p.get("sleeper_id"))}
    mine = _text(my_team_id)

    def row(pid: str) -> dict[str, Any]:
        player, contract = players.get(pid, {}), contracts.get(pid)
        team = (by_team.get(_text((contract or {}).get("league_team_id"))) if contract else None) or sleeper_team.get(pid)
        salary, years = _contract(contract) if contract else (None, None)
        return {
            "player_id": pid,
            "name": _text(player.get("full_name")) or _text((contract or {}).get("player_name")) or pid,
            "pos": _text(player.get("position")) or _text((contract or {}).get("pos")),
            "nfl_team": _text(player.get("team")) or "FA",
            "age": player.get("age"),
            "injury": _text(player.get("injury_status")) or None,
            "rookie": player.get("years_exp") == 0,
            "rank_ppg": ppg.ranking_ppg.get(pid),
            "last_ppg": ppg.last_ppg.get(pid),
            "points": season_points(ppg, pid),
            "team_id": team["team_id"] if team else None,
            "owner_name": team["owner_name"] if team else None,
            "is_mine": bool(team) and team["team_id"] == mine,
            "salary": salary,
            "years_left": years,
            "rookie_deal": bool((contract or {}).get("is_rookie")),
            "designation": designation.get(pid),
        }

    rostered_ids = set(contracts) | set(sleeper_team)
    rostered = [row(pid) for pid in rostered_ids]
    positions = [p for p in POSITIONS if kickers or p != "K"]
    rostered = [r for r in rostered if r["pos"] in positions or not r["pos"]]
    free = [row(pid) for pid in players if pid not in rostered_ids and _text(players[pid].get("position")) in positions]
    free.sort(key=rank_key)
    keep = {_text(i) for i in keep_ids}
    rows = rostered + free[:fa_limit] + [r for r in free[fa_limit:] if r["player_id"] in keep]
    rows.sort(key=rank_key)
    owners = sorted(league_teams, key=lambda t: (t["team_id"] != mine, t["owner_name"].lower()))
    return {
        "season": ppg.active_season,
        "last_season": ppg.last_season,
        "season_started": ppg.active_season_started,
        "players": rows,
        "positions": positions,
        "owners": [{"team_id": t["team_id"], "owner_name": t["owner_name"], "team_name": t["team_name"], "is_mine": t["team_id"] == mine}
                   for t in owners],
    }


def _words(text: str) -> str:
    return " ".join("".join(ch for ch in text.lower() if ch.isalnum() or ch == " ").split())


def name_matches(name: str, needle: str) -> bool:
    """'aj brown' finds A.J. Brown, 'mc' finds McCaffrey (same rule as the app's search)."""
    hay = _words(name)
    return all(word in hay for word in _words(needle).split())


SALARY_CAPS = {"Under $5": 5, "Under $10": 10, "Under $20": 20}


def filter_players(rows: list[dict[str, Any]], *, search: str = "", status: str = "All", pos: str = "All",
                   owner: str | None = None, salary: str = "Any", contract: str = "Any", sort: str = "Points",
                   ends: int | None = None, season: int | None = None,
                   saved: Iterable[str] = ()) -> list[dict[str, Any]]:
    """The Players tab's filters, for the website. A name search always looks through the whole league.

    `ends` keeps contracts ending after that season (needs `season`, the current one), like the app's
    "Contract ends" filter: after this season means 1 year left or fewer. Status "★ Saved" keeps the
    owner's starred players (`saved`), like the app's ★ Saved chip.
    """
    saved = set(saved)

    def keep(p: dict[str, Any]) -> bool:
        if search.strip():
            if not name_matches(p["name"], search):
                return False
        elif status == "★ Saved":
            if p["player_id"] not in saved:
                return False
        elif status != "All" and (status == "Rostered") != bool(p["team_id"]):
            return False
        if pos != "All" and p["pos"] != pos:
            return False
        if owner and p["team_id"] != owner:
            return False
        pay = p["salary"]
        if salary != "Any" and (pay is None or (pay < 20 if salary == "$20+" else pay >= SALARY_CAPS[salary])):
            return False
        years = p["years_left"]
        if ends is not None and season is not None:
            left = ends - season + 1
            if years is None or (years > left if left <= 1 else years != left):
                return False
        return {
            "Any": True,
            "Expiring": years is not None and years <= 1,
            "2+ years": (years or 0) >= 2,
            "Rookie deal": p["rookie_deal"],
            "Taxi": p["designation"] == "taxi",
            "IR": p["designation"] == "ir",
        }[contract]

    out = [p for p in rows if keep(p)]
    return out if sort == "Points" else sort_rows(out, sort)  # rows come ranked by points


def nfl_teams(pool: Iterable[dict[str, Any]]) -> dict[str, str]:
    return {_text(p.get("sleeper_id")): _text(p.get("team")) or "FA" for p in pool}


def expiring(state: dict[str, Any], my_team_id: str | None, years_out: int = 0,
             pool: Iterable[dict[str, Any]] = (), ppg: Any = None) -> list[dict[str, Any]]:
    """Contracts ending after this season (years_out=0) or a later one, most points first.

    These players hit free agency at that season's rollover unless extended.
    """
    nfl = nfl_teams(pool)
    rows = []
    for r in state.get("roster", []):
        left = int(r.get("contract_years_left") or 0)
        if left != years_out + 1 and not (years_out == 0 and left < 1):
            continue
        team_id = _text(r.get("league_team_id"))
        rows.append({
            "player_id": _text(r.get("sleeper_player_id")),
            "name": _text(r.get("player_name")) or _text(r.get("sleeper_player_id")),
            "pos": _text(r.get("pos")),
            "owner_name": _text(r.get("owner_name")),
            "team_id": team_id,
            "salary": round(float(r.get("contract_cap_hit") or r.get("cap_hit") or 0), 2),
            "is_mine": bool(my_team_id) and team_id == _text(my_team_id),
        })
    for row in rows:
        pid = row["player_id"]
        row["nfl_team"] = nfl.get(pid, "FA")
        row["rank_ppg"] = ppg.ranking_ppg.get(pid) if ppg else None
        row["points"] = season_points(ppg, pid) if ppg else None
    rows.sort(key=lambda r: (r["points"] is None, -(r["points"] or 0), -r["salary"], r["name"]))
    return rows


# ---- Transfer targets ---------------------------------------------------------------

def target_ids(client: Any, league_id: str) -> list[str]:
    """Players this owner saved, newest first. Row security limits it to their own list."""
    rows = (
        client.table("market_targets").select("player_id,created_at")
        .eq("league_id", league_id).order("created_at", desc=True).execute().data
        or []
    )
    return [_text(r.get("player_id")) for r in rows if r.get("player_id")]


def save_target(client: Any, league_id: str, player_id: str) -> None:
    client.table("market_targets").upsert({"league_id": league_id, "player_id": player_id},
                                          on_conflict="league_id,user_id,player_id", ignore_duplicates=True).execute()


def drop_target(client: Any, league_id: str, player_id: str) -> None:
    client.table("market_targets").delete().eq("league_id", league_id).eq("player_id", player_id).execute()


def targets(ids: Iterable[str], state: dict[str, Any], my_team_id: str | None,
            pool: Iterable[dict[str, Any]], ppg: Any) -> list[dict[str, Any]]:
    """Saved targets with who has them now (or free agent), salary and points, in saved order."""
    signed = {_text(r.get("sleeper_player_id")): r for r in state.get("roster", [])}
    players = {_text(p.get("sleeper_id")): p for p in pool}
    out = []
    for pid in ids:
        row, player = signed.get(pid), players.get(pid, {})
        name = _text((row or {}).get("player_name")) or _text(player.get("full_name"))
        if not name:
            continue
        team_id = _text((row or {}).get("league_team_id"))
        out.append({
            "player_id": pid,
            "name": name,
            "pos": _text((row or {}).get("pos")) or _text(player.get("position")),
            "nfl_team": _text(player.get("team")) or "FA",
            "owner_name": _text((row or {}).get("owner_name")) or None,
            "team_id": team_id or None,
            "salary": round(float((row or {}).get("contract_cap_hit") or (row or {}).get("cap_hit") or 0), 2) if row else None,
            "years_left": int((row or {}).get("contract_years_left") or 0) if row else None,
            "is_mine": bool(my_team_id) and team_id == _text(my_team_id),
            "rank_ppg": ppg.ranking_ppg.get(pid),
            "points": season_points(ppg, pid),
        })
    return out


def _names(items: list[str]) -> str:
    return ", ".join(items[:-1]) + (" and " if len(items) > 1 else "") + items[-1]


def strategy_question(saved: list[dict[str, Any]], season: int) -> str:
    """The question the Plan button sends to the Front Office. My own starred players are ones I'm
    watching on my roster, not transfer targets, so the GM gets them as a separate list."""
    if not saved:
        return f"Plan my offseason after the {season} season."
    others = [t for t in saved if not t.get("is_mine")]
    mine = [t["name"] for t in saved if t.get("is_mine")]
    watching = f"On my own roster I'm keeping an eye on {_names(mine)}." if mine else ""
    if not others:
        return (f"Plan my offseason. {watching} "
                "Should I keep, extend, start or trade each of them?")
    names = [f"{t['name']} ({t['owner_name']})" if t.get("owner_name") else f"{t['name']} (free agent)" for t in others]
    question = (f"Plan my offseason. My transfer targets are {_names(names)}. "
                "Which ones should I go after, in what order, and should I trade for each now or wait for the auction?")
    return f"{question} {watching}" if watching else question


# ---- This week, for the Market list (PROJ column, last-3 trend, next game) --------------------------------

TREND_WEEKS = 3


def recent_form(weekly: list[dict[str, float]], avg: dict[str, float]) -> dict[str, dict[str, float]]:
    """player_id -> {"last3": average over the games he played in the given weeks, "trend": last3 - season average}.

    `weekly` is the last few weeks' league-scoring points (only games played), newest first. A player
    with no games in those weeks gets nothing; one without a season average gets last3 only.
    """
    totals: dict[str, list[float]] = {}
    for week in weekly:
        for pid, pts in week.items():
            totals.setdefault(pid, []).append(pts)
    out: dict[str, dict[str, float]] = {}
    for pid, pts in totals.items():
        last3 = round(sum(pts) / len(pts), 1)
        row: dict[str, float] = {"last3": last3}
        if avg.get(pid) is not None:
            row["trend"] = round(last3 - avg[pid], 1)
        out[pid] = row
    return out


def next_games(matchups: dict[str, dict[str, Any]], dvp: dict[tuple[str, str], dict[str, Any]], week: int,
               kickoff: Callable[[dict[str, Any]], str | None]) -> Callable[[str, str], dict[str, Any] | None]:
    """A lookup (nfl_team, pos) -> this week's game for the row's second line: opponent, home/away, kickoff,
    and the defense's rank against that position (1 = toughest, teams = easiest). Teams with no game this
    week are on bye ({"bye": True}); with no schedule at all it returns None."""
    def find(team: str, pos: str) -> dict[str, Any] | None:
        if not matchups or not team or team == "FA":
            return None
        game = matchups.get(team)
        if not game:
            return {"week": week, "bye": True}
        rating = dvp.get((game["opponent"], pos)) or {}
        return {"week": week, "bye": False, "opp": game["opponent"], "home": bool(game.get("home")), "kickoff": kickoff(game),
                "opp_rank": rating.get("rank"), "teams": rating.get("teams"), "final": bool(game.get("final_score"))}
    return find


def position_ranks(totals: dict[str, float], positions: dict[str, str]) -> dict[str, str]:
    """player_id -> "WR41": rank at his position by season points (league scoring), among everyone who scored."""
    by_pos: dict[str, list[tuple[str, float]]] = {}
    for pid, pts in totals.items():
        pos = positions.get(pid) or ""
        if pos in POSITIONS:
            by_pos.setdefault(pos, []).append((pid, pts))
    out: dict[str, str] = {}
    for pos, rows in by_pos.items():
        rows.sort(key=lambda r: r[1], reverse=True)
        for rank, (pid, _pts) in enumerate(rows, start=1):
            out[pid] = f"{pos}{rank}"
    return out


DVP_POSITIONS = ("QB", "RB", "WR", "TE")


def defense_ranks(games: list[tuple[int, str, str, float]], opponent: Callable[[str, int], str | None]) -> dict[tuple[str, str], dict[str, Any]]:
    """(defense, pos) -> {"rank", "teams"} from league-scoring points allowed per game: rank 1 = toughest.

    `games` is one row per player game: (week, pos, nfl team, league points); `opponent(team, week)` names
    the defense he faced that week."""
    allowed: dict[tuple[str, str], float] = {}
    weeks: dict[str, set[int]] = {}
    for week, pos, team, pts in games:
        defense = opponent(team, week) if pos in DVP_POSITIONS and team else None
        if not defense:
            continue
        allowed[(defense, pos)] = allowed.get((defense, pos), 0.0) + pts
        weeks.setdefault(defense, set()).add(week)
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for pos in DVP_POSITIONS:
        per_game = {d: allowed.get((d, pos), 0.0) / len(w) for d, w in weeks.items() if w}
        for rank, d in enumerate(sorted(per_game, key=lambda d: (per_game[d], d)), start=1):
            out[(d, pos)] = {"rank": rank, "teams": len(per_game)}
    return out


def game_state(next_game: dict[str, Any] | None, live: dict[str, Any] | None, now_utc: Any, game_hours: float) -> str | None:
    """pre / in / post for the row's game: the live scoreboard (ESPN) when it has the game, else the nflverse
    final score, else a guess from the kickoff time (kickoff + game_hours = over)."""
    if not next_game or next_game.get("bye"):
        return None
    if live and live.get("state") in ("pre", "in", "post"):
        return live["state"]
    if next_game.get("final"):
        return "post"
    kick = next_game.get("kickoff")
    if not kick:
        return "pre"
    try:
        start = datetime.fromisoformat(kick)
    except ValueError:
        return "pre"
    if now_utc < start:
        return "pre"
    return "in" if now_utc < start + timedelta(hours=game_hours) else "post"


# ---- One set of numbers for the Market list: every column and every sort -----------------------------------

BAR_WEEKS = 6


def played_line(stats: Any) -> bool:
    """A real game in a stat line: games played or any snaps."""
    return bool(stats) and bool(stats.get("gp") or stats.get("off_snp") or stats.get("def_snp") or stats.get("st_snp"))


def player_numbers(games: list[tuple[int, float]], week: int, bye_week: int | None = None,
                   now_pts: float | None = None, now_state: str | None = None) -> dict[str, Any]:
    """Season points, PPG, games, last-3-games average (and how many games it covers), the gap from his PPG, and
    one bar per week for the last BAR_WEEKS weeks, from his league-scoring points in the games he played.

    `games` is [(week, points)] for finished weeks before `week`; his game this week counts once it is final
    (now_state "post" with now_pts). Bars: {"week", "pts"} with pts None when he didn't play, "bye" on his team's
    bye, and "live" while this week's game is on."""
    played = sorted(games)
    if now_state == "post" and now_pts is not None:
        played.append((week, float(now_pts)))
    total = round(sum(p for _, p in played), 1)
    count = len(played)
    avg = round(total / count, 1) if count else None
    recent = [p for _, p in played[-3:]]
    last3 = round(sum(recent) / len(recent), 1) if recent else None
    by_week = dict(played)
    bars = []
    for w in range(max(1, week - BAR_WEEKS + 1), week + 1):
        bar: dict[str, Any] = {"week": w, "pts": by_week.get(w)}
        if w == bye_week:
            bar["bye"] = True
        if w == week and now_state == "in" and now_pts is not None:
            bar.update(pts=float(now_pts), live=True)
        bars.append(bar)
    return {
        "points": total if count else None,
        "avg": avg,
        "games": count or None,
        "last3": last3,
        "last3_games": len(recent) or None,
        "trend": round(last3 - avg, 1) if last3 is not None and avg is not None else None,
        "bars": bars,
    }


def sort_rows(rows: list[dict[str, Any]], sort: str) -> list[dict[str, Any]]:
    """The Market sorts, on the same numbers the list shows (shared by the app's menu and the website's select)."""
    def num(v: Any) -> float:
        return float(v) if v is not None else float("-inf")

    def week_num(p: dict[str, Any]) -> float:
        state = (p.get("next") or {}).get("state")
        if (p.get("next") or {}).get("bye"):
            return float("-inf")
        return num(p.get("week_pts")) if state in ("in", "post") else num(p.get("proj"))

    per_dollar = lambda p: p["rank_ppg"] / p["salary"] if p.get("rank_ppg") is not None and p.get("salary") else float("-inf")  # noqa: E731
    keys: dict[str, Callable[[dict[str, Any]], Any]] = {
        "Points": lambda p: -num(p.get("points")),
        "PPG": lambda p: -num(p.get("rank_ppg")),
        "Last 3 games": lambda p: -num(p.get("last3")),
        "This week": lambda p: -week_num(p),
        "Value per $": lambda p: -per_dollar(p),
        "Salary": lambda p: -(p.get("salary") or 0),
        "Youngest": lambda p: p["age"] if p.get("age") is not None else 99,
    }
    key = keys.get(sort)
    return sorted(rows, key=lambda p: (key(p), p.get("name") or "")) if key else list(rows)
