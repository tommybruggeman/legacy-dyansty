"""The league's week as it stands right now, for the Assistant GM (app and website alike).

Everything here is our own data: matchup scores from our scoring engine (api.own_league rescoring each week from the
live watcher's ESPN lines, then the official nflverse lines), the game week from our own schedule (api.game_week: a
week is final the moment its last game ends), and NFL game scores from the same ESPN scoreboard the box score reads.
Sleeper's matchup rows only supply who starts and who plays whom until the league runs its own weeks.

- results(): every finished regular-season week, scored our way, as league_matchups-shaped rows (standings and
  playoff odds read these, so a week counts the moment it ends instead of after the next morning's Sleeper sync).
- scoreboard(): one week's matchups with scores, projected finals, win chances and each starter's live line.
- context_block(): the compact "League scoreboard" text added to every GM question (about 400-700 tokens).
- scoreboard_tool(): get_week_scoreboard, for any team's starters, any week, and the NFL scores.
No model calls; reads are shared league-wide and cached for LIVE_TTL seconds.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

LIVE_TTL = 30          # seconds a scoreboard is shared by every owner (the app's own pages refresh every 5-30 s)
RESULTS_TTL = 30
STATUS_WORD = {"waiting": "to play", "playing": "playing", "final": "done", "bye": "bye"}


# ---- who's who ------------------------------------------------------------------------------------------------------

def owners_by_roster(client: Any, league_id: str) -> dict[int, str]:
    """roster id -> owner name, the same names the power rankings, standings and GM tools use (league_teams)."""
    from api import cache

    def load() -> dict[int, str]:
        rows = (client.table("league_teams").select("owner_name,team_name,sleeper_roster_id")
                .eq("league_id", league_id).execute().data or [])
        out = {}
        for r in rows:
            try:
                out[int(r["sleeper_roster_id"])] = str(r.get("owner_name") or r.get("team_name") or "")
            except (TypeError, ValueError, KeyError):
                continue
        return out
    return cache.cached(("gm_owner_names", league_id), 600, load)


def _name(names: Mapping[int, str], roster_id: Any) -> str:
    try:
        return names.get(int(roster_id)) or f"Roster {roster_id}"
    except (TypeError, ValueError):
        return f"Roster {roster_id}"


def week_state(client: Any, season: int) -> dict[str, Any] | None:
    """{"current", "last_final", "final"} from our own game week (api.game_week)."""
    from api import game_week
    return game_week.state(client, int(season))


def sync(client: Any, sleeper_id: str | None) -> None:
    """Make sure api.sleeper's matchup rows are our own scores (live watcher + official lines), shared 5 s."""
    if not sleeper_id:
        return
    from services import own_scores
    own_scores.sync(client, sleeper_id)


def matchup_json(client: Any, sleeper_id: str | None) -> Callable[[str], Any]:
    """A get_json for league_ai.front_office.current_opponent that reads our own week (playoff weeks pair teams by OUR
    bracket, not Sleeper's placeholder pairings)."""
    from api import sleeper

    def get(url: str) -> Any:
        sync(client, sleeper_id)
        path = url.split("/v1/", 1)[-1]
        return sleeper.get(path, ttl=60)
    return get


# ---- finished weeks ---------------------------------------------------------------------------------------------------

def results(client: Any, league_id: str, sleeper_id: str | None, season: int, playoff_start: int | None = None) -> dict[str, Any] | None:
    """{"rows": [...], "last_final", "current"}: every finished regular-season week scored our way, one row per team
    in league_matchups' shape (owner_name, opponent_name, week, points, opponent_points, won, tie, top5,
    standing_points, is_playoff, season). None when our week or scores can't be read (callers fall back)."""
    if not sleeper_id:
        return None
    from api import cache

    def load() -> dict[str, Any] | None:
        from api import league
        state = week_state(client, season)
        if not state:
            return None
        sync(client, sleeper_id)
        names = owners_by_roster(client, league_id)
        last_regular = int(playoff_start or 15) - 1
        rows: list[dict[str, Any]] = []
        for week in range(1, min(int(state["last_final"]), last_regular) + 1):
            for r in league.week_results(sleeper_id, week):
                rows.append({"season": int(season), "week": week, "owner_name": _name(names, r["team"]),
                             "opponent_name": _name(names, r["opp"]) if r.get("opp") else None,
                             "points": round(float(r["score"]), 2), "opponent_points": round(float(r["opp_score"]), 2),
                             "won": bool(r["win"]), "tie": bool(r["tie"]), "top5": bool(r["top5"]),
                             "standing_points": int(r["standing_points"]), "is_playoff": False})
        return {"rows": rows, "last_final": int(state["last_final"]), "current": int(state["current"])}
    try:
        return cache.cached(("gm_results", league_id, sleeper_id, int(season), playoff_start), RESULTS_TTL, load)
    except Exception as exc:
        print(f"GM_RESULTS_ERROR {type(exc).__name__}", flush=True)
        return None


def standings_table(rows: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The Front Office standings table (league_ai.front_office.season_table's shape) from results() rows, ranked the
    league's way: standing points, then points for, wins and top-5 weeks."""
    agg: dict[str, dict[str, float]] = {}
    for r in rows:
        if r.get("is_playoff"):
            continue
        a = agg.setdefault(str(r["owner_name"]), {"w": 0, "l": 0, "t": 0, "top5": 0, "pf": 0.0, "pa": 0.0, "sp": 0, "g": 0})
        a["g"] += 1
        a["w"] += 1 if r.get("won") else 0
        a["t"] += 1 if r.get("tie") else 0
        a["l"] += 0 if r.get("won") or r.get("tie") else 1
        a["top5"] += 1 if r.get("top5") else 0
        a["pf"] += float(r.get("points") or 0)
        a["pa"] += float(r.get("opponent_points") or 0)
        a["sp"] += int(r.get("standing_points") or 0)
    ordered = sorted(agg.items(), key=lambda x: (-x[1]["sp"], -x[1]["pf"], -x[1]["w"], -x[1]["top5"]))
    return [{"Team": name, "Wins": int(a["w"]), "Losses": int(a["l"]), "Ties": int(a["t"]), "Top 5": int(a["top5"]),
             "PF": round(a["pf"], 1), "PA": round(a["pa"], 1), "Standing Points": int(a["sp"]),
             "PF Per Game": round(a["pf"] / a["g"], 1) if a["g"] else 0.0, "Games": int(a["g"]), "rank": i + 1}
            for i, (name, a) in enumerate(ordered)]


# ---- one week's scoreboard ----------------------------------------------------------------------------------------------

def _line_text(parts: list[Mapping[str, Any]] | None) -> str:
    return ", ".join(str(p.get("text") or "") for p in parts or [] if p.get("text"))


def _game_text(game: Mapping[str, Any] | None, team: Any = None) -> str:
    """'Q3 7:12, KC 17-14 LV' / 'final, KC 27-20 LV' / '' (not started)."""
    if not game or game.get("state") == "pre":
        return ""
    head = "final" if game.get("state") == "post" else (game.get("detail") or f"Q{game.get('quarter')} {game.get('clock')}")
    return f"{head}, {team or game.get('team') or ''} {game.get('score')}-{game.get('opp_score')} {game.get('opp')}".replace(",  ", ", ")


def _remaining_sd(players: list[Mapping[str, Any]]) -> float:
    """How much a side's projected final can still move (nfl_live.win_chance's per-player spread)."""
    var = 0.0
    for p in players:
        if p.get("status") in ("waiting", "playing") and p.get("proj") is not None:
            base = p.get("live_proj") if p.get("live_proj") is not None else p["proj"]
            left = max(0.0, float(base) - (float(p.get("points") or 0) if p.get("status") == "playing" else 0.0))
            var += (2.0 * math.sqrt(left) + 0.4) ** 2
    return math.sqrt(var)


def _live_sides(client: Any, season: int, sleeper_id: str, week: int) -> dict[int, dict[str, Any]]:
    """roster id -> starters with live points, status, projection and stat line (api.box_score, shared with the app's
    game cards), plus the side's projected final."""
    from api import box_score, cache
    sides = cache.cached(("gm_week_sides", sleeper_id, int(season), int(week)), LIVE_TTL,
                         lambda: box_score.week_sides(client, {"season": int(season), "sleeper_id": sleeper_id}, int(week)))
    return {int(s["roster_id"]): s for s in sides if s.get("roster_id") is not None}


def _final_sides(client: Any, season: int, sleeper_id: str, week: int, rows: list[Mapping[str, Any]], current: int) -> dict[int, dict[str, Any]]:
    """A finished week: each starter's points (ours) and stat line from our official / watcher lines."""
    from api import nfl_live, own_league, teams
    try:
        lines = own_league.week_lines(client, int(season), int(week), int(current))
    except Exception:
        lines = {}
    out: dict[int, dict[str, Any]] = {}
    ids = [str(p) for r in rows for p in r.get("starters") or [] if p and str(p) != "0"]
    info = teams.player_info(client, ids)
    for r in rows:
        if r.get("roster_id") is None:
            continue
        pts = r.get("players_points") or {}
        players = []
        for pid in [str(p) for p in r.get("starters") or [] if p and str(p) != "0"]:
            i = info.get(pid) or {}
            pos = str(i.get("position") or "")
            players.append({"player_id": pid, "points": float(pts.get(pid) or 0), "status": "final", "pos": pos, "team": i.get("team"),
                            "proj": None, "live_proj": None, "short_line": nfl_live.short_line((lines.get(pid) or {}).get("stats"), pos)})
        out[int(r["roster_id"])] = {"roster_id": int(r["roster_id"]), "players": players, "projected": None}
    return out


def scoreboard(client: Any, league_id: str, sleeper_id: str | None, season: int, week: int) -> dict[str, Any] | None:
    """One week's league scoreboard (our scores) and NFL games. None without a Sleeper-linked season."""
    if not sleeper_id or not week:
        return None
    from api import cache, nfl_live, sleeper, teams

    def load() -> dict[str, Any]:
        state = week_state(client, season) or {}
        final = int(week) <= int(state.get("last_final") or 0)
        current = int(state.get("current") or week)
        sync(client, sleeper_id)
        rows = sleeper.get(f"league/{sleeper_id}/matchups/{int(week)}", ttl=LIVE_TTL) or []
        names = owners_by_roster(client, league_id)
        if final:
            sides = _final_sides(client, season, sleeper_id, week, rows, current)
        else:
            try:
                sides = _live_sides(client, season, sleeper_id, week)
            except Exception as exc:
                print(f"GM_WEEK_SIDES_ERROR {type(exc).__name__}", flush=True)
                sides = {}
        info = teams.player_info(client, [p["player_id"] for s in sides.values() for p in s["players"]])
        by_mid: dict[Any, list[Mapping[str, Any]]] = {}
        for r in rows:
            if r.get("matchup_id") is not None and r.get("roster_id") is not None:
                by_mid.setdefault(r["matchup_id"], []).append(r)
        games = []
        for mid, pair in sorted(by_mid.items(), key=lambda x: x[0]):
            if len(pair) != 2:
                continue
            out_sides = []
            for r in pair:
                rid = int(r["roster_id"])
                side = sides.get(rid) or {"players": [], "projected": None}
                score = float(r.get("points") or 0)
                players = []
                for p in side["players"]:
                    players.append({"name": str((info.get(p["player_id"]) or {}).get("full_name") or p["player_id"]),
                                    "pos": p.get("pos"), "team": p.get("team"), "points": round(float(p.get("points") or 0), 2),
                                    "status": STATUS_WORD.get(str(p.get("status")), p.get("status")),
                                    "projected_final": p.get("live_proj"), "pregame_proj": p.get("proj"),
                                    "line": _line_text(p.get("short_line")), "game": _game_text(p.get("game"), p.get("team")),
                                    **({"injury": p["injury"]} if p.get("injury") else {})})
                statuses = [p.get("status") for p in side["players"]]
                out_sides.append({"roster_id": rid, "owner": _name(names, rid), "score": round(score, 2),
                                  "projected": None if final else side.get("projected"),
                                  "playing": statuses.count("playing"), "to_play": statuses.count("waiting"),
                                  "done": statuses.count("final"), "sd": round(_remaining_sd(side["players"]), 1),
                                  "starters": players, "_raw": side})
            chance = None if final else nfl_live.win_chance([{**s["_raw"], "score": s["score"]} for s in out_sides], False)
            for s, c in zip(out_sides, chance or [None, None]):
                s["win_chance"] = c
            if final:
                a, b = out_sides
                for s, o in ((a, b), (b, a)):
                    s["result"] = "won" if s["score"] > o["score"] else "lost" if s["score"] < o["score"] else "tied"
            for s in out_sides:
                s.pop("_raw", None)
            games.append({"matchup_id": mid, "sides": out_sides})
        nfl = nfl_games(client, season, week, final)
        started = any(s["playing"] or s["done"] for g in games for s in g["sides"]) or any(g["state"] != "pre" for g in nfl)
        return {"week": int(week), "final": final, "started": started, "current_week": current,
                "last_final_week": int(state.get("last_final") or 0), "games": games, "nfl": nfl,
                "as_of": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    try:
        return cache.cached(("gm_scoreboard", league_id, sleeper_id, int(season), int(week)), LIVE_TTL, load)
    except Exception as exc:
        print(f"GM_SCOREBOARD_ERROR {type(exc).__name__}", flush=True)
        return None


def nfl_games(client: Any, season: int, week: int, final: bool) -> list[dict[str, Any]]:
    """The week's NFL games: state (pre/in/post), score and clock from the ESPN scoreboard, our nflverse schedule
    (nfl_games) for anything ESPN didn't answer."""
    from api import nfl_live
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    board = nfl_live.week_games(int(season), int(week), final)
    for team, g in board.items():
        if team in seen or not g.get("home"):
            continue
        seen.update({team, str(g.get("opp"))})
        out.append({"home": team, "away": g.get("opp"), "home_score": g.get("score"), "away_score": g.get("opp_score"),
                    "state": g.get("state"), "detail": g.get("detail") or ""})
    if out:
        return out
    try:
        rows = (client.table("nfl_games").select("home_team,away_team,home_score,away_score,gameday,gametime")
                .eq("season", int(season)).eq("week", int(week)).execute().data or [])
    except Exception:
        rows = []
    for r in rows:
        done = r.get("home_score") is not None and r.get("away_score") is not None
        out.append({"home": r.get("home_team"), "away": r.get("away_team"), "home_score": r.get("home_score"), "away_score": r.get("away_score"),
                    "state": "post" if done else "pre", "detail": "final" if done else f"{r.get('gameday') or ''} {r.get('gametime') or ''}".strip()})
    return out


def odds_live(board: Mapping[str, Any] | None) -> dict[str, tuple[float, float, float]]:
    """owner -> (projected final, sd still to come, share still to play) for the playoff odds, once this week's games
    have started. Empty before kickoff (the odds then use each team's usual expected points) and for a final week."""
    if not board or board.get("final") or not board.get("started"):
        return {}
    out = {}
    for g in board.get("games") or []:
        for s in g["sides"]:
            if s.get("projected") is None:
                continue
            proj = float(s["projected"])
            left = sum(float(p.get("projected_final") or 0) - (float(p.get("points") or 0) if p.get("status") == "playing" else 0.0)
                       for p in s["starters"] if p.get("status") in ("to play", "playing"))
            out[s["owner"]] = (proj, max(float(s.get("sd") or 0.0), 0.1), max(0.0, min(1.0, left / proj)) if proj > 0 else 1.0)
    return out


# ---- what the GM reads ----------------------------------------------------------------------------------------------------

def _pct(v: Any) -> str:
    return f", {v}% to win" if v is not None else ""


def _side_text(s: Mapping[str, Any], final: bool) -> str:
    if final:
        return f"{s['owner']} {s['score']:.2f}"
    left = []
    if s.get("playing"):
        left.append(f"{s['playing']} playing")
    if s.get("to_play"):
        left.append(f"{s['to_play']} to play")
    proj = f"proj {s['projected']:.1f}" if s.get("projected") is not None else ""
    bits = ", ".join(b for b in [proj, *left] if b) or "all done"
    return f"{s['owner']} {s['score']:.2f} ({bits}{_pct(s.get('win_chance'))})"


def _nfl_text(games: list[Mapping[str, Any]]) -> str:
    done = [g for g in games if g.get("state") == "post"]
    live = [g for g in games if g.get("state") == "in"]
    parts = [f"{g['away']} {g['away_score']} @ {g['home']} {g['home_score']} ({g.get('detail') or 'live'})" for g in live]
    parts += [f"{g['away']} {g['away_score']} @ {g['home']} {g['home_score']} (final)" for g in done]
    waiting = len(games) - len(done) - len(live)
    return "; ".join(parts) + (f"; {waiting} still to kick off" if waiting and parts else "")


def _top5_text(board: Mapping[str, Any]) -> str:
    sides = [s for g in board.get("games") or [] for s in g["sides"]]
    key = (lambda s: s["score"]) if board.get("final") else (lambda s: s.get("projected") if s.get("projected") is not None else s["score"])
    top = sorted(sides, key=key, reverse=True)[:5]
    return ", ".join(f"{s['owner']} {key(s):.1f}" for s in top)


def context_block(client: Any, league_id: str, sleeper_id: str | None, season: int, week: int | None,
                  standings: list[Mapping[str, Any]] | None = None, owner: str | None = None, now: datetime | None = None) -> str:
    """The "League scoreboard" block added to every GM question: this week's matchups live (score, projected final,
    who is still to play, win chance), last week's final results and top 5, the standings as of the last finished
    week, and NFL game scores. Our own data only; "" when nothing can be read."""
    try:
        state = week_state(client, season)
        current = int((state or {}).get("current") or week or 0)
        last_final = int((state or {}).get("last_final") or 0)
        if not sleeper_id or not current:
            return ""
        lines = ["## League scoreboard (live, from the app's own scoring; this supersedes any older score, record or odds you saw)"]
        now_board = scoreboard(client, league_id, sleeper_id, season, current) if current != last_final else None
        last_board = scoreboard(client, league_id, sleeper_id, season, last_final) if last_final else None
        if last_board and last_board.get("games"):
            lines.append(f"- Week {last_final} is FINAL (every game over); it already counts in the standings below. Results: "
                         + "; ".join(_result_text(g) for g in last_board["games"]) + f". Top 5 scores: {_top5_text(last_board)}.")
        if now_board and now_board.get("games"):
            if now_board.get("started"):
                nfl = now_board.get("nfl") or []
                done = sum(1 for g in nfl if g.get("state") == "post")
                live = sum(1 for g in nfl if g.get("state") == "in")
                lines.append(f"- Week {current} is IN PROGRESS ({done} of {len(nfl)} NFL games final, {live} live). Live scores are real points so far "
                             "(not final): each side shows its projected final (banked points + what its starters still project), starters still "
                             "playing / to play, and win chance.")
            else:
                lines.append(f"- Week {current} hasn't kicked off yet: scores are 0, so read the projected finals and win chances.")
            lines.append(f"- Week {current} matchups: " + "; ".join(" vs ".join(_side_text(s, False) for s in g["sides"]) for g in now_board["games"]) + ".")
            if now_board.get("started"):
                lines.append(f"- Week {current} top-5 race (projected finals): {_top5_text(now_board)}.")
        if standings:
            through = f"through week {last_final}" if last_final else "so far"
            lines.append(f"- Standings {through} (our rules: 2 per win, 1 per top-5 week, then points for): "
                         + "; ".join(f"{r.get('rank')}. {r.get('Team')} {int(r.get('Wins', 0))}-{int(r.get('Losses', 0))}"
                                     + (f"-{int(r['Ties'])}" if r.get("Ties") else "")
                                     + f" {int(r.get('Standing Points', 0))} pts, PF {float(r.get('PF') or 0):.1f}" for r in standings) + ".")
        board = now_board if now_board and now_board.get("started") else last_board
        if board and board.get("nfl"):
            text = _nfl_text(board["nfl"])
            if text:
                lines.append(f"- NFL week {board['week']} scores: {text}.")
        lines.append("- Every starter's live points, stat line and game clock for any team or week: get_week_scoreboard (owner=..., week=...). "
                     "Playoff odds (get_playoff_odds) already count finished weeks and this week's live scores.")
        return "\n".join(lines) if len(lines) > 2 else ""
    except Exception as exc:
        print(f"GM_SCOREBOARD_CONTEXT_ERROR {type(exc).__name__}", flush=True)
        return ""


def _result_text(g: Mapping[str, Any]) -> str:
    a, b = g["sides"]
    if a["score"] == b["score"]:
        return f"{a['owner']} {a['score']:.2f} tied {b['owner']} {b['score']:.2f}"
    w, l = (a, b) if a["score"] > b["score"] else (b, a)
    return f"{w['owner']} {w['score']:.2f} beat {l['owner']} {l['score']:.2f}"


def scoreboard_tool(client: Any, league_id: str, sleeper_id: str | None, season: int, current_week: Callable[[], int]) -> Any:
    """get_week_scoreboard: any week's matchups (live or final, our scoring), every starter's points and stat line for
    one owner's game (or all games), and the NFL scores."""
    from league_ai.tools import ToolSpec

    def run(week: int | None = None, owner: str | None = None) -> dict[str, Any]:
        state = week_state(client, season) or {}
        wk = int(week or state.get("current") or current_week() or 0)
        board = scoreboard(client, league_id, sleeper_id, season, wk)
        if not board or not board.get("games"):
            return {"error": f"no matchups found for week {wk}"}
        games = board["games"]
        if owner:
            want = owner.strip().casefold()
            hit = [g for g in games if any(want in s["owner"].casefold() for s in g["sides"])]
            games = hit or games
        detail = len(games) <= 2
        return {
            "week": board["week"], "status": "final" if board["final"] else ("in progress" if board["started"] else "not started"),
            "standings_count_through_week": board["last_final_week"], "as_of_utc": board["as_of"],
            "games": [{"sides": [{k: v for k, v in s.items() if k != "starters" or detail} for s in g["sides"]]} for g in games],
            "nfl_games": board["nfl"],
            "how_to_use": "Scores are this league's own scoring. For a week in progress, score = points so far, projected = banked points plus "
                          "what each starter still projects (live-adjusted for players in their game), win_chance in %. status per starter: done, "
                          "playing, to play, bye. A week counts in the standings the moment its last NFL game ends. Pass owner to see one game's "
                          "starters (omit for every game's totals).",
        }
    return ToolSpec(
        "get_week_scoreboard",
        "The league's scoreboard for a week, live while games are on: every matchup's score, projected final, starters still to play and "
        "win chance, and for one owner's game every starter's points, stat line (yards, catches, TDs) and NFL game clock; plus the NFL "
        "scores. Use for 'how's my matchup', 'who's winning', 'how did X do this week', 'what did my starters score' and for any past week "
        "(week=N). Defaults to the week being played now.",
        {"type": "object", "properties": {
            "week": {"type": "integer", "description": "NFL week; omit for this week"},
            "owner": {"type": "string", "description": "Owner name (or part of it) to see that game's starters; omit for all games."},
        }},
        run,
    )
