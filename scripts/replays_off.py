"""Turn session replays off (Tommy, 2026-12-11): block new pictures and delete the saved ones.

New uploads are blocked by setting the private 'replays' bucket's file size limit to 1 byte, which every app build
respects (uploads fail quietly; replay.ts never breaks the app). Then every saved picture and its frame rows go.
Reversible later by raising the limit again. Prints counts only.

    python -m scripts.replays_off
"""
from __future__ import annotations

import os

from supabase import create_client


def main() -> int:
    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    try:
        client.storage.update_bucket("replays", {"public": False, "file_size_limit": 1})
        print("[replays] new uploads blocked (file size limit 1 byte)")
    except Exception as exc:
        print(f"[replays] could not block uploads ({type(exc).__name__})")
    os.environ["REPLAY_KEEP_DAYS"] = "0"
    from scripts import prune_replays
    for _ in range(5):  # list() pages at 1,000 sessions; repeat until empty
        prune_replays.main()
    left = 0
    bucket = client.storage.from_("replays")
    for owner in bucket.list("", {"limit": 1000}) or []:
        for folder in bucket.list(owner["name"], {"limit": 1000}) or []:  # what's left: whole-page pictures (<owner>/pages/...)
            path = f"{owner['name']}/{folder['name']}"
            files = [f"{path}/{f['name']}" for f in bucket.list(path, {"limit": 1000}) or []]
            for i in range(0, len(files), 100):
                bucket.remove(files[i:i + 100])
            if not files:
                left += 1
    print(f"[replays] folders left with nothing removed: {left}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
