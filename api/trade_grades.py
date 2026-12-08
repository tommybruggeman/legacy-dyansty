"""Lifetime trade grades for History > Moves: what each trade actually did for each team, re-graded every week.

Unit: points above replacement (PAR), turned into wins added at the end.

- Players: points they scored in a STARTING slot for the team that got them, above a replacement starter at their position
  that season, for every week they stayed on that roster after the trade. Bench points count for nothing.
- Picks: followed to the player drafted with them (whoever made the pick), and that player's started PAR for the team
  that drafted him. A pick not drafted yet is valued at what same-round picks have produced so far (marked projected).
- Cap: salary is charged at the league's going rate (started PAR a cap dollar buys: the season's started PAR over every
  team's cap), for the share of each season the player was held. Cap space sent in the trade is credited to the team
  that got it at the same rate (like any piece, the sender's loss shows when the two sides are compared). Dead cap from
  cutting a traded-for player (50% of each remaining season, $1 contracts free) is charged to the team that cut him.
- Still to come: a player still on the roster adds a projection (his recent PAR per week over the rest of this season
  plus one more season, at half weight), so a trade's grade keeps moving until every piece is gone.
- Wins added = PAR / points per win (fitted from our own standings: how many season points bought one more win).
- Fair at the time: what each side's pieces had produced per week in the 8 weeks before the trade, shared out. It never
  changes, so a smart trade that got unlucky reads differently from a lucky one.

Pure: rows in, grades out. No AI, no outside calls.
"""
from __future__ import annotations

import re
from collections import defaultdict
from statistics import mean
from typing import Any, Iterable, Mapping

WEEKS_PER_SEASON = 14         # regular season weeks (PAR outside them still counts; this only scales cap and projections)
REPLACEMENT_RANK = 0.75       # replacement starter = a low-end starter: the score 3/4 of the way down that week's started list at the position
PROJECTION_WEIGHT = 0.5
PRE_TRADE_WEEKS = 8


def _f(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _money(text: Any) -> float:
    m = re.search(r"-?\d+(?:\.\d+)?", str(text or ""))
    return float(m.group()) if m else 0.0


class League:
    """Who held whom each week, what they scored when started, and the season-level rates."""

    def __init__(self, lineups: Iterable[Mapping[str, Any]], matchups: Iterable[Mapping[str, Any]], salaries: Mapping[tuple[str, int], float],
                 cap_per_team: float = 225.0, drops: Iterable[Mapping[str, Any]] = (), fix=lambda x: x):
        self.started: dict[tuple[str, int, int], tuple[str, float]] = {}  # (player, season, week) -> (team, pts) when started
        self.held: dict[tuple[str, int, int], str] = {}                    # (player, season, week) -> team holding him
        self.pos: dict[str, str] = {}
        by_week: dict[tuple[str, int, int], list[float]] = defaultdict(list)
        self.weeks: set[tuple[int, int]] = set()
        for row in lineups:
            season, week, team = int(row["season"]), int(row["week"]), fix(row.get("owner_name"))
            det = row.get("details") or {}
            if not _f(det.get("points")):
                continue  # a week not played yet (or a team out of the playoffs): nothing happened
            self.weeks.add((season, week))
            for p in det.get("starters") or []:
                pid = str(p.get("id"))
                self.started[(pid, season, week)] = (team, _f(p.get("pts")))
                self.held[(pid, season, week)] = team
                if p.get("pos"):
                    self.pos[pid] = str(p["pos"])
                    if _f(p.get("pts")):  # a starter who didn't play (bye, injury) says nothing about replacement level
                        by_week[(str(p["pos"]), season, week)].append(_f(p.get("pts")))
            for p in det.get("bench") or []:
                pid = str(p.get("id"))
                self.held[(pid, season, week)] = team
                if p.get("pos"):
                    self.pos.setdefault(pid, str(p["pos"]))
        levels: dict[tuple[str, int], list[float]] = defaultdict(list)
        for (pos, season, _), scores in by_week.items():
            ranked = sorted(scores, reverse=True)
            levels[(pos, season)].append(ranked[min(len(ranked) - 1, int(REPLACEMENT_RANK * len(ranked)))])
        self.repl = {k: mean(v) for k, v in levels.items()}
        self.salaries = salaries
        # league rate: started PAR a cap dollar buys = the season's started PAR (scaled to a full season) over every team's cap
        par_by_season: dict[int, float] = defaultdict(float)
        for (pid, season, _), (_, pts) in self.started.items():
            par_by_season[season] += max(0.0, pts - self.repl.get((self.pos.get(pid, ""), season), 0.0))
        teams = {t for (_, _, _), t in self.held.items()}
        weeks_in = defaultdict(int)
        for s_, _ in self.weeks:
            weeks_in[s_] += 1
        budget = max(1.0, cap_per_team * max(1, len(teams)))
        self.rate = {s_: par_by_season[s_] * WEEKS_PER_SEASON / max(weeks_in[s_], 1) / budget for s_ in par_by_season}
        self.drops = {(str(d.get("player_id")), fix(d.get("owner_name"))): (int(d.get("season") or 0), int(d.get("week") or 0))
                      for d in drops if d.get("player_id")}
        # points per win, fitted from regular-season team totals: slope of wins on points for
        totals: dict[tuple[int, str], list[float]] = defaultdict(lambda: [0.0, 0.0])
        for m in matchups:
            if m.get("is_playoff") or m.get("points") is None:
                continue
            t = totals[(int(m["season"]), fix(m["owner_name"]))]
            t[0] += _f(m["points"]); t[1] += 1.0 if m.get("won") is True else 0.0
        pts = [v[0] for v in totals.values()]; wins = [v[1] for v in totals.values()]
        if len(pts) > 2 and max(pts) > min(pts):
            mp, mw = mean(pts), mean(wins)
            cov = sum((p - mp) * (w - mw) for p, w in zip(pts, wins)); var = sum((p - mp) ** 2 for p in pts)
            self.points_per_win = max(20.0, var / cov) if cov > 0 else 60.0
        else:
            self.points_per_win = 60.0
        self.last = max(self.weeks) if self.weeks else (0, 0)

    def rate_for(self, season: int) -> float:
        """That season's rate, else the nearest season we have (cap sent for a season not played yet)."""
        if season in self.rate:
            return self.rate[season]
        return self.rate[min(self.rate, key=lambda s_: abs(s_ - season))] if self.rate else 0.0

    def par(self, pid: str, season: int, week: int) -> float:
        hit = self.started.get((pid, season, week))
        if not hit:
            return 0.0
        return hit[1] - self.repl.get((self.pos.get(pid, ""), season), 0.0)

    def tenure(self, pid: str, team: str, after: tuple[int, int]) -> list[tuple[int, int]]:
        """Weeks from `after` on while `team` held the player without a break (a trade away or a drop ends it)."""
        out = []
        for sw in sorted(w for w in self.weeks if w > after):
            holder = self.held.get((pid, *sw))
            if holder == team:
                out.append(sw)
            elif holder is not None or out:
                break
        return out

    def recent_par_per_week(self, pid: str, before: tuple[int, int], n: int = PRE_TRADE_WEEKS) -> float:
        weeks = [w for w in sorted(self.weeks) if w < before][-n:]
        return sum(self.par(pid, *w) for w in weeks) / len(weeks) if weeks else 0.0


def _piece_value(lg: League, pid: str, team: str, after: tuple[int, int]) -> dict[str, float]:
    weeks = lg.tenure(pid, team, after)
    par = sum(lg.par(pid, *w) for w in weeks)
    seasons = defaultdict(int)
    for s, _ in weeks:
        seasons[s] += 1
    known = sorted((s_, v) for (p_, s_), v in lg.salaries.items() if p_ == pid)
    def salary(season: int) -> float:
        exact = lg.salaries.get((pid, season))
        if exact is not None:
            return exact
        earlier = [v for s_, v in known if s_ <= season]
        return earlier[-1] if earlier else (known[0][1] if known else 0.0)
    cap = sum(salary(s) * min(1.0, n / WEEKS_PER_SEASON) * lg.rate_for(s) for s, n in seasons.items())
    dropped = lg.drops.get((pid, team))
    if dropped and weeks and dropped >= weeks[-1]:
        ds, dw = dropped
        for (p_, season), salary in lg.salaries.items():
            if p_ == pid and season >= ds and salary > 1:
                share = max(0.0, 1 - dw / WEEKS_PER_SEASON) if season == ds else 1.0
                cap += 0.5 * salary * share * lg.rate_for(season)
    still = bool(weeks) and weeks[-1] == lg.last
    proj = 0.0
    if still:
        per_week = lg.recent_par_per_week(pid, (lg.last[0], lg.last[1] + 1))
        left = max(0, WEEKS_PER_SEASON - lg.last[1]) + WEEKS_PER_SEASON
        proj = PROJECTION_WEIGHT * max(0.0, per_week) * left
    return {"par": par, "cap": cap, "proj": proj, "weeks": len(weeks)}


def grade_letter(net_wins: float) -> str:
    for cut, letter in ((1.5, "A+"), (1.0, "A"), (0.6, "A-"), (0.35, "B+"), (0.15, "B"), (-0.15, "C"), (-0.35, "C-"), (-0.6, "D"), (-1.0, "D-")):
        if net_wins >= cut:
            return letter
    return "F"


def grade_trades(trades: Iterable[Mapping[str, Any]], lg: League, drafts: Iterable[Mapping[str, Any]], fix=lambda x: x) -> list[dict[str, Any]]:
    """trades: [{key, season, week, legs: [{kind: player|pick|cap, to, from, player_id?, name, pick_season?, pick_round?,
    original_owner?, amount?, cap_season?}]}] -> each with sides [{owner, wins, grade, par, cap, proj, fair_share, pieces}]."""
    drafted: dict[tuple[int, int, str], Mapping[str, Any]] = {}
    by_round: dict[int, list[float]] = defaultdict(list)
    for d in drafts:
        det = d.get("details") or {}
        if det.get("draft_type") == "auction" or not det.get("round"):
            continue
        key = (int(d["season"]), int(det["round"]), fix(det.get("original_owner") or d.get("owner_name")))
        drafted[key] = d
        if d.get("player_id"):
            v = _piece_value(lg, str(d["player_id"]), fix(d.get("owner_name")), (int(d["season"]), 0))
            by_round[int(det["round"])].append(v["par"] - v["cap"])
    out = []
    for t in trades:
        when = (int(t["season"]), int(t.get("week") or 0))
        sides: dict[str, dict[str, Any]] = {}

        def side(owner: str) -> dict[str, Any]:
            return sides.setdefault(owner, {"owner": owner, "par": 0.0, "cap": 0.0, "proj": 0.0, "fair": 0.0, "pieces": []})

        for leg in t.get("legs") or []:
            to, frm = fix(leg.get("to")), fix(leg.get("from"))
            s = side(to)
            if frm:
                side(frm)
            if leg["kind"] == "player" and leg.get("player_id"):
                pid = str(leg["player_id"])
                v = _piece_value(lg, pid, to, when)
                s["par"] += v["par"]; s["cap"] += v["cap"]; s["proj"] += v["proj"]
                s["fair"] += max(0.0, lg.recent_par_per_week(pid, (when[0], when[1] + 1)))
                s["pieces"].append({"name": leg.get("name"), "par": round(v["par"], 1), "cap": round(v["cap"], 1), "weeks": v["weeks"], "still": v["proj"] > 0})
            elif leg["kind"] == "pick":
                key = (int(leg.get("pick_season") or 0), int(leg.get("pick_round") or 0), fix(leg.get("original_owner")))
                d = drafted.get(key)
                if d and d.get("player_id"):
                    v = _piece_value(lg, str(d["player_id"]), fix(d.get("owner_name")), (int(d["season"]), 0))
                    s["par"] += v["par"]; s["cap"] += v["cap"]; s["proj"] += v["proj"]
                    s["pieces"].append({"name": f"{leg.get('name')} → {d.get('player_name')}", "par": round(v["par"], 1), "cap": round(v["cap"], 1),
                                        "weeks": v["weeks"], "still": v["proj"] > 0})
                else:
                    hist = by_round.get(key[1]) or []
                    guess = PROJECTION_WEIGHT * (mean(hist) if hist else 0.0)
                    s["proj"] += max(0.0, guess)
                    s["pieces"].append({"name": f"{leg.get('name')} (not drafted yet)", "par": 0.0, "cap": 0.0, "weeks": 0, "still": True})
                s["fair"] += max(0.0, mean(by_round.get(key[1]) or [0.0]) / (2 * WEEKS_PER_SEASON))
            elif leg["kind"] == "cap":
                season = int(leg.get("cap_season") or when[0])
                value = _money(leg.get("amount")) * lg.rate_for(season)
                s["par"] += value  # only what each side received counts, so the sender's loss shows in the comparison
                s["pieces"].append({"name": f"${_money(leg.get('amount')):g} cap", "par": round(value, 1), "cap": 0.0, "weeks": 0, "still": False})
        if len(sides) < 2:
            continue
        nets = {o: v["par"] - v["cap"] + v["proj"] for o, v in sides.items()}
        # fair at the time needs a track record on both sides (a rookie-only or offseason side has none to compare)
        total_fair = sum(v["fair"] for v in sides.values()) if all(v["fair"] > 0 for v in sides.values()) else 0.0
        result = []
        for o, v in sides.items():
            others = [n for k, n in nets.items() if k != o]
            net_wins = (nets[o] - (mean(others) if others else 0.0)) / lg.points_per_win
            result.append({"owner": o, "wins": round(net_wins, 2), "grade": grade_letter(net_wins), "par": round(v["par"], 1), "cap": round(v["cap"], 1),
                           "proj": round(v["proj"], 1), "fair_share": round(v["fair"] / total_fair, 2) if total_fair > 0 else None,
                           "settling": v["proj"] > abs(v["par"] - v["cap"]), "pieces": v["pieces"]})
        out.append({"key": t["key"], "season": when[0], "week": when[1], "sides": result})
    return out


def trades_from_events(events: Iterable[Mapping[str, Any]], fix=lambda x: x) -> list[dict[str, Any]]:
    """league_history_events trade legs (one row per player/pick, details shared) -> trades with typed legs."""
    by: dict[str, dict[str, Any]] = {}
    for e in events:
        if e.get("kind") != "trade":
            continue
        det = e.get("details") or {}
        key = str(e.get("occurred_at") or e.get("event_id"))
        t = by.setdefault(key, {"key": key, "season": e.get("season"), "week": e.get("week") or 0, "legs": [], "_seen": set()})
        if e.get("player_id") and e.get("position") != "PICK":
            frm = next((p.get("from") for p in det.get("players") or [] if p.get("player") == e.get("player_name")), None)
            leg = ("player", str(e["player_id"]))
            if leg not in t["_seen"]:
                t["_seen"].add(leg)
                t["legs"].append({"kind": "player", "player_id": str(e["player_id"]), "name": e.get("player_name"), "to": e.get("owner_name"), "from": frm})
        if "_detail_done" not in t:
            t["_detail_done"] = True
            for p in det.get("picks") or []:
                m = re.match(r"(\d{4})\s*R(\d+)", str(p.get("pick") or ""))
                if m:
                    t["legs"].append({"kind": "pick", "pick_season": int(m.group(1)), "pick_round": int(m.group(2)), "original_owner": p.get("original_owner"),
                                      "name": f"{m.group(1)} round {m.group(2)} pick", "to": p.get("to"), "from": p.get("from")})
            for f in det.get("faab") or []:
                if isinstance(f, dict) and f.get("to"):
                    t["legs"].append({"kind": "cap", "amount": f.get("amount"), "cap_season": f.get("season"), "to": f.get("to"), "from": f.get("from")})
    for t in by.values():
        t.pop("_seen", None); t.pop("_detail_done", None)
    return list(by.values())
