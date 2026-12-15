from services import team_roster_state as trs


class _Q:
    def __init__(self, rows):
        self.rows = rows

    def select(self, *_):
        return self

    def in_(self, _col, ids):
        self.ids = set(ids)
        return self

    def execute(self):
        return type("R", (), {"data": [r for r in self.rows if r["sleeper_id"] in self.ids]})()


class _Client:
    def __init__(self, rows):
        self.rows = rows

    def table(self, name):
        assert name == "nfl_players"
        return _Q(self.rows)


def test_roster_takes_position_from_nfl_players():
    roster = [{"sleeper_player_id": "1", "pos": "WR"}, {"sleeper_player_id": "2", "pos": "TE"}]
    out = trs._nfl_positions(_Client([{"sleeper_id": "1", "position": "RB"}]), roster)
    assert [r["pos"] for r in out] == ["RB", "TE"]  # missing from nfl_players keeps the snapshot's


def test_roster_positions_survive_a_failed_read():
    class Broken:
        def table(self, _):
            raise RuntimeError("down")
    roster = [{"sleeper_player_id": "1", "pos": "WR"}]
    assert trs._nfl_positions(Broken(), roster) == roster
