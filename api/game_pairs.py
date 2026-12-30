"""Games that have no shared matchup id, such as the consolation bye pair (Tommy, 2026-12-20: "I know it's not a head
to head but I still wanna go into the game and see the players head to head").

Such a pairing gets a made-up matchup id that names both rosters, so the box score can be opened like any other game:
PAIR_BASE + first roster * 100 + second roster. Real ids (Sleeper's, ours, and loser-bracket ids above 100) stay far
below PAIR_BASE, so the two never collide.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

PAIR_BASE = 10000


def pair_id(a: int, b: int) -> int:
    """The made-up matchup id for two rosters (in the order given: that side shows first)."""
    return PAIR_BASE + int(a) * 100 + int(b)


def rosters_of(matchup_id: int) -> tuple[int, int] | None:
    """(first roster, second roster) for a made-up id, else None."""
    if matchup_id < PAIR_BASE:
        return None
    rest = matchup_id - PAIR_BASE
    a, b = divmod(rest, 100)
    return (a, b) if a and b and a != b else None


def game_rows(rows: Iterable[Mapping[str, Any]], matchup_id: int) -> list[Mapping[str, Any]]:
    """One game's matchup rows: the rows sharing the id, or for a made-up id the two rosters' rows in its order."""
    pair = rosters_of(matchup_id)
    if pair is None:
        return [r for r in rows if r.get("matchup_id") == matchup_id]
    by_roster = {r.get("roster_id"): r for r in rows}
    return [by_roster[rid] for rid in pair if rid in by_roster]
