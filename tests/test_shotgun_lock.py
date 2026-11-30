import unittest

from api import home


def _t(score, rest, left):
    return {"score": score, "rest": rest, "left": left, "playing": 0, "projected": round(score + rest, 1)}


class ShotgunLockTest(unittest.TestCase):
    def test_nine_points_back_with_a_player_left_is_not_locked(self):
        # Last place projects 9 under the next team and still has a player going: not locked.
        live = {1: _t(80.0, 5.0, 1), 2: _t(94.0, 0.0, 0), 3: _t(120.0, 0.0, 0)}
        out = home.shotgun(live, {1: "A", 2: "B", 3: "C"}, {}, None, 10.0)
        self.assertFalse(out["locked"])

    def test_locked_once_last_place_cannot_get_there(self):
        live = {1: _t(60.0, 2.0, 1), 2: _t(110.0, 0.0, 0), 3: _t(120.0, 0.0, 0)}
        out = home.shotgun(live, {1: "A", 2: "B", 3: "C"}, {}, None, 10.0)
        self.assertTrue(out["locked"])
        self.assertEqual(out["last"]["roster_id"], 1)

    def test_locked_when_last_place_is_done_below_everyone_done(self):
        live = {1: _t(90.0, 0.0, 0), 2: _t(91.0, 0.0, 0), 3: _t(120.0, 0.0, 0)}
        self.assertTrue(home.shotgun(live, {}, {}, None, 10.0)["locked"])


if __name__ == "__main__":
    unittest.main()
