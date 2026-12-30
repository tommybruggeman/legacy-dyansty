from pipeline.league_history.run import app_history_rows


def test_app_moves_get_source_and_summary():
    rows = [{"league_id": "L", "event_id": "app:t:a1", "kind": "waiver", "owner_name": "A", "player_name": "P", "position": "WR", "faab_bid": 3.0},
            {"league_id": "L", "event_id": "app:t:d2", "kind": "drop", "owner_name": "A", "player_name": "Q", "position": "RB", "faab_bid": None}]
    out = app_history_rows(rows)
    assert all(r["source"] == "app" and r["refreshed_at"] and r["counterparty_names"] == [] for r in out)
    assert out[0]["summary"] == "A added P (WR) for $3 FAAB" and out[1]["summary"] == "A dropped Q (RB)"
    assert out[0]["event_id"] == "app:t:a1"
