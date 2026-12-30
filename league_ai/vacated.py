"""Who picks up the work when a player is ruled out.

The weekly projection lines come from an outside feed (api.projections.week_lines) that is refreshed on its own clock,
so a player ruled out after it last moved (Friday report, Saturday downgrade, Sunday inactives) still carries his full
line and his teammates don't get his work. Tommy, 2026-12-13: the GM didn't know D'Andre Swift was ruled out and Kyle
Monangai's projection never rose.

From our own live status feed (api.player_status -> nfl_players.injury_status, checked every minute):
  * a player who is Out / IR / PUP / NFI / suspended for this game projects 0, and
  * part of his projected stat line goes to the teammates at his position, split by how much work each is already
    projected for (carries + targets for a back, targets for a receiver or tight end, pass attempts for a quarterback).

If the feed has already caught up (his line is ~0 and the teammates' lines are already bigger), there is nothing left to
move, so the two never count the same absence twice. Pure functions, no database.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Iterable, Mapping

OUT = {"Out", "IR", "PUP", "NFI", "Sus", "Suspended", "Away", "Retired"}
# Of an out player's projected work, the share his teammates at the same position pick up; the rest goes to other
# positions or simply isn't there (a backup quarterback throws for less, a committee leaves carries to the QB and receivers).
ABSORB = {"QB": 0.8, "RB": 0.8, "WR": 0.65, "TE": 0.6}
MOVED_PREFIXES = ("pass_", "rush_", "rec", "fum")
FRESH_DAYS = 3  # an Out tag counts for this game only once kickoff is this close (Tuesday's leftover Out from last week doesn't)


def opportunity(pos: str, stats: Mapping[str, Any]) -> float:
    def f(k: str) -> float:
        try:
            return float(stats.get(k) or 0)
        except (TypeError, ValueError):
            return 0.0
    if pos == "QB":
        return f("pass_att") + f("rush_att")
    if pos == "RB":
        return f("rush_att") + f("rec_tgt")
    return f("rec_tgt") or f("rec")


def _moved(stats: Mapping[str, Any]) -> dict[str, float]:
    out: dict[str, float] = {}
    for k, v in (stats or {}).items():
        if not str(k).startswith(MOVED_PREFIXES):
            continue
        try:
            out[k] = float(v)
        except (TypeError, ValueError):
            continue
    return out


def counts_this_game(gameday: Any, today: date | None = None) -> bool:
    try:
        gd = date.fromisoformat(str(gameday)[:10])
    except (TypeError, ValueError):
        return False
    return 0 <= (gd - (today or date.today())).days <= FRESH_DAYS


def redistribute(lines: Mapping[str, Mapping[str, Any]], out_ids: Iterable[str]) -> tuple[dict[str, dict[str, Any]], dict[str, list[str]]]:
    """lines: player_id -> {"stats", "pos", "team"} (every projected player). out_ids: players ruled out for this game.

    Returns (changed, notes): changed has a new stat line for each out player (empty) and each teammate who gained work;
    notes maps a teammate to the out players whose work he picked up (for the GM's explanation)."""
    changed: dict[str, dict[str, Any]] = {}
    notes: dict[str, list[str]] = {}
    out_set = {str(i) for i in out_ids if str(i) in lines}
    for oid in sorted(out_set):
        line = lines[oid]
        pos, team = str(line.get("pos") or "").upper(), str(line.get("team") or "")
        changed[oid] = {**line, "stats": {}}
        share = ABSORB.get(pos)
        vacated = _moved(line.get("stats") or {})
        if not share or not team or not vacated:
            continue
        mates = [pid for pid, l in lines.items()
                 if pid not in out_set and str(l.get("pos") or "").upper() == pos and str(l.get("team") or "") == team]
        if not mates:
            continue
        weights = {pid: opportunity(pos, (changed.get(pid) or lines[pid]).get("stats") or {}) for pid in mates}
        total = sum(weights.values())
        if total <= 0:
            weights, total = {pid: 1.0 for pid in mates}, float(len(mates))
        for pid, w in weights.items():
            if w <= 0:
                continue
            cur = changed.get(pid) or {**lines[pid], "stats": dict(lines[pid].get("stats") or {})}
            stats = dict(cur["stats"])
            for k, v in vacated.items():
                try:
                    base = float(stats.get(k) or 0)
                except (TypeError, ValueError):
                    base = 0.0
                stats[k] = base + v * share * w / total
            changed[pid] = {**cur, "stats": stats}
            notes.setdefault(pid, []).append(oid)
    return changed, notes
