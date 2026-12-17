"""Create (or reset) Apple's App Review login and link it to the commissioner's team.

Prints nothing secret: the new password goes to $GITHUB_ENV (masked) and to
mobile/store/metadata/review_information/demo_password.txt on the runner only.
"""
from __future__ import annotations

import os
import secrets
import sys

from supabase import create_client

EMAIL = "applereview@legacydynasty.app"


def _current_commissioner_team(client) -> dict | None:
    """The commissioner's team in the real (non-test) league whose active season is the newest."""
    rows = (client.table("league_memberships").select("league_id,league_team_id").eq("role", "commissioner")
            .not_.is_("league_team_id", "null").execute().data or [])
    if not rows:
        return None
    ids = sorted({str(r["league_id"]) for r in rows})
    leagues = {str(l["id"]): l for l in client.table("leagues").select("*").in_("id", ids).execute().data or []}
    seasons = client.table("league_seasons").select("league_id,season").eq("is_active", True).in_("league_id", ids).execute().data or []
    active = {str(r["league_id"]): int(r["season"]) for r in seasons}
    real = [r for r in rows if not (leagues.get(str(r["league_id"])) or {}).get("is_test")] or rows
    best = max(real, key=lambda r: active.get(str(r["league_id"]), 0))
    return {**best, "season": active.get(str(best["league_id"]))}


def main() -> int:
    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    password = "Ld-" + secrets.token_urlsafe(12)
    print(f"::add-mask::{password}", flush=True)

    user = next((u for u in client.auth.admin.list_users(per_page=1000) if (u.email or "").lower() == EMAIL), None)
    if user:
        client.auth.admin.update_user_by_id(user.id, {"password": password, "email_confirm": True})
        print("[review] login reset", flush=True)
    else:
        user = client.auth.admin.create_user({"email": EMAIL, "password": password, "email_confirm": True}).user
        print("[review] login created", flush=True)

    boss = _current_commissioner_team(client)
    if not boss:
        print("[review] no commissioner membership with a team; can't link the demo login", flush=True)
        return 1
    # One link only, to the league everyone is playing in now (an old copy showed last season's Home).
    links = client.table("league_memberships").select("league_id").eq("user_id", user.id).execute().data or []
    print(f"[review] demo links before: {len(links)}; linking to the league with active season {boss.get('season')}", flush=True)
    for row in links:
        if str(row["league_id"]) != str(boss["league_id"]):
            client.table("league_memberships").delete().eq("user_id", user.id).eq("league_id", row["league_id"]).execute()
    try:
        client.table("user_active_league").delete().eq("user_id", user.id).execute()
    except Exception:
        pass
    client.table("league_memberships").upsert(
        {"league_id": boss["league_id"], "user_id": user.id, "role": "member", "league_team_id": boss["league_team_id"]},
        on_conflict="league_id,user_id",
    ).execute()
    print("[review] linked to the commissioner's team", flush=True)

    with open(os.environ["GITHUB_ENV"], "a") as env:
        env.write(f"REVIEW_EMAIL={EMAIL}\nREVIEW_PASSWORD={password}\n")
    with open("mobile/store/metadata/review_information/demo_password.txt", "w") as f:
        f.write(password)
    return 0


if __name__ == "__main__":
    sys.exit(main())
