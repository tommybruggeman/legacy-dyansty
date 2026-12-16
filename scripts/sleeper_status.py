"""Print the real league's Sleeper status and playoff settings (numbers only, no names)."""
import requests

LEAGUE = "1361083066197491712"
d = requests.get(f"https://api.sleeper.app/v1/league/{LEAGUE}", timeout=25).json()
s = d.get("settings") or {}
print("status", d.get("status"), "season", d.get("season"))
print({k: s.get(k) for k in ("playoff_week_start", "playoff_teams", "playoff_round_type", "leg", "last_scored_leg", "playoff_type")})
print("nfl state", {k: v for k, v in requests.get("https://api.sleeper.app/v1/state/nfl", timeout=25).json().items() if k in ("week", "season_type", "leg")})
