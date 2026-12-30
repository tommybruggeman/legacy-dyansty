from datetime import datetime, timezone
from types import SimpleNamespace

from league_ai import shadow_model, shadow_grade


def test_enabled_through_jan_20_2027(monkeypatch):
    monkeypatch.delenv("LEAGUE_AI_SHADOW", raising=False)
    assert shadow_model.enabled(datetime(2027, 1, 15, tzinfo=timezone.utc))
    assert not shadow_model.enabled(datetime(2027, 1, 22, tzinfo=timezone.utc))
    monkeypatch.setenv("LEAGUE_AI_SHADOW", "off")
    assert not shadow_model.enabled(datetime(2026, 12, 20, tzinfo=timezone.utc))


def test_quiet_blocks_writes_and_cards():
    calls = []
    tools = SimpleNamespace(tools={n: SimpleNamespace(fn=lambda _n=n, **kw: calls.append(_n) or {"real": _n})
                                   for n in ("remember", "log_prediction", "propose_trade", "get_player_stats")})
    ran = shadow_model.quiet(tools)
    assert tools.tools["remember"].fn(text="x") == {"logged": True}
    assert tools.tools["log_prediction"].fn() == {"logged": True}
    assert "card" in tools.tools["propose_trade"].fn()
    assert tools.tools["get_player_stats"].fn(name="A") == {"real": "get_player_stats"}
    assert calls == ["get_player_stats"]
    assert ran == ["remember", "log_prediction", "propose_trade", "get_player_stats"]


def test_start_skips_without_factory_or_with_images():
    assert shadow_model.start(None, None, tools_factory=None, images=None) is None
    assert shadow_model.start(None, None, tools_factory=lambda: None, images=[object()]) is None


class _Q:
    def __init__(self, rows):
        self.rows = rows

    def __getattr__(self, name):
        return lambda *a, **k: self

    def execute(self):
        return SimpleNamespace(data=self.rows)


def test_report_counts_agreement_and_wins():
    rows = [{"id": 1, "result": {"topic": "lookup", "effort": "low",
                                 "primary": {"model": "claude-sonnet-5-5", "ok": True, "cost": 0.1, "seconds": 6, "facts_wrong": 0},
                                 "shadow": {"model": "claude-haiku-5-5", "ok": True, "cost": 0.005, "seconds": 4, "facts_wrong": 1},
                                 "judge": {"same_call": True, "winner": "claude-haiku-5-5", "accuracy_gap": "none"}}}]
    client = SimpleNamespace(table=lambda name: _Q(rows))
    out = shadow_grade.report(client)
    assert out["all"]["same_call"] == "100%"
    assert out["all"]["judge_wins"] == {"haiku-5-5": 1}
    assert out["topic=lookup"]["answers_with_a_wrong_fact"] == {"sonnet-5-5": "0%", "haiku-5-5": "100%"}


def test_grade_handles_uuid_ids(monkeypatch):
    rows = [{"id": "4567b8d3-10b2-419e-8882-c7b432d51e59", "league_id": "L", "question": "q", "result": {
        "primary": {"model": "claude-sonnet-5-5", "ok": True, "text": "A"}, "shadow": {"model": "claude-haiku-5-5", "ok": True, "text": "B"}}}]
    updates = []

    class Q(_Q):
        def update(self, payload):
            updates.append(payload)
            return self

    client = SimpleNamespace(table=lambda name: Q(rows))
    monkeypatch.setattr(shadow_grade, "judge", lambda *a, **k: ({"same_call": True, "better": "tie", "accuracy_gap": "none", "why": "x"},
                                                                 {"input_tokens": 10, "output_tokens": 5}))
    monkeypatch.setitem(__import__("sys").modules, "anthropic", SimpleNamespace(Anthropic=lambda **k: None))
    shadow_grade.grade(client)
    assert updates and updates[0]["result"]["judge"]["winner"] == "tie"
