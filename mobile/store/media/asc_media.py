"""Puts the posters, real screens and the preview video on a draft App Store version (default 1.0.1).

    python asc_media.py VERSION SHOTS_DIR [VIDEO.mp4]

Creates the draft version when it doesn't exist yet, replaces its iPhone screenshots with SHOTS_DIR/*.png
(in file-name order) and its app preview with VIDEO. Nothing is submitted: the owner reviews the draft in
App Store Connect. Prints counts and states only (public Actions log).
Env: ASC_KEY_ID, ASC_ISSUER_ID, ASC_KEY_P8.
"""
from __future__ import annotations

import hashlib
import os
import sys
import time
from pathlib import Path

import jwt
import requests

API = "https://api.appstoreconnect.apple.com/v1"
BUNDLE = "com.tommybruggeman.legacydynasty"


def headers() -> dict:
    now = int(time.time())
    token = jwt.encode({"iss": os.environ["ASC_ISSUER_ID"].strip(), "iat": now, "exp": now + 1100, "aud": "appstoreconnect-v1"},
                       os.environ["ASC_KEY_P8"], algorithm="ES256", headers={"kid": os.environ["ASC_KEY_ID"].strip()})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def call(method: str, path: str, **kw) -> dict:
    r = requests.request(method, path if path.startswith("http") else API + path, headers=headers(), timeout=60, **kw)
    if r.status_code >= 400:
        raise SystemExit(f"[media] {method} {path.split('?')[0]} failed: {r.status_code} {r.text[:400]}")
    return r.json() if r.text else {}


def upload(kind: str, parent_rel: str, parent_type: str, parent_id: str, path: Path, extra: dict | None = None) -> None:
    """Reserve, PUT the parts, then commit with the MD5 (Apple's asset upload flow)."""
    data = path.read_bytes()
    res = call("POST", f"/{kind}", json={"data": {"type": kind, "attributes": {"fileName": path.name, "fileSize": len(data), **(extra or {})},
                                                    "relationships": {parent_rel: {"data": {"type": parent_type, "id": parent_id}}}}})
    item = res["data"]
    for op in item["attributes"]["uploadOperations"]:
        part = data[op["offset"]:op["offset"] + op["length"]]
        hdrs = {h["name"]: h["value"] for h in op.get("requestHeaders", [])}
        r = requests.request(op["method"], op["url"], headers=hdrs, data=part, timeout=300)
        if r.status_code >= 300:
            raise SystemExit(f"[media] upload part failed: {r.status_code}")
    call("PATCH", f"/{kind}/{item['id']}", json={"data": {"type": kind, "id": item["id"],
                                                          "attributes": {"uploaded": True, "sourceFileChecksum": hashlib.md5(data).hexdigest()}}})
    print(f"[media] uploaded {path.name}")


def main() -> int:
    version, shots_dir = sys.argv[1], Path(sys.argv[2])
    video = Path(sys.argv[3]) if len(sys.argv) > 3 else None
    app = call("GET", f"/apps?filter[bundleId]={BUNDLE}")["data"][0]
    versions = call("GET", f"/apps/{app['id']}/appStoreVersions?limit=20")["data"]
    live = next((v for v in versions if v["attributes"]["appStoreState"] in ("READY_FOR_SALE", "READY_FOR_DISTRIBUTION")), None)
    draft = next((v for v in versions if v["attributes"]["versionString"] == version), None)
    if not draft:
        draft = call("POST", "/appStoreVersions", json={"data": {"type": "appStoreVersions", "attributes": {"platform": "IOS", "versionString": version},
                                                                "relationships": {"app": {"data": {"type": "apps", "id": app["id"]}}}}})["data"]
        print(f"[media] created draft {version}")
    print(f"[media] draft {version}: {draft['attributes']['appStoreState']}")

    locs = call("GET", f"/appStoreVersions/{draft['id']}/appStoreVersionLocalizations")["data"]
    loc = next((l for l in locs if l["attributes"]["locale"] == "en-US"), None) or locs[0]

    # Same screenshot size class as the live listing.
    display = "APP_IPHONE_67"
    if live:
        for l in call("GET", f"/appStoreVersions/{live['id']}/appStoreVersionLocalizations")["data"]:
            sets = call("GET", f"/appStoreVersionLocalizations/{l['id']}/appScreenshotSets")["data"]
            if sets:
                display = sets[0]["attributes"]["screenshotDisplayType"]
                break
    print(f"[media] screenshot type {display}")

    sets = call("GET", f"/appStoreVersionLocalizations/{loc['id']}/appScreenshotSets")["data"]
    sset = next((s for s in sets if s["attributes"]["screenshotDisplayType"] == display), None)
    if not sset:
        sset = call("POST", "/appScreenshotSets", json={"data": {"type": "appScreenshotSets", "attributes": {"screenshotDisplayType": display},
                     "relationships": {"appStoreVersionLocalization": {"data": {"type": "appStoreVersionLocalizations", "id": loc["id"]}}}}})["data"]
    for old in call("GET", f"/appScreenshotSets/{sset['id']}/appScreenshots")["data"]:
        call("DELETE", f"/appScreenshots/{old['id']}")
    for png in sorted(shots_dir.glob("*.png")):
        upload("appScreenshots", "appScreenshotSet", "appScreenshotSets", sset["id"], png)

    if video and video.exists():
        ptype = display.replace("APP_", "")
        psets = call("GET", f"/appStoreVersionLocalizations/{loc['id']}/appPreviewSets")["data"]
        pset = next((s for s in psets if s["attributes"]["previewType"] == ptype), None)
        if not pset:
            pset = call("POST", "/appPreviewSets", json={"data": {"type": "appPreviewSets", "attributes": {"previewType": ptype},
                         "relationships": {"appStoreVersionLocalization": {"data": {"type": "appStoreVersionLocalizations", "id": loc["id"]}}}}})["data"]
        for old in call("GET", f"/appPreviewSets/{pset['id']}/appPreviews")["data"]:
            call("DELETE", f"/appPreviews/{old['id']}")
        upload("appPreviews", "appPreviewSet", "appPreviewSets", pset["id"], video, {"previewFrameTimeCode": "00:00:08:00"})
    print("[media] done: review the draft in App Store Connect")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
