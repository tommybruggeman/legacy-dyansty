"""The weeks the app runs itself: matchups scored from app lineups, and the playoff bracket from our own standings.

Once the league switch is on (league_app_transactions.enabled), every week from `own_from_week` (default: the first
playoff week) is the app's. For those weeks this module builds rows in the same shape as Sleeper's
league/{id}/matchups/{week} and league/{id}/winners_bracket and hands them to api.sleeper as overrides, so every page
that reads matchups (Matchups, box scores, Home, Shotgun, standings) shows the app's numbers without its own code path.

- Lineups: league_lineups (the week's saved row, else the latest earlier one, else Sleeper's lineup that week).
- Points: our scoring engine (scoring/engine.py) with the league's saved rules, over our own stat lines: the official
  copy for finished weeks (nflverse, scripts/final_scores.py) and the live watcher's for the week being played
  (ESPN's free feed). Sleeper's public weekly lines are only the fallback.
- Pairings: regular-season weeks keep Sleeper's schedule; playoff weeks come from our bracket.
- Bracket: seeds are our standings (2 per win, 1 per top-5 week, points-for tiebreaker) through the last regular week.
  Higher score wins; a tie goes to the higher seed.
"""
from __future__ import annotations

from typing import Any, Callable, Iterable, Mapping

from api import lineups, live_stats
from scoring import engine
from scoring.shadow import stat_lines

# Sleeper bracket layouts: (round, match, top slot, bottom slot, placement). A slot is a seed number, or ("w", m) /
# ("l", m) for the winner or loser of match m. Placement 1 is the final, 3 the third-place game.
LAYOUTS: dict[int, list[tuple[int, int, Any, Any, int | None]]] = {
    4: [(1, 1, 1, 4, None), (1, 2, 2, 3, None), (2, 3, ("w", 1), ("w", 2), 1), (2, 4, ("l", 1), ("l", 2), 3)],
    6: [(1, 1, 3, 6, None), (1, 2, 4, 5, None), (2, 3, 1, ("w", 2), None), (2, 4, 2, ("w", 1), None),
        (3, 5, ("w", 3), ("w", 4), 1), (3, 6, ("l", 3), ("l", 4), 3)],
    8: [(1, 1, 1, 8, None), (1, 2, 4, 5, None), (1, 3, 3, 6, None), (1, 4, 2, 7, None),
        (2, 5, ("w", 1), ("w", 2), None), (2, 6, ("w", 3), ("w", 4), None),
        (3, 7, ("w", 5), ("w", 6), 1), (3, 8, ("l", 5), ("l", 6), 3)],
}

# Loser bracket layouts, by how many teams miss the playoffs; slots are seeds within the loser bracket (1 = the best
# team that missed). One week per round. Winners move on and losers drop into placement games, so every team plays
# for a finishing spot; a game's place is counted inside the loser bracket (1 = best finish after the playoff teams).
LOSER_LAYOUTS: dict[int, list[tuple[int, int, Any, Any, int | None]]] = {
    2: [(1, 1, 1, 2, 1)],
    4: [(1, 1, 1, 4, None), (1, 2, 2, 3, None), (2, 3, ("w", 1), ("w", 2), 1), (2, 4, ("l", 1), ("l", 2), 3)],
    # Legacy (teams 5-10): week 1 7v10 and 8v9 with 5 and 6 on a bye; week 2 5 v the 8/9 winner and 6 v the 7/10
    # winner, while the two week-1 losers start ONE two-week 9th place game (weeks 2-3, see LOSER_SPANS: Tommy,
    # 2026-11-22, so nobody plays a dead game or a rematch); week 3 the 5th and 7th place games.
    6: [(1, 1, 3, 6, None), (1, 2, 4, 5, None),
        (2, 3, 1, ("w", 2), None), (2, 4, 2, ("w", 1), None), (2, 5, ("l", 1), ("l", 2), 5),
        (3, 6, ("w", 3), ("w", 4), 1), (3, 7, ("l", 3), ("l", 4), 3)],
    8: [(1, 1, 1, 8, None), (1, 2, 4, 5, None), (1, 3, 3, 6, None), (1, 4, 2, 7, None),
        (2, 5, ("w", 1), ("w", 2), None), (2, 6, ("w", 3), ("w", 4), None), (2, 7, ("l", 1), ("l", 2), None), (2, 8, ("l", 3), ("l", 4), None),
        (3, 9, ("w", 5), ("w", 6), 1), (3, 10, ("l", 5), ("l", 6), 3), (3, 11, ("w", 7), ("w", 8), 5), (3, 12, ("l", 7), ("l", 8), 7)],
}

# Loser-bracket games that last more than one round: {teams: {match: rounds}}. Its score is the total over its weeks.
LOSER_SPANS: dict[int, dict[int, int]] = {6: {5: 2}}

# App matchup ids for loser-bracket games sit above the winners bracket's, so the two never share one.
LOSER_MATCHUP_OFFSET = 100


def loser_layout(count: int) -> list[tuple[int, int, Any, Any, int | None]]:
    return list(LOSER_LAYOUTS.get(count, []))


def loser_spans(count: int) -> dict[int, int]:
    return dict(LOSER_SPANS.get(count, {}))


def game_weeks(weeks: Mapping[int, list[int]], rnd: int, span: int = 1) -> list[int]:
    """The weeks one game is played: its round's weeks, plus the next rounds' for a game that spans several."""
    return [w for r in range(rnd, rnd + span) for w in weeks.get(r, [])]


def loser_weeks(start: int, count: int) -> dict[int, list[int]]:
    """Loser bracket round -> its week: one week per round from the first playoff week."""
    layout = loser_layout(count)
    rounds = max((g[0] for g in layout), default=0)
    return {r: [start + r - 1] for r in range(1, rounds + 1)}


def round_weeks(start: int, rounds: int, round_type: int) -> dict[int, list[int]]:
    """Round -> its weeks. Sleeper's playoff_round_type: 0 one week each, 1 a two-week final, 2 two weeks each."""
    out, week = {}, start
    for r in range(1, rounds + 1):
        span = 2 if round_type == 2 or (round_type == 1 and r == rounds) else 1
        out[r] = list(range(week, week + span))
        week += span
    return out


def build_bracket(seeds: list[int], points: Mapping[tuple[int, int], float], done: Callable[[int], bool],
                  weeks: Mapping[int, list[int]], layout: list[tuple[int, int, Any, Any, int | None]] | None = None,
                  auto_loss: Iterable[tuple[int, int]] = (), spans: Mapping[int, int] | None = None,
                  ) -> list[dict[str, Any]]:
    """Sleeper-shaped bracket (winners by default). seeds: roster ids, best first. points: (week, roster_id) -> score.
    done(round) says whether that round's weeks are final, so a winner can be named. auto_loss: (week, roster_id)
    pairs for teams that started a Sunday over the cap; such a team loses that round unless both teams did.
    spans: match -> rounds it lasts (default 1); such a game is scored over all its weeks and decided after its last
    round. Each game carries its weeks ("weeks") and its last round ("last_r")."""
    forfeit = set(auto_loss)
    layout = layout if layout is not None else (LAYOUTS.get(len(seeds)) or LAYOUTS[4])
    seed_of = {rid: i + 1 for i, rid in enumerate(seeds)}
    games: dict[int, dict[str, Any]] = {}

    def team(slot: Any) -> int | None:
        if isinstance(slot, int):
            return seeds[slot - 1] if slot <= len(seeds) else None
        kind, m = slot
        return games.get(m, {}).get(kind)

    for rnd, m, top, bottom, place in layout:
        t1, t2 = team(top), team(bottom)
        game: dict[str, Any] = {"r": rnd, "m": m, "t1": t1, "t2": t2, "w": None, "l": None}
        if place:
            game["p"] = place
        if isinstance(top, tuple):
            game["t1_from"] = {top[0]: top[1]}
        if isinstance(bottom, tuple):
            game["t2_from"] = {bottom[0]: bottom[1]}
        if rnd not in weeks:
            continue
        span = int((spans or {}).get(m, 1))
        last_r = min(rnd + span - 1, max(weeks))
        gw = game_weeks(weeks, rnd, span)
        game["weeks"], game["last_r"] = gw, last_r
        if t1 and t2 and done(last_r):
            s1 = sum(points.get((w, t1), 0.0) for w in gw)
            s2 = sum(points.get((w, t2), 0.0) for w in gw)
            f1 = any((w, t1) in forfeit for w in gw)
            f2 = any((w, t2) in forfeit for w in gw)
            if f1 != f2:
                win = t2 if f1 else t1
            else:
                win = t1 if s1 > s2 or (s1 == s2 and seed_of[t1] < seed_of[t2]) else t2
            game["w"], game["l"] = win, t2 if win == t1 else t1
        games[m] = game
    return list(games.values())


def week_pairs(bracket: Iterable[Mapping[str, Any]], week: int, weeks: Mapping[int, list[int]]) -> dict[int, int]:
    """roster_id -> matchup id for one playoff week (teams not playing that week are left out)."""
    out: dict[int, int] = {}
    for g in bracket:
        if week in (g.get("weeks") or weeks.get(int(g["r"]), [])):
            for rid in (g.get("t1"), g.get("t2")):
                if rid:
                    out[int(rid)] = int(g["m"])
    return out


def team_row(roster: Mapping[str, Any], slots: list[str], saved: list[Mapping[str, Any]], sleeper_row: Mapping[str, Any] | None,
             lines: Mapping[str, Mapping[str, Any]], scoring: Mapping[str, Any], matchup_id: int | None,
             past: bool = False) -> dict[str, Any]:
    """One team's Sleeper-shaped matchup row for an app week. past=True for a finished week: its lineup stands as it
    was played, even for a player dropped or moved to taxi/IR since, so later roster moves never change its score."""
    players = [str(p) for p in roster.get("players") or []]
    benched = {str(p) for p in (roster.get("taxi") or []) + (roster.get("reserve") or [])}
    eligible = {p for p in players if p not in benched}
    sleeper_starters = [str(p) for p in (sleeper_row or {}).get("starters") or []]
    if past:
        eligible |= {str(x.get("player_id")) for r in saved[:1] for x in r.get("slots") or [] if x.get("player_id")}
        eligible |= {p for p in sleeper_starters if p not in ("", "0")}
    ids = lineups.effective(slots, list(saved), sleeper_starters, eligible)
    starters = [pid or "0" for pid in ids]
    starters_points = [engine.lineup_points([pid], lines, scoring) for pid in starters]
    players_points = {p: engine.lineup_points([p], lines, scoring) for p in players}
    return {
        "roster_id": roster.get("roster_id"), "matchup_id": matchup_id, "starters": starters, "players": players,
        "points": round(sum(starters_points), 2), "starters_points": starters_points, "players_points": players_points,
        "custom_points": None, "source": "app",
    }


def build(*, season: int, own_from: int, current_week: int, league: Mapping[str, Any], rosters: list[Mapping[str, Any]],
          team_of_roster: Mapping[int, str], saved: list[Mapping[str, Any]], scoring: Mapping[str, Any], slots: list[str],
          sleeper_rows: Callable[[int], list[Mapping[str, Any]]], lines_for: Callable[[int], Mapping[str, Mapping[str, Any]]],
          standings_for: Callable[[dict[int, list[dict[str, Any]]]], list[int]],
          auto_loss: Iterable[tuple[int, int]] = ()) -> dict[str, Any]:
    """Every app-owned week up to the current one: {"weeks": {week: rows}, "bracket": [...] or None}.

    standings_for(own_rows_so_far) returns roster ids in standings order through the last regular week.
    """
    settings = league.get("settings") or {}
    playoff_start = int(settings.get("playoff_week_start") or 15)
    playoff_teams = int(settings.get("playoff_teams") or 4)
    playoff_teams = playoff_teams if playoff_teams in LAYOUTS else 4
    rounds = max(r for r, *_ in LAYOUTS[playoff_teams])
    weeks_by_round = round_weeks(playoff_start, rounds, int(settings.get("playoff_round_type") or 0))
    last_week = max(w for ws in weeks_by_round.values() for w in ws)
    if settings.get("loser_bracket", True):
        last_week = max([last_week, *(w for ws in loser_weeks(playoff_start, len(rosters) - playoff_teams).values() for w in ws)])

    saved_by_team: dict[str, list[Mapping[str, Any]]] = {}
    for row in sorted(saved, key=lambda r: -int(r.get("week") or 0)):
        saved_by_team.setdefault(str(row.get("league_team_id")), []).append(row)

    out: dict[int, list[dict[str, Any]]] = {}
    seeds: list[int] | None = None
    losers: list[int] = []
    points: dict[tuple[int, int], float] = {}

    def resolved(before: int) -> list[dict[str, Any]]:  # rounds that ended before `before` name their winners
        return build_bracket(seeds or [], points, lambda r: max(weeks_by_round[r]) < before, weeks_by_round, auto_loss=auto_loss)

    def losers_resolved(before: int) -> list[dict[str, Any]]:
        layout = loser_layout(len(losers)) if settings.get("loser_bracket", True) else []
        if not layout:
            return []
        lweeks = loser_weeks(playoff_start, len(losers))
        return build_bracket(losers, points, lambda r: max(lweeks[r]) < before, lweeks, layout, auto_loss=auto_loss,
                             spans=loser_spans(len(losers)))

    def seed_all(own: dict[int, list[dict[str, Any]]]) -> list[int]:
        nonlocal losers
        order = standings_for(own)
        losers = order[playoff_teams:]
        return order[:playoff_teams]

    for week in range(own_from, min(current_week, last_week) + 1):
        lines, raw = lines_for(week), {int(r["roster_id"]): r for r in sleeper_rows(week) if r.get("roster_id") is not None}
        if week >= playoff_start:
            if seeds is None:
                seeds = seed_all(out)
            pairs: dict[int, Any] = week_pairs(resolved(week), week, weeks_by_round)
            pairs.update({rid: LOSER_MATCHUP_OFFSET + m for rid, m in week_pairs(losers_resolved(week), week, loser_weeks(playoff_start, len(losers))).items()})
        else:
            pairs = {rid: r.get("matchup_id") for rid, r in raw.items()}
        rows = []
        for roster in rosters:
            rid = int(roster["roster_id"])
            team_saved = [r for r in saved_by_team.get(team_of_roster.get(rid, ""), []) if int(r.get("week") or 0) <= week]
            rows.append(team_row(roster, slots, team_saved, raw.get(rid), lines, scoring, pairs.get(rid), past=week < current_week))
            points[(week, rid)] = rows[-1]["points"]
        out[week] = rows
    if seeds is None and current_week >= playoff_start and own_from <= playoff_start:
        seeds = seed_all(out)
    bracket = resolved(current_week) if seeds else None
    loser_bracket = losers_resolved(current_week) if seeds else None
    return {"weeks": out, "bracket": bracket, "losers_bracket": loser_bracket, "playoff_start": playoff_start,
            "weeks_by_round": weeks_by_round}


def _all(query: Any, size: int = 1000) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    while True:
        rows = query.range(len(out), len(out) + size - 1).execute().data or []
        out.extend(rows)
        if len(rows) < size:
            return out


def service_team_state(client: Any, league_id: str, season: int) -> dict[str, Any]:
    """The roster part of the canonical team state, read straight from the tables for background jobs.
    read_canonical_team_state_authenticated needs a signed-in league member, so the service-role key (GitHub Actions:
    league-history-sync) can't call it. Same rules as the SQL: live contracts with an active or scheduled season,
    taxi = locked rookie taxi assignment for the season, IR = this season's ir_adjustment."""
    live = {"active", "scheduled"}
    agreements = _all(client.table("contract_agreements").select("id,league_team_id,player_id,sleeper_player_id,status,superseded_by_contract_id")
                      .eq("league_id", league_id).in_("status", sorted(live)).is_("superseded_by_contract_id", "null"))
    agreements = [a for a in agreements if a.get("status") in live and not a.get("superseded_by_contract_id")]
    ids = [str(a["id"]) for a in agreements]
    on_books: set[str] = set()
    for i in range(0, len(ids), 200):
        for r in (client.table("contract_seasons").select("contract_id,season,obligation_status").in_("contract_id", ids[i:i + 200])
                  .eq("season", season).execute().data or []):
            if int(r.get("season") or 0) == int(season) and r.get("obligation_status") in live:
                on_books.add(str(r.get("contract_id")))
    seasons = {str(r["id"]) for r in (client.table("league_seasons").select("id,season").eq("league_id", league_id).eq("season", season)
                                      .execute().data or []) if int(r.get("season") or 0) == int(season)}
    taxi = {(str(r.get("league_team_id")), str(r.get("player_id")))
            for r in (client.table("rookie_taxi_assignments").select("league_team_id,player_id,league_season_id,locked,unlocked_at")
                      .eq("league_id", league_id).execute().data or [])
            if str(r.get("league_season_id")) in seasons and r.get("locked") and not r.get("unlocked_at")}
    ir = [{"sleeper_player_id": r.get("sleeper_player_id"), "adjustment_type": "ir_adjustment"}
          for r in (client.table("cap_adjustments").select("sleeper_player_id,adjustment_type,season").eq("league_id", league_id)
                    .eq("season", season).eq("adjustment_type", "ir_adjustment").execute().data or [])
          if r.get("adjustment_type") == "ir_adjustment" and int(r.get("season") or 0) == int(season)]
    roster = [{"contract_agreement_id": str(a["id"]), "league_team_id": str(a.get("league_team_id")), "player_id": a.get("player_id"),
               "sleeper_player_id": a.get("sleeper_player_id"),
               "roster_designation": "taxi" if (str(a.get("league_team_id")), str(a.get("sleeper_player_id"))) in taxi else None}
              for a in agreements if str(a["id"]) in on_books]
    return {"roster": roster, "cap_adjustments": ir}


def app_rosters(client: Any, league_id: str, season: int, roster_of_team: Mapping[str, int], service: bool = False) -> list[dict[str, Any]]:
    """Each team's roster as the app holds it (live contracts), shaped like Sleeper's rosters: players, taxi, reserve.
    service=True: a background job with the service-role key, which reads the tables instead of the members-only RPC."""
    from api import teams as teams_mod
    state = service_team_state(client, league_id, season) if service else teams_mod.load_team_state(client, league_id, season)
    out = {rid: {"roster_id": rid, "players": [], "taxi": [], "reserve": []} for rid in roster_of_team.values()}
    ir = {str(r.get("sleeper_player_id")) for r in state.get("cap_adjustments", []) if r.get("adjustment_type") == "ir_adjustment"}
    for r in state.get("roster", []):
        rid, pid = roster_of_team.get(str(r.get("league_team_id"))), str(r.get("sleeper_player_id") or "")
        if rid is None or not pid or not r.get("contract_agreement_id"):
            continue
        out[rid]["players"].append(pid)
        if teams_mod.roster_designation(r) == "taxi":
            out[rid]["taxi"].append(pid)
        elif teams_mod.roster_designation(r) == "ir" or pid in ir:
            out[rid]["reserve"].append(pid)
    return list(out.values())


def merge_rosters(sleeper_rows: list[Mapping[str, Any]], app: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Sleeper's roster rows with players, taxi and reserve swapped for the app's; a starter no longer held becomes an empty slot ("0")."""
    mine = {int(r["roster_id"]): r for r in app}
    out = []
    for row in sleeper_rows:
        try:
            ours = mine.pop(int(row.get("roster_id")))
        except (TypeError, ValueError, KeyError):
            out.append(dict(row))
            continue
        held = set(ours["players"])
        out.append({**row, "players": list(ours["players"]), "taxi": list(ours["taxi"]), "reserve": list(ours["reserve"]),
                    "starters": [p if p in held else "0" for p in row.get("starters") or []]})
    out += [dict(r) for r in mine.values()]
    return out


def week_lines(client: Any, season: int, week: int, current: int) -> Mapping[str, Mapping[str, Any]]:
    """The stat lines an app week is scored from: our official copy for finished weeks (nflverse, saved daily and
    locked), our live watcher's lines for the week being played, and Sleeper's public lines only as a fallback."""
    from api import league, sleeper
    official = live_stats.final_lines(client, season, week)  # saved the morning after a week's last game
    if official:
        return official
    fallback = stat_lines(season, week, get_json=lambda url: sleeper.get_url(url, ttl=league.LIVE_TTL if week == current else 3600))
    # The week being played takes the watcher's lines while it's saving; a week that already ended keeps the watcher's
    # final box scores (ESPN) until the official copy lands the next morning, so Sleeper's stats stay only a backup.
    ours = live_stats.fresh_lines(client, season, week) if week == current else live_stats.lines(client, season, week)
    return {**fallback, **ours}


def own_scores(season: int, current: int, scoring: Mapping[str, Any], *,
               rows_for: Callable[[int], list[dict[str, Any]]],
               lines_for: Callable[[int], Mapping[str, Mapping[str, Any]]]) -> dict[str, Any]:
    """{"matchups/<week>": rows} for weeks 1..current, each Sleeper row rescored by our engine from our own lines.
    A week we can't score (no rows, no lines, or a read error) is left out, so it falls back to Sleeper's rows."""
    out: dict[str, Any] = {}
    if not scoring:
        return out
    for week in range(1, max(1, current) + 1):
        try:
            rows, lines = rows_for(week), lines_for(week)
        except Exception:
            continue
        if rows and lines:
            out[f"matchups/{week}"] = live_stats.rescore(rows, lines, scoring)
    return out


def auto_losses(client: Any, league_id: str, season: int, roster_of_team: Mapping[str, int]) -> dict[int, set[int]]:
    """week -> roster ids that started that Sunday over the cap (cap_auto_losses, written at the first Sunday
    kickoff by scripts/push_alerts.py). Empty when the table isn't there yet."""
    try:
        rows = (client.table("cap_auto_losses").select("week,league_team_id").eq("league_id", league_id)
                .eq("season", season).execute().data or [])
    except Exception:
        return {}
    out: dict[int, set[int]] = {}
    for r in rows:
        rid = roster_of_team.get(str(r.get("league_team_id")))
        if rid is not None:
            out.setdefault(int(r["week"]), set()).add(int(rid))
    return out


def mark_auto_losses(rows: list[dict[str, Any]], roster_ids: set[int]) -> list[dict[str, Any]]:
    """A copy of one week's matchup rows with auto_loss set on the over-the-cap teams (scores untouched)."""
    return [{**r, "auto_loss": True} if r.get("roster_id") is not None and int(r["roster_id"]) in roster_ids else dict(r)
            for r in rows]


# How long one rebuild of the league's weeks is shared. Kept short because page caches stack on top of it (live points
# would otherwise lag the watcher by 30+ s); a rebuild is a few cached reads plus rescoring, so 5 s stays cheap.
SYNC_TTL = 5


def sync(client: Any, league_id: str, sleeper_id: str, season: int, service: bool = False) -> None:
    """Rebuild the app's weeks for one league and hand them to api.sleeper (shared by every owner for LIVE_TTL).
    service=True when the client is the service-role key (background jobs), not a signed-in owner."""
    from api import cache, game_week, league, sleeper  # here, not at import time: api.league reads api.sleeper too
    game_week.remember(client)  # the game week is read from our own schedule with this client

    def load() -> dict[str, Any]:
        switch = (client.table("league_app_transactions").select("enabled,own_from_week")
                  .eq("league_id", league_id).limit(1).execute().data or [{}])[0]
        from api import playoffs
        from league_ai.settings_store import load_settings
        settings = load_settings(client, league_id)
        rules = playoffs.rules_of(settings)  # our playoff format (Settings), not Sleeper's
        start = rules["playoff_week_start"]
        info = {"settings": {"playoff_week_start": start, "playoff_teams": rules["playoff_teams"],
                             "playoff_round_type": playoffs.round_type(rules),
                             "loser_bracket": rules["loser_bracket"]}}
        own_from = int(switch.get("own_from_week") or start)
        current = league.current_week()
        teams = client.table("league_teams").select("id,sleeper_roster_id").eq("league_id", league_id).execute().data or []
        roster_of_team = {str(t["id"]): int(t["sleeper_roster_id"]) for t in teams if t.get("sleeper_roster_id") is not None}
        forfeits = auto_losses(client, league_id, season, roster_of_team)

        def with_forfeits(week: int, rows: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
            rows = rows if rows is not None else (sleeper.raw(f"league/{sleeper_id}/matchups/{week}", ttl=3600) or [])
            return mark_auto_losses(rows, forfeits[week]) if week in forfeits else rows
        if not switch.get("enabled") or current < own_from:
            # Still on Sleeper for rosters and lineups, but every point is ours: each week's starters (Sleeper's rows)
            # scored by our engine from our own stat lines (week_lines: official finals, the live watcher, and
            # Sleeper's public stats only as a backup feed).
            scoring = settings.scoring_settings or ((sleeper.raw(f"league/{sleeper_id}") or {}).get("scoring_settings") or {})
            scored = own_scores(
                season, current, scoring,
                rows_for=lambda w: sleeper.raw(f"league/{sleeper_id}/matchups/{w}", ttl=league.LIVE_TTL if w == current else 3600) or [],
                lines_for=lambda w: week_lines(client, season, w, current))
            for week in forfeits:
                scored[f"matchups/{week}"] = with_forfeits(week, scored.get(f"matchups/{week}"))
            sleeper.put_many(f"league/{sleeper_id}/", scored)
            return {"weeks": []}
        for week in forfeits:  # regular-season weeks before own_from still come from Sleeper's rows
            if week < own_from:
                sleeper.put(f"league/{sleeper_id}/matchups/{week}", with_forfeits(week, None))
        saved = (client.table("league_lineups").select("league_team_id,week,slots")
                 .eq("league_id", league_id).eq("season", season).execute().data or [])

        def standings_for(own: dict[int, list[dict[str, Any]]]) -> list[int]:
            for week, rows in own.items():
                sleeper.put(f"league/{sleeper_id}/matchups/{week}", with_forfeits(week, rows))
            return [int(r["roster_id"]) for r in league.standings(sleeper_id, {}, None)["rows"]]

        rosters = app_rosters(client, league_id, season, roster_of_team, service=service)
        # Who holds whom is the app's from here on (trades, waivers, drops): every page that reads the league's rosters
        # gets the app's players, taxi and IR on top of Sleeper's row (owner and season totals).
        sleeper.put(f"league/{sleeper_id}/rosters", merge_rosters(sleeper.raw(f"league/{sleeper_id}/rosters", ttl=600) or [], rosters))
        result = build(
            season=season, own_from=own_from, current_week=current, league=info,
            rosters=rosters,
            team_of_roster={rid: tid for tid, rid in roster_of_team.items()},
            saved=saved, scoring=settings.scoring_settings or ((sleeper.raw(f"league/{sleeper_id}") or {}).get("scoring_settings") or {}), slots=lineups.starter_slots(settings.roster_positions),
            sleeper_rows=lambda w: sleeper.raw(f"league/{sleeper_id}/matchups/{w}", ttl=league.LIVE_TTL if w == current else 3600) or [],
            lines_for=lambda w: week_lines(client, season, w, current),
            standings_for=standings_for,
            auto_loss={(w, rid) for w, rids in forfeits.items() for rid in rids},
        )
        for week, rows in result["weeks"].items():
            sleeper.put(f"league/{sleeper_id}/matchups/{week}", with_forfeits(week, rows))
        if result["bracket"] is not None:
            sleeper.put(f"league/{sleeper_id}/winners_bracket", result["bracket"])
        if result.get("losers_bracket") is not None:
            sleeper.put(f"league/{sleeper_id}/losers_bracket", result["losers_bracket"])
        return {"weeks": sorted(result["weeks"])}

    cache.cached(("own_league", league_id, sleeper_id), SYNC_TTL, load)
