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
from datetime import date, timedelta
from typing import Any, Iterable, Mapping

PLACE_ORDER = "QBRBWRTEK"
GROUP_ORDER = ["Single week", "Season", "Streaks", "Career", "Moves"]


def _group(label: str) -> str:
    low = label.lower()
    if "streak" in low or "straight" in low:
        return "Streaks"
    if "season" in low:
        return "Season"
    if any(w in low for w in ("trade", "faab", "contract")):
        return "Moves"
    if any(w in low for w in ("titles", "trips", "playoff record", "career")):
        return "Career"
    return "Single week"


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


def player_ids(events: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """Player name -> id from every event that carries both, so names in trades can open the player's page."""
    out: dict[str, str] = {}
    for e in events:
        if e.get("player_id") and e.get("player_name"):
            out.setdefault(str(e["player_name"]), str(e["player_id"]))
    return out


def apply_draft_results(events: list[Mapping[str, Any]], results: list[Mapping[str, Any]], fix) -> list[Mapping[str, Any]]:
    """A season the league entered its own rookie draft for (league_draft_results) uses that draft instead of the draft
    service's copy. Each pick's original owner is worked out from the traded picks: a pick traded away belongs to
    the team that held it at the draft, so it is matched to one of that team's picks in the round; every other pick
    was the picker's own."""
    if not results:
        return events
    seasons = {int(r["season"]) for r in results}
    keep = [e for e in events if not (e.get("kind") == "draft_pick" and int(e.get("season") or 0) in seasons
                                      and (e.get("details") or {}).get("draft_type") != "auction")]
    holder: dict[tuple[int, int, str], str] = {}  # (season, round, original owner) -> team holding it at the draft
    for e in sorted((e for e in events if e.get("kind") == "trade"), key=lambda e: str(e.get("occurred_at") or "")):
        for p in (e.get("details") or {}).get("picks") or []:
            m = str(p.get("pick") or "").split(" R")
            if len(m) == 2 and m[0].isdigit() and m[1].isdigit() and int(m[0]) in seasons:
                holder[(int(m[0]), int(m[1]), fix(p.get("original_owner")))] = fix(p.get("to"))
    teams_n = max((int(r["slot"]) for r in results), default=10)
    added = []
    for season in seasons:
        rows = sorted((r for r in results if int(r["season"]) == season), key=lambda r: (int(r["round"]), int(r["slot"])))
        for rnd in sorted({int(r["round"]) for r in rows}):
            picks = [dict(r, owner_name=fix(r["owner_name"])) for r in rows if int(r["round"]) == rnd]
            orig: dict[int, str] = {}
            for (s_, r_, o), h in holder.items():
                if s_ != season or r_ != rnd or o == h:
                    continue
                free = [p for p in picks if p["owner_name"] == h and int(p["slot"]) not in orig]
                if free:
                    orig[int(free[0]["slot"])] = o  # the earliest open slot: a pick bought from a weaker team comes before a team's own
            for p in picks:
                slot = int(p["slot"])
                added.append({"event_id": f"league:draft:{season}:{rnd}:{slot}", "kind": "draft_pick", "season": season, "week": 0,
                              "occurred_at": f"{season}-08-01", "owner_name": p["owner_name"], "player_id": p.get("player_id"),
                              "player_name": p.get("player_name"), "position": p.get("position") or "",
                              "details": {"round": rnd, "slot": slot, "overall": (rnd - 1) * teams_n + slot, "draft_type": "linear",
                                          "original_owner": orig.get(slot, p["owner_name"]), "source": "league_records"}})
    return keep + added


def _moves(events: Iterable[Mapping[str, Any]], fix) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    events = list(events)
    ids = player_ids(events)
    trades: dict[str, dict[str, Any]] = {}
    drafts: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in events:
        det = e.get("details") or {}
        if e.get("kind") == "trade":
            key = str(e.get("occurred_at") or e.get("event_id"))
            if key in trades:
                continue
            sides: dict[str, list[str]] = defaultdict(list)
            side_ids: dict[str, list[str | None]] = defaultdict(list)
            for p in det.get("players") or []:
                sides[fix(p.get("to"))].append(f"{p.get('player')} ({p.get('position')})")
                side_ids[fix(p.get("to"))].append(ids.get(str(p.get("player"))))
            for p in det.get("picks") or []:
                sides[fix(p.get("to"))].append(f"{str(p.get('pick') or '').replace(' R', ' round ')} pick")
                side_ids[fix(p.get("to"))].append(None)
            for f in det.get("faab") or []:
                if isinstance(f, dict) and f.get("to"):
                    sides[fix(f["to"])].append(str(f.get("amount")))
                    side_ids[fix(f["to"])].append(None)
            if sides:
                trades[key] = dict(key=key, season=e.get("season"), week=e.get("week") or 0, date=key[:10],
                                   sides=[dict(owner=o, gets=g, ids=side_ids[o]) for o, g in sides.items()])
        elif e.get("kind") == "draft_pick" and det.get("draft_type") != "auction" and det.get("round"):
            drafts[str(e.get("season"))].append(dict(pick=f"{det['round']}.{int(det.get('slot') or 0):02d}", overall=int(det.get("overall") or 0),
                                                     owner=fix(e.get("owner_name")), player=e.get("player_name"), pos=e.get("position") or "",
                                                     player_id=str(e["player_id"]) if e.get("player_id") else None))
    for v in drafts.values():
        v.sort(key=lambda x: x["overall"])
    return sorted(trades.values(), key=lambda t: t["date"], reverse=True), dict(drafts)


def build(*, league: str, matchups: Iterable[Mapping[str, Any]], results: Iterable[Mapping[str, Any]], events: Iterable[Mapping[str, Any]],
          teams: Iterable[Mapping[str, Any]], me: str | None, lineups: Iterable[Mapping[str, Any]] = (),
          salaries: Mapping[tuple[str, int], float] | None = None, cap_per_team: float = 225.0,
          draft_results: Iterable[Mapping[str, Any]] = (), awards_input: Mapping[str, Any] | None = None) -> dict[str, Any]:
    teams = list(teams)
    fix = name_fixer(teams)
    events = apply_draft_results(list(events), list(draft_results), fix)
    matchups = list(matchups)
    lineups = list(lineups)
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
                    records=[], rings=[], trades=[], drafts={}, awards=[])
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
            ring = rings.setdefault(key, dict(name=p.get("name"), position=p.get("position") or "", count=0, started=0, wins=[],
                                              player_id=str(p["player_id"]) if p.get("player_id") else None))
            ring["count"] += 1; ring["started"] += bool(p.get("started"))
            ring["wins"].append(dict(season=c["season"], owner=c["champion"], started=bool(p.get("started"))))
    ring_list = sorted(rings.values(), key=lambda r: (-r["count"], -r["started"], r["name"] or ""))

    trades, drafts = _moves(events, fix)
    grades = _grades(events, lineups, matchups, salaries, cap_per_team, fix)
    for t in trades:
        g = grades.get(t["key"])
        if g:
            for side in t["sides"]:
                side["grade"] = next((x for x in g["sides"] if x["owner"] == side["owner"]), None)
            t["summary"] = trade_summary(t)
    owners = {fix(t.get("owner_name")): dict(team_name=t.get("team_name"), team_abbr=t.get("team_abbr")) for t in teams if t.get("owner_name")}
    records = _records(games, tables, names) + _more_records(games, tables, alltime, lineups, events, trades, fix)
    records = sorted(records, key=lambda r: GROUP_ORDER.index(_group(r["label"])))
    for r in records:
        r["group"] = _group(r["label"])
    awards = []
    if awards_input is not None and lineups:
        from api import season_awards
        try:
            awards = season_awards.build(games=games, place=place, tables=tables, events=events, lineups=lineups, matchups=matchups,
                                         cap_per_team=cap_per_team, draft_results=draft_results, fix=fix, **awards_input)
        except Exception as exc:  # awards must never take the rest of History down
            print(f"SEASON_AWARDS_FAILED {type(exc).__name__}")
    return dict(league=league, first_season=seasons[0], seasons=list(reversed(seasons)), me=me, owners=owners, champions=champions,
                alltime=alltime, tables={str(k): v for k, v in tables.items()}, h2h=dict(h2h), records=records,
                rings=ring_list, trades=trades, drafts=drafts, awards=awards)


def _first(name: Any) -> str:
    return str(name or "").split(" ")[0]


def _best_piece(grade: Mapping[str, Any]) -> Mapping[str, Any] | None:
    pieces = [p for p in grade.get("pieces") or [] if p.get("name")]
    return max(pieces, key=lambda p: _f(p.get("par")) - _f(p.get("cap")), default=None)


def _val(p: Mapping[str, Any]) -> float:
    return _f(p.get("par")) - _f(p.get("cap"))


def _piece(p: Mapping[str, Any]) -> str:
    name = str(p.get("name") or "")
    if name.startswith("$"):
        return f"the {name.removesuffix(' cap')} of cap space"
    if " → " in name:  # "2025 round 3 pick → Isaiah Likely"
        pick, player = name.split(" → ", 1)
        year, _, rnd = pick.split(" ")[:3]
        return f"{player} (the {year} {_ordinal(int(rnd))}-rounder)" if rnd.isdigit() else player
    return name.replace(" (not drafted yet)", ", not used yet")


def _ordinal(n: int) -> str:
    return {1: "1st", 2: "2nd", 3: "3rd"}.get(n, f"{n}th")


def _impact(p: Mapping[str, Any]) -> str:
    """How much a piece helped, in words. Points are started points above a replacement starter, after salary."""
    v, cap = _val(p), str(p.get("name") or "").startswith("$")
    if cap:
        return "made the difference" if v >= 25 else "helped a little"
    if v >= 100:
        return "has been a weekly difference-maker"
    if v >= 40:
        return "has been a solid starter"
    if v >= 15:
        return "has chipped in"
    return "has barely moved the needle"


def trade_summary(t: Mapping[str, Any]) -> str | None:
    """One or two plain sentences on who is ahead and why, written from the grade numbers by template (no AI)."""
    graded = [s for s in t.get("sides") or [] if s.get("grade")]
    if len(graded) < 2:
        return None
    graded.sort(key=lambda s: -_f(s["grade"].get("wins")))
    top, low = graded[0], graded[-1]
    gap = _f(top["grade"].get("wins"))
    early = any(s["grade"].get("settling") for s in graded)
    T, L = _first(top["owner"]), _first(low["owner"])
    tb, lb = _best_piece(top["grade"]), _best_piece(low["grade"])
    if gap < 0.15:
        good = [(s, p) for s in graded if (p := _best_piece(s["grade"])) and _val(p) >= 15]
        if len(good) >= 2:
            (s1, p1), (s2, p2) = good[:2]
            return (f"Pretty even{' so far' if early else ''}. {_cap(_piece(p1))} has helped {_first(s1['owner'])} about as much as "
                    f"{_piece(p2)} has helped {_first(s2['owner'])}.")
        if good:
            (s1, p1), = good
            return f"Pretty even{' so far' if early else ''}. {_cap(_piece(p1))} {_impact(p1)} for {_first(s1['owner'])}, but it hasn't added up to much of an edge."
        return "A wash so far. Neither side has gotten much out of it yet." if early else "A wash. Neither side got much out of it."
    verdict = (f"{T} won this one big" if gap >= 1.0 else f"{T} won this one" if gap >= 0.6 else f"{T} has the better end of this")
    if early:
        verdict = (f"{T} is winning this one big" if gap >= 1.0 else f"{T} is winning this one" if gap >= 0.6
                   else f"{T} has the better end of this so far")
    yet = " yet" if early else ""
    if not (tb and _val(tb) >= 15) and not (lb and _val(lb) > 0):
        return f"{verdict}, mostly because nothing {L} got back has really helped{yet}."
    first = (f"{verdict}, thanks to a few useful starts from {_piece(tb)}." if _val(tb) < 40 else f"{verdict}, thanks to {_piece(tb)}, who {_impact(tb)}.") if not _piece(tb).startswith("the $") else f"{verdict}: {_piece(tb)} {_impact(tb)}." if tb and _val(tb) >= 15 else f"{verdict}."
    if lb and _val(lb) >= 15:
        second = f" {_cap(_piece(lb))} {_impact(lb)} for {L}, but not enough to close the gap."
    elif lb and _val(lb) > 0:
        second = f" {L}'s best piece, {_piece(lb)}, has barely moved the needle."
    else:
        second = f" Nothing {L} got back has really helped{yet}."
    return first + second


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _grades(events: list[Mapping[str, Any]], lineups: list[Mapping[str, Any]], matchups: list[Mapping[str, Any]],
            salaries: Mapping[tuple[str, int], float] | None, cap_per_team: float, fix) -> dict[str, dict[str, Any]]:
    """Lifetime grade per trade (api/trade_grades.py), keyed like the trade list; {} without lineup history."""
    if not lineups:
        return {}
    from api import trade_grades
    pay: dict[tuple[str, int], float] = dict(salaries or {})
    for e in events:  # the salary each player carried the season he moved (trades, pickups, auction drafts)
        if e.get("player_id") and e.get("contract_salary") is not None and e.get("season"):
            pay.setdefault((str(e["player_id"]), int(e["season"])), _f(e["contract_salary"]))
    lg = trade_grades.League(lineups, matchups, pay, cap_per_team=cap_per_team, drops=[e for e in events if e.get("kind") == "drop"], fix=fix)
    drafts = [e for e in events if e.get("kind") == "draft_pick"]
    graded = trade_grades.grade_trades(trade_grades.trades_from_events(events, fix), lg, drafts, fix)
    return {g["key"]: g for g in graded}


def _season_opener(season: int) -> date:
    """NFL opener: the Thursday after Labor Day (first Monday of September)."""
    first = date(season, 9, 1)
    labor_day = first + timedelta(days=(0 - first.weekday()) % 7)
    return labor_day + timedelta(days=3)


def _preseason(e: Mapping[str, Any]) -> bool:
    """A pickup before the season's first game is the preseason FA auction, not a waiver bid."""
    when = str(e.get("occurred_at") or "")[:10]
    try:
        return date.fromisoformat(when) < _season_opener(int(e.get("season")))
    except (TypeError, ValueError):
        return False


def _more_records(games, tables, alltime, lineups, events, trades, fix) -> list[dict[str, Any]]:
    """The rest of the record book: more single-week marks, season bests and worsts, streaks, careers and moves."""
    out: list[dict[str, Any]] = []
    played = [m for m in games if m.get("opponent_name") and m.get("opponent_points") is not None]
    wins = [m for m in played if m.get("won") is True]
    if wins:
        lw = min(wins, key=lambda m: m["points"])
        out.append(dict(label="Lowest score in a win", name=lw["owner_name"], value=f"{lw['points']:.1f}",
                        detail=f"beat {lw['opponent_name']} ({lw['opponent_points']:.1f}), {_wk(lw)}"))
    po = [m for m in played if m["is_playoff"]]
    if po:
        hp = max(po, key=lambda m: m["points"])
        out.append(dict(label="Highest playoff score", name=hp["owner_name"], value=f"{hp['points']:.1f}", detail=f"{_wk(hp)} vs {hp['opponent_name']}"))
    best_player = None
    for row in lineups:
        for p in (row.get("details") or {}).get("starters") or []:
            if best_player is None or _f(p.get("pts")) > best_player[0]:
                best_player = (_f(p.get("pts")), p, row)
    if best_player:
        pts, p, row = best_player
        name = next((e.get("player_name") for e in events if str(e.get("player_id")) == str(p.get("id")) and e.get("player_name")), None)
        out.append(dict(label="Best single-player week", name=fix(row.get("owner_name")), value=f"{pts:.1f}",
                        detail=f"{name or 'player ' + str(p.get('id'))} ({p.get('pos') or '?'}), {row['season']} wk {row['week']}",
                        player_id=str(p["id"]) if p.get("id") else None))
    # streaks: losing, and straight top-5 weeks
    names = sorted({m["owner_name"] for m in games})
    def longest(test):
        best = None
        for n in names:
            cur = 0
            for m in [g for g in games if g["owner_name"] == n and not g["is_playoff"]]:
                cur = cur + 1 if test(m) else 0
                if cur and (best is None or cur > best[0]):
                    best = (cur, n, m)
        return best
    ls = longest(lambda m: m.get("won") is False)
    if ls:
        out.append(dict(label="Longest losing streak", name=ls[1], value=f"{ls[0]} straight", detail=f"through {ls[2]['season']} wk {ls[2]['week']}"))
    t5 = longest(lambda m: bool(m.get("top_scorer_bonus")))
    if t5:
        out.append(dict(label="Most straight top-5 weeks", name=t5[1], value=f"{t5[0]} straight", detail=f"through {t5[2]['season']} wk {t5[2]['week']}"))
    flat = [(s, r) for s, rows in tables.items() for r in rows if r["w"] + r["l"] >= 10]
    if flat:
        fp = min(flat, key=lambda x: x[1]["pf"]); br = max(flat, key=lambda x: (x[1]["w"] - x[1]["l"], x[1]["pf"]))
        wr = min(flat, key=lambda x: (x[1]["w"] - x[1]["l"], x[1]["pf"]))
        out += [dict(label="Fewest points, season", name=fp[1]["name"], value=f"{fp[1]['pf']:,.0f}", detail=str(fp[0])),
                dict(label="Best record, season", name=br[1]["name"], value=f"{br[1]['w']}-{br[1]['l']}", detail=str(br[0])),
                dict(label="Worst record, season", name=wr[1]["name"], value=f"{wr[1]['w']}-{wr[1]['l']}", detail=str(wr[0]))]
    if alltime:
        def leaders(key):  # everyone tied for the top, so a shared record names them all
            top = max(key(o) for o in alltime)
            return top, [o for o in alltime if key(o) == top]
        def names_of(group):
            return " & ".join(o["name"].split(" ")[0] for o in group) if len(group) > 1 else group[0]["name"]
        top, who = leaders(lambda o: o["titles"])
        if top:
            out.append(dict(label="Most titles", name=names_of(who), value=str(top), detail="tied" if len(who) > 1 else f"{who[0]['finals']} finals"))
        top, who = leaders(lambda o: o["playoffs"])
        out.append(dict(label="Most playoff trips", name=names_of(who), value=str(top), detail="finished seasons"))
        top, who = leaders(lambda o: (o["playoff_w"] - o["playoff_l"], o["playoff_w"]))
        out.append(dict(label="Best playoff record", name=names_of(who), value=f"{who[0]['playoff_w']}-{who[0]['playoff_l']}", detail="all playoff games"))
        top, who = leaders(lambda o: o["t5"])
        out.append(dict(label="Most top-5 weeks, career", name=names_of(who), value=str(top), detail="all seasons"))
    count: dict[str, int] = defaultdict(int)
    for t in trades:
        for side in t["sides"]:
            count[side["owner"]] += 1
    if count:
        n = max(count, key=lambda k: count[k])
        out.append(dict(label="Most trades", name=n, value=str(count[n]), detail="all seasons"))
        big = max(trades, key=lambda t: sum(len(s["gets"]) for s in t["sides"]))
        out.append(dict(label="Biggest trade", name=" & ".join(s["owner"] for s in big["sides"]), value=f"{sum(len(s['gets']) for s in big['sides'])} pieces",
                        detail=f"{big['date']}"))
        graded = [(s["grade"]["wins"], s["owner"], t) for t in trades for s in t["sides"] if s.get("grade")]
        if graded:
            w, who, t = max(graded, key=lambda x: x[0])
            out.append(dict(label="Best trade (wins added)", name=who, value=f"+{w:.1f}", detail=f"{t['date']}: got " + ", ".join(
                next(s for s in t["sides"] if s["owner"] == who)["gets"][:3])))
    bids = [e for e in events if e.get("kind") == "waiver" and e.get("faab_bid") and not _preseason(e)]
    if bids:
        top = max(_f(e["faab_bid"]) for e in bids)
        tied = sorted((e for e in bids if _f(e["faab_bid"]) == top), key=lambda e: (e.get("season") or 0, e.get("week") or 0, str(e.get("occurred_at") or "")))
        if len(tied) == 1:
            b = tied[0]
            out.append(dict(label="Highest FAAB bid", name=fix(b.get("owner_name")), value=f"${top:g}", detail=f"{b.get('player_name')}, {b.get('season')} wk {b.get('week')}"))
        else:  # a shared record names everyone who matched it, oldest first
            owners = list(dict.fromkeys(_first(fix(e.get("owner_name"))) for e in tied))
            who = owners[0] if len(owners) == 1 else ", ".join(owners[:-1]) + " & " + owners[-1]
            detail = " · ".join(f"{e.get('player_name')} ({_first(fix(e.get('owner_name')))}, {e.get('season')} wk {e.get('week')})" for e in tied)
            out.append(dict(label="Highest FAAB bid", name=who, value=f"${top:g}", detail=detail))
    auction = [e for e in events if e.get("kind") == "draft_pick" and (e.get("details") or {}).get("auction_amount")]
    if auction:
        a = max(auction, key=lambda e: _f((e.get("details") or {}).get("auction_amount")))
        out.append(dict(label="Biggest contract", name=fix(a.get("owner_name")), value=f"${_f(a['details']['auction_amount']):g}",
                        detail=f"{a.get('player_name')}, {a.get('season')} auction"))
    return out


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
    events = all_rows("league_history_events", "event_id, kind, season, week, occurred_at, owner_name, player_id, player_name, position, faab_bid, contract_salary, details",
                      kind=["trade", "draft_pick", "waiver", "drop", "add"])
    lineups = all_rows("league_history_events", "season, week, owner_name, details", kind="lineup")
    try:
        draft_results = all_rows("league_draft_results", "season, round, slot, owner_name, player_name, player_id, position")
    except Exception:  # before sql/history-2025-rookie-draft.sql is run
        draft_results = []
    try:
        cap = float(((client.table("league_rules").select("salary_cap").eq("league_id", league_id).limit(1).execute().data or [{}])[0].get("salary_cap")) or 225)
    except Exception:
        cap = 225.0
    return build(league=league_name, matchups=matchups, results=results, events=events, teams=teams, me=me, lineups=lineups, cap_per_team=cap,
                 draft_results=draft_results, awards_input=_awards_input(client, league_id, lineups, all_rows))


def _awards_input(client: Any, league_id: str, lineups: list[Mapping[str, Any]], all_rows) -> dict[str, Any] | None:
    """What History > Awards needs beyond the history rows: player names and NFL draft years (rookies), and the salary each
    new contract signed for. Never fails History: a missing piece just leaves the awards out."""
    try:
        ids = sorted({str(p.get("id")) for r in lineups for p in (r.get("details") or {}).get("starters") or [] if p.get("id")})
        names: dict[str, str] = {}
        rookie_year: dict[str, int] = {}
        for i in range(0, len(ids), 300):
            for p in (client.table("nfl_players").select("sleeper_id,full_name,draft_year").in_("sleeper_id", ids[i:i + 300]).execute().data or []):
                names[str(p["sleeper_id"])] = p.get("full_name") or ""
                if p.get("draft_year"):
                    rookie_year[str(p["sleeper_id"])] = int(p["draft_year"])
        try:
            agreements = all_rows("contract_agreements", "id, sleeper_player_id, origin, signed_season, created_at")
            seasons = all_rows("contract_seasons", "contract_id, season, salary, obligation_status")
        except Exception:
            agreements, seasons = [], []
        return dict(names=names, rookie_year=rookie_year, agreements=agreements, contract_seasons=seasons)
    except Exception as exc:
        print(f"SEASON_AWARDS_INPUT_FAILED {type(exc).__name__}")
        return None
