"""Home tab: one page that changes with the calendar.

In season it leads with your game (game day, Thu-Mon) or last week's recap
(Tue-Wed); in the fantasy playoffs it shows the bracket. In the offseason
it is your rookie-deal decisions until the rollover (June 30), then draft
prep. Everything here comes from data the app already loads, so Home never
calls the AI; its Front Office card shows the week's saved brief line.
"""
from __future__ import annotations

import math
import random

from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from api import game_pairs
from services.matchups_view import LOCK_PER_PLAYER, LOCK_REMAINING_MULT
from services.matchups_view import _team_points as team_points
from services.standings_rules import TOP_FIVE_POINTS, WIN_POINTS

ROLLOVER_MONTH, ROLLOVER_DAY = 6, 30
ROSTER_MAX = 22
GAME_DAYS = {2, 3, 4, 5, 6, 0}  # Wed-Mon (Monday=0); only Tuesday is last week's recap (Tommy, 2026-11-04)
ROUND_NAMES = {1: "Semifinal", 2: "Final"}
EASTERN = ZoneInfo("America/New_York")
# Home's day flips at midnight Pacific, so Monday night's final screen stays up
# until the West Coast's Monday is over (Tommy, 2026-11-02).
HOME_TZ = ZoneInfo("America/Los_Angeles")
# nflverse team codes that differ from Sleeper's.
NFLVERSE_TEAMS = {"LA": "LAR"}


def _f(value: Any) -> float:
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def _text(value: Any) -> str:
    return str(value or "").strip()


# Sleeper's league status is only a fallback now (when our schedule isn't loaded). Sleeper flips a league to
# "post_season" when its playoffs start, which once made Home show Draft Prep in week 15 (2026-12-16).
SLEEPER_SEASON_STATUSES = {"in_season", "post_season"}
SEASON_LEAD_DAYS = 6  # Home leaves the offseason the week before week 1's first game


def phase(today: date, league_status: str | None, week: int, playoff_start: int | None, *, in_season: bool | None = None) -> str:
    """game_day, recap, playoffs, decisions (offseason until the rollover) or draft_prep.
    `in_season` comes from our own schedule + playoff format (season_live); Sleeper's status only when it's None."""
    live = in_season if in_season is not None else (league_status or "") in SLEEPER_SEASON_STATUSES
    if live:
        if playoff_start and week >= playoff_start:
            return "playoffs"
        return "game_day" if today.weekday() in GAME_DAYS else "recap"
    # The offseason starts at the final game (late December), so Oct-Dec belong to the decisions stretch too;
    # Draft Prep is only the summer, between the June 30 rollover and the new season.
    if (today.month, today.day) <= (ROLLOVER_MONTH, ROLLOVER_DAY) or today.month >= 10:
        return "decisions"
    return "draft_prep"


EVENT_WEEK_DAYS = 7  # "Draft Week" / "Auction Week" cover the 7 days before the event
EVENT_TZ = ZoneInfo("America/Denver")  # Settings saves the draft/auction start in league (Mountain) time
ROUND_TITLES = {"Championship": "Championship", "Semifinal": "Semifinals", "Quarterfinal": "Quarterfinals"}


def _event_day(value: str | None) -> date | None:
    try:
        return datetime.fromisoformat(str(value or "")[:16]).date() if value else None
    except ValueError:
        return None


def page_title(phase_name: str, today: date, *, game_today: bool = False, playoff_label: str | None = None,
               rookie_draft_at: str | None = None, fa_auction_at: str | None = None) -> str:
    """Home's big page title, named for the stretch of the year (Tommy, 2026-11-29). The week lives on the card's
    gold WK chip, so titles never repeat it. In season: Recap (Tuesday), Game Day on ANY day with an NFL game
    (odd Wed/Fri/Sat games too), otherwise Pregame on Wednesday and Game Prep on the other days (Tommy, 2026-11-29). Playoffs: the round I'm in (Semifinals / Championship), else Playoffs; Tuesday is still Recap.
    Offseason: Draft Week / Draft Night and Auction Week / Bidding Day around the dates set in Settings,
    otherwise Offseason (until the June 30 rollover) and Draft Prep."""
    if phase_name in ("decisions", "draft_prep"):
        for at, week_title, day_title in ((rookie_draft_at, "Draft Week", "Draft Night"), (fa_auction_at, "Auction Week", "Bidding Day")):
            day = _event_day(at)
            if day == today:
                return day_title
            if day and 0 < (day - today).days <= EVENT_WEEK_DAYS:
                return week_title
        return "Offseason" if phase_name == "decisions" else "Draft Prep"
    if phase_name == "recap" or (phase_name == "playoffs" and today.weekday() == 1):
        return "Recap"
    if phase_name == "playoffs":
        return ROUND_TITLES.get(str(playoff_label or ""), "Playoffs")
    return "Game Day" if game_today else "Pregame" if today.weekday() == 2 else "Game Prep"


def game_today(kickoff_times: Iterable[datetime], today: date) -> bool:
    """Any NFL kickoff on Home's calendar day (Pacific, same clock as the phase)."""
    return any(k.astimezone(HOME_TZ).date() == today for k in kickoff_times)


def schedule_week(gamedays: dict[int, str], today: date) -> int | None:
    """The NFL week Home shows, from our own schedule: the first week whose last game
    day is today or later. Monday night's week holds until that day is over, then
    the next week starts. None when the schedule is missing or the season is over."""
    for week in sorted(gamedays):
        try:
            last = date.fromisoformat(str(gamedays[week])[:10])
        except ValueError:
            continue
        if last >= today:
            return week
    return None


def gameday_spans(rows: Iterable[dict[str, Any]]) -> dict[int, tuple[str, str]]:
    """{week: (first game day, last game day)} for weeks 1-18 from nfl_games rows (week, gameday)."""
    spans: dict[int, tuple[str, str]] = {}
    for r in rows:
        wk, day = r.get("week"), str(r.get("gameday") or "")[:10]
        if wk is None or not day or int(wk) > 18:
            continue
        first, last = spans.get(int(wk), (day, day))
        spans[int(wk)] = (min(first, day), max(last, day))
    return spans


def season_live(spans: dict[int, tuple[str, str]], today: date, last_week: int | None) -> bool | None:
    """Is the fantasy season on, from our own data: from the week before week 1's first game through the last
    game day of the league's final playoff week (Settings). None when the schedule isn't loaded."""
    try:
        start = date.fromisoformat(spans[min(spans)][0]) - timedelta(days=SEASON_LEAD_DAYS)
        end_week = last_week if last_week in spans else max(spans)
        end = date.fromisoformat(spans[end_week][1])
    except (ValueError, KeyError):
        return None
    return start <= today <= end


def rollover_deadline(today: date) -> date:
    return date(today.year, ROLLOVER_MONTH, ROLLOVER_DAY)


def my_game(games: list[dict[str, Any]], my_roster_id: int | None) -> dict[str, Any] | None:
    """My game as me vs them, or None on a bye."""
    for game in games:
        sides = game.get("teams") or []
        mine = [t for t in sides if t.get("roster_id") == my_roster_id]
        if mine:
            them = next((t for t in sides if t is not mine[0]), None)
            return {"matchup_id": game.get("matchup_id"), "me": mine[0], "them": them}
    return None


def standing_points_earned(game: dict[str, Any] | None) -> int:
    """Standing points from one finished game: a win plus a Top 5 score."""
    if not game or not game.get("me"):
        return 0
    me, them = game["me"], game.get("them") or {}
    return WIN_POINTS * (me["score"] > them.get("score", 0)) + TOP_FIVE_POINTS * bool(me.get("top5"))


def bracket(matches: list[dict[str, Any]], names: dict[int, str], points: dict[tuple[int, int], float], playoff_start: int) -> list[dict[str, Any]]:
    """Sleeper's winners bracket as rounds of games with names and scores.

    `points` maps (round, roster_id) to that roster's score in the round's week.
    """
    rounds: dict[int, list[dict[str, Any]]] = {}
    for m in matches:
        rnd = int(m.get("r") or 0)
        if not rnd or m.get("p") not in (None, 1):  # keep the title path, not placement games
            continue

        def side(roster_id: Any) -> dict[str, Any] | None:
            if not isinstance(roster_id, int):
                return None
            return {"roster_id": roster_id, "name": names.get(roster_id) or f"Roster {roster_id}", "score": points.get((rnd, roster_id))}

        rounds.setdefault(rnd, []).append({"a": side(m.get("t1")), "b": side(m.get("t2")), "winner": m.get("w")})
    last = max(rounds) if rounds else 0
    return [{"round": r, "week": playoff_start + r - 1, "label": "Final" if r == last else ROUND_NAMES.get(r, f"Round {r}"), "games": games}
            for r, games in sorted(rounds.items())]


def bracket_from_view(view: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The title path of our own playoff bracket (api/playoffs.build) as rounds of games for the Home card.

    Same shape as the old Sleeper bracket (round, week, label, games of a/b/winner) plus each empty side's
    placeholder, a no-break space so the slot stays empty but keeps its height until a team is set (Tommy: no "Winner of" text). Scores are round totals (both weeks of a two-week round).
    """
    rounds: dict[int, dict[str, Any]] = {}
    for g in (view or {}).get("tree") or []:
        if g.get("bracket") != "winners" or g.get("place") not in (None, 1):
            continue
        sides = [t if t.get("roster_id") else None for t in g["teams"]]
        rnd = rounds.setdefault(g["round"], {"round": g["round"], "week": g["weeks"][0], "weeks": g["weeks"], "label": g["label"], "games": []})
        rnd["games"].append({
            "a": _bracket_side(sides[0]), "b": _bracket_side(sides[1]), "winner": g.get("winner"), "state": g.get("state"),
            "placeholders": [None if s else "\u00a0" for s in sides],
        })
    return [rounds[r] for r in sorted(rounds)]


def _bracket_side(t: dict[str, Any] | None) -> dict[str, Any] | None:
    if not t:
        return None
    started = any(leg is not None for leg in t.get("legs") or [])
    return {"roster_id": t["roster_id"], "name": t["name"], "score": t["score"] if started else None, "avatar": t.get("avatar"), "seed": t.get("seed")}


def playoff_game(view: dict[str, Any] | None) -> dict[str, Any] | None:
    """My game this playoff round from our bracket: round totals, seeds, and what each side banked in earlier
    weeks of the round (carry), so this week's projection + carry = the projected round total."""
    if not view:
        return None
    game = next((g for g in [*view.get("games", []), *view.get("losers", [])] if g.get("mine")), None)
    if not game:
        return None
    # The game's own weeks, not the title round's: consolation games are one week even while the final is in its
    # second week, so only a game that really spans weeks carries points from an earlier one (Tommy, 2027-01-01).
    gw = list(game.get("weeks") or [])
    if view.get("week") in gw:
        leg, legs = gw.index(view["week"]) + 1, len(gw)
    else:
        leg, legs = int(view.get("leg") or 1), int(view.get("legs") or 1)
    sides = [t for t in game["teams"] if t.get("roster_id")]
    me = next((t for t in sides if t.get("is_me")), None)
    if not me:
        return None
    them = next((t for t in sides if t is not me), None)

    def side(t: dict[str, Any] | None) -> dict[str, Any] | None:
        if not t:
            return None
        carry = round(sum(p for p in (t.get("legs") or [])[:leg - 1] if p is not None), 2)
        return {"roster_id": t["roster_id"], "name": t["name"], "score": t["score"], "avatar": t.get("avatar"), "seed": t.get("seed"), "carry": carry}

    return {"label": game["label"], "bracket": game["bracket"], "leg": leg, "legs": legs,
            "matchup_id": game.get("matchup_id"), "state": game.get("state"), "me": side(me), "them": side(them)}


def playoff_bye(view: dict[str, Any] | None, my_roster_id: int | None) -> dict[str, Any] | None:
    """A consolation bye week (Tommy, 2026-11-22): both bye teams' scores and projections (they still count for
    Shotgun Watch and the top 5) and who I play next, or the game whose winner I play."""
    if not view or my_roster_id is None:
        return None
    byes = view.get("byes") or []
    me = next((t for t in byes if t.get("roster_id") == my_roster_id), None)
    if not me:
        return None
    them = next((t for t in byes if t is not me), None)
    tree = view.get("loser_tree") or []

    def side(t: dict[str, Any] | None) -> dict[str, Any] | None:
        return {k: t.get(k) for k in ("roster_id", "name", "avatar", "score", "proj")} if t else None

    nxt = next((g for g in tree if g.get("mine") and g.get("weeks") and min(g["weeks"]) > view["week"]), None)
    vs, feeder = None, None
    for k, t in enumerate((nxt or {}).get("teams") or []):
        if t.get("roster_id") and t["roster_id"] != my_roster_id:
            vs = t["name"]
        elif not t.get("roster_id"):
            for kind, m in ((nxt.get("feeds") or [None, None])[k] or {}).items():
                g = next((x for x in tree if x.get("m") == int(m)), None)
                if g:
                    feeder = {"kind": kind, "names": [x["name"] for x in g["teams"] if x.get("roster_id")]}
    mid = view.get("bye_matchup_id")
    if mid is not None and them:  # me first on the game page
        mid = game_pairs.pair_id(me["roster_id"], them["roster_id"])
    return {"me": side(me), "them": side(them), "matchup_id": mid, "next_week": min(nxt["weeks"]) if nxt else None, "next_vs": vs, "feeder": feeder}


def champion(view: dict[str, Any] | None, my_roster_id: int | None) -> dict[str, Any] | None:
    """The champion once the title game is final: who, and the final score over whom."""
    if not view or not view.get("champion"):
        return None
    final = next((g for g in view.get("tree") or [] if g.get("place") == 1 and g.get("state") == "final"), None)
    if not final:
        return None
    win = view["champion"]
    sides = [t for t in final["teams"] if t.get("roster_id")]
    opp = next((t for t in sides if t["roster_id"] != win["roster_id"]), None)
    mine = next((t for t in sides if t["roster_id"] == win["roster_id"]), win)
    return {"roster_id": win["roster_id"], "name": win["name"], "avatar": win.get("avatar"), "is_me": win["roster_id"] == my_roster_id,
            "score": mine.get("score"), "opponent": {"roster_id": opp["roster_id"], "name": opp["name"], "score": opp.get("score")} if opp else None}


def draft_board(standings: list[dict[str, Any]], playoff_teams: int, odds: dict[int, list[float]] | None,
                picks: list[dict[str, Any]], team_of: dict[int, str], names: dict[int, str], pics: dict[int, str | None],
                year: int, my_roster_id: int | None, rounds: int = 3) -> dict[str, Any]:
    """The next rookie draft's board for Tuesday/Wednesday playoff Home (Tommy, 2026-11-22): straight reverse of the
    final finish, the same order every round. Teams that missed the playoffs are locked in reverse standings order;
    the playoff teams' picks move with the bracket until their finish is decided, shown as the most likely owner with
    odds and the other possible teams. Traded picks show their current owner "via" the original team."""
    order = [int(r["roster_id"]) for r in standings]
    n = len(order)
    roster_of = {tid: rid for rid, tid in team_of.items()}
    owner: dict[tuple[int, int], int] = {}  # (round, original roster) -> current roster
    for p in picks:
        if int(p.get("draft_year") or 0) != year:
            continue
        if _text(p.get("asset_status")) not in {"", "tradable", "active", "available", "owned"}:
            continue
        orig = roster_of.get(_text(p.get("original_league_team_id")))
        cur = roster_of.get(_text(p.get("current_owner_league_team_id")))
        if orig is not None and cur is not None:
            owner[(int(p.get("round_number") or 0), orig)] = cur

    def who(rid: int, rnd: int, pct: float | None = None) -> dict[str, Any]:
        cur = owner.get((rnd, rid), rid)
        out = {"roster_id": cur, "name": names.get(cur, f"Roster {cur}"), "avatar": pics.get(cur), "is_me": cur == my_roster_id,
               "via": names.get(rid) if cur != rid else None}
        if pct is not None:
            out["pct"] = round(pct * 100)
        return out

    out_rounds = []
    for rnd in range(1, rounds + 1):
        rows = []
        for slot in range(1, n + 1):
            place = n + 1 - slot  # 1.01 goes to last place
            label = f"{rnd}.{slot:02d}"
            if place > playoff_teams or not odds:
                rows.append({"pick": label, "locked": True, "owner": who(order[place - 1], rnd)})
                continue
            ranked = sorted(((rid, o[place - 1]) for rid, o in odds.items() if o[place - 1] > 0.0005), key=lambda x: -x[1])
            if len(ranked) == 1 or (ranked and ranked[0][1] > 0.9995):
                rows.append({"pick": label, "locked": True, "owner": who(ranked[0][0], rnd)})
            elif ranked:
                rows.append({"pick": label, "locked": False, "owner": who(ranked[0][0], rnd, ranked[0][1]),
                             "others": [who(rid, rnd, pct) for rid, pct in ranked[1:]]})
        out_rounds.append({"round": rnd, "picks": rows})
    return {"year": year, "locked": sum(r["locked"] for r in out_rounds[0]["picks"]) if out_rounds else 0, "rounds": out_rounds}


CHAMPION_DAYS = 10  # the champion card stays on Home this long after the title game (Tommy, 2026-11-22)


def rookie_decisions(decisions: list[dict[str, Any]], roster: Iterable[dict[str, Any]], ppg: dict[str, float]) -> list[dict[str, Any]]:
    """My rollover decisions with the player's name, position, salary and PPG."""
    by_id = {_text(r.get("sleeper_player_id")): r for r in roster}
    out = []
    for d in decisions:
        pid = _text(d.get("player_id"))
        row = by_id.get(pid, {})
        status = _text(d.get("decision_status"))
        choice = {"recontract": "keep", "decline": "walk", "commissioner_review": "review"}.get(_text(d.get("owner_choice")))
        out.append({
            "decision_id": _text(d.get("id")),
            "player_id": pid,
            "name": _text(row.get("player_name")) or pid,
            "pos": _text(row.get("pos")),
            "salary": _f(row.get("contract_cap_hit") or row.get("cap_hit")),
            "ppg": ppg.get(pid),
            "choice": choice,
            "open": status in {"waiting_for_owner", "recontract_invalid"} and not d.get("locked_at"),
            "status": status,
        })
    return sorted(out, key=lambda r: (-r["salary"], r["name"]))


def rookie_deals_ending(roster: Iterable[dict[str, Any]], team_id: str, ppg: dict[str, float]) -> list[dict[str, Any]]:
    """Before the commissioner opens decisions: my rookie deals in their final year."""
    out = []
    for r in roster:
        if _text(r.get("league_team_id")) != team_id or not r.get("is_rookie") or int(r.get("contract_years_left") or 0) > 1:
            continue
        pid = _text(r.get("sleeper_player_id"))
        out.append({"decision_id": None, "player_id": pid, "name": _text(r.get("player_name")) or pid, "pos": _text(r.get("pos")),
                    "salary": _f(r.get("contract_cap_hit") or r.get("cap_hit")), "ppg": ppg.get(pid), "choice": None, "open": False, "status": "not_open"})
    return sorted(out, key=lambda r: (-r["salary"], r["name"]))


def coming_off_books(roster: Iterable[dict[str, Any]], team_id: str) -> dict[str, Any]:
    rows = sorted(
        ({"name": _text(r.get("player_name")), "player_id": _text(r.get("sleeper_player_id")), "pos": _text(r.get("pos")),
          "salary": _f(r.get("contract_cap_hit") or r.get("cap_hit"))}
         for r in roster if _text(r.get("league_team_id")) == team_id and int(r.get("contract_years_left") or 0) <= 1),
        key=lambda r: -r["salary"],
    )
    return {"total": round(sum(r["salary"] for r in rows), 2), "players": rows}


def who_has_money(summaries: list[dict[str, Any]], season_index: int = 1, limit: int = 4,
                  roster_counts: dict[str, int] | None = None) -> list[dict[str, Any]]:
    """Owners with the most cap space in a season (next season by default)."""
    def space(s: dict[str, Any]) -> float:
        years = s.get("cap_by_year") or []
        return years[season_index]["space"] if len(years) > season_index else s.get("cap_space", 0)

    ranked = sorted(summaries, key=lambda s: -space(s))
    counts = roster_counts or {}
    return [{"name": s["owner_name"], "space": space(s), "is_me": bool(s.get("is_me")), "team_id": s.get("team_id"),
             "open_spots": max(0, ROSTER_MAX - counts[s["team_id"]]) if s.get("team_id") in counts else None}
            for s in ranked[:limit]]


def upcoming_picks(picks: list[dict[str, Any]]) -> dict[str, Any]:
    if not picks:
        return {"year": None, "picks": []}
    year = min(p["year"] for p in picks)
    return {"year": year, "picks": [p for p in picks if p["year"] == year]}


# ---- pictures and live player status ------------------------------------------

AVATAR_URL = "https://sleepercdn.com/avatars/thumbs/{}"
GAME_LENGTH_HOURS = 3.5


def avatars(users: list[dict[str, Any]], rosters: list[dict[str, Any]]) -> dict[int, str | None]:
    """roster_id -> the owner's Sleeper picture (their team picture first)."""
    by_user = {}
    for u in users:
        team_pic = _text((u.get("metadata") or {}).get("avatar"))
        by_user[u.get("user_id")] = team_pic or (AVATAR_URL.format(u["avatar"]) if u.get("avatar") else None)
    return {r["roster_id"]: by_user.get(r.get("owner_id")) for r in rosters if r.get("roster_id") is not None}


def kickoffs(games: Iterable[dict[str, Any]]) -> dict[str, datetime]:
    """NFL team -> kickoff (UTC) from nfl_games rows (gameday + gametime are US Eastern)."""
    out: dict[str, datetime] = {}
    for g in games:
        day, clock = _text(g.get("gameday")), _text(g.get("gametime")) or "13:00"
        try:
            start = datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=EASTERN).astimezone(timezone.utc)
        except ValueError:
            continue
        for team in (_text(g.get("home_team")), _text(g.get("away_team"))):
            if team:
                out[NFLVERSE_TEAMS.get(team, team)] = start
    return out


def player_status(team: str, starts: dict[str, datetime], now: datetime) -> str:
    """bye, waiting, playing or final, from the kickoff time."""
    start = starts.get(team)
    if start is None:
        return "bye"
    if now < start:
        return "waiting"
    return "playing" if now < start + timedelta(hours=GAME_LENGTH_HOURS) else "final"


def lineup(row: dict[str, Any] | None, info: dict[str, dict[str, Any]], starts: dict[str, datetime], now: datetime) -> list[dict[str, Any]]:
    """One side's starters with live points, status and kickoff, in lineup order."""
    if not row:
        return []
    points = row.get("starters_points") or []
    out = []
    for index, pid in enumerate(row.get("starters") or []):
        pid = _text(pid)
        if not pid or pid == "0":
            out.append({"player_id": None, "name": "Empty slot", "pos": "", "team": "", "points": 0.0,
                        "status": "empty", "kickoff": None, "injury": None})
            continue
        meta = info.get(pid, {})
        team = _text(meta.get("team")) or (pid if not pid.isdigit() else "")
        start = starts.get(team)
        out.append({
            "player_id": pid,
            "name": _text(meta.get("full_name")) or pid,
            "pos": _text(meta.get("position")) or ("DEF" if not pid.isdigit() else ""),
            "team": team,
            "points": _f(points[index] if index < len(points) else 0),
            "status": player_status(team, starts, now),
            "kickoff": start.isoformat() if start else None,
            "injury": _text(meta.get("injury_status")) or None,
        })
    return out


def lineup_issues(players: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Starters who are out, doubtful, questionable, on bye, or empty slots, before they play."""
    flagged = []
    for p in players:
        if p["status"] == "empty":
            flagged.append({**p, "issue": "Empty slot"})
        elif p["status"] == "bye":
            flagged.append({**p, "issue": "On bye"})
        elif p["status"] == "waiting" and (p["injury"] or "").lower() in {"out", "ir", "doubtful", "questionable", "pup", "sus"}:
            flagged.append({**p, "issue": p["injury"].capitalize()})
    return flagged


def race(games: list[dict[str, Any]], my_roster_id: int | None, pics: dict[int, str | None]) -> list[dict[str, Any]]:
    """Every team's score this week, best first (the Top 5 race)."""
    everyone = sorted((t for g in games for t in g["teams"]), key=lambda t: t.get("rank") or 99)
    return [{"rank": t.get("rank"), "roster_id": t["roster_id"], "name": t["name"], "score": t["score"],
             "top5": bool(t.get("top5")), "is_me": t["roster_id"] == my_roster_id, "avatar": pics.get(t["roster_id"])}
            for t in everyone]


def standings_table(rows: list[dict[str, Any]], team_ids: dict[int, str], pics: dict[int, str | None], playoff_teams: int, show: int = 6) -> list[dict[str, Any]]:
    """Top of the standings for Home's table; I'm always included."""
    picked = rows[:show]
    me = next((r for r in rows if r.get("is_me")), None)
    if me and me not in picked:
        picked = picked[: show - 1] + [me]
    return [{"rank": r["rank"], "roster_id": r["roster_id"], "name": r["name"], "wins": r.get("wins", 0), "losses": r.get("losses", 0),
             "ties": r.get("ties", 0), "standing_points": r.get("standing_points", 0), "is_me": bool(r.get("is_me")),
             "in": r["rank"] <= playoff_teams, "team_id": team_ids.get(r["roster_id"]), "avatar": pics.get(r["roster_id"])}
            for r in picked]


# ---- the bottom of game-day Home -------------------------------------------------
#
# Wed-Sat: Highest projected (the league's top projected players this week, by position).
# Sunday: the week's scoreboard (every Legacy game) until Shotgun watch takes over
# midway through the late games. Shotgun watch follows the lowest projected final
# score (last place shotguns a beer) and everyone close to it: within 10 projected
# points until the late games end, 7 on Sunday night, 5 on Monday. Once last place
# can't change it shows the locked result.

LATE_SLATE_HOUR = 16          # Sunday kickoffs from 4 PM Eastern on are the late games
LATE_SLATE_END_HOUR = 19      # ...and before 7 PM (later is the night game)
SHOTGUN_AFTER = timedelta(hours=1, minutes=45)  # about halftime of the late games
SHOTGUN_WINDOWS = {"late": 10.0, "night": 7.0, "monday": 5.0}
RISER_MIN_PROJ, RISER_MIN_GAMES, RISERS_SHOWN = 8.0, 2, 20
TOP_PER_POS = 5   # Highest projected: the card shows 5 per position chip
OUT_TAGS = {"out", "ir", "doubtful", "pup", "sus", "na", "nfi", "away", "retired"}


def _late_slate(starts: Iterable[datetime], sunday: date) -> list[datetime]:
    out = []
    for s in starts:
        local = s.astimezone(EASTERN)
        if local.date() == sunday and LATE_SLATE_HOUR <= local.hour < LATE_SLATE_END_HOUR:
            out.append(s)
    return sorted(set(out))


def bottom_mode(now: datetime, starts: dict[str, datetime]) -> dict[str, Any]:
    """Which card sits at the bottom of game-day Home: risers, scoreboard or shotgun (with its window).

    Days follow the league's own clock (US Eastern kickoffs), so Sunday is the NFL's Sunday.
    """
    local = now.astimezone(EASTERN)
    day = local.weekday()
    if day in (2, 3, 4, 5):
        return {"mode": "risers"}
    if day == 0 or (day == 1 and now.astimezone(HOME_TZ).weekday() == 0):  # Monday holds until midnight Pacific
        return {"mode": "shotgun", "window": SHOTGUN_WINDOWS["monday"]}
    if day != 6:
        return {"mode": "scoreboard"}
    late = _late_slate(starts.values(), local.date())
    if not late:  # no late games found: fall back to a 6:05 PM Eastern switch, night window after 7:30
        switch = local.replace(hour=18, minute=5, second=0, microsecond=0)
        night = local.replace(hour=19, minute=30, second=0, microsecond=0)
    else:
        switch = late[0].astimezone(EASTERN) + SHOTGUN_AFTER
        night = late[-1].astimezone(EASTERN) + timedelta(hours=GAME_LENGTH_HOURS)
    if local < switch:
        return {"mode": "scoreboard"}
    return {"mode": "shotgun", "window": SHOTGUN_WINDOWS["night" if local >= night else "late"]}


def remaining(status: str, projected: float, kickoff: datetime | None, now: datetime) -> float:
    """What's left of one starter's projection: all of it before kickoff, the unplayed share while playing."""
    if status == "waiting":
        return projected
    if status != "playing" or kickoff is None:
        return 0.0
    played = (now - kickoff).total_seconds() / (GAME_LENGTH_HOURS * 3600)
    return round(max(0.0, projected * (1 - played)), 2)


def team_live(rows: list[dict[str, Any]], info: dict[str, dict[str, Any]], starts: dict[str, datetime], now: datetime,
              projections: dict[str, float], active: dict[str, float] | None = None) -> dict[int, dict[str, Any]]:
    """roster_id -> score now, starters left to play, and the projected rest of the week. active: the in-game
    projection for players already in their game (no "might not play" discount)."""
    out: dict[int, dict[str, Any]] = {}
    for row in rows:
        rid = row.get("roster_id")
        if rid is None:
            continue
        players = lineup(row, info, starts, now)
        left = [p for p in players if p["status"] in ("waiting", "playing")]
        rests = [remaining(p["status"], ((active or {}) if p["status"] == "playing" else {}).get(p["player_id"] or "")
                           or projections.get(p["player_id"] or "", 0.0), starts.get(p["team"]), now) for p in left]
        rest = sum(rests)
        score = _f(team_points(row))
        out[int(rid)] = {"score": score, "left": len(left), "playing": sum(p["status"] == "playing" for p in left),
                         "rest": round(rest, 2), "projected": round(score + rest, 1),
                         "sd": round(math.sqrt(sum(player_spread(r) ** 2 for r in rests)), 2)}
    return out


TOP_FIVE = 5


def top5_line(live: dict[int, dict[str, Any]], final: bool = False, places: int = TOP_FIVE,
              my_roster_id: int | None = None) -> dict[str, Any] | None:
    """The score it takes to finish top 5 this week: the 5th-best projected final (the 5th-best score once final).
    With my roster: my score now, projected final and % chance to finish top 5 (top5_odds), for Home's top-5 track."""
    if len(live) < places:
        return None
    key = "score" if final else "projected"
    finals = sorted((t[key] for t in live.values()), reverse=True)
    out: dict[str, Any] = {"line": round(finals[places - 1], 1), "final": final}
    mine = live.get(my_roster_id) if my_roster_id is not None else None
    if mine:
        out.update(score=round(mine["score"], 1), projected=round(mine["projected"], 1),
                   chance=top5_odds(live, places).get(my_roster_id))
    return out


def top5_odds(live: dict[int, dict[str, Any]], places: int = TOP_FIVE, sims: int = 2000) -> dict[int, float]:
    """Each team's % chance to finish in the week's top `places`, simulated the same way as last_odds
    (score now + a normal draw of what its unfinished starters still score). Ties go to the team (a shared
    5th place still earns the point). Free; seeded so it doesn't flicker."""
    if not live:
        return {}
    rng = random.Random(11)
    ids = list(live)
    hits = dict.fromkeys(ids, 0)
    for _ in range(sims):
        finals = {rid: live[rid]["score"] + (max(0.0, live[rid]["rest"] + rng.gauss(0.0, 1.0) * live[rid].get("sd", 0.0))
                                             if live[rid].get("left") else 0.0) for rid in ids}
        cut = sorted(finals.values(), reverse=True)[places - 1] if len(ids) >= places else -1.0
        for rid in ids:
            if finals[rid] >= cut:
                hits[rid] += 1
    return {rid: round(100.0 * hits[rid] / sims) for rid in ids}


def scoreboard(games: list[dict[str, Any]], live: dict[int, dict[str, Any]], my_roster_id: int | None,
               pics: dict[int, str | None]) -> list[dict[str, Any]]:
    """Every Legacy game this week, mine first, each side with its score, starters left and projected final."""
    out = []
    for g in games:
        sides = [{"roster_id": t["roster_id"], "name": t["name"], "score": t["score"], "top5": bool(t.get("top5")),
                  "left": live.get(t["roster_id"], {}).get("left", 0),
                  "projected": live.get(t["roster_id"], {}).get("projected"), "is_me": t["roster_id"] == my_roster_id,
                  "avatar": pics.get(t["roster_id"])} for t in g.get("teams") or []]
        sides.sort(key=lambda s: (not s["is_me"], -s["score"]))
        out.append({"matchup_id": g.get("matchup_id"), "teams": sides, "mine": any(s["is_me"] for s in sides)})
    out.sort(key=lambda g: (not g["mine"], -max((s["score"] for s in g["teams"]), default=0)))
    return out


def _reach(t: dict[str, Any]) -> float:
    """The most a team can still finish with (its score once frozen): the same wide ceiling as the
    Matchups rank lock, three times what's left plus 15 for each starter still to play or playing."""
    return t["score"] + LOCK_REMAINING_MULT * t["rest"] + LOCK_PER_PLAYER * t.get("left", 0)


LAST_CUTOFF = 2.0      # % chance to finish last; under it an owner drops off Shotgun watch (Tommy, 2026-11-29)
LAST_SIMS = 4000


def player_spread(rest: float) -> float:
    """Spread of one unfinished starter's remaining points: the same fit as the matchup win chance
    (nfl_live.win_chance, 2 x sqrt(points still projected) + 0.4)."""
    return 2.0 * math.sqrt(max(0.0, rest)) + 0.4


def last_odds(live: dict[int, dict[str, Any]], sims: int = LAST_SIMS) -> dict[int, float]:
    """Each team's % chance to finish last: its score now plus a normal draw of what its unfinished
    starters still score (projected rest, spread sd), simulated together. Free; seeded so it doesn't flicker."""
    if not live:
        return {}
    rng = random.Random(7)
    ids = list(live)
    hits = dict.fromkeys(ids, 0)
    for _ in range(sims):
        # what's still to come never goes below zero (a rare fumble aside, teams don't lose points late)
        finals = {rid: live[rid]["score"] + (max(0.0, live[rid]["rest"] + rng.gauss(0.0, 1.0) * live[rid].get("sd", 0.0))
                                             if live[rid].get("left") else 0.0) for rid in ids}
        hits[min(ids, key=lambda r: finals[r])] += 1
    return {rid: round(100.0 * hits[rid] / sims, 1) for rid in ids}


def still_alive(live: dict[int, dict[str, Any]]) -> set[int]:
    """Teams that can still finish last.

    A team is safe once some other team is sure to finish below it: that team's best possible
    final (_reach) is under this team's score now. So a frozen owner sitting above someone who is
    also done (or can't climb past them) drops off the watch.
    """
    return {rid for rid, t in live.items()
            if not any(_reach(o) < t["score"] for oid, o in live.items() if oid != rid)}


def shotgun(live: dict[int, dict[str, Any]], names: dict[int, str], pics: dict[int, str | None], my_roster_id: int | None,
            window: float) -> dict[str, Any] | None:
    """Who is on the can (lowest projected final) and everyone else with at least a 2% chance to finish last
    (last_odds). `window` is no longer used (kept for the call sites).

    Owners under 2%, or who can't finish last at all (still_alive), are left off; the app shows the LOCKED IN
    card once nobody else is left. `locked` stays the strict rule: only one team can still finish last.
    """
    if len(live) < 2:
        return None
    sure = still_alive(live)   # can still finish last at all (wide ceiling); only these can be shown
    odds = last_odds(live)
    alive = {rid for rid in sure if odds.get(rid, 0.0) >= LAST_CUTOFF}
    ranked = sorted(live.items(), key=lambda kv: (kv[1]["projected"], kv[1]["score"]))
    # The lowest projected final can never be safe (anyone sure to finish under it projects lower).
    last_id, last = next((kv for kv in ranked if kv[0] in alive), ranked[0])
    locked = sure == {last_id}

    def row(rid: int, t: dict[str, Any]) -> dict[str, Any]:
        return {"roster_id": rid, "name": names.get(rid) or f"Roster {rid}", "avatar": pics.get(rid), "is_me": rid == my_roster_id,
                "score": t["score"], "projected": t["projected"], "left": t["left"], "playing": t["playing"],
                "frozen": t["left"] == 0, "gap": round(t["projected"] - last["projected"], 1),
                "chance": odds.get(rid)}

    if locked:  # the closest escapes, by final score
        escapes = sorted((row(rid, t) for rid, t in live.items() if rid != last_id), key=lambda o: o["score"])
        return {"window": window, "locked": True, "last": row(last_id, last), "danger": escapes[:2], "safe": [],
                "needs": None}

    others = [row(rid, t) for rid, t in ranked if rid != last_id and rid in alive]
    lr = row(last_id, last)
    needs = None
    if not lr["frozen"]:
        # how much last place needs to pass the lowest score still in the race right now
        chase = min(others, key=lambda o: o["score"], default=None)
        if chase and chase["score"] >= last["score"]:
            needs = {"points": round(chase["score"] - last["score"] + 0.01, 2), "to_pass": chase["name"],
                     "who": lr["name"], "who_is_me": lr["is_me"], "to_pass_is_me": chase["is_me"]}
    else:
        # last place is done: how much the lowest score below them needs to send them to the can
        below = [o for o in others if o["score"] < last["score"]]
        if below:
            chase = min(below, key=lambda o: o["score"])
            needs = {"points": round(last["score"] - chase["score"] + 0.01, 2), "to_pass": lr["name"],
                     "who": chase["name"], "who_is_me": chase["is_me"], "to_pass_is_me": lr["is_me"]}
    return {
        "window": window,
        "locked": False,
        "last": lr,
        # Everyone still at 2%+ to finish last (the old fixed points window is gone; Tommy, 2026-11-29)
        "danger": others[:5],
        "safe": [],
        "needs": needs,
    }


def risers(proj: dict[str, float], avg: dict[str, float], games: dict[str, int], info: dict[str, dict[str, Any]],
           owners: dict[str, int], names: dict[int, str], my_roster_id: int | None, last_week: dict[str, float],
           limit: int = RISERS_SHOWN) -> list[dict[str, Any]]:
    """GM's Risers: players whose projection this week beats their season average by the most.

    Only skill players with a real projection (RISER_MIN_PROJ) and at least RISER_MIN_GAMES games this
    season, so one-game wonders and backups don't crowd the list.
    """
    rows = []
    for pid, p in proj.items():
        meta = info.get(pid, {})
        pos = _text(meta.get("position")).upper()
        if _text(meta.get("injury_status")).lower() in OUT_TAGS:
            continue
        if pos not in ("QB", "RB", "WR", "TE") or p < RISER_MIN_PROJ or (games.get(pid) or 0) < RISER_MIN_GAMES or avg.get(pid) is None:
            continue
        rise = round(p - avg[pid], 1)
        if rise <= 0:
            continue
        rid = owners.get(pid)
        rows.append({"player_id": pid, "name": _text(meta.get("full_name")) or pid, "pos": pos, "team": _text(meta.get("team")),
                     "avg": round(avg[pid], 1), "proj": round(p, 1), "rise": rise, "last": last_week.get(pid),
                     "roster_id": rid, "owner": names.get(rid) if rid is not None else None, "is_mine": rid is not None and rid == my_roster_id,
                     "injury": _text(meta.get("injury_status")) or None})
    rows.sort(key=lambda r: (-r["rise"], -r["proj"]))
    return rows[:limit]


def top_projected(proj: dict[str, float], avg: dict[str, float], info: dict[str, dict[str, Any]], owners: dict[str, int],
                  names: dict[int, str], my_roster_id: int | None, last_week: dict[str, float],
                  per_pos: int = TOP_PER_POS) -> list[dict[str, Any]]:
    """Highest projected: the top projected skill players this week, rostered or not, best first.

    Keeps the top per_pos at each position (so every position chip on the card fills) and skips players
    ruled out. Same row shape as risers(); avg is None for players without games yet and rise is unused.
    """
    rows = []
    for pid, p in proj.items():
        meta = info.get(pid, {})
        pos = _text(meta.get("position")).upper()
        if pos not in ("QB", "RB", "WR", "TE") or _text(meta.get("injury_status")).lower() in OUT_TAGS:
            continue
        rid = owners.get(pid)
        a = avg.get(pid)
        rows.append({"player_id": pid, "name": _text(meta.get("full_name")) or pid, "pos": pos, "team": _text(meta.get("team")),
                     "avg": round(a, 1) if a is not None else None, "proj": round(p, 1), "rise": 0.0, "last": last_week.get(pid),
                     "roster_id": rid, "owner": names.get(rid) if rid is not None else None, "is_mine": rid is not None and rid == my_roster_id,
                     "injury": _text(meta.get("injury_status")) or None})
    rows.sort(key=lambda r: -r["proj"])
    kept: dict[str, int] = {}
    out = []
    for r in rows:
        if kept.get(r["pos"], 0) < per_pos:
            kept[r["pos"]] = kept.get(r["pos"], 0) + 1
            out.append(r)
    return out
