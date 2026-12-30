from datetime import datetime, timedelta, timezone

from api import season_awards as sa


def test_reveal_is_tuesday_after_final_9am_mountain():
    assert sa.reveal_at(2026, 17) == datetime(2027, 1, 5, 16, tzinfo=timezone.utc)
    assert sa.reveal_at(2025, 17) == datetime(2025, 12, 30, 16, tzinfo=timezone.utc)


def test_fixed_scale():
    assert sa.overall_grade(3.2) == "A+" and sa.overall_grade(2.0) == "A" and sa.overall_grade(0) == "C" and sa.overall_grade(-2) == "F"


def _lineup(season, week, owner, starters, best=None):
    pts = round(sum(p["pts"] for p in starters), 2)
    return dict(season=season, week=week, owner_name=owner, details=dict(starters=starters, bench=[], points=pts, best=best or pts))


def _game(season, week, a, b, pa, pb, playoff=False):
    return [dict(season=season, week=week, owner_name=a, opponent_name=b, points=pa, opponent_points=pb, won=pa > pb, is_playoff=playoff),
            dict(season=season, week=week, owner_name=b, opponent_name=a, points=pb, opponent_points=pa, won=pb > pa, is_playoff=playoff)]


def test_build_two_teams_hidden_until_reveal():
    lineups, games = [], []
    for w in range(1, 4):
        lineups += [_lineup(2026, w, "Ann A", [{"id": "1", "pos": "QB", "pts": 30.0}, {"id": "2", "pos": "RB", "pts": 10.0}]),
                    _lineup(2026, w, "Bob B", [{"id": "3", "pos": "QB", "pts": 12.0}, {"id": "4", "pos": "RB", "pts": 8.0 + w}])]
        games += _game(2026, w, "Ann A", "Bob B", 40.0, 20.0 + w, playoff=w == 3)
    tables = {2026: [dict(rank=1, name="Ann A"), dict(rank=2, name="Bob B")]}
    args = dict(games=games, place={2026: {"Ann A": 1, "Bob B": 2}}, tables=tables, events=[], lineups=lineups, matchups=games,
                cap_per_team=225.0, names={"1": "Qb One", "2": "Rb Two", "3": "Qb Three", "4": "Rb Four"}, rookie_year={"4": 2026})
    assert sa.build(now=sa.reveal_at(2026, 3) - timedelta(minutes=1), **args) == []
    out = sa.build(now=sa.reveal_at(2026, 3), **args)
    assert [a["season"] for a in out] == [2026]
    got = {x["key"]: x for g in out[0]["groups"] for x in g["awards"]}
    assert got["mvp"]["win"]["name"] == "Qb One" and got["mvp"]["win"]["value"] == "60.0"
    assert got["roy"]["win"]["name"] == "Rb Four"
    assert got["pmvp"]["win"]["team"] == "QB · Ann"
    assert got["shotgun"]["win"]["name"] == "Bob" and got["shotgun"]["win"]["value"] == "3"
    assert out[0]["moy"]["name"] == "Ann" and len(out[0]["managers"]) == 2
