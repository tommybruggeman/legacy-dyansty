"""League History (app Settings > History, website History page): every season since the league began, built only
from our own tables, so it fills itself in as each season ends.

- league_matchups: every game (regular season + playoffs), Sleeper's official score for Sleeper seasons (a commissioner
  correction wins), ours once the league runs in the app.
- league_season_results: each finished season's final places and the champion's title roster (pipeline/league_history).
- league_history_events: trades and rookie draft picks.

build() is pure (rows in, view out) so the app endpoint and the website page share it.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable, Mapping

PLACE_ORDER = "QBRBWRTEK"


def _f(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def name_fixer(teams: Iterable[Mapping[str, Any]]):
    """Older rows can carry 'Roster N' (before the owner was linked): map it through league_teams.sleeper_roster_id."""
    by_roster = {int(t["sleeper_roster_id"]): str(t["owner_name"]) for t in teams if t.get("sleeper_roster_id") and t.get("owner_name")}

    def fix(name: Any) -> str:
        text = str(name or "")
        if text.startswith("Roster "):
            try:
                return by_roster.get(int(text.split()[1]), text)
            except ValueError:
                return text
        return text
    return fix


def _tables(games: list[dict[str, Any]], seasons: list[int]) -> dict[int, list[dict[str, Any]]]:
    reg: dict[int, dict[str, dict[str, float]]] = {s: defaultdict(lambda: dict(sp=0, w=0, l=0, t5=0, pf=0.0, pa=0.0)) for s in seasons}
    for m in games:
        if m["is_playoff"]:
            continue
        r = reg[m["season"]][m["owner_name"]]
        r["sp"] += _f(m.get("standing_points")); r["w"] += m.get("won") is True; r["l"] += m.get("won") is False
        r["t5"] += bool(m.get("top_scorer_bonus")); r["pf"] += m["points"]; r["pa"] += _f(m.get("opponent_points"))
    out = {}
    for s in seasons:
        order = sorted(reg[s].items(), key=lambda x: (-x[1]["sp"], -x[1]["pf"]))
        out[s] = [dict(rank=i + 1, name=n, sp=int(r["sp"]), w=int(r["w"]), l=int(r["l"]), t5=int(r["t5"]), pf=round(r["pf"], 1),
                       pa=round(r["pa"], 1), playoff=None) for i, (n, r) in enumerate(order)]
    return out


def _wk(m: Mapping[str, Any]) -> str:
    return f"{m['season']} wk {m['week']}{' (playoffs)' if m['is_playoff'] else ''}"


def _records(games: list[dict[str, Any]], tables: Mapping[int, list[dict[str, Any]]], names: list[str]) -> list[dict[str, Any]]:
    played = [m for m in games if m.get("opponent_name") and m.get("opponent_points") is not None]
    if not played:
        return []
    rec = lambda label, m, value, detail: dict(label=label, name=m["owner_name"], value=value, detail=detail)
    wins = [m for m in played if m.get("won") is True]
    losses = [m for m in played if m.get("won") is False]
    hi = max(played, key=lambda m: m["points"])
    lo = min(played, key=lambda m: m["points"])
    out = [rec("Highest score", hi, f"{hi['points']:.1f}", f"{_wk(hi)} vs {hi['opponent_name']}"),
           rec("Lowest score", lo, f"{lo['points']:.1f}", f"{_wk(lo)} vs {lo['opponent_name']}")]
    if wins:
        blow = max(wins, key=lambda m: m["points"] - m["opponent_points"])
        close = min(wins, key=lambda m: m["points"] - m["opponent_points"])
        out += [rec("Biggest blowout", blow, f"+{blow['points'] - blow['opponent_points']:.1f}",
                    f"{blow['points']:.1f} to {blow['opponent_points']:.1f} vs {blow['opponent_name']}, {_wk(blow)}"),
                rec("Closest win", close, f"+{close['points'] - close['opponent_points']:.2f}",
                    f"{close['points']:.2f} to {close['opponent_points']:.2f} vs {close['opponent_name']}, {_wk(close)}")]
    if losses:
        hl = max(losses, key=lambda m: m["points"])
        out.append(rec("Highest score in a loss", hl, f"{hl['points']:.1f}", f"lost to {hl['opponent_name']} ({hl['opponent_points']:.1f}), {_wk(hl)}"))
    best = None
    for n in names:
        cur = 0
        for m in [g for g in games if g["owner_name"] == n and not g["is_playoff"]]:
            cur = cur + 1 if m.get("won") is True else 0
            if cur and (best is None or cur > best[0]):
                best = (cur, n, m)
    if best:
        out.append(dict(label="Longest win streak", name=best[1], value=f"{best[0]} straight", detail=f"through {best[2]['season']} wk {best[2]['week']}"))
    flat = [(s, r) for s, rows in tables.items() for r in rows]
    if flat:
        bs = max(flat, key=lambda x: x[1]["sp"]); bp = max(flat, key=lambda x: x[1]["pf"]); bt = max(flat, key=lambda x: x[1]["t5"])
        out += [dict(label="Most standing points, season", name=bs[1]["name"], value=str(bs[1]["sp"]), detail=f"{bs[0]} ({bs[1]['w']}-{bs[1]['l']}, {bs[1]['t5']} top-5 weeks)"),
                dict(label="Most points, season", name=bp[1]["name"], value=f"{bp[1]['pf']:,.0f}", detail=str(bp[0])),
                dict(label="Most top-5 weeks, season", name=bt[1]["name"], value=str(bt[1]["t5"]), detail=str(bt[0]))]
    return out


def _moves(events: Iterable[Mapping[str, Any]], fix) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    trades: dict[str, dict[str, Any]] = {}
    drafts: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in events:
        det = e.get("details") or {}
        if e.get("kind") == "trade":
            key = str(e.get("occurred_at") or e.get("event_id"))
            if key in trades:
                continue
            sides: dict[str, list[str]] = defaultdict(list)
            for p in det.get("players") or []:
                sides[fix(p.get("to"))].append(f"{p.get('player')} ({p.get('position')})")
            for p in det.get("picks") or []:
                sides[fix(p.get("to"))].append(f"{str(p.get('pick') or '').replace(' R', ' round ')} pick")
            for f in det.get("faab") or []:
                if isinstance(f, dict) and f.get("to"):
                    sides[fix(f["to"])].append(str(f.get("amount")))
            if sides:
                trades[key] = dict(season=e.get("season"), week=e.get("week") or 0, date=key[:10], sides=[dict(owner=o, gets=g) for o, g in sides.items()])
        elif e.get("kind") == "draft_pick" and det.get("draft_type") != "auction" and det.get("round"):
            drafts[str(e.get("season"))].append(dict(pick=f"{det['round']}.{int(det.get('slot') or 0):02d}", overall=int(det.get("overall") or 0),
                                                     owner=fix(e.get("owner_name")), player=e.get("player_name"), pos=e.get("position") or ""))
    for v in drafts.values():
        v.sort(key=lambda x: x["overall"])
    return sorted(trades.values(), key=lambda t: t["date"], reverse=True), dict(drafts)


def build(*, league: str, matchups: Iterable[Mapping[str, Any]], results: Iterable[Mapping[str, Any]], events: Iterable[Mapping[str, Any]],
          teams: Iterable[Mapping[str, Any]], me: str | None) -> dict[str, Any]:
    teams = list(teams)
    fix = name_fixer(teams)
    rows: dict[tuple[int, int, str], dict[str, Any]] = {}
    for m in matchups:
        if m.get("points") is None:
            continue
        r = {**m, "owner_name": fix(m.get("owner_name")), "opponent_name": fix(m.get("opponent_name")) or None,
             "points": _f(m.get("points")), "opponent_points": None if m.get("opponent_points") is None else _f(m.get("opponent_points")),
             "is_playoff": bool(m.get("is_playoff"))}
        rows[(int(r["season"]), int(r["week"]), r["owner_name"])] = r
    games = sorted(rows.values(), key=lambda m: (m["season"], m["week"]))
    seasons = sorted({int(m["season"]) for m in games})
    if not seasons:
        return dict(league=league, first_season=None, seasons=[], me=me, owners={}, champions=[], alltime=[], tables={}, h2h={},
                    records=[], rings=[], trades=[], drafts={})
    place: dict[int, dict[str, int]] = defaultdict(dict)
    rosters: dict[int, list[dict[str, Any]]] = {}
    for r in results:
        if r.get("playoff_place"):
            place[int(r["season"])][fix(r["owner_name"])] = int(r["playoff_place"])
        if r.get("title_roster"):
            rosters[int(r["season"])] = list(r["title_roster"])
    tables = _tables(games, seasons)
    for s, t in tables.items():
        for row in t:
            row["playoff"] = place[s].get(row["name"])
    decided = {s for s in seasons if 1 in place[s].values()}

    def final_score(s: int, a: str, b: str) -> dict[str, Any] | None:
        g = [m for m in games if m["season"] == s and m["is_playoff"] and m["owner_name"] == a and m["opponent_name"] == b]
        return g[-1] if g else None

    champions = []
    for s in reversed(seasons):
        if s not in decided:
            champions.append(dict(season=s, in_progress=True, leader=tables[s][0]["name"] if tables[s] else None, note="Playoffs under way"))
            continue
        p = place[s]
        c = next(n for n, v in p.items() if v == 1)
        ru = next((n for n, v in p.items() if v == 2), None)
        row = next((r for r in tables[s] if r["name"] == c), None)
        g = final_score(s, c, ru) if ru else None
        champions.append(dict(season=s, champion=c, runner_up=ru, third=next((n for n, v in p.items() if v == 3), None),
                              score=g and g["points"], opp_score=g and g["opponent_points"], seed=row and row["rank"],
                              record=row and f"{row['w']}-{row['l']}",
                              roster=sorted(rosters.get(s, []), key=lambda x: (PLACE_ORDER.find((x.get("position") or "ZZ")[:2]) % 99, x.get("name") or ""))))

    names = sorted({m["owner_name"] for m in games})
    alltime = []
    for n in names:
        mine = [(s, next((r for r in tables[s] if r["name"] == n), None)) for s in seasons]
        mine = [(s, r) for s, r in mine if r]
        done = [(s, r) for s, r in mine if s in decided]
        tot = lambda k: sum(r[k] for _, r in mine)
        own = [m for m in games if m["owner_name"] == n]
        best = max(own, key=lambda m: m["points"])
        pw = [m for m in own if m["is_playoff"]]
        alltime.append(dict(name=n, titles=sum(place[s].get(n) == 1 for s in seasons), finals=sum(place[s].get(n) in (1, 2) for s in seasons),
                            playoffs=sum(r["rank"] <= 4 for _, r in done), seasons=len(mine), w=tot("w"), l=tot("l"), sp=tot("sp"), t5=tot("t5"),
                            pf=round(tot("pf"), 1), pa=round(tot("pa"), 1),
                            avg_finish=round(sum(r["rank"] for _, r in done) / len(done), 1) if done else round(sum(r["rank"] for _, r in mine) / max(1, len(mine)), 1),
                            best_finish=min(r["rank"] for _, r in mine), best_week=dict(points=best["points"], season=best["season"], week=best["week"]),
                            playoff_w=sum(m.get("won") is True for m in pw), playoff_l=sum(m.get("won") is False for m in pw),
                            finishes=[dict(season=s, rank=r["rank"], playoff=r["playoff"]) for s, r in mine]))
    alltime.sort(key=lambda r: (-r["titles"], -r["sp"], -r["pf"]))

    h2h: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for m in games:
        a, b = m["owner_name"], m["opponent_name"]
        if not b or m["opponent_points"] is None:
            continue
        c = h2h[a].setdefault(b, dict(w=0, l=0, pf=0.0, pa=0.0, games=[]))
        c["w"] += m.get("won") is True; c["l"] += m.get("won") is False
        c["pf"] = round(c["pf"] + m["points"], 1); c["pa"] = round(c["pa"] + m["opponent_points"], 1)
        c["games"].append(dict(season=m["season"], week=m["week"], pts=m["points"], opp=m["opponent_points"], won=m.get("won"), playoff=m["is_playoff"]))

    # Rings: every player on a title roster gets one per title, with who they won with.
    rings: dict[str, dict[str, Any]] = {}
    for c in champions:
        for p in c.get("roster") or []:
            key = str(p.get("player_id") or p.get("name"))
            ring = rings.setdefault(key, dict(name=p.get("name"), position=p.get("position") or "", count=0, started=0, wins=[]))
            ring["count"] += 1; ring["started"] += bool(p.get("started"))
            ring["wins"].append(dict(season=c["season"], owner=c["champion"], started=bool(p.get("started"))))
    ring_list = sorted(rings.values(), key=lambda r: (-r["count"], -r["started"], r["name"] or ""))

    trades, drafts = _moves(events, fix)
    owners = {fix(t.get("owner_name")): dict(team_name=t.get("team_name"), team_abbr=t.get("team_abbr")) for t in teams if t.get("owner_name")}
    return dict(league=league, first_season=seasons[0], seasons=list(reversed(seasons)), me=me, owners=owners, champions=champions,
                alltime=alltime, tables={str(k): v for k, v in tables.items()}, h2h=dict(h2h), records=_records(games, tables, names),
                rings=ring_list, trades=trades, drafts=drafts)


def load(client: Any, league_id: str, league_name: str, teams: list[Mapping[str, Any]], me: str | None) -> dict[str, Any]:
    """Read the three tables (service or owner client) and build the view."""
    def all_rows(table: str, cols: str, **eq: Any) -> list[dict[str, Any]]:
        out, start = [], 0
        while True:
            q = client.table(table).select(cols).eq("league_id", league_id)
            for k, v in eq.items():
                q = q.in_(k, v) if isinstance(v, list) else q.eq(k, v)
            batch = q.range(start, start + 999).execute().data or []
            out += batch
            if len(batch) < 1000:
                return out
            start += 1000
    matchups = all_rows("league_matchups", "season, week, owner_name, opponent_name, points, opponent_points, won, top_scorer_bonus, standing_points, is_playoff")
    try:
        results = all_rows("league_season_results", "season, owner_name, playoff_place, title_roster")
    except Exception:  # before sql/league-history.sql is run
        results = []
    events = all_rows("league_history_events", "event_id, kind, season, week, occurred_at, owner_name, player_name, position, details", kind=["trade", "draft_pick"])
    return build(league=league_name, matchups=matchups, results=results, events=events, teams=teams, me=me)
