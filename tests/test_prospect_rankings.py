from league_ai import prospect_rankings as pr


def _row(aid, name, pos, **kw):
    base = {"cfbd_athlete_id": aid, "name": name, "position": pos, "college": "State", "class_year": 3, "height": 75, "weight": 220}
    base.update(kw)
    return base


ROWS = [
    _row("1", "Jeremiah Smith", "WR", receptions=60, rec_yds=1000, rec_td=12, scrimmage_yds=1000),
    _row("2", "Darian Mensah", "QB", pass_att=300, pass_yds=3000, pass_td=25, pass_int=5, rush_yds=40),
    _row("3", "Jadan Baugh", "RB", rush_att=150, rush_yds=900, rush_td=11, receptions=10, rec_yds=80, scrimmage_yds=980),
]


def test_stat_and_size_lines_come_from_our_data():
    assert pr.stat_line(ROWS[1]) == "3,000 pass yds · 25 TD · 5 INT"
    assert pr.stat_line(ROWS[2]).startswith("150 car · 900 rush yds · 11 rush TD")
    assert pr.size_line(ROWS[0]) == "6'3\" · 220 · Jr"


def test_assemble_matches_ids_and_names_and_drops_unknowns():
    raw = {"headline": "H", "players": [
        {"rank": 1, "athlete_id": "1", "name": "J. Smith", "text": "One. Two. Three.", "tags": ["Rising", "Made up"]},
        {"rank": 2, "athlete_id": "", "name": "Darian Mensah", "text": "QB text."},
        {"rank": 3, "athlete_id": "999", "name": "Not In Table", "text": "x"},
        {"rank": 4, "athlete_id": "3", "name": "Jadan Baugh", "text": "RB text."},
    ], "sources": [{"title": "t", "url": "https://example.com"}, {"title": "bad", "url": "javascript:x"}]}
    prev = {"data": {"players": [{"rank": 1, "athlete_id": "3"}, {"rank": 2, "athlete_id": "1"}]}}
    out = pr.assemble(raw, ROWS, prev)
    assert [p["name"] for p in out["players"]] == ["Jeremiah Smith", "Darian Mensah", "Jadan Baugh"]
    assert [p["move"] for p in out["players"]] == ["up", "new", "down"]
    assert out["players"][0]["tags"] == ["Rising"]
    assert out["players"][0]["photo"].endswith("/1.png")
    assert out["sources"] == [{"title": "t", "url": "https://example.com"}]


def test_candidates_keep_last_weeks_board():
    rows = ROWS + [_row("9", "Deep Sleeper", "TE")]
    cands = pr.candidates(rows, {"9"})
    assert {c["cfbd_athlete_id"] for c in cands} >= {"1", "2", "3", "9"}


def test_waits_for_first_edition():
    from datetime import date
    assert pr.run(object(), object(), today=date(2026, 11, 24)) == {"skipped": "first edition is 2026-12-15"}


def test_production_is_weighted_by_level_of_play():
    fcs = _row("7", "Small School", "QB", conference="MVFC", pass_yds=4000, pass_td=35)
    p4 = _row("8", "Power Arm", "QB", conference="SEC", pass_yds=3200, pass_td=25)
    assert pr.production(p4) > pr.production(fcs)


def test_board_player_outside_candidates_matches_by_name():
    raw = {"players": [{"rank": 1, "athlete_id": "", "name": "Jadan Baugh", "text": "RB text."}]}
    out = pr.assemble(raw, ROWS, None)
    assert out["players"][0]["athlete_id"] == "3"


def test_blend_keeps_position_slots_and_reorders_within_position():
    players = [{"athlete_id": a, "pos": pos} for a, pos in [("q1", "QB"), ("w1", "WR"), ("q2", "QB"), ("q3", "QB")]]
    # Claude: q1, q2, q3. Our model: q3, q1, q2. Blend: q1 .5, q3 1.0, q2 1.5
    out = pr.blend_within_position(players, {"q1": 1.0, "q2": 0.5, "q3": 2.0})
    assert [p["athlete_id"] for p in out] == ["q1", "w1", "q3", "q2"]


def test_mock_pick_parsing():
    assert pr._mock_pick({"mock_pick": 12}) == 12
    assert pr._mock_pick({"mock": "Pick 7 · Jets"}) == 7
    assert pr._mock_pick({"mock": "Not in mocks"}) is None


def test_shipped_model_weights_load_and_score():
    from league_ai import prospect_model as pm
    w = pm.load_weights()
    assert w and set(w["positions"]) == {"QB", "RB", "WR", "TE"}
    runner = {"position": "QB", "rush_ypg_adj": 70.0, "ypa_adj": 8.5}
    pocket = {"position": "QB", "rush_ypg_adj": 5.0, "ypa_adj": 8.5}
    assert pm.model_value(runner, w, 10) > pm.model_value(pocket, w, 10)        # rushing QBs score better
    assert pm.model_value(pocket, w, 5) > pm.model_value(pocket, w, 60)         # earlier mock slot scores better
    assert 0 <= pm.college_grade(runner, w) <= 100


def test_qb_needs_round_one_or_two_mock_and_returning_players_drop():
    rows = [_row(str(i), f"QB {i}", "QB", conference="SEC") for i in range(1, 6)] + [_row("9", "Jeremiah Smith", "WR")]
    raw = {"players": [
        {"rank": 1, "athlete_id": "1", "name": "QB 1", "text": "t", "mock_pick": 3},
        {"rank": 2, "athlete_id": "2", "name": "QB 2", "text": "t", "mock_pick": 90},         # the one exception
        {"rank": 3, "athlete_id": "3", "name": "QB 3", "text": "t", "mock": "Not in mocks"},  # over the limit
        {"rank": 4, "athlete_id": "4", "name": "QB 4", "text": "t", "mock": "Pick 40 · Jets"},
        {"rank": 5, "athlete_id": "5", "name": "QB 5", "text": "t", "mock_pick": 10, "status": "returning"},
        {"rank": 6, "athlete_id": "9", "name": "Jeremiah Smith", "text": "t", "status": "undecided"},
    ]}
    out = pr.assemble(raw, rows, None)
    assert [p["name"] for p in out["players"]] == ["QB 1", "QB 4", "QB 2", "Jeremiah Smith"]   # ordered by mock slot
    assert out["players"][-1]["status"] == "undecided"


def test_declare_note_switches_after_deadline():
    from datetime import date
    assert "official list" in pr.declare_note(date(2027, 1, 20), 2026)
    assert "mid-January 2027" in pr.declare_note(date(2026, 12, 22), 2026)


def test_eligibility_from_high_school_class():
    ok = _row("1", "Rs Soph", "QB", class_year=2, recruit_year=2024, draft_eligible=True)
    unknown = _row("2", "Walk On", "QB", class_year=2)
    assert pr.eligible(ok) is True and pr.eligible(unknown) is None
    assert "HS class 2024, eligible" in pr.candidate_text([ok]) and "HS class unknown" in pr.candidate_text([unknown])


def test_consensus_averages_mocks_and_orders_the_board():
    raw = {"mocks": [
        {"title": "A", "url": "https://a.example", "picks": [{"pick": 3, "name": "Jeremiah Smith"}, {"pick": 10, "name": "Darian Mensah"},
                                                               {"pick": 20, "name": "Jadan Baugh"}]},
        {"title": "B", "url": "https://b.example", "picks": [{"pick": 1, "name": "Jeremiah Smith"}, {"pick": 30, "name": "Jadan Baugh"},
                                                               {"pick": 32, "name": "Nobody Known"}]},
        {"title": "tiny", "url": "https://c.example", "picks": [{"pick": 1, "name": "Jadan Baugh"}]},   # under 3 players: ignored
    ], "players": [
        {"rank": 1, "athlete_id": "3", "name": "Jadan Baugh", "text": "t"},
        {"rank": 2, "athlete_id": "2", "name": "Darian Mensah", "text": "t"},
        {"rank": 3, "athlete_id": "1", "name": "Jeremiah Smith", "text": "t"},
    ]}
    out = pr.assemble(raw, ROWS, None)
    assert [p["name"] for p in out["players"]] == ["Jeremiah Smith", "Jadan Baugh", "Darian Mensah"]
    smith, baugh, mensah = out["players"]
    assert smith["consensus_pick"] == 2 and smith["mocks_listed"] == 2
    assert baugh["consensus_pick"] == 25
    assert mensah["consensus_pick"] == 25 and mensah["mocks_listed"] == 1     # missing from B: 32 + 8 = 40 -> (10 + 40) / 2
    assert len(out["mocks"]) == 2 and "Avg pick 2" in smith["mock"]
