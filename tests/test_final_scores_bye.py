from scripts import final_scores


class _Q:
    def __init__(self, data): self.data = data
    def select(self, *a): return self
    def eq(self, *a): return self
    def limit(self, *a): return self
    def execute(self): return self


class _DB:
    def __init__(self, lines): self.lines, self.reads = lines, 0
    def table(self, name):
        self.reads += 1
        return _Q([{"lines": self.lines}])


def test_quick_probe_hit_needs_no_read():
    db = _DB({})
    assert final_scores.saved_has_def(db, 2026, 10, {"has_def": True}) and db.reads == 0


def test_probe_team_on_bye_still_counts_other_defenses():
    db = _DB({"KC": {"pos": "DEF", "stats": {}}, "123": {"pos": "RB", "stats": {}}})
    assert final_scores.saved_has_def(db, 2026, 10, {"has_def": False})


def test_week_without_defense_lines_is_refilled():
    db = _DB({"123": {"pos": "RB", "stats": {}}})
    assert not final_scores.saved_has_def(db, 2026, 10, {"has_def": False})
