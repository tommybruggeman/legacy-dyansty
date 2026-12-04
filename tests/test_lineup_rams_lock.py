from datetime import datetime, timezone

from api import lineups


def test_rams_lock_at_kickoff_even_though_nflverse_calls_them_la():
    games = [{"gameday": "2026-12-03", "gametime": "20:15", "home_team": "LA", "away_team": "KC"}]
    starts = lineups.kickoffs(games)
    after = datetime(2026, 12, 4, 6, 0, tzinfo=timezone.utc)
    assert lineups.is_locked("kyren", "LAR", starts, after)
    assert lineups.is_locked("chiefs_rb", "KC", starts, after)
    assert not lineups.is_locked("kyren", "LAR", starts, datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc))
