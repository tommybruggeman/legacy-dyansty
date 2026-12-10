"""Which app builds may still run (the forced-update check). No sign-in.

Screen and data changes reach every phone over the air (EAS Update, .github/workflows/app-update.yml).
A change to the app's native code can't: it needs a new App Store version. When one ships, raise MIN_BUILD
(or set APP_MIN_BUILD on the Cloud Run service) to that build number, and phones on older builds show a
full-screen "Update Legacy Dynasty" page with an App Store button instead of the app.
"""

from __future__ import annotations

import os
from typing import Any

# 115 = App Store 1.0.1, the oldest build over-the-air updates still reach (1.0.0 build 112 can't get them).
MIN_BUILD = 115
STORE_URL = "https://apps.apple.com/app/id6827836037"


def min_build() -> int:
    raw = os.getenv("APP_MIN_BUILD", "").strip()
    return int(raw) if raw.isdigit() else MIN_BUILD


def version_info() -> dict[str, Any]:
    return {"min_build": min_build(), "store_url": STORE_URL}
