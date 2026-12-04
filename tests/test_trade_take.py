from types import SimpleNamespace as N

from api import trade_take

ME = {"players": [
    {"player_id": "1", "contract_id": "c1", "name": "Qb One", "pos": "QB", "ppg": 22.7, "value": 90, "salary": 48, "years": 2},
    {"player_id": "2", "contract_id": "c2", "name": "Qb Two", "pos": "QB", "ppg": 18.0, "value": 60, "salary": 30, "years": 1},
]}
GET = [{"player_id": "9", "contract_id": "c9", "name": "Rb Nine", "pos": "RB", "ppg": 22.1, "value": 70, "salary": 34, "years": 2}]


class FakeSdk:
    calls = 0

    class messages:  # noqa: N801
        @staticmethod
        def create(**kwargs):
            FakeSdk.calls += 1
            assert "Never say who wins" in kwargs["system"]
            return N(content=[N(type="text", text="You trade QB points for RB points.")], usage=N(input_tokens=300, output_tokens=40))


def test_facts_cover_lineup_cap_and_partner_over_cap():
    f = trade_take.facts(me=ME, gives=[ME["players"][0]], gets=GET, slots=["QB", "RB", "SUPER_FLEX"], season=2026,
                         record="7-6", place="5th of 12", cap_left={2026: 15.5}, their_cap_left={2026: -2.0}, partner="Jules")
    assert f["starting_lineup"].startswith("+") or f["starting_lineup"].startswith("-")
    assert "through 2027" in f["you_get"][0]
    assert "$15.5 in 2026" in f["your_cap_left_after"]
    assert "Jules would be over the cap" in f["note"]


def test_take_is_remembered_by_key():
    f = trade_take.facts(me=ME, gives=[ME["players"][0]], gets=GET, slots=["QB", "RB"], season=2026)
    key = trade_take.key_of("L", "T", [ME["players"][0]], GET)
    FakeSdk.calls = 0
    a = trade_take.take(f, key=key, sdk=FakeSdk())
    b = trade_take.take(f, key=key, sdk=FakeSdk())
    assert a["text"] == b["text"] and b["cached"] and FakeSdk.calls == 1


def test_cap_after():
    assert trade_take.cap_after(10, [{"contract_id": "a", "salary": 48}], [{"contract_id": "b", "salary": 34}], 0, 5) == 19
