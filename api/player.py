"""The full player page: NFL stats next to how the player has done in this league.

NFL numbers come from the nflverse tables (nfl_player_stats, nfl_games,
nfl_injuries, nfl_practice_reports, nfl_injury_episodes). League numbers
come from Sleeper matchups (points, starts) and the contract history read.
Every piece is optional: a missing table or a failed read leaves that card
out instead of breaking the page.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable

from concurrent.futures import ThreadPoolExecutor

from api import cache, nfl_live, player_cards, projections, props, sleeper
from api.home import EASTERN
from api.teams import _f, _text
from league_ai import injury_outlook, news_timeline
from league_ai.nfl_data import (
    add_weather,
    bye_weeks_from_games,
    defense_vs_position,
    matchup_label,
    season_games,
    team_code,
    team_next_week,
    week_matchups,
)

DVP_POSITIONS = {"QB", "RB", "WR", "TE"}
# Sep 1 through Feb 14 counts as the season for "mid-season pickup".
SEASON_MONTHS = {9, 10, 11, 12, 1}

ACQUIRED = {
    "rookie_draft": "Rookie draft",
    "fa_auction": "FA auction",
    "sleeper_waiver": "Waiver pickup",
    "sleeper_free_agent": "Free agent pickup",
    "commissioner_manual_add": "Added by commissioner",
}


def _n(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _int(value: Any) -> int:
    return int(round(_n(value)))


def snap_pct(row: dict[str, Any]) -> int | None:
    pct = row.get("offense_pct")
    if pct is None:
        return None
    pct = _n(pct)
    return int(round(pct * 100 if pct <= 1 else pct))


def nfl_line(row: dict[str, Any] | None, pos: str) -> dict[str, Any] | None:
    """One game's box score, in the few numbers that matter for the position."""
    if not row:
        return None
    line = {
        "carries": _int(row.get("carries")), "rush_yds": _int(row.get("rushing_yards")), "rush_td": _int(row.get("rushing_tds")),
        "targets": _int(row.get("targets")), "rec": _int(row.get("receptions")), "rec_yds": _int(row.get("receiving_yards")),
        "rec_td": _int(row.get("receiving_tds")), "fum": _int(row.get("fumbles_lost")), "snap_pct": snap_pct(row),
    }
    if pos == "QB":
        line.update({
            "comp": _int(row.get("completions")), "att": _int(row.get("attempts")),
            "pass_yds": _int(row.get("passing_yards")), "pass_td": _int(row.get("passing_tds")), "ints": _int(row.get("interceptions")),
        })
    return line


# Sleeper weekly stat keys -> the nfl_player_stats columns the page reads.
SLEEPER_TO_NFL = {
    "pass_cmp": "completions", "pass_att": "attempts", "pass_yd": "passing_yards", "pass_td": "passing_tds", "pass_int": "interceptions",
    "rush_att": "carries", "rush_yd": "rushing_yards", "rush_td": "rushing_tds",
    "rec_tgt": "targets", "rec": "receptions", "rec_yd": "receiving_yards", "rec_td": "receiving_tds",
    "fum_lost": "fumbles_lost",
}


def sleeper_nfl_row(stats: dict[str, Any] | None, week: int, game: dict[str, Any] | None) -> dict[str, Any] | None:
    """A finished game's line from Sleeper's live weekly stats, shaped like an nfl_player_stats row.

    Used for a game the nightly nflverse load hasn't picked up yet; None when he didn't play.
    """
    if not projections.played(stats):
        return None
    row: dict[str, Any] = {dst: _n(stats.get(src)) for src, dst in SLEEPER_TO_NFL.items()}
    snaps, team_snaps = _n(stats.get("off_snp")), _n(stats.get("tm_off_snp"))
    row.update({
        "week": week, "source": "sleeper",
        "offense_pct": round(snaps / team_snaps, 3) if snaps and team_snaps else None,
        "opponent": (game or {}).get("opp"), "is_home": (game or {}).get("home"),
    })
    return row


def open_week_games(season: int, team: str, open_weeks: Iterable[int], games_for: Any = None) -> dict[int, dict[str, Any]]:
    """Week -> his team's game, for weeks Sleeper hasn't closed yet where that game has kicked off
    (ESPN scoreboard state "in" or "post"). Byes and games not started yet are left out."""
    games_for = games_for or (lambda w: nfl_live.week_games(season, w, False))
    code = team_code(team)
    out: dict[int, dict[str, Any]] = {}
    for week in open_weeks:
        game = (games_for(week) or {}).get(code) if code else None
        if game and game.get("state") in ("in", "post"):
            out[week] = game
    return out


def live_weeks(games: dict[int, dict[str, Any]]) -> set[int]:
    """Weeks whose game is still being played (left out of season averages until final)."""
    return {w for w, g in games.items() if g.get("state") == "in"}


def sleeper_rows(season: int, player_id: str, finished: dict[int, dict[str, Any]], nfl_rows: list[dict[str, Any]], lines_for: Any = None) -> list[dict[str, Any]]:
    """Stat rows for open-week games (live or final) the nightly nflverse load doesn't have yet, from Sleeper's weekly stats."""
    lines_for = lines_for or (lambda w: projections.week_lines("stats", season, w, 15 if finished.get(w, {}).get("state") == "in" else 120))
    have = {int(r["week"]) for r in nfl_rows if r.get("week") is not None}
    out = []
    for week, game in sorted(finished.items()):
        if week in have:
            continue
        row = sleeper_nfl_row(((lines_for(week) or {}).get(player_id) or {}).get("stats"), week, game)
        if row:
            out.append(row)
    return out


def _opp_label(home: bool | None, opp: str) -> str:
    return f"{'vs' if home else 'at'} {opp}" if opp else ""


def schedule_by_week(games: Iterable[dict[str, Any]], team: str) -> dict[int, dict[str, Any]]:
    """Week -> {opp, home, final score} for one NFL team."""
    team = team_code(team)
    out: dict[int, dict[str, Any]] = {}
    for g in games:
        home, away = team_code(g.get("home_team")), team_code(g.get("away_team"))
        if team not in (home, away) or g.get("week") is None:
            continue
        is_home = team == home
        out[int(g["week"])] = {"opp": away if is_home else home, "home": is_home}
    return out


def game_log(
    league_weeks: list[dict[str, Any]],
    nfl_rows: list[dict[str, Any]],
    schedule: dict[int, dict[str, Any]],
    bye_week: int | None,
    pos: str,
) -> list[dict[str, Any]]:
    """Every scored week, newest first: opponent, NFL line, league points and lineup spot.

    status is started, bench, out (his team played, he didn't), bye, or free_agent
    (he played but wasn't on a league roster that week).
    """
    by_week = {int(r["week"]): r for r in nfl_rows if r.get("week") is not None}
    out = []
    for w in league_weeks:
        week = int(w["week"])
        row = by_week.get(week)
        game = schedule.get(week) or {}
        opp = team_code(row.get("opponent")) if row and row.get("opponent") else game.get("opp", "")
        home = row.get("is_home") if row and row.get("is_home") is not None else game.get("home")
        if week == bye_week and not row:
            status = "bye"
        elif row is None and w.get("points") in (None, 0):
            status = "out" if game else "bye"
        elif w.get("started"):
            status = "started"
        elif w.get("points") is None or w.get("unrostered"):
            status = "free_agent"
        else:
            status = "bench"
        out.append({
            "week": week,
            "opp": "" if status == "bye" else _opp_label(home, opp),
            "status": status,
            "points": None if status in ("bye", "out") else w.get("points"),
            "line": nfl_line(row, pos),
        })
    return list(reversed(out))


def season_tiles(nfl_rows: list[dict[str, Any]], pos: str) -> dict[str, Any] | None:
    """Four season numbers for the position, plus average snap share."""
    games = [r for r in nfl_rows if r.get("week") is not None]
    if not games:
        return None
    total = lambda f: sum(_n(r.get(f)) for r in games)  # noqa: E731
    carries, rush, rec, rec_yds = total("carries"), total("rushing_yards"), total("receptions"), total("receiving_yards")
    tds = total("rushing_tds") + total("receiving_tds")
    if pos == "QB":
        att = total("attempts")
        tiles = [
            {"value": f"{total('passing_yards'):,.0f}", "label": "pass yds"},
            {"value": f"{total('passing_tds'):.0f}", "label": "pass TDs"},
            {"value": f"{total('interceptions'):.0f}", "label": "INTs"},
            {"value": f"{100 * total('completions') / att:.0f}%" if att else "—", "label": "completions"},
        ]
    elif pos == "RB":
        tiles = [
            {"value": f"{rush:,.0f}", "label": "rush yds"},
            {"value": f"{rush / carries:.1f}" if carries else "—", "label": "per carry"},
            {"value": f"{rec:.0f}", "label": "catches"},
            {"value": f"{tds:.0f}", "label": "total TDs"},
        ]
    else:
        tiles = [
            {"value": f"{rec:.0f}", "label": "catches"},
            {"value": f"{rec_yds:,.0f}", "label": "rec yds"},
            {"value": f"{total('targets'):.0f}", "label": "targets"},
            {"value": f"{tds:.0f}", "label": "total TDs"},
        ]
    snaps = [s for s in (snap_pct(r) for r in games) if s is not None]
    recent = [s for s in (snap_pct(r) for r in sorted(games, key=lambda r: int(r["week"]))[-3:]) if s is not None]
    avg = round(sum(snaps) / len(snaps)) if snaps else None
    trend = None
    if avg is not None and recent:
        last = sum(recent) / len(recent)
        trend = "up" if last >= avg + 5 else "down" if last <= avg - 5 else None
    return {"games": len(games), "tiles": tiles, "snap_pct": avg, "snap_trend": trend}


# Option 1 stat card: four numbers per position, per game and season total, ranked among NFL players at the position.
RANK_MIN_GAMES = 3
RANK_STATS: dict[str, list[tuple[str, str, tuple[str, ...], bool]]] = {
    # key, label, columns summed, lower is better
    "QB": [("pass_yds", "pass yds", ("passing_yards",), False), ("pass_td", "pass TDs", ("passing_tds",), False),
           ("ints", "INTs", ("interceptions",), True), ("rush_yds", "rush yds", ("rushing_yards",), False)],
    "RB": [("rush_yds", "rush yds", ("rushing_yards",), False), ("rec", "catches", ("receptions",), False),
           ("rec_yds", "rec yds", ("receiving_yards",), False), ("td", "TDs", ("rushing_tds", "receiving_tds"), False)],
    "WR": [("rec", "catches", ("receptions",), False), ("rec_yds", "rec yds", ("receiving_yards",), False),
           ("targets", "targets", ("targets",), False), ("td", "TDs", ("rushing_tds", "receiving_tds"), False)],
}
RANK_STATS["TE"] = RANK_STATS["WR"]
RANK_COLUMNS = sorted({c for defs in RANK_STATS.values() for _, _, cols, _ in defs for c in cols})


def stat_totals(rows: Iterable[dict[str, Any]], pos: str) -> tuple[int, dict[str, float]]:
    """Games and season totals for the position's four stats."""
    games = [r for r in rows if r.get("week") is not None]
    return len(games), {key: sum(_n(r.get(c)) for r in games for c in cols) for key, _, cols, _ in RANK_STATS.get(pos, [])}


def position_pool(client: Any, season: int, pos: str) -> list[dict[str, Any]]:
    """Every NFL player at the position this season with RANK_MIN_GAMES+ games: sleeper_id, games, totals. Shared for 6 hours."""
    def load() -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for start in range(0, 20000, 1000):
            chunk = (client.table("nfl_player_stats").select(",".join(["gsis_id", "sleeper_id", "week", *RANK_COLUMNS]))
                     .eq("season", season).eq("season_type", "REG").eq("position", pos)
                     .order("gsis_id").order("week").range(start, start + 999).execute().data or [])
            rows.extend(chunk)
            if len(chunk) < 1000:
                break
        by_player: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            by_player.setdefault(str(r.get("gsis_id")), []).append(r)
        pool = []
        for player_rows in by_player.values():
            games, totals = stat_totals(player_rows, pos)
            if games >= RANK_MIN_GAMES:
                pool.append({"sleeper_id": str(player_rows[0].get("sleeper_id") or ""), "games": games, "totals": totals})
        return pool
    return cache.cached(("pos_pool", season, pos), 21600, load)


def ranked_stats(nfl_rows: list[dict[str, Any]], pos: str, pool: list[dict[str, Any]], player_id: str) -> dict[str, Any] | None:
    """His four stats per game and for the season, each with his rank among the pool (1 = best).

    He is ranked against everyone else in the pool, so a player under the games cutoff still gets a rank.
    """
    defs = RANK_STATS.get(pos)
    games, totals = stat_totals(nfl_rows, pos)
    if not defs or not games:
        return None
    others = [p for p in pool if p["sleeper_id"] != str(player_id)]
    size = len(others) + 1

    def rank(mine: float, theirs: list[float], lower: bool) -> int:
        return 1 + sum(1 for v in theirs if (v < mine if lower else v > mine))

    stats = []
    for key, label, _, lower in defs:
        total, per_game = totals[key], totals[key] / games
        stats.append({
            "key": key, "label": label, "lower_better": lower,
            "total": round(total), "per_game": round(per_game, 1),
            "rank_total": rank(total, [p["totals"][key] for p in others], lower) if others else None,
            "rank_per_game": rank(per_game, [p["totals"][key] / p["games"] for p in others], lower) if others else None,
        })
    return {"games": games, "pool": size if others else None, "min_games": RANK_MIN_GAMES, "stats": stats}


def league_ranks(weeks: Iterable[list[dict[str, Any]]], positions: dict[str, str]) -> dict[str, dict[str, Any]]:
    """Player -> rank at his position by total league points this season (rostered weeks only)."""
    totals: dict[str, float] = {}
    for rows in weeks:
        for row in rows or []:
            for pid, pts in (row.get("players_points") or {}).items():
                totals[pid] = totals.get(pid, 0.0) + _n(pts)
    out: dict[str, dict[str, Any]] = {}
    by_pos: dict[str, list[str]] = {}
    for pid in totals:
        pos = positions.get(pid)
        if pos:
            by_pos.setdefault(pos, []).append(pid)
    for pos, ids in by_pos.items():
        ids.sort(key=lambda p: totals[p], reverse=True)
        for rank, pid in enumerate(ids, start=1):
            out[pid] = {"rank": rank, "of": len(ids), "pos": pos, "total": round(totals[pid], 1)}
    return out


def _when(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def contract_history(rows: list[dict[str, Any]], years_left: dict[str, int] | None = None) -> list[dict[str, Any]]:
    """Contract events, newest first, as titled rows: how he was acquired, by whom, for how much, and what happened."""
    out = []
    for r in rows:
        kind = _text(r.get("event_type"))
        when = _when(r.get("effective_at") or r.get("created_at"))
        new = r.get("new_values") or {}
        prev = r.get("previous_values") or {}
        salary = new.get("salary") if new.get("salary") is not None else prev.get("salary")
        years = new.get("years")
        if years is None and r.get("start_season") and r.get("end_season"):
            years = int(r["end_season"]) - int(r["start_season"]) + 1
        source = _text(r.get("acquisition_type")) or _text(r.get("source"))
        if kind == "signed":
            title = ACQUIRED.get(source, "Signed")
            if source in ("sleeper_waiver", "sleeper_free_agent") and when and when.month in SEASON_MONTHS:
                title = "Mid-season pickup"
        elif kind == "imported":
            title = "Rookie deal" if r.get("contract_type") == "rookie" else "Signed"
        else:
            title = {
                "traded": "Traded for", "released": "Released", "expired": "Contract ended",
                "extended": "Extended", "option_exercised": "Rookie option kept", "option_declined": "Rookie option declined",
            }.get(kind)
        if not title:
            continue
        status = _text(r.get("contract_status"))
        live = status in ("active", "scheduled") and kind not in ("released", "expired")
        if kind == "released":
            tag = "ENDED"
        elif kind == "traded":
            tag = "TRADED"
        elif live:
            left = (years_left or {}).get(_text(r.get("league_team_id")))
            tag = f"{left} YR{'S' if left != 1 else ''} LEFT" if left else "ACTIVE"
        elif r.get("contract_type") == "rookie":
            tag = "ROOKIE DEAL"
        else:
            tag = status.upper() or None
        out.append({
            "kind": kind,
            "title": title,
            "owner": _text(r.get("owner_name")),
            "team_id": _text(r.get("league_team_id")),
            "date": when.strftime("%b %Y") if when else str(r.get("effective_season") or ""),
            "salary": _f(salary) if salary is not None else None,
            "years": int(years) if years else None,
            "tag": tag,
            "live": live,
            "at": when.isoformat() if when else f"{r.get('effective_season') or ''}",
        })
    # The live contract is the newest signing/trade still active; older rows for it are history.
    seen_live = False
    for row in out:
        if row["live"] and not seen_live:
            seen_live = True
        elif row["live"]:
            row["live"] = False
            if row["tag"] and "LEFT" in row["tag"]:
                row["tag"] = "ACTIVE" if row["kind"] != "traded" else "TRADED"
    return out


LIFE_KINDS = ("draft_pick", "trade", "add", "waiver", "drop", "commissioner")
# A league move and the contract row it created describe the same thing: keep the contract row (it has the money).
SAME_AS = {"draft_pick": ("signed", "imported"), "add": ("signed", "imported"), "waiver": ("signed", "imported"),
           "trade": ("traded",), "drop": ("released",), "commissioner": ("signed", "released")}


def lifetime_history(contracts: list[dict[str, Any]], events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """His whole life in the league, newest first: contract rows plus every draft, trade, pickup and drop from
    league history (all seasons), with a league move dropped when a contract row within 3 days already covers it."""
    out = list(contracts)
    for e in events:
        kind = _text(e.get("kind"))
        if kind not in LIFE_KINDS:
            continue
        when = _when(e.get("occurred_at"))
        season = e.get("season")
        if when and any(c["kind"] in SAME_AS[kind] and (cw := _when(c.get("at"))) and abs((cw - when).total_seconds()) <= 3 * 86400
                        for c in contracts):
            continue
        d = e.get("details") or {}
        if kind == "draft_pick":
            rnd, slot = d.get("round"), d.get("slot")
            title = f"Drafted {rnd}.{int(slot):02d}" if rnd and slot else "Drafted"
            if d.get("draft_type") == "auction" or d.get("auction_amount"):
                title = "Won at auction"
        else:
            title = {"trade": "Traded for", "add": "Picked up", "waiver": "Claimed off waivers", "drop": "Dropped",
                     "commissioner": "Commissioner move"}[kind]
        money = e.get("contract_salary") if e.get("contract_salary") is not None else None
        faab = e.get("faab_bid") if kind == "waiver" else None
        out.append({
            "kind": {"trade": "traded", "drop": "released"}.get(kind, kind),
            "title": title,
            "owner": _text(e.get("owner_name")),
            "team_id": None,
            "date": when.strftime("%b %Y") if when else (str(season) if season else ""),
            "salary": _f(money) if money is not None else None,
            "years": int(e["contract_years"]) if e.get("contract_years") else None,
            "faab": _f(faab) if faab is not None else None,
            "tag": None,
            "live": False,
            "at": when.isoformat() if when else f"{season or ''}-12-31T00:00:00+00:00",
        })

    def key(row: dict[str, Any]) -> str:
        w = _when(row.get("at"))
        return w.isoformat() if w else f"{row.get('at') or ''}-12-31T00:00:00+00:00"
    out.sort(key=key, reverse=True)
    return out


def next_game(games: list[dict[str, Any]], season: int, team: str, pos: str, dvp: dict | None, bye_week: int | None) -> dict[str, Any] | None:
    if not team:
        return None
    week = team_next_week(games, team)  # past this week once his own game is final
    if not week:
        return None
    team = team_code(team)
    if bye_week == week:
        return {"week": week, "bye": True}
    matchups = week_matchups(games, week)
    try:
        matchups = add_weather(matchups, season, week)
    except Exception:
        pass
    game = matchups.get(team)
    if not game:
        return None
    kickoff = None
    try:
        clock = _text(game.get("gametime")) or "13:00"
        kickoff = datetime.fromisoformat(f"{game['gameday']}T{clock}").replace(tzinfo=EASTERN).astimezone(timezone.utc).isoformat()
    except (KeyError, TypeError, ValueError):
        pass
    rating = (dvp or {}).get((game["opponent"], pos)) if pos in DVP_POSITIONS else None
    weather = None
    roof = _text(game.get("roof"))
    wx = game.get("weather") or {}
    if roof in ("dome", "closed"):
        weather = "Indoors"
    elif wx.get("temp_f") is not None:
        weather = f"{wx['temp_f']:.0f}°" + (f", wind {wx['wind_mph']:.0f}" if wx.get("wind_mph") and wx["wind_mph"] >= 12 else "")
    vs = None
    if rating:
        rank, teams = int(rating["rank"]), int(rating.get("teams") or 32)
        easy = teams - rank + 1
        vs = {
            "label": matchup_label(rating),
            "text": f"{_ordinal(easy)} easiest" if easy <= teams / 2 else f"{_ordinal(rank)} toughest",
            "allowed": rating.get("ppg_allowed"),
        }
    return {
        "week": week,
        "bye": False,
        "opp": game["opponent"],
        "home": bool(game.get("home")),
        "kickoff": kickoff,
        "team_total": game.get("implied_points"),
        "weather": weather,
        "vs_pos": vs,
    }


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


PRACTICE = {
    "Did Not Participate In Practice": "Did not practice",
    "Limited Participation in Practice": "Limited practice",
    "Full Participation in Practice": "Full practice",
}


# Statuses Sleeper and ESPN use for a player who is fine.
HEALTHY = {"", "active", "healthy", "none", "na", "n/a"}


DAY_PRACTICE = {"DNP": "Did not practice", "Limited": "Limited practice", "Full": "Full practice"}


def health(
    meta: dict[str, Any], espn: dict[str, Any] | None, practice: list[dict[str, Any]], episodes: list[dict[str, Any]], season: int,
    estimate: dict[str, Any] | None = None, days: list[dict[str, Any]] | None = None, current_week: int | None = None,
) -> dict[str, Any]:
    """current_week is the NFL week his team plays next. A practice report older than last week's is left
    out: a player on IR drops off the weekly report, so his newest one can be months old (Week 5 for a
    Week 6 injury) and would read as this week's."""
    status = _text(meta.get("injury_status")) or _text((espn or {}).get("status"))
    if status.lower() in HEALTHY:
        status = ""
    latest = practice[0] if practice else None
    this_week = None
    if latest and int(latest.get("season") or 0) == season:
        this_week = {
            "week": int(latest["week"]),
            "practice": PRACTICE.get(_text(latest.get("practice_status")), _text(latest.get("practice_status")) or None),
            "game_status": _text(latest.get("report_status")) or None,
            "injury": _text(latest.get("report_injury") or latest.get("practice_injury")) or None,
        }
    # Day-by-day lines (nfl_practice_days) for the newest week; they lead once this week's report starts.
    days = [d for d in (days or []) if int(d.get("season") or 0) == season]
    if days:
        week = max(int(d["week"]) for d in days)
        if not this_week or week >= this_week["week"]:
            lines = injury_outlook.practice_week([d for d in days if int(d["week"]) == week])
            practiced = injury_outlook.practice_days_only(lines)
            last = practiced[-1] if practiced else {}
            same = this_week if this_week and this_week["week"] == week else {}
            this_week = {
                "week": week,
                "practice": DAY_PRACTICE.get(_text(last.get("practice"))) or same.get("practice"),
                "game_status": same.get("game_status") or _text(injury_outlook.latest_game_status(lines)) or None,
                "injury": same.get("injury"),
                "days": [{"day": d.get("day"), "practice": d.get("practice")} for d in practiced],
            }
    if this_week and current_week and this_week["week"] < current_week - 1:
        this_week = None
    missed = []
    for e in episodes[:4]:
        games = int(e.get("games_missed") or 0)
        if games <= 0:
            continue
        missed.append({
            "injury": (_text(e.get("injury")) or "injury").lower(),
            "season": int(e.get("last_game_season") or 0),
            "games": games,
            "back": bool(e.get("returned")),
        })
    return {
        "status": status or "Healthy",
        "healthy": not status,
        "detail": _text(meta.get("injury_body_part")) or _text((espn or {}).get("injury_type")) or None,
        "update": _text((espn or {}).get("short_comment")) or None,
        "return": _text((espn or {}).get("return_date")) or None,
        "this_week": this_week,
        "missed": missed,
        "estimate": estimate if status else None,
    }


PLAYED = ("started", "bench", "free_agent")
OUT_WORDS = {"out", "ir", "injured reserve", "pup", "pup-r", "suspended", "sus", "doubtful-out", "nfi", "away", "retired"}


def current_injury(h: dict[str, Any], season: int) -> None:
    """Put the injury he's out with now at the top of his history when the saved history doesn't have it yet
    (an absence that started last season isn't saved until he plays again)."""
    r = h.get("report") or {}
    total = len(r.get("missed_weeks") or []) + int(r.get("missed_before") or 0)
    if not r or not total:
        return
    missed = h.setdefault("missed", [])
    if any(not m.get("back") for m in missed):
        return
    hurt = r.get("hurt") or {}
    name = (h.get("detail") or r.get("detail") or "injury").lower()
    missed.insert(0, {"injury": name, "season": int(hurt.get("season") or season), "games": total, "back": False})
IR_STATUSES = {"ir", "injured reserve", "pup", "pup-r", "nfi"}
IR_MIN_GAMES = 4


def _games_later(game_weeks: list[int], first: int, n: float) -> int | None:
    """The week of his team's game after missing n games, counting from `first` (byes skipped)."""
    ahead = [w for w in game_weeks if w >= first]
    k = max(0, int(round(n)))
    return ahead[k] if k < len(ahead) else None


def injury_report(h: dict[str, Any], log: list[dict[str, Any]], schedule: dict[int, dict[str, Any]],
                  espn: dict[str, Any] | None, last_season: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The labelled rows of the player page's injury report: when he got hurt, games missed so far,
    the earliest week IR allows him back and the week range players like him usually return.

    log is the game log (newest first). Only built for a player with an injury tag. last_season is his last game
    the season before ({season, week, opp, missed}): when he hasn't played at all this season, that's where he got hurt.
    """
    if h.get("healthy"):
        return None
    missed: list[int] = []
    hurt = None
    for g in log:  # newest first: the run of missed games back to his last game
        if g.get("status") == "bye" or g.get("live"):
            continue
        if g.get("status") == "out":
            missed.append(int(g["week"]))
            continue
        if g.get("status") in PLAYED:
            hurt = {"week": int(g["week"]), "opp": g.get("opp") or None}
        break
    missed.sort()
    game_weeks = sorted(schedule)
    last_logged = max((int(g["week"]) for g in log), default=0)
    first_out = missed[0] if missed else next((w for w in game_weeks if w > last_logged), None)
    on_ir = str(h.get("status") or "").strip().lower() in IR_STATUSES
    eligible = _games_later(game_weeks, first_out, IR_MIN_GAMES) if on_ir and first_out else None
    next_game = next((w for w in game_weeks if w > last_logged), None)
    # IR's 4 games are long done: he can come back any week now, once his team activates him.
    eligible_now = bool(eligible and next_game and eligible <= next_game)
    missed_before = 0
    if hurt is None and missed and missed[0] == (game_weeks[0] if game_weeks else missed[0]) and last_season:
        hurt = {"week": int(last_season["week"]), "opp": last_season.get("opp") or None, "season": int(last_season["season"])}
        missed_before = int(last_season.get("missed") or 0)
    est = h.get("estimate") or None
    estimate = None
    if est and first_out and est.get("p25") is not None and est.get("p75") is not None:
        if len(missed) + missed_before > float(est["p75"]):
            estimate = {"past_usual": True}
        else:
            lo = _games_later(game_weeks, first_out, float(est["p25"]))
            hi = _games_later(game_weeks, first_out, float(est["p75"]))
            if lo and next_game:
                lo = max(lo, next_game)
            if lo and eligible:
                lo = max(lo, eligible)
            if hi and lo:
                hi = max(hi, lo)
            estimate = {"weeks": [lo, hi]} if lo else None
    espn = espn or {}
    detail = " ".join(x for x in (_text(espn.get("side")), _text(espn.get("detail"))) if x and x.lower() != "not specified") or None
    news = None
    if _text(espn.get("short_comment")):
        news = {"text": _text(espn.get("short_comment")), "date": (_text(espn.get("reported_at")) or "")[:10] or None}
    return {
        "hurt": hurt,
        "missed_weeks": missed,
        "on_ir": on_ir,
        "eligible_week": eligible,
        "eligible_now": eligible_now,
        "missed_before": missed_before,
        "estimate": estimate,
        "detail": detail,
        "news": news,
    }


def news_return(espn: dict[str, Any] | None, games: list[dict[str, Any]], team: str | None) -> dict[str, Any] | None:
    """When the latest news says he's due back (coach / reporter timeline), as his team's game week."""
    espn = espn or {}
    if not team:
        return None
    return news_timeline.read(espn.get("short_comment"), espn.get("long_comment"), espn.get("reported_at"), games, team,
                              datetime.now(EASTERN).date(), code=team_code)


def injury_name(meta: dict[str, Any], espn: dict[str, Any] | None, practice: list[dict[str, Any]]) -> str | None:
    """The body part to compare against past absences: this week's report first, then ESPN, then Sleeper."""
    latest = practice[0] if practice else {}
    return injury_outlook.injury_key(latest.get("report_injury") or latest.get("practice_injury")
                                     or (espn or {}).get("injury_type") or meta.get("injury_body_part"))


def injury_estimate(episodes: list[dict[str, Any]], pos: str, injury: str | None) -> dict[str, Any] | None:
    """How long players with a real role usually miss with this injury, in plain words."""
    typical = injury_outlook.typical_absence(episodes, pos, injury) if injury else None
    if not typical:
        return None
    med = typical["median_games_missed"]
    return {
        "injury": injury,
        "median_games": med,
        "range": typical["middle_half"],
        "p25": typical.get("p25"),
        "p75": typical.get("p75"),
        "absences": typical["absences"],
        "scope": typical["scope"],
        "text": f"{injury.capitalize()}: usually {med:g} game{'' if med == 1 else 's'} out ({typical['middle_half']}) across {typical['absences']} {typical['scope']}",
    }


def load_injury_episodes(client: Any, injury: str) -> list[dict[str, Any]]:
    """Every past absence with this injury, shared by all players for 12 hours."""
    def load() -> list[dict[str, Any]]:
        return client.table("nfl_injury_episodes").select("injury,position,games_missed,returned,pre_snap_pct,pre_opps").eq("injury", injury).limit(3000).execute().data or []
    return _safe(lambda: cache.cached(("injury_eps", injury), 43200, load), [])


# ---- loaders: one read each, every one allowed to fail -----------------------

def _safe(load: Any, default: Any) -> Any:
    try:
        return load()
    except Exception:
        return default


def load_nfl_rows(client: Any, player_id: str, season: int) -> list[dict[str, Any]]:
    return _safe(lambda: client.table("nfl_player_stats").select("*").eq("sleeper_id", player_id).eq("season", season)
                 .eq("season_type", "REG").order("week").limit(25).execute().data or [], [])


def load_last_season(client: Any, player_id: str, season: int) -> dict[str, Any] | None:
    """His last regular-season game the season before, and how many of his team's games came after it."""
    rows = _safe(lambda: client.table("nfl_player_stats").select("week,team,opponent").eq("sleeper_id", player_id)
                 .eq("season", season - 1).eq("season_type", "REG").order("week", desc=True).limit(1).execute().data or [], [])
    if not rows:
        return None
    last = rows[0]
    week = int(last["week"])
    later = [w for w in schedule_by_week(_safe(lambda: season_games(client, season - 1), []), _text(last.get("team"))) if w > week]
    return {"season": season - 1, "week": week, "opp": _text(last.get("opponent")) or None, "missed": len(later)}


def load_espn(client: Any, player_id: str) -> dict[str, Any] | None:
    rows = _safe(lambda: client.table("nfl_injuries").select("status,injury_type,detail,side,short_comment,long_comment,return_date,reported_at").eq("sleeper_id", player_id).limit(1).execute().data or [], [])
    return rows[0] if rows else None


def load_play_rates(client: Any) -> dict[tuple[str, str, str], dict[str, Any]]:
    """How often players with a given tag played (nfl_injury_play_rates), shared for 6 hours."""
    def load() -> dict[tuple[str, str, str], dict[str, Any]]:
        rows = client.table("nfl_injury_play_rates").select("scope,game_status,practice,listings,rate").limit(2000).execute().data or []
        return {(r["scope"], r.get("game_status") or "", r.get("practice") or ""): r for r in rows}
    return cache.cached(("play_rates",), 21600, load)


def load_practice(client: Any, player_id: str) -> list[dict[str, Any]]:
    return _safe(lambda: client.table("nfl_practice_reports").select("season,week,practice_status,report_status,report_injury,practice_injury")
                 .eq("sleeper_id", player_id).order("season", desc=True).order("week", desc=True).limit(1).execute().data or [], [])


def load_practice_days(client: Any, player_id: str, season: int) -> list[dict[str, Any]]:
    return _safe(lambda: client.table("nfl_practice_days").select("season,week,practice_date,day,source,practice_status,game_status")
                 .eq("sleeper_id", player_id).eq("season", season).order("practice_date", desc=True).limit(12).execute().data or [], [])


def load_episodes(client: Any, player_id: str) -> list[dict[str, Any]]:
    rows = _safe(lambda: client.table("nfl_injury_episodes").select("injury,last_game_season,last_game_week,games_missed,returned")
                 .eq("sleeper_id", player_id).limit(30).execute().data or [], [])
    return sorted(rows, key=lambda r: (int(r.get("last_game_season") or 0), int(r.get("last_game_week") or 0)), reverse=True)


def load_writeups(client: Any, player_id: str, season: int) -> list[dict[str, Any]]:
    """His weekly recaps (league_ai.writeups), newest first: [{week, text, chips}]."""
    rows = _safe(lambda: client.table("player_writeups").select("week,text,chips,created_at").eq("sleeper_id", player_id)
                 .eq("season", season).order("week", desc=True).limit(8).execute().data or [], [])
    return [{"week": int(r["week"]), "text": r["text"], "chips": r.get("chips") or [], "date": str(r.get("created_at") or "")[:10] or None}
            for r in rows if r.get("text")]


def skip_missed_recaps(writeups: list[dict[str, Any]], nfl_rows: list[dict[str, Any]], h: dict[str, Any]) -> list[dict[str, Any]]:
    """While he's hurt the injury report card is on the page, so recaps of weeks he didn't play only repeat it."""
    if h.get("healthy"):
        return writeups
    played = {int(r["week"]) for r in nfl_rows if r.get("week") is not None}
    return [w for w in writeups if w["week"] in played]


def load_history(client: Any, league_id: str, player_id: str) -> list[dict[str, Any]]:
    return _safe(lambda: client.rpc("read_player_contract_history_authenticated", {"p_league_id": league_id, "p_player_id": player_id}).execute().data or [], [])


def load_league_events(client: Any, league_id: str, player_id: str) -> list[dict[str, Any]]:
    """Every draft, trade, pickup and drop of this player in the league, all seasons (league_history_events)."""
    return _safe(lambda: client.table("league_history_events").select("kind,season,occurred_at,owner_name,faab_bid,contract_salary,contract_years,details")
                 .eq("league_id", league_id).eq("player_id", player_id).in_("kind", list(LIFE_KINDS)).limit(200).execute().data or [], [])


def load_ranks(client: Any, league_id: str, sleeper_id: str, weeks: int, player_info: Any) -> dict[str, dict[str, Any]]:
    """Position ranks for every rostered player, shared by the whole league for 10 minutes."""
    def load() -> dict[str, dict[str, Any]]:
        matchups = [sleeper.get(f"league/{sleeper_id}/matchups/{w}", ttl=86400) or [] for w in range(1, weeks + 1)]
        ids = {pid for rows in matchups for row in rows for pid in (row.get("players_points") or {})}
        info = player_info(client, ids)
        return league_ranks(matchups, {pid: _text(i.get("position")) for pid, i in info.items()})
    return cache.cached(("ranks", league_id, weeks), 600, load)


def page_extras(
    client: Any,
    *,
    league_id: str,
    sleeper_id: str,
    season: int,
    player_id: str,
    meta: dict[str, Any],
    pos: str,
    league_weeks: list[dict[str, Any]],
    last_week: int,
    years_left: dict[str, int],
    salary: float | None,
    player_info: Any,
    finished: dict[int, dict[str, Any]] | None = None,
    playoff_weeks: Iterable[int] = player_cards.PLAYOFF_WEEKS,
) -> dict[str, Any]:
    """Everything beyond the basic contract card, read side by side.

    last_week is the last week Sleeper has closed. finished holds later weeks (Sleeper still has them
    open) where his game has kicked off: they're in league_weeks and get a stat line here. A game
    still going is marked live and stays out of the season numbers until it's final.
    """
    finished = {w: g for w, g in (finished or {}).items() if w > last_week}
    open_weeks = sorted(finished)
    live = live_weeks(finished)
    team = _text(meta.get("team"))
    jobs = {
        "nfl": lambda: load_nfl_rows(client, player_id, season),
        "games": lambda: _safe(lambda: season_games(client, season), []),
        "espn": lambda: load_espn(client, player_id),
        "practice": lambda: load_practice(client, player_id),
        "practice_days": lambda: load_practice_days(client, player_id, season),
        "episodes": lambda: load_episodes(client, player_id),
        "last_season": lambda: load_last_season(client, player_id, season),
        "history": lambda: load_history(client, league_id, player_id),
        "league_events": lambda: load_league_events(client, league_id, player_id),
        "writeups": lambda: load_writeups(client, player_id, season),
        "ranks": lambda: _safe(lambda: load_ranks(client, league_id, sleeper_id, last_week, player_info), {}),
        "pool": lambda: _safe(lambda: position_pool(client, season, pos), []) if pos in RANK_STATS else [],
        "dvp": lambda: _safe(lambda: defense_vs_position(client, season), {}) if pos in DVP_POSITIONS else {},
        "week_ranks": lambda: weekly_ranks(sleeper_id, season, last_week, player_id, pos, open_weeks),
        "team_rows": lambda: _safe(lambda: player_cards.load_team_rows(client, season, team), []) if team else [],
        "team_hurt": lambda: _safe(lambda: player_cards.load_team_hurt(client, team), []) if team else [],
        "career": lambda: _safe(lambda: player_cards.load_career(client, player_id), []),
        "rates": lambda: _safe(lambda: load_play_rates(client), {}),
    }
    futures = {k: cache.pool.submit(f) for k, f in jobs.items()}
    got = {k: _safe(f.result, None) for k, f in futures.items()}

    games = got["games"] or []
    bye = bye_weeks_from_games(games).get(team_code(team)) if team else None
    nfl_rows = got["nfl"] or []
    if finished:
        nfl_rows = nfl_rows + (_safe(lambda: sleeper_rows(season, player_id, finished, nfl_rows), []) or [])
    log = game_log(league_weeks, nfl_rows, schedule_by_week(games, team), bye, pos)
    week_ranks = got["week_ranks"] or {}
    for g in log:
        g["rank"] = week_ranks.get(g["week"]) if g["status"] in ("started", "bench", "free_agent") else None
        if g["week"] in live:
            g["live"] = True
            detail = (finished.get(g["week"]) or {}).get("detail")
            if detail and g["status"] not in ("bye", "out"):
                g["opp"] = f"{g['opp']} · {detail}".strip(" ·")
    done = [g for g in log if not g.get("live")]
    league_weeks = [w for w in league_weeks if int(w["week"]) not in live]
    upcoming = _safe(lambda: next_game(games, season, team, pos, got["dvp"], bye), None)
    if upcoming and not upcoming.get("bye"):
        upcoming["projected"] = _safe(lambda: projections.week_projections(client, sleeper_id, season, upcoming["week"], [player_id], {player_id: pos}, {player_id: team}).get(player_id), None)
        upcoming["yards_line"] = _safe(lambda: props.yards_line(player_id, pos, team, season, upcoming["week"]), None)
    estimate = None
    if _text(meta.get("injury_status")) or _text((got["espn"] or {}).get("status")):
        injury = _safe(lambda: injury_name(meta, got["espn"], got["practice"] or []), None)
        estimate = _safe(lambda: injury_estimate(load_injury_episodes(client, injury), pos, injury), None) if injury else None
    current_week = (upcoming or {}).get("week") or (max((int(g["week"]) for g in done), default=0) + 1 if done else None)
    h = health(meta, got["espn"], got["practice"] or [], got["episodes"] or [], season, estimate, got["practice_days"] or [], current_week)
    h["report"] = _safe(lambda: injury_report(h, log, schedule_by_week(games, team) if team else {}, got["espn"], got["last_season"]), None)
    current_injury(h, season)
    is_out = bool((h.get("report") or {}).get("on_ir")) or _text(h.get("status")).lower() in OUT_WORDS
    if upcoming and not upcoming.get("bye") and is_out:
        upcoming["out"] = h.get("status")  # on IR / ruled out: no projection to show
        upcoming["projected"] = None
    h["news_return"] = _safe(lambda: news_return(got["espn"], games, team), None) if not h.get("healthy") else None
    espn_for_call = got["espn"]
    if h.get("news_return") and news_timeline.return_date(h["news_return"]):
        espn_for_call = {**(got["espn"] or {}), "return_date": news_timeline.return_date(h["news_return"])}  # the news is newer than ESPN's date
    h["call"] = _safe(lambda: player_cards.play_call(h, pos, espn_for_call, got["rates"] or {}, player_cards.game_date((upcoming or {}).get("kickoff"))), None)
    h["summary"] = player_cards.news_summary(got["espn"]) if not h.get("healthy") else None
    if _text(h.get("status")) in ("Away", "Retired"):  # stepping away / retired: the headlines, not an injury sheet
        from api import player_news
        h["away"] = (_safe(lambda: player_news.for_player(client, player_id), None) if h["status"] == "Away" else None) \
            or {"status": h["status"], "official": h["status"] == "Retired" or None, "since": None, "headlines": []}
        h["estimate"] = None
    career = got["career"] or []
    ranks = _safe(lambda: player_cards.finishes(client, player_id, pos, {int(r["season"]) for r in career}, season), {})
    scored = [w["points"] for w in league_weeks if w.get("points")]
    best = max((g for g in done if g.get("points") is not None and g["status"] in ("started", "bench")), key=lambda g: g["points"], default=None)
    ppg = sum(scored) / len(scored) if scored else None
    rank = (got["ranks"] or {}).get(player_id)
    started = sum(1 for g in done if g["status"] == "started")
    played = sum(1 for g in done if g["status"] in ("started", "bench"))
    return {
        "bye_week": bye,
        "nfl_season": season_tiles(nfl_rows, pos),
        "nfl_ranked": _safe(lambda: ranked_stats(nfl_rows, pos, got["pool"] or [], player_id), None),
        "league_season": {
            "ppg": round(ppg, 1) if ppg is not None else None,
            "ppg_started": _avg([g["points"] for g in done if g["status"] == "started" and g["points"] is not None]),
            "rank": rank,
            "started": started,
            "played": played,
            "per_dollar": round(ppg / salary, 1) if ppg and salary else None,
            "best": {"week": best["week"], "points": best["points"], "opp": best["opp"]} if best else None,
        },
        "game_log": log,
        "live": bool(live),
        "next_game": upcoming,
        "health": h,
        "history": lifetime_history(contract_history(got["history"] or [], years_left), got["league_events"] or []),
        "writeups": skip_missed_recaps(got["writeups"] or [], nfl_rows, h),
        "role": _safe(lambda: player_cards.role_on_team(got["team_rows"] or [], player_id, pos, got["team_hurt"] or []), None),
        "rest_of_season": _safe(lambda: player_cards.rest_of_season(games, team, pos, got["dvp"] or {}, (upcoming or {}).get("week"), playoff_weeks), None),
        "past_seasons": _safe(lambda: player_cards.past_seasons(career, pos, ranks), None),
    }


def weekly_scores(sleeper_id: str, season: int, last_week: int, player_id: str, pos: str, open_weeks: Iterable[int] = ()) -> dict[int, dict[str, Any]]:
    """Week -> {label: his position rank ("RB7"), points}, scored with league rules across every NFL player.

    Weeks after last_week (open_weeks) are still being played, so they're re-read instead of cached for the day.
    """
    weeks = list(range(1, last_week + 1)) + sorted(w for w in set(open_weeks) if w > last_week)

    def one(week: int) -> dict[str, Any] | None:
        return projections.week_ranks(sleeper_id, season, week, week <= last_week, {player_id: pos}).get(player_id)
    with ThreadPoolExecutor(max_workers=6) as pool:
        rows = list(pool.map(lambda w: _safe(lambda: one(w), None), weeks))
    return {w: r for w, r in zip(weeks, rows) if r}


def weekly_ranks(sleeper_id: str, season: int, last_week: int, player_id: str, pos: str, open_weeks: Iterable[int] = ()) -> dict[int, str]:
    return {w: r["label"] for w, r in weekly_scores(sleeper_id, season, last_week, player_id, pos, open_weeks).items() if r.get("label")}


def with_unrostered_points(league_weeks: list[dict[str, Any]], scores: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """Weeks he wasn't on a league roster get his real game scored with league rules, so free agents show points, not BYE."""
    out = []
    for w in league_weeks:
        got = scores.get(int(w["week"]))
        if w.get("points") is None and got and got.get("points") is not None:
            w = {**w, "points": round(float(got["points"]), 2), "unrostered": True}
        out.append(w)
    return out


def _avg(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 1) if values else None
