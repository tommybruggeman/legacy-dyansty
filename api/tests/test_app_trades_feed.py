from api.activity import app_trade_cards


def test_app_trade_becomes_a_trade_card_with_cap_as_faab():
    rows = [{"id": "x1", "decided_at": "2026-12-04T05:00:00Z", "from_league_team_id": "A", "to_league_team_id": "B",
             "players": [{"player_id": "1", "name": "Qb One", "from_league_team_id": "A", "to_league_team_id": "B"},
                         {"player_id": "2", "name": "Rb Two", "from_league_team_id": "B", "to_league_team_id": "A"}],
             "picks": [{"draft_pick_id": "p", "label": "2027 R3", "from_league_team_id": "A", "to_league_team_id": "B"}],
             "cap": [{"amount": 2, "season": 2026, "from_league_team_id": "A", "to_league_team_id": "B"}]}]
    [card] = app_trade_cards(rows, 2026, 14, {"A": "Alex", "B": "Jules"}, {"1": {"salary": 48, "years": 2}, "2": {"salary": 34, "years": 2}})
    assert card["id"] == "app-x1" and card["owners"] == ["Alex", "Jules"]
    alex, jules = card["sides"]
    assert [p["name"] for p in alex["players"]] == ["Rb Two"] and alex["faab"] == -2.0 and alex["cap_change"] == -14.0
    assert [p["label"] for p in jules["picks"]] == ["2027 R3"] and jules["faab"] == 2.0


def test_app_trade_cap_in_later_seasons_shows_by_year():
    rows = [{"id": "x2", "decided_at": "2026-12-04T05:00:00Z", "from_league_team_id": "A", "to_league_team_id": "B",
             "players": [], "picks": [],
             "cap": [{"amount": 5, "season": 2026, "from_league_team_id": "A", "to_league_team_id": "B"},
                     {"amount": 3, "season": 2027, "from_league_team_id": "A", "to_league_team_id": "B"}]}]
    [card] = app_trade_cards(rows, 2026, 14, {"A": "Alex", "B": "Jules"}, {})
    alex, jules = card["sides"]
    assert alex["faab"] == -5.0 and alex["cap_years"] == [{"season": 2027, "amount": -3.0}]
    assert jules["faab"] == 5.0 and jules["cap_years"] == [{"season": 2027, "amount": 3.0}]
