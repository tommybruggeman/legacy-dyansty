from api import activity

HIST = [
    {"event_id": "sleeper:7:a1", "kind": "waiver", "season": 2025, "week": 3, "occurred_at": "2025-09-20T10:00:00Z", "owner_name": "Grady",
     "player_id": "1", "player_name": "A", "position": "RB", "faab_bid": 12, "details": {"type": "waiver"}},
    {"event_id": "sleeper:7:d2", "kind": "drop", "season": 2025, "week": 3, "occurred_at": "2025-09-20T10:00:00Z", "owner_name": "Grady",
     "player_id": "2", "player_name": "B", "position": "WR", "details": {"type": "waiver"}},
    {"event_id": "sleeper:draft:d1:2", "kind": "draft_pick", "season": 2026, "week": 0, "occurred_at": "2026-07-10T00:00:00Z", "owner_name": "Nando",
     "player_id": "9", "player_name": "R2", "position": "WR", "details": {"round": 1, "slot": 2, "overall": 2}},
    {"event_id": "sleeper:draft:d1:1", "kind": "draft_pick", "season": 2026, "week": 0, "occurred_at": "2026-07-10T00:00:00Z", "owner_name": "Tommy",
     "player_id": "8", "player_name": "R1", "position": "RB", "details": {"round": 1, "slot": 1, "overall": 1}},
    {"event_id": "sleeper:old26:a5", "kind": "add", "season": 2026, "week": 2, "occurred_at": "2026-09-15T00:00:00Z", "owner_name": "Tommy",
     "player_id": "5", "player_name": "Stale", "position": "TE", "details": {"type": "free_agent"}},
]


def test_moves_pair_add_and_drop():
    items = activity.moves(HIST)
    claim = next(i for i in items if i["id"] == "7")
    assert claim["type"] == "waiver" and claim["adds"][0]["faab"] == 12 and [d["name"] for d in claim["drops"]] == ["B"]


def test_drafts_in_pick_order():
    (draft,) = activity.drafts(HIST)
    assert [p["name"] for p in draft["picks"]] == ["R1", "R2"] and draft["season"] == 2026


def test_merge_uses_live_for_this_season_but_keeps_draft_picks():
    live = [{"event_id": "sleeper:99:a6", "kind": "add", "season": 2026, "owner_name": "Tommy"}]
    merged = activity.merge(HIST, live, 2026)
    ids = {r["event_id"] for r in merged}
    assert "sleeper:old26:a5" not in ids and "sleeper:99:a6" in ids and "sleeper:draft:d1:1" in ids and "sleeper:7:a1" in ids
    assert activity.merge(HIST, [], 2026) == HIST


def test_live_rows_reads_sleeper_transactions():
    tx = {"transaction_id": "55", "type": "waiver", "status": "complete", "leg": 8, "status_updated": 1793300000000,
          "adds": {"11": 3}, "drops": {"12": 3}, "settings": {"waiver_bid": 7}, "roster_ids": [3]}
    calls = []

    def get(path, ttl=0):
        calls.append(path)
        if path.endswith("/transactions/8"):
            return [tx]
        if path.endswith("/rosters"):
            return [{"roster_id": 3, "owner_id": "u3"}]
        return []

    rows, bids = activity.live_rows("L", "S", 2026, 8, [{"owner_name": "Grady", "sleeper_roster_id": 3}],
                              lambda ids: {"11": {"full_name": "New Guy", "position": "WR"}, "12": {"full_name": "Old Guy", "position": "RB"}},
                              {"11": {"salary": 1, "years": 1}}, get)
    kinds = sorted(r["kind"] for r in rows)
    assert kinds == ["drop", "waiver"]
    add = next(r for r in rows if r["kind"] == "waiver")
    assert add["owner_name"] == "Grady" and add["faab_bid"] == 7 and add["player_name"] == "New Guy" and add["contract_salary"] == 1
    assert "league/S/transactions/1" in calls
    assert bids == {(8, "11"): [{"owner": "Grady", "amount": 7.0, "won": True}]}


def test_waiver_bids_include_losing_claims():
    class Owners:
        def name(self, rid):
            return {1: "Nick", 2: "Grady", 3: "Chase"}[rid]

    txs = [{"type": "waiver", "status": "complete", "leg": 9, "adds": {"7": 1}, "settings": {"waiver_bid": 14}},
           {"type": "waiver", "status": "failed", "leg": 9, "adds": {"7": 2}, "settings": {"waiver_bid": 11}},
           {"type": "waiver", "status": "failed", "leg": 9, "adds": {"7": 3}, "settings": {"waiver_bid": 15}},
           {"type": "free_agent", "status": "complete", "leg": 9, "adds": {"8": 1}}]
    bids = activity.waiver_bids(txs, Owners())
    assert [b["owner"] for b in bids[(9, "7")]] == ["Nick", "Chase", "Grady"]  # winner first (ties go to waiver order)
    assert (9, "8") not in bids


def test_dead_cap_index_counts_seasons_charged():
    def state(season, rows):
        return {"season": season, "dead_cap": rows, "cap_adjustments": []}

    a = {"league_team_id": "T1", "player_id": "11", "player_name": "Chase Brown", "amount": 3, "adjustment_type": "dropped_player_charge"}
    b = {"league_team_id": "T2", "player_id": "12", "player_name": "Jake Ferguson", "amount": 2, "adjustment_type": "dropped_player_charge"}
    idx = activity.dead_cap_index([state(2026, [a, b]), state(2027, [a]), state(2028, [])])
    assert idx[("T1", "11")] == {"amount": 3.0, "through": 2027}
    assert idx[("T2", "jake ferguson")] == {"amount": 2.0, "through": 2026}


def test_app_moves_group_add_with_its_drop_and_carry_the_winning_bid():
    from api import activity
    events = [
        {"idempotency_key": "waiver:c1", "event_type": "signed", "player_id": "10", "league_team_id": "t1", "created_at": "2026-12-16T08:00:01+00:00"},
        {"idempotency_key": "waiver-drop:c1", "event_type": "released", "player_id": "20", "league_team_id": "t1", "created_at": "2026-12-16T08:00:00+00:00"},
        {"idempotency_key": "owner-add:u9", "event_type": "signed", "player_id": "30", "league_team_id": "t2", "created_at": "2026-12-20T15:00:00+00:00"},
        {"idempotency_key": "owner-drop:u8", "event_type": "released", "player_id": "40", "league_team_id": "t2", "created_at": "2026-12-17T15:00:00+00:00"},
        {"idempotency_key": "owner-drop:u8:dead-cap-event", "event_type": "dead_cap_created", "player_id": "40", "league_team_id": "t2", "created_at": "2026-12-17T15:00:00+00:00"},
        {"idempotency_key": "sleeper:xyz", "event_type": "signed", "player_id": "50", "league_team_id": "t2", "created_at": "2026-12-17T15:00:00+00:00"},
    ]
    rows = activity.app_rows(events, {"c1": {"bid": 7}}, {"t1": "Tommy", "t2": "Dylan"},
                             {"10": {"full_name": "A", "position": "WR"}}, "L", 2026, {15: "2026-12-21", 16: "2026-12-28"})
    items = {i["id"]: i for i in activity.moves(rows)}
    assert set(items) == {"c1", "u9", "u8"}
    assert items["c1"]["type"] == "waiver" and items["c1"]["adds"][0]["faab"] == 7 and items["c1"]["drops"][0]["player_id"] == "20"
    assert items["u9"]["type"] == "free_agent" and items["u8"]["type"] == "drop"
    assert all(i["week"] == 15 for i in items.values())
