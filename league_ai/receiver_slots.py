"""WR1 / WR2 / WR3 splits: how each defense does against each receiver slot, and how a receiver did by matchup. No model call.

A defense's plain "points allowed to WRs" mixes a team's top target with its third option. This splits it by slot:

- slot: in each game, an offense's WRs who played are ordered by their season targets per game with that team, so the
  top-volume receiver who suited up is that game's WR1, the next WR2, then WR3. When a team's usual WR1 sits, his
  replacement is graded as that game's WR1, the way defenses actually saw it.
- defense: PPR points per game allowed to each slot this season, ranked 1 = toughest of the league.
- receiver: his slot, and his game log with the opponent's rank against the slot he played that day, grouped into
  tough (top 10), middle and soft (bottom 10) defenses.

Built only from nfl_player_stats rows (our own stats table), so it does not depend on any outside matchup service.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable, Mapping

SLOTS = ("WR1", "WR2", "WR3")
TOUGH_TOP = 10   # ranks 1-10 count as tough, the last 10 as soft


def _f(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _team(v: Any) -> str:
    return str(v or "").upper().strip()


def assign_slots(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """WR rows of one season with 'slot' (WR1/WR2/WR3/WR4+) and 'season_tpg' added. Rows need gsis_id, week, team, opponent, targets."""
    wr = [dict(r) for r in rows if str(r.get("position") or "").upper() == "WR" and r.get("team") and r.get("opponent") and r.get("week") is not None and r.get("gsis_id")]
    totals: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0])   # (team, gsis) -> [targets, games]
    for r in wr:
        t = totals[(_team(r["team"]), str(r["gsis_id"]))]
        t[0] += _f(r.get("targets"))
        t[1] += 1
    games: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for r in wr:
        tg, n = totals[(_team(r["team"]), str(r["gsis_id"]))]
        r["season_tpg"] = round(tg / n, 2) if n else 0.0
        games[(_team(r["team"]), int(r["week"]))].append(r)
    for group in games.values():
        group.sort(key=lambda r: (-r["season_tpg"], -_f(r.get("targets")), str(r["gsis_id"])))
        for i, r in enumerate(group):
            r["slot"] = SLOTS[i] if i < len(SLOTS) else "WR4+"
    return wr


def defense_vs_slots(slotted: Iterable[Mapping[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    """(defense, slot) -> PPR per game allowed to that slot, targets per game, rank (1 = toughest) and games."""
    pts: dict[tuple[str, str], float] = defaultdict(float)
    tgts: dict[tuple[str, str], float] = defaultdict(float)
    weeks: dict[str, set[int]] = defaultdict(set)
    for r in slotted:
        d = _team(r.get("opponent"))
        weeks[d].add(int(r["week"]))
        if r.get("slot") in SLOTS:
            pts[(d, r["slot"])] += _f(r.get("fantasy_points_ppr"))
            tgts[(d, r["slot"])] += _f(r.get("targets"))
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for slot in SLOTS:
        ppg = {d: pts[(d, slot)] / len(w) for d, w in weeks.items() if w}
        if not ppg:
            continue
        avg = sum(ppg.values()) / len(ppg)
        for rank, d in enumerate(sorted(ppg, key=lambda d: (ppg[d], d)), start=1):
            n = len(weeks[d])
            out[(d, slot)] = {"ppr_allowed_pg": round(ppg[d], 1), "targets_pg": round(tgts[(d, slot)] / n, 1), "rank_toughest_first": rank,
                              "teams": len(ppg), "games": n, "vs_league_avg": f"{(ppg[d] / avg - 1) * 100:+.0f}%" if avg else None}
    return out


def tier(rank: int | None, teams: int | None) -> str | None:
    if not rank or not teams:
        return None
    if rank <= TOUGH_TOP:
        return "tough"
    if rank > teams - TOUGH_TOP:
        return "soft"
    return "middle"


def defense_table(dvs: Mapping[tuple[str, str], Mapping[str, Any]], defense: str | None = None) -> list[dict[str, Any]]:
    """One row per defense with its WR1/WR2/WR3 numbers, sorted by points allowed to WR2 (softest first) unless a defense is named."""
    teams = sorted({d for d, _ in dvs})
    if defense:
        teams = [t for t in teams if t == _team(defense)]
    rows = []
    for d in teams:
        row: dict[str, Any] = {"defense": d}
        for slot in SLOTS:
            v = dvs.get((d, slot))
            if v:
                row[slot] = {"ppr_allowed_pg": v["ppr_allowed_pg"], "rank_toughest_first": f"{v['rank_toughest_first']} of {v['teams']}", "vs_league_avg": v["vs_league_avg"]}
        rows.append(row)
    rows.sort(key=lambda r: -(dvs.get((r["defense"], "WR2")) or {}).get("ppr_allowed_pg", 0))
    return rows


def receiver_split(slotted: list[Mapping[str, Any]], dvs: Mapping[tuple[str, str], Mapping[str, Any]], gsis_id: str,
                   league_points: Mapping[int, float] | None = None) -> dict[str, Any]:
    """A receiver's slot mix and his points by how tough each opponent was against the slot he played that game."""
    mine = sorted((r for r in slotted if str(r.get("gsis_id")) == str(gsis_id)), key=lambda r: int(r["week"]))
    if not mine:
        return {}
    lp = dict(league_points or {})
    slot_counts: dict[str, int] = defaultdict(int)
    log = []
    groups: dict[str, list[tuple[float, float | None]]] = defaultdict(list)
    for r in mine:
        slot = r.get("slot") or "WR4+"
        slot_counts[slot] += 1
        d = dvs.get((_team(r["opponent"]), slot)) if slot in SLOTS else None
        t = tier(d["rank_toughest_first"], d["teams"]) if d else None
        wk = int(r["week"])
        entry = {"week": wk, "opponent": _team(r["opponent"]), "slot": slot, "ppr": round(_f(r.get("fantasy_points_ppr")), 1), "targets": int(_f(r.get("targets")))}
        if wk in lp:
            entry["league_points"] = round(float(lp[wk]), 1)
        if d:
            entry["opp_rank_vs_slot"] = f"{d['rank_toughest_first']} of {d['teams']}"
            entry["opp_ppr_allowed_to_slot_pg"] = d["ppr_allowed_pg"]
            entry["matchup"] = t
        log.append(entry)
        if t:
            groups[t].append((_f(r.get("fantasy_points_ppr")), lp.get(wk)))
    usual = max(slot_counts, key=lambda s: (slot_counts[s], -SLOTS.index(s) if s in SLOTS else -9))
    by_tier = {}
    for t in ("soft", "middle", "tough"):
        g = groups.get(t)
        if not g:
            continue
        row: dict[str, Any] = {"games": len(g), "ppr_pg": round(sum(p for p, _ in g) / len(g), 1)}
        lg = [x for _, x in g if x is not None]
        if lg:
            row["league_ppg"] = round(sum(lg) / len(lg), 1)
        by_tier[t] = row
    return {"usual_slot": usual, "slot_games": dict(slot_counts), "by_opponent_tier": by_tier, "game_log": log,
            "season_targets_pg": mine[-1].get("season_tpg")}
