from datetime import datetime, timedelta, timezone

from api import alerts, player_news as pn, player_status as ps

NOW = datetime(2026, 12, 16, 16, 0, tzinfo=timezone.utc)
PLAYERS = [
    {"sleeper_id": "11584", "full_name": "Bucky Irving", "position": "RB", "team": "TB"},
    {"sleeper_id": "1", "full_name": "Mike Evans", "position": "WR", "team": "TB"},
    {"sleeper_id": "2", "full_name": "Josh Allen", "position": "QB", "team": "BUF"},
    {"sleeper_id": "3", "full_name": "Josh Allen", "position": "QB", "team": "JAX"},  # two of them: never matched
]


def h(title, source, hours=1):
    return {"title": title, "source": source, "url": f"https://x/{source}/{hash(title)}", "published_at": NOW - timedelta(hours=hours)}


def test_kind_of():
    assert pn.kind_of("Bucs RB Bucky Irving appears to announce retirement: 'Closing a chapter'") == "away"
    assert pn.kind_of("'7 logging off': Bucky Irving suggests he's retiring in social media post") is None  # speculation
    assert pn.kind_of("Buccaneers running back Bucky Irving makes apparent retirement announcement") == "away"
    assert pn.kind_of("Broncos urged to move on: should Bo Nix retire?") is None
    assert pn.kind_of("Bo Nix away from the team for personal reasons") is None
    assert pn.kind_of("Bucky Irving 'retirement' takes weird twist after injury report") == "away"
    assert pn.kind_of("Bucky Irving says he is not expected to retire") == "back"
    assert pn.kind_of("Bucky Irving returns to practice") == "back"
    assert pn.kind_of("Bucs to retire Mike Evans' jersey number") is None
    assert pn.kind_of("Bucky Irving ruled out for Sunday") is None


def test_match_needs_unique_full_name():
    names = pn.name_index(PLAYERS)
    rows = pn.match([h("Bucky Irving appears to announce retirement", "Yahoo Sports"),
                     h("Josh Allen retirement rumors are silly", "ESPN")], names)
    assert [r["sleeper_id"] for r in rows] == ["11584"]


def test_flag_needs_two_outlets_and_clears():
    names = pn.name_index(PLAYERS)
    one = pn.match([h("Bucky Irving appears to announce retirement", "Yahoo Sports")], names)
    assert pn.flags(one, NOW) == {}
    two = one + pn.match([h("Bucky Irving makes apparent retirement announcement", "NBC Sports", 2)], names)
    assert pn.flags(two, NOW) == {}  # three outlets needed
    two = two + pn.match([h("Buccaneers' Bucky Irving Makes Retirement Plans Clear", "Heavy", 3)], names)
    got = pn.flags(two, NOW)
    assert got["11584"]["flag"] == "Away"
    back = two + pn.match([h("Bucky Irving returns to the team", "ESPN", 0)], names)
    assert pn.flags(back, NOW) == {}
    assert pn.flags(two, NOW + pn.STALE + timedelta(days=1)) == {}


def test_official_labels():
    assert ps.label("Reserve/Retired") == "Retired"
    assert ps.label("Reserve/Left Squad") == "Away"
    assert ps.label("Commissioner Exempt") == "Away"
    assert ps.label("Injured Reserve") == "IR"


def test_retired_sticks_when_off_roster():
    rows = {"9": {"status": "Retired", "body_part": ""}}
    updates, changes = ps.step(rows, {}, NOW)
    assert not changes and not updates


def test_alert_wording():
    a = alerts.status_change(changes=[{"sleeper_id": "11584", "from_status": "Healthy", "to_status": "Away", "source": "news"}],
                             names={"11584": "Bucky Irving"})
    assert a.title.endswith("Bucky Irving may be stepping away")
    assert "Not official" in a.body


def test_only_the_story_subject_is_matched():
    names = pn.name_index(PLAYERS + [{"sleeper_id": "8", "full_name": "Bo Nix", "position": "QB", "team": "DEN"}])
    rows = pn.match([
        h("Bucky Irving's Message About Bo Nix Resurfaces Amid Retirement Buzz", "Heavy"),
        h("Sean Payton Announces Retirement Plans as Broncos HC Demands Improvement From Bo Nix & Co. Before Playoffs", "EssentiallySports"),
        h("Buccaneers' Bucky Irving Makes Retirement Plans Clear", "Heavy"),
        h("Why Bucky Irving Is Seemingly Retiring From NFL", "Heavy"),
        h("'7 logging off': Bucky Irving suggests he's retiring in social media post", "Yardbarker"),
    ], names)
    assert {r["sleeper_id"] for r in rows} == {"11584"}
    assert len(rows) == 2
