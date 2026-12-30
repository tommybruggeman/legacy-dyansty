import pytest

from api import cache, own_league, sleeper


@pytest.fixture(autouse=True)
def clean():
    sleeper._claims.clear(); sleeper._overrides.clear(); own_league.FAILURES.clear(); cache.clear()
    yield
    sleeper._claims.clear(); sleeper._overrides.clear(); own_league.FAILURES.clear(); cache.clear()


def test_claimed_paths_never_fall_back_to_sleeper(monkeypatch):
    monkeypatch.setattr(sleeper, "raw", lambda path, ttl=0: ["sleeper's copy"])
    sleeper.claim("league/9/", 15, 16)
    assert sleeper.get("league/9/rosters") is None
    assert sleeper.get("league/9/winners_bracket") is None
    assert sleeper.get("league/9/matchups/15") is None and sleeper.get("league/9/matchups/16") is None
    assert sleeper.get("league/9/matchups/14") == ["sleeper's copy"]  # regular season stays Sleeper's rows
    assert sleeper.get("league/9/matchups/17") == ["sleeper's copy"]  # a week the app hasn't built yet
    assert sleeper.get("league/9/users") == ["sleeper's copy"]
    assert sleeper.get("league/8/rosters") == ["sleeper's copy"]  # another league
    sleeper.put("league/9/rosters", ["app's copy"])
    assert sleeper.get("league/9/rosters") == ["app's copy"]
    sleeper.unclaim("league/9/")
    assert sleeper.get("league/9/matchups/15") == ["sleeper's copy"]


def test_failed_sync_is_logged_backed_off_and_reraised(monkeypatch, capsys):
    calls = []

    class Boom:
        def table(self, name):
            calls.append(name)
            raise RuntimeError("read failed")

    monkeypatch.setattr("api.game_week.remember", lambda client: None)
    with pytest.raises(RuntimeError):
        own_league.sync(Boom(), "L1", "S1", 2026)
    assert "OWN_LEAGUE_SYNC_FAILED RuntimeError: read failed" in capsys.readouterr().err
    assert len(own_league.recent_failures()) == 1
    own_league.sync(Boom(), "L1", "S1", 2026)  # within SYNC_TTL: no new database read, no raise
    assert len(calls) == 1
