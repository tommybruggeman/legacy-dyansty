import unittest
from datetime import datetime, timezone
from unittest import mock

from league_ai import news_feeds as nf


def play(text, q=2, clock="5:12"):
    return {"text": text, "period": {"number": q}, "clock": {"displayValue": clock}}


SUMMARY = {
    "boxscore": {"players": [{"team": {"abbreviation": "SF"}, "statistics": [{"athletes": [
        {"athlete": {"displayName": "Deebo Samuel", "shortName": "D. Samuel"}},
        {"athlete": {"displayName": "Christian West", "shortName": "C. West"}}]}]}]},
    "drives": {"previous": [{"plays": [
        play("J.Price right end to SF 46 for 2 yards (F.Warner). SF-C.West was injured during the play.", 1, "9:01"),
        play("(Shotgun) J.Price left end. ** Injury Update: SF-C.West has returned to the game.", 1, "4:40"),
        play("(Shotgun) D.Samuel right end to SEA 12 for 8 yards (B.Murphy). SF-D.Samuel was injured during the play. His return is Questionable.", 4, "2:10"),
        play("S.Darnold pass deep middle to J.Smith-Njigba for 21 yards. SEA-A.Bradford was injured during the play.", 3, "1:00"),
    ]}]},
    "article": {"headline": "Mac Jones rallies the 49ers", "published": "2026-11-30T00:47:33Z",
                "story": "<p>Mac Jones threw two touchdown passes.</p><p>Samuel left with an ankle injury and did not return. Coach Kyle Shanahan said Samuel would get an MRI on Monday.</p>"},
}


class GameInjuryTests(unittest.TestCase):
    def test_play_by_play_injuries_with_returns(self):
        rows = {r["player"]: r for r in nf.game_injuries(SUMMARY)}
        self.assertEqual(rows["Christian West"]["returned"], True)
        self.assertEqual(rows["Christian West"]["hurt"], "Q1 9:01")
        self.assertEqual(rows["Deebo Samuel"]["returned"], False)
        self.assertEqual(rows["Deebo Samuel"]["return_status"], "Questionable")
        self.assertEqual(rows["A.Bradford"]["team"], "SEA")

    def test_recap_injury_lines(self):
        lines = nf.injury_lines(SUMMARY["article"]["story"])
        self.assertEqual(lines, ["Samuel left with an ankle injury and did not return.", "Coach Kyle Shanahan said Samuel would get an MRI on Monday."])
        self.assertEqual(nf.injury_lines(SUMMARY["article"]["story"], ["mri"]), ["Coach Kyle Shanahan said Samuel would get an MRI on Monday."])

    def test_team_names(self):
        self.assertEqual(nf.team_for("Niners"), "SF")
        self.assertEqual(nf.team_for("kc"), "KC")
        self.assertEqual(nf.team_for("Washington Commanders"), "WAS")
        self.assertIsNone(nf.team_for("Mars Rovers"))

    def test_team_news_combines_sources_and_survives_a_dead_one(self):
        now = datetime(2026, 11, 30, 2, 0, tzinfo=timezone.utc)
        sched = {"events": [{"id": "1", "date": "2026-11-29T21:25Z", "competitions": [{"status": {"type": {"state": "post"}},
                 "competitors": [{"team": {"abbreviation": "SF"}}, {"team": {"abbreviation": "SEA"}}]}]},
                            {"id": "2", "date": "2026-12-06T21:25Z", "competitions": [{}]}]}
        news = {"articles": [{"type": "HeadlineNews", "id": "9", "published": "2026-11-30T01:00:00Z", "headline": "49ers' Samuel hurts ankle",
                              "description": "Samuel left Sunday's game with an ankle injury."},
                             {"type": "Story", "id": "8", "published": "2026-11-29T11:00:00Z", "headline": "NFL Week 12 uniforms", "description": "Alternates."}]}
        story = {"headlines": [{"story": "Samuel will have an MRI on his ankle Monday, Shanahan said. The team flew home."}]}
        rss = ("<rss><item><title><![CDATA[Kyle Shanahan Postgame Press Conference]]></title><link>https://www.49ers.com/news/x</link>"
               "<pubDate>Mon, 30 Nov 2026 01:30:00 GMT</pubDate><description>Shanahan on the comeback win.</description></item></rss>")
        page = "<p>Shanahan said Samuel's ankle is a sprain and he is day-to-day.</p>"

        def fake(url, as_json=True):
            if "schedule" in url:
                return sched
            if "summary" in url:
                return SUMMARY
            if "news?team" in url:
                return news
            if "content.core" in url:
                return story
            if "rss/news" in url:
                return rss
            if "49ers.com/news" in url:
                return page
            raise RuntimeError("google is down")

        with mock.patch.object(nf, "_fetch", side_effect=fake):
            out = nf.team_news("SF", days=2, player="Deebo Samuel", now=now)
        self.assertEqual(out["last_game"], {"vs": "SEA", "date": "2026-11-29", "state": "post"})
        self.assertEqual([h["player"] for h in out["in_game_injuries"]], ["Deebo Samuel"])
        titles = [s["title"] for s in out["stories"]]
        self.assertIn("Kyle Shanahan Postgame Press Conference", titles)
        self.assertNotIn("NFL Week 12 uniforms", titles)
        press = next(s for s in out["stories"] if s["title"].startswith("Kyle"))
        self.assertEqual(press["lines"], ["Shanahan said Samuel's ankle is a sprain and he is day-to-day."])
        espn = next(s for s in out["stories"] if s["title"].startswith("49ers'"))
        self.assertEqual(espn["lines"], ["Samuel will have an MRI on his ankle Monday, Shanahan said."])
        self.assertEqual(out["unavailable"], ["google_news"])

    def test_google_news_drops_content_farms(self):
        rss = ("<rss>"
               "<item><title>Deebo Samuel leaves with shoulder injury - USA Today</title><pubDate>Mon, 30 Nov 2026 01:04:00 GMT</pubDate><source url='x'>USA Today</source></item>"
               "<item><title>Deebo Samuel Exits Game - cwibc.co.id</title><pubDate>Mon, 30 Nov 2026 00:44:00 GMT</pubDate><source url='x'>cwibc.co.id</source></item>"
               "<item><title>Inactives Week 12 - 49ers.com</title><pubDate>Sun, 29 Nov 2026 19:54:00 GMT</pubDate><source url='x'>49ers.com</source></item>"
               "</rss>")
        with mock.patch.object(nf, "_fetch", return_value=rss):
            got = nf.google_news("SF", datetime(2026, 11, 28, tzinfo=timezone.utc), ["Samuel"])
        self.assertEqual([(g["source"], g["title"]) for g in got],
                         [("USA Today", "Deebo Samuel leaves with shoulder injury"), ("49ers.com", "Inactives Week 12")])


if __name__ == "__main__":
    unittest.main()
