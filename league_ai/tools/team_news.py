"""get_team_news: what happened to a team's players in and after its latest game, from free public news feeds.

Thin wrapper over league_ai.news_feeds (the swappable source adapter). No model calls; results are cached a few
minutes per feed and shared, so a question costs only the tokens of a compact result.
"""
from __future__ import annotations

from typing import Any

from league_ai import news_feeds
from league_ai.tools import ToolSpec


def team_news_tools(client: Any = None) -> list[ToolSpec]:
    def get_team_news(team: str, player: str | None = None, days: int = 3) -> dict[str, Any]:
        code = news_feeds.team_for(team)
        if not code:
            return {"error": f"Couldn't tell which NFL team '{team}' is. Use the team code (SF, KC...) or nickname."}
        out = news_feeds.team_news(code, days=days, player=player)
        out["how_to_read"] = ("in_game_injuries comes from the official play-by-play: hurt = when he went down, returned = he came back "
                              "into the game (False means he did not return). stories are the newest ESPN, recap and club-site "
                              "pieces with their injury lines (coach press-conference quotes land here), headlines are beat-writer "
                              "and local outlets. Say where each fact comes from and when; if nothing covers a player, say so.")
        return out

    return [ToolSpec(
        name="get_team_news",
        description=("Latest news for one NFL team from its most recent game and the days after: who was injured during the game "
                     "and whether he returned (official play-by-play), the game recap, ESPN stories, the club's own site (practice "
                     "reports, inactives, coach press conferences) and beat-writer headlines. Use it for anything after kickoff "
                     "or newer than the injury report: 'postgame injury report', 'did X get hurt', 'what did the coach say', "
                     "'any news on X'. Pass player to focus on one player."),
        input_schema={"type": "object", "properties": {
            "team": {"type": "string", "description": "NFL team code or nickname, e.g. SF, 49ers, Niners"},
            "player": {"type": "string", "description": "Optional player name to focus on"},
            "days": {"type": "integer", "description": "How many days back to read (1-7, default 3)"},
        }, "required": ["team"]},
        fn=get_team_news,
    )]
