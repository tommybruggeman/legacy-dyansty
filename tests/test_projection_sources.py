from league_ai import projection_sources as ps


def test_espn_lines_maps_stats_and_picks_the_week():
    payload = {"players": [{"player": {"id": 1, "stats": [
        {"statSourceId": 0, "statSplitTypeId": 1, "seasonId": 2025, "scoringPeriodId": 3, "stats": {"3": 999}},
        {"statSourceId": 1, "statSplitTypeId": 1, "seasonId": 2025, "scoringPeriodId": 3, "stats": {"3": 250, "4": 2, "53": 1}}]}}]}
    out = ps.espn_lines(payload, 2025, 3, lambda i: "S1" if i == 1 else None)
    assert out == {"S1": {"pass_yd": 250.0, "pass_td": 2.0, "rec": 1.0}}
    assert ps.ppr(out["S1"]) == 250 * 0.04 + 8 + 1


def test_ratio_and_blend():
    assert ps.ratio(None, 10) is None
    assert ps.ratio(5, 1) is None          # Sleeper line too small
    assert ps.ratio(30, 10) == 1.6         # capped
    assert ps.blend(20, [(1.2, 0.5), (None, 0.3)]) == 20 * 1.1


def test_opportunity_uses_only_earlier_games():
    table = ps.opportunity_table([{"player_id": "G", "week": w, "total_fantasy_points_exp": w} for w in (1, 2, 3, 4)], lambda g: "S")
    assert ps.opportunity_before(table, "S", 4) == 2.0
    assert ps.opportunity_before(table, "S", 2) is None
