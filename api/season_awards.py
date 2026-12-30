"""History > Awards: the twelve end-of-season awards, worked out from our own tables for every finished season.

One unit for every award that weighs value: points a player scored in a STARTING slot above a basic starter at his
position that week (api.trade_grades.League.par), minus what his salary cost (salary x the league's going rate x the
share of the season he was held). Points per win comes from our own standings, so "wins added" = points / that.

Rules (Tommy, Dec 2026):
- MVP: started points, regular season. Runner-up shown.
- Playoff MVP: the champion's player with the most points over a basic starter at his position, playoff weeks.
- Rookie of the Year: started points by a rookie, regular season.
- Best Contract: contracts NEW this season (auction, FA auction, waiver, rookie draft), value minus salary.
- Worst Contract: new contracts of $10+, no rookie-draft deals, ranked by cap dollars wasted.
- Waiver Steal: started points for the team after the pickup.
- Trade of the Year: own gain PER WEEK since the trade (players received only, this season only, playoff weeks count,
  at least 3 weeks).
- Fleeced: the most lopsided trade this season, named for the side that lost.
- Highest Score / Dud: best and worst team week, with that week's best or worst starter.
- Shotgun King: most last-place weeks (weeks every team played); a tie names everyone.
- Manager of the Year: auction + lineups + finish + trades + waivers + rookies, graded on a fixed scale.

A season shows once its champion is known AND its reveal time has passed (the Tuesday after the final, 9 AM Mountain),
so the push alert and the page open together. build() is pure: rows in, view out.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import mean
from typing import Any, Callable, Iterable, Mapping

from api import trade_grades as tg

WORST_MIN_SALARY = 10.0
TRADE_MIN_WEEKS = 3
FINISH_PTS_PER_PLACE = 20.0
REVEAL_HOUR_UTC = 16  # 9 AM Mountain
PARTS = [("auction", "AUCTION", "AUC"), ("lineups", "LINEUPS", "LINE"), ("finish", "FINISH", "FIN"), ("trades", "TRADES", "TRD"),
         ("waivers", "WAIVERS", "WAIV"), ("rookies", "ROOKIES", "RKIE")]


def _f(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _first(name: Any) -> str:
    return str(name or "").split(" ")[0]


def _ts(x: Any) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(x).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def season_opener(season: int) -> date:
    """NFL opener: the Thursday after Labor Day."""
    first = date(season, 9, 1)
    return first + timedelta(days=(0 - first.weekday()) % 7) + timedelta(days=3)


def reveal_at(season: int, last_week: int) -> datetime:
    """The Tuesday after the last week's Monday game, 9 AM Mountain."""
    day = season_opener(season) + timedelta(days=(last_week - 1) * 7 + 5)
    return datetime(day.year, day.month, day.day, REVEAL_HOUR_UTC, tzinfo=timezone.utc)


def overall_grade(wins: float) -> str:
    """Manager of the Year: fixed scale in wins added (not a curve)."""
    for cut, letter in ((3, "A+"), (2, "A"), (1.5, "A-"), (1, "B+"), (0.6, "B"), (0.3, "B-"), (0.1, "C+"), (-0.1, "C"), (-0.3, "C-"),
                        (-0.6, "D+"), (-1, "D"), (-1.5, "D-")):
        if wins >= cut:
            return letter
    return "F"


def _pts(v: float) -> str:
    return f"{v:.1f}"


def _signed(v: float, digits: int = 1) -> str:
    return f"{'+' if v >= 0 else '−'}{abs(v):.{digits}f}"


def _weeks_list(ws: Iterable[int]) -> str:
    return ", ".join(str(w) for w in sorted(ws))


class Season:
    def __init__(self, season: int, *, games: list[dict[str, Any]], place: Mapping[str, int], table: list[dict[str, Any]],
                 events: list[Mapping[str, Any]], lineups: Mapping[tuple[int, int, str], Mapping[str, Any]], lg: tg.League,
                 name: Callable[[str], str], rookies: set[str], salary_of: Callable[[str, int, Any, str], float | None], fix=lambda x: x):
        self.fix = fix
        self.s, self.lg, self.name, self.rookies, self.salary_of = season, lg, name, rookies, salary_of
        self.games = [m for m in games if m["season"] == season and m["points"] is not None]
        self.place, self.table, self.lineups = place, table, lineups
        self.events = events
        self.ev = [e for e in events if e.get("season") == season]
        reg = [m["week"] for m in self.games if not m["is_playoff"]]
        self.reg_last = max(reg) if reg else 14
        self.po_weeks = sorted({m["week"] for m in self.games if m["is_playoff"]})
        self.weeks = sorted(w for s, w in lg.weeks if s == season)
        self.rate = lg.rate_for(season)
        self.ppw = lg.points_per_win
        self.owners = sorted({m["owner_name"] for m in self.games})

    # ---------- helpers
    def pos(self, pid: str) -> str:
        return self.lg.pos.get(pid, "")

    def starts(self, weeks: Iterable[int], owner: str | None = None) -> dict[str, list[tuple[str, int, float]]]:
        """player -> [(owner, week, started pts)] for these weeks."""
        ws = set(weeks)
        out: dict[str, list[tuple[str, int, float]]] = defaultdict(list)
        for (pid, s, w), (team, pts) in self.lg.started.items():
            if s == self.s and w in ws and (owner is None or team == owner):
                out[pid].append((team, w, pts))
        return out

    def team_of(self, rows: list[tuple[str, int, float]]) -> str:
        counts: dict[str, int] = defaultdict(int)
        for team, _, _ in rows:
            counts[team] += 1
        return max(counts, key=lambda t: (counts[t], max(w for o, w, _ in rows if o == t)))

    def cost(self, salary: float, n_weeks: int) -> float:
        return salary * self.rate * n_weeks / tg.WEEKS_PER_SEASON

    def held_weeks(self, pid: str, owner: str, after_week: int) -> list[int]:
        return [w for s, w in self.lg.tenure(pid, owner, (self.s, after_week)) if s == self.s]

    # ---------- player awards
    def _top_started(self, pool: Callable[[str], bool], label: str, key: str, icon: str) -> dict[str, Any] | None:
        st = self.starts(range(1, self.reg_last + 1))
        tot = {pid: sum(p for _, _, p in rows) for pid, rows in st.items() if pool(pid)}
        order = sorted(tot, key=lambda p: -tot[p])
        if not order:
            return None
        def who(pid: str) -> dict[str, Any]:
            return dict(name=self.name(pid), team=f"{self.pos(pid)} · {_first(self.team_of(st[pid]))}", value=_pts(tot[pid]), player_id=pid)
        win = who(order[0]); win["detail"] = f"Points in the lineup, weeks 1-{self.reg_last}"
        out = dict(key=key, icon=icon, label=label, win=win)
        if len(order) > 1:
            r = who(order[1]); r["detail"] = r.pop("team")
            out["runner"] = r
        return out

    def mvp(self) -> dict[str, Any] | None:
        return self._top_started(lambda p: True, "MVP", "mvp", "⭐")

    def roy(self) -> dict[str, Any] | None:
        return self._top_started(lambda p: p in self.rookies, "ROOKIE OF THE YEAR", "roy", "🌱")

    def playoff_mvp(self) -> dict[str, Any] | None:
        champ = next((o for o, p in self.place.items() if p == 1), None)
        if not champ or not self.po_weeks:
            return None
        st = self.starts(self.po_weeks, champ)
        par = {pid: sum(self.lg.par(pid, self.s, w) for _, w, _ in rows) for pid, rows in st.items()}
        if not par:
            return None
        pid = max(par, key=lambda p: par[p])
        span = f"weeks {self.po_weeks[0]}-{self.po_weeks[-1]}" if len(self.po_weeks) > 1 else f"week {self.po_weeks[0]}"
        return dict(key="pmvp", icon="🏆", label="PLAYOFF MVP",
                    win=dict(name=self.name(pid), team=f"{self.pos(pid)} · {_first(champ)}", value=_signed(par[pid]),
                             detail=f"Over a basic {self.pos(pid) or 'starter'}, {span}", player_id=pid))

    # ---------- new contracts
    def new_contracts(self) -> list[dict[str, Any]]:
        out, seen = [], set()
        for e in sorted(self.ev, key=lambda e: str(e.get("occurred_at") or "")):
            kind, det = e.get("kind"), e.get("details") or {}
            if kind not in ("draft_pick", "waiver", "add") or not e.get("player_id"):
                continue
            pid, owner = str(e["player_id"]), e["owner_name"]
            if (pid, owner) in seen:
                continue
            seen.add((pid, owner))
            pre = kind == "draft_pick" or _preseason(e)
            if kind == "draft_pick":
                how = "AUCTION" if det.get("draft_type") == "auction" or det.get("auction_amount") else "ROOKIE DRAFT"
                salary = _f(det.get("auction_amount")) if how == "AUCTION" else _f(e.get("contract_salary"))
            else:
                how = "FA AUCTION" if pre else "WAIVER"
                salary = _f(e.get("contract_salary")) or _f(e.get("faab_bid"))
            signed = self.salary_of(pid, self.s, e.get("occurred_at"), how)
            if signed is not None:
                salary = signed
            elif kind != "draft_pick":
                salary = max(1.0, _f(e.get("faab_bid")))
            week = 0 if pre else max(0, int(e.get("week") or 1) - 1)
            # the contract's whole season, whoever held it after signing (a trade doesn't reset it)
            weeks = [w for w in self.weeks if w > week and self.lg.held.get((pid, self.s, w))]
            par = sum(self.lg.par(pid, self.s, w) for w in weeks)
            pts = sum(self.lg.started.get((pid, self.s, w), ("", 0.0))[1] for w in weeks)
            worth = par / self.rate if self.rate else 0.0
            mine = self.held_weeks(pid, owner, week)
            own_par = sum(self.lg.par(pid, self.s, w) for w in mine)
            own_pts = sum(self.lg.started.get((pid, self.s, w), ("", 0.0))[1] for w in mine)
            out.append(dict(pid=pid, owner=owner, how=how, salary=salary, pts=pts, par=par, worth=worth, gain=worth - salary,
                            week=int(e.get("week") or 0), bid=_f(e.get("faab_bid")), own_net=own_par - self.cost(salary, len(mine)),
                            own_pts=own_pts))
        return out

    def _contract_row(self, c: Mapping[str, Any], best: bool) -> dict[str, Any]:
        return dict(name=self.name(c["pid"]), who=f"{self.pos(c['pid'])} · {_first(c['owner'])}", salary=f"${c['salary']:g}",
                    pts=f"{c['pts']:.1f} pts", value=f"worth ~${max(0.0, c['worth']):.0f}" if best else f"${max(0.0, -c['gain']):.0f} wasted",
                    player_id=c["pid"])

    def contracts(self, acq: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        best = sorted([c for c in acq if c["gain"] > 0], key=lambda c: -c["gain"])[:5]
        worst = sorted([c for c in acq if c["salary"] >= WORST_MIN_SALARY and c["how"] != "ROOKIE DRAFT" and c["gain"] < -0.5], key=lambda c: c["gain"])[:5]
        return best, worst

    def contract_awards(self, best: list[dict[str, Any]], worst: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        if best:
            c = best[0]
            out.append(dict(key="best", sheet="contracts", icon="💰", label="BEST CONTRACT",
                            win=dict(name=self.name(c["pid"]), team=f"{self.pos(c['pid'])} · {_first(c['owner'])}", value=f"${c['salary']:g}",
                                     detail=f"{c['pts']:.1f} pts · worth about ${max(0.0, c['worth']):.0f}", tag=c["how"], player_id=c["pid"])))
        if worst:
            c = worst[0]
            out.append(dict(key="worst", sheet="contracts", icon="🧾", label="WORST CONTRACT",
                            win=dict(name=self.name(c["pid"]), team=f"{self.pos(c['pid'])} · {_first(c['owner'])}", value=f"${c['salary']:g}",
                                     detail=f"${max(0.0, -c['gain']):.0f} of cap wasted · {c['pts']:.1f} pts", tag=c["how"], player_id=c["pid"])))
        return out

    def waiver_steal(self, acq: list[dict[str, Any]]) -> dict[str, Any] | None:
        pool = [c for c in acq if c["how"] == "WAIVER"]
        if not pool:
            return None
        c = max(pool, key=lambda c: c["own_pts"])
        return dict(key="waiver", icon="🎣", label="WAIVER STEAL",
                    win=dict(name=self.name(c["pid"]), team=f"{self.pos(c['pid'])} · {_first(c['owner'])}", value=_pts(c["own_pts"]),
                             detail=f"Picked up week {c['week']} for ${c['bid']:g}", player_id=c["pid"]))

    # ---------- trades (this season only, players received only)
    def _salary(self, pid: str) -> float:
        exact = self.lg.salaries.get((pid, self.s))
        if exact is not None:
            return exact
        known = sorted((s, v) for (p, s), v in self.lg.salaries.items() if p == pid)
        earlier = [v for s, v in known if s <= self.s]
        return earlier[-1] if earlier else (known[0][1] if known else 0.0)

    def trades(self) -> list[dict[str, Any]]:
        out = []
        for t in tg.trades_from_events(self.events):
            if int(t.get("season") or 0) != self.s:
                continue
            wk = int(t.get("week") or 0)
            n = len([w for w in self.weeks if w > wk])
            sides: dict[str, dict[str, Any]] = {}
            for leg in t["legs"]:
                to, frm = self.fix(leg.get("to")) or None, self.fix(leg.get("from")) or None
                if not to:
                    continue
                side = sides.setdefault(to, dict(owner=to, net=0.0, gets=[], players=[]))
                if frm:
                    sides.setdefault(frm, dict(owner=frm, net=0.0, gets=[], players=[]))
                if leg["kind"] == "player" and leg.get("player_id"):
                    pid = str(leg["player_id"])
                    ws = self.held_weeks(pid, to, wk)
                    par = sum(self.lg.par(pid, self.s, w) for w in ws)
                    pts = sum(self.lg.started.get((pid, self.s, w), ("", 0.0))[1] for w in ws)
                    side["net"] += par - self.cost(self._salary(pid), len(ws))
                    side["gets"].append(leg.get("name") or self.name(pid))
                    side["players"].append(dict(pid=pid, name=leg.get("name") or self.name(pid), pts=pts, salary=self._salary(pid)))
                elif leg["kind"] == "pick":
                    side["gets"].append(f"{leg.get('pick_season')} {_ordinal(int(leg.get('pick_round') or 0))}")
                elif leg["kind"] == "cap":
                    side["gets"].append(f"${tg._money(leg.get('amount')):g} cap")
            if len(sides) >= 2:
                out.append(dict(week=wk, n=n, sides=list(sides.values())))
        return out

    def trade_awards(self, trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        rows = [(s["net"] / t["n"], s, t) for t in trades if t["n"] >= TRADE_MIN_WEEKS for s in t["sides"]]
        if rows:
            per, s, t = max(rows, key=lambda r: r[0])
            out.append(dict(key="trade", icon="🤝", label="TRADE OF THE YEAR",
                            win=dict(name=_first(s["owner"]), value=_signed(per), detail=f"pts a week · week {t['week']}"),
                            pieces=[dict(owner=_first(x["owner"]), gets=x["gets"], tone="good" if x is s else "even") for x in t["sides"]]))
        gaps = [(max(x["net"] for x in t["sides"]) - min(x["net"] for x in t["sides"]), t) for t in trades]
        if gaps:
            _, t = max(gaps, key=lambda g: g[0])
            loser = min(t["sides"], key=lambda x: x["net"])
            star = max(loser["players"], key=lambda p: p["salary"], default=None)
            win = dict(name=_first(loser["owner"]), value=_pts(star["pts"]) if star else _signed(loser["net"]),
                       detail=f"pts from {star['name']} since week {t['week']}" if star else f"pts since week {t['week']}")
            out.append(dict(key="fleeced", icon="🐑", label="FLEECED", win=win,
                            pieces=[dict(owner=_first(x["owner"]), gets=x["gets"], tone="bad" if x is loser else "good")
                                    for x in sorted(t["sides"], key=lambda x: x is not loser)]))
        return out

    # ---------- weekly
    def _starter(self, owner: str, week: int, worst: bool) -> str:
        r = self.lineups.get((self.s, week, owner)) or {}
        st = (r.get("details") or {}).get("starters") or []
        if not st:
            return ""
        p = (min if worst else max)(st, key=lambda p: _f(p.get("pts")))
        return f" · {self.name(str(p.get('id')))} {_f(p.get('pts')):.1f}"

    def weekly(self) -> list[dict[str, Any]]:
        def real(m: Mapping[str, Any]) -> bool:  # a commissioner-set score (a penalty) isn't a real week
            r = self.lineups.get((self.s, m["week"], m["owner_name"]))
            lp = _f((r or {}).get("details", {}).get("points")) if r else None
            return lp is None or abs(lp - _f(m["points"])) <= 1
        done = [m for m in self.games if _f(m["points"]) > 0 and real(m)]
        if not done:
            return []
        hi = max(done, key=lambda m: m["points"]); lo = min(done, key=lambda m: m["points"])
        out = [dict(key="high", icon="🔥", label="HIGHEST SCORE", win=dict(name=_first(hi["owner_name"]), value=_pts(hi["points"]),
                    detail=f"Week {hi['week']} vs {_first(hi.get('opponent_name'))}{self._starter(hi['owner_name'], hi['week'], False)}")),
               dict(key="dud", icon="💤", label="DUD OF THE YEAR", win=dict(name=_first(lo["owner_name"]), value=_pts(lo["points"]),
                    detail=f"Week {lo['week']} vs {_first(lo.get('opponent_name'))}{self._starter(lo['owner_name'], lo['week'], True)}"))]
        byw: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for m in done:
            byw[m["week"]].append(m)
        full = max(len(v) for v in byw.values())
        last: dict[str, list[int]] = defaultdict(list)
        for w, ms in byw.items():
            if len(ms) < full:
                continue  # a playoff week with byes isn't a last place for anyone
            low = min(m["points"] for m in ms)
            for m in ms:
                if m["points"] == low:
                    last[m["owner_name"]].append(w)
        if last:
            top = max(len(v) for v in last.values())
            kings = sorted((o for o, v in last.items() if len(v) == top), key=lambda o: min(last[o]))
            names = " & ".join(_first(o) for o in kings)
            detail = " · ".join(f"{_first(o)} wks {_weeks_list(last[o])}" for o in kings) if len(kings) > 1 else f"Weeks {_weeks_list(last[kings[0]])}"
            out.append(dict(key="shotgun", icon="🍺", label="SHOTGUN KING", win=dict(name=names, value=str(top), detail=detail)))
        return out

    # ---------- Manager of the Year
    def managers(self, acq: list[dict[str, Any]], trades: list[dict[str, Any]], drafts: list[Mapping[str, Any]],
                 drafter: Mapping[str, str]) -> list[dict[str, Any]]:
        part: dict[str, dict[str, float]] = {o: defaultdict(float) for o in self.owners}
        for c in acq:
            if c["owner"] not in part:
                continue
            if c["how"] in ("AUCTION", "FA AUCTION"):
                part[c["owner"]]["auction"] += c["own_net"]
            elif c["how"] == "WAIVER":
                part[c["owner"]]["waivers"] += c["own_net"]
        for t in trades:
            for s in t["sides"]:
                if s["owner"] in part:
                    part[s["owner"]]["trades"] += s["net"] - sum(x["net"] for x in t["sides"] if x is not s)
        lost: dict[str, float] = defaultdict(float)
        for (s, w, o), r in self.lineups.items():
            if s == self.s and o in part and (s, w) in self.lg.weeks:
                d = r.get("details") or {}
                if _f(d.get("points")):
                    lost[o] += _f(d.get("best")) - _f(d.get("points"))
        if lost:
            avg = mean(lost.values())
            for o in lost:
                part[o]["lineups"] = avg - lost[o]
        # rookies: our own rookie-draft picks (any draft up to this one), while the drafter still has them; positive-only
        for pid, owner in drafter.items():
            if owner not in part:
                continue
            ws = [w for w in self.weeks if self.lg.held.get((pid, self.s, w)) == owner]
            if not ws:
                continue
            sal = self.salary_of(pid, self.s, None, "ROOKIE") or self._salary(pid) or 1.0
            v = sum(self.lg.par(pid, self.s, w) for w in ws) - self.cost(sal, len(ws))
            part[owner]["rookies"] += max(0.0, v)
        n = len(self.table) or len(self.owners)
        mid = (n + 1) / 2
        for row in self.table:
            o = row["name"]
            if o not in part:
                continue
            pts = (mid - row["rank"]) * FINISH_PTS_PER_PLACE
            if self.place.get(o):  # playoff teams: the average of regular-season place and final place
                pts = (pts + (mid - self.place[o]) * FINISH_PTS_PER_PLACE) / 2
            part[o]["finish"] = pts
        rows = []
        for o, p in part.items():
            total = sum(p[k] for k, _, _ in PARTS)
            rows.append(dict(owner=o, name=_first(o), total=total, grade=overall_grade(total / self.ppw),
                             parts=[tg.grade_letter(p[k] / self.ppw) for k, _, _ in PARTS], raw={k: round(p[k], 1) for k, _, _ in PARTS}))
        rows.sort(key=lambda r: -r["total"])
        return rows

    def build(self, drafts: list[Mapping[str, Any]], drafter: Mapping[str, str]) -> dict[str, Any]:
        acq = self.new_contracts()
        trades = self.trades()
        best, worst = self.contracts(acq)
        mgrs = self.managers(acq, trades, drafts, drafter)
        top = mgrs[0] if mgrs else None
        moy = None
        if top:
            runner = " · ".join(f"{m['name']} {m['grade']}" for m in mgrs[1:3])
            moy = dict(name=top["name"], team=top["owner"], grade=top["grade"],
                       score=f"{_signed(top['total'], 0)} pts · about {top['total'] / self.ppw:.1f} wins added",
                       parts=[[label, g] for (_, label, _), g in zip(PARTS, top["parts"])], runner=runner)
        big = [a for a in (self.mvp(), self.playoff_mvp(), self.roy()) if a]
        moves = self.trade_awards(trades) + [a for a in (self.waiver_steal(acq),) if a]
        groups = [dict(title="THE BIG ONES", awards=big), dict(title="MONEY", awards=self.contract_awards(best, worst)),
                  dict(title="MOVES", awards=moves), dict(title="WEEKLY", awards=self.weekly())]
        return dict(season=self.s, moy=moy, columns=[c for _, _, c in PARTS],
                    managers=[dict(name=m["name"], grade=m["grade"], pts=_signed(m["total"], 0), parts=m["parts"]) for m in mgrs],
                    groups=[g for g in groups if g["awards"]],
                    contracts=dict(best=[self._contract_row(c, True) for c in best], worst=[self._contract_row(c, False) for c in worst]),
                    weeks=dict(regular=self.reg_last, playoffs=self.po_weeks))


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _preseason(e: Mapping[str, Any]) -> bool:
    when = str(e.get("occurred_at") or "")[:10]
    try:
        return date.fromisoformat(when) < season_opener(int(e.get("season")))
    except (TypeError, ValueError):
        return False


def salary_finder(agreements: Iterable[Mapping[str, Any]], contract_seasons: Iterable[Mapping[str, Any]]):
    """The salary a new contract actually signed for: the agreement signed that season closest in time to the move (an
    event's own contract_salary can still be the player's old deal), else the season's imported contract."""
    by_contract: dict[str, dict[int, float]] = defaultdict(dict)
    for s in contract_seasons:
        if s.get("obligation_status") == "voided":
            continue
        by_contract[str(s["contract_id"])][int(s["season"])] = _f(s.get("salary"))
    signed: dict[tuple[str, int], list[tuple[datetime, float]]] = defaultdict(list)
    season_salary: dict[tuple[str, int], float] = {}
    for a in agreements:
        pid = str(a.get("sleeper_player_id") or "")
        seasons = by_contract.get(str(a.get("id"))) or {}
        if not pid or not seasons:
            continue
        for season, sal in seasons.items():
            season_salary.setdefault((pid, season), sal)
        if a.get("origin") == "signed" and a.get("signed_season"):
            ss = int(a["signed_season"])
            when = _ts(a.get("created_at"))
            if when:
                signed[(pid, ss)].append((when, seasons.get(ss, seasons[min(seasons)])))

    def find(pid: str, season: int, when: Any, how: str) -> float | None:
        if how == "ROOKIE":
            return season_salary.get((pid, season))
        t = _ts(when)
        near = signed.get((pid, season)) or []
        if t and near:
            at, sal = min(near, key=lambda x: abs((x[0] - t).total_seconds()))
            if abs((at - t).total_seconds()) <= 5 * 86400:
                return sal
        return None
    return find


def build(*, games: list[dict[str, Any]], place: Mapping[int, Mapping[str, int]], tables: Mapping[int, list[dict[str, Any]]],
          events: list[Mapping[str, Any]], lineups: list[Mapping[str, Any]], matchups: list[Mapping[str, Any]], cap_per_team: float,
          names: Mapping[str, str], rookie_year: Mapping[str, int], agreements: Iterable[Mapping[str, Any]] = (),
          contract_seasons: Iterable[Mapping[str, Any]] = (), draft_results: Iterable[Mapping[str, Any]] = (), fix=lambda x: x,
          now: datetime | None = None, preview: bool = False) -> list[dict[str, Any]]:
    """Every season whose champion is known and whose reveal time has passed, newest first (preview=True: all decided)."""
    now = now or datetime.now(timezone.utc)
    final_week = {}
    for m in games:
        if m.get("won") is not None:
            final_week[m["season"]] = max(final_week.get(m["season"], 0), m["week"])
    last_week = {}
    for m in games:
        last_week[m["season"]] = max(last_week.get(m["season"], 0), m["week"])
    show = [s for s in sorted(final_week, reverse=True)
            if 1 in (place.get(s) or {}).values() and (preview or now >= reveal_at(s, last_week[s]))]
    if not show:
        return []
    events = [{**e, "owner_name": fix(e.get("owner_name"))} for e in events]
    lu_rows: dict[tuple[int, int, str], Mapping[str, Any]] = {}
    for r in lineups:
        s, w = int(r["season"]), int(r["week"])
        if w <= final_week.get(s, 0):  # a week still being played (or not yet) says nothing
            lu_rows[(s, w, fix(r.get("owner_name")))] = {**r, "owner_name": fix(r.get("owner_name"))}
    pay: dict[tuple[str, int], float] = {}
    for e in events:
        if e.get("player_id") and e.get("contract_salary") is not None and e.get("season"):
            pay.setdefault((str(e["player_id"]), int(e["season"])), _f(e["contract_salary"]))
    lg = tg.League(list(lu_rows.values()), matchups, pay, cap_per_team=cap_per_team, drops=[e for e in events if e.get("kind") == "drop"], fix=fix)
    salary_of = salary_finder(agreements, contract_seasons)
    drafts = [e for e in events if e.get("kind") == "draft_pick"]
    pick_owner: dict[str, tuple[int, str]] = {}
    for e in drafts:
        det = e.get("details") or {}
        if e.get("player_id") and det.get("round") and det.get("draft_type") != "auction" and not det.get("auction_amount"):
            pick_owner[str(e["player_id"])] = (int(e["season"]), e["owner_name"])
    for r in draft_results:
        if r.get("player_id"):
            pick_owner[str(r["player_id"])] = (int(r["season"]), fix(r.get("owner_name")))
    nm = lambda pid: names.get(str(pid)) or next((e.get("player_name") for e in events if str(e.get("player_id")) == str(pid) and e.get("player_name")), None) or "Player"
    name_cache: dict[str, str] = {}
    def name(pid: str) -> str:
        if pid not in name_cache:
            name_cache[pid] = nm(pid)
        return name_cache[pid]
    out = []
    for s in show:
        rookies = {pid for pid, y in rookie_year.items() if y == s} | {pid for pid, (y, _) in pick_owner.items() if y == s}
        drafter = {pid: o for pid, (y, o) in pick_owner.items() if y <= s}
        season = Season(s, games=games, place=place.get(s) or {}, table=tables.get(s) or [], events=events, lineups=lu_rows, lg=lg,
                        name=name, rookies=rookies, salary_of=salary_of, fix=fix)
        out.append(season.build(drafts, drafter))
    return out
