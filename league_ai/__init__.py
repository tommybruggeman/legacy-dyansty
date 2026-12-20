"""League AI: Claude-powered co-GM for the Legacy dynasty app.

Read-only over league state. Entry point: league_ai.service.answer().
"""

# Leagues set up from ESPN answer Sleeper-shaped reads here (league_source); Sleeper leagues are untouched.
import league_source as _league_source

_league_source.install_requests_hook()
