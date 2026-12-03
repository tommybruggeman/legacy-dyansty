from types import SimpleNamespace

from api import go_live


ARMED = {"league_id": "L", "armed": True, "enabled": False, "own_from_week": 15}


def test_not_due_while_week_14_is_being_played():
    assert not go_live.due(ARMED, {"current": 14, "last_final": 13})


def test_due_the_moment_week_14_is_final():
    assert go_live.due(ARMED, {"current": 15, "last_final": 14})


def test_never_due_unarmed_live_or_without_a_week():
    state = {"current": 15, "last_final": 14}
    assert not go_live.due({**ARMED, "armed": False}, state)
    assert not go_live.due({**ARMED, "enabled": True}, state)
    assert not go_live.due({**ARMED, "own_from_week": None}, state)
    assert not go_live.due(ARMED, None)  # our schedule can't be read: wait, don't guess


def test_faab_is_budget_minus_spent():
    teams = [{"id": "a", "sleeper_roster_id": 1}, {"id": "b", "sleeper_roster_id": 2}, {"id": "c", "sleeper_roster_id": None}]
    rosters = [{"roster_id": 1, "settings": {"waiver_budget_used": 37}}, {"roster_id": 2, "settings": {}}]
    assert go_live.faab_rows(teams, rosters, 100) == [{"league_team_id": "a", "amount": 63.0}, {"league_team_id": "b", "amount": 100.0}]
    assert go_live.faab_rows(teams, rosters, None) == []


def test_lineups_follow_slot_order_and_keep_empty_slots():
    teams = [{"id": "a", "sleeper_roster_id": 1}]
    matchups = [{"roster_id": 1, "starters": ["11", "0", "33"]}]
    out = go_live.lineup_rows(teams, matchups, ["QB", "RB", "WR", "FLEX"])
    assert out == [{"league_team_id": "a", "slots": [{"slot": "QB", "player_id": "11"}, {"slot": "RB", "player_id": None},
                                                     {"slot": "WR", "player_id": "33"}, {"slot": "FLEX", "player_id": None}]}]


class Table:
    def __init__(self, db, name):
        self.db, self.name = db, name

    def __getattr__(self, attr):
        return lambda *a, **k: self

    def execute(self):
        return SimpleNamespace(data=self.db.get(self.name, []))


class Client:
    def __init__(self, db):
        self.db, self.calls = db, []

    def table(self, name):
        return Table(self.db, name)

    def rpc(self, fn, params):
        self.calls.append((fn, params))
        return SimpleNamespace(execute=lambda: SimpleNamespace(data={"changed": False}))


def test_run_waits_during_week_14_and_never_syncs_or_flips():
    client = Client({"league_app_transactions": [ARMED]})
    synced = []
    assert go_live.run(client, week_state=lambda: {"current": 14, "last_final": 13}, sync=synced.append) == 0
    assert synced == [] and client.calls == []


def test_run_with_nothing_armed_is_one_read():
    client = Client({})
    assert go_live.run(client, week_state=lambda: 1 / 0) == 0  # the game week isn't even read


def test_tie_order_is_reverse_standings():
    teams = [{"id": "a", "sleeper_roster_id": 1}, {"id": "b", "sleeper_roster_id": 2}, {"id": "c", "sleeper_roster_id": 3}]
    standing = [{"roster_id": 2}, {"roster_id": 3}, {"roster_id": 1}]  # best first
    assert go_live.priority_rows(teams, standing) == [{"league_team_id": "a", "priority": 1}, {"league_team_id": "c", "priority": 2},
                                                      {"league_team_id": "b", "priority": 3}]
