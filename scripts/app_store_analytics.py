"""Apple's daily App Store numbers for the app (downloads and discovery by source), copied into our own database.

Uses the App Store Connect Analytics Reports API (free). The first run asks Apple for two report requests: an
ONGOING one (new days, every day) and a ONE_TIME_SNAPSHOT (history back to launch). Apple takes a day or two to
start delivering; until then this prints "waiting on Apple" and exits cleanly.

What Apple gives (docs checked 2026-12-11):
- Standard reports: source type (App Store search / browse / app referrer / web referrer / unavailable), download
  type (first-time, redownload...), page type, territory, device, by day. Small numbers show.
- Detailed reports: also the referring website or app, the ct= campaign token and the page title, but Apple leaves
  out any row from fewer than 5 people and adds a little noise. Weekly and monthly detailed rows pass that bar more
  often than daily ones, so those are kept too.
- Search keywords for normal (unpaid) App Store search: never available.

Needs an API key with the Admin role the first time (Apple only lets Admin request a report type); after that a
Sales and Reports key can download. Secrets: ASC_ANALYTICS_KEY_ID / ASC_ANALYTICS_KEY_P8 (falls back to
ASC_KEY_ID / ASC_KEY_P8), ASC_ISSUER_ID, SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY.

The repo and its Actions logs are public: this prints counts and statuses only, never the numbers' contents.

    python -m scripts.app_store_analytics            # fetch what's new
    python -m scripts.app_store_analytics --status   # only say what Apple has ready
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import os
import re
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Iterable

import requests

API = "https://api.appstoreconnect.apple.com"
BUNDLE_ID = "com.tommybruggeman.legacydynasty"
APP_ID = os.getenv("ASC_APP_ID", "6827836037")

# Report name (as Apple lists it) -> our short name. Matched loosely so small wording changes don't break it.
REPORT_PATTERNS = [
    (re.compile(r"discovery and engagement", re.I), "discovery"),
    (re.compile(r"web preview", re.I), "web_preview"),
    (re.compile(r"installation", re.I), "installs"),
    (re.compile(r"pre-?order", re.I), None),
    (re.compile(r"download", re.I), "downloads"),
]
FIELDS = {  # our column -> Apple column names it can come from
    "day": ("Date",),
    "event": ("Download Type", "Event"),
    "engagement": ("Engagement Type",),
    "source_type": ("Source Type",),
    "source_info": ("Source Info",),
    "campaign": ("Campaign",),
    "page_type": ("Page Type",),
    "page_title": ("Page Title",),
    "territory": ("Territory",),
    "device": ("Device",),
}
DIMS = list(FIELDS)[1:]


def report_kind(name: str) -> str | None:
    for pattern, kind in REPORT_PATTERNS:
        if pattern.search(name or ""):
            return kind
    return None


def _env(*names: str) -> str:
    for n in names:
        v = os.getenv(n, "").strip()
        if v:
            return v
    raise SystemExit(f"Missing secret: {names[0]}")


def token() -> str:
    import jwt

    key = _env("ASC_ANALYTICS_KEY_P8", "ASC_KEY_P8")
    if "BEGIN" not in key:  # pasted without the header lines, or base64 of the file
        try:
            import base64
            decoded = base64.b64decode(key).decode()
            key = decoded if "BEGIN" in decoded else key
        except Exception:
            pass
    if "BEGIN" not in key:
        key = "-----BEGIN PRIVATE KEY-----\n" + key.strip() + "\n-----END PRIVATE KEY-----"
    now = int(time.time())
    return jwt.encode({"iss": _env("ASC_ISSUER_ID"), "iat": now, "exp": now + 1100, "aud": "appstoreconnect-v1"},
                      key.replace("\\n", "\n"), algorithm="ES256", headers={"kid": _env("ASC_ANALYTICS_KEY_ID", "ASC_KEY_ID"), "typ": "JWT"})


class Apple:
    def __init__(self) -> None:
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Bearer {token()}"

    def get(self, path: str, **params: Any) -> dict[str, Any]:
        r = self.s.get(path if path.startswith("http") else API + path, params=params or None, timeout=60)
        if r.status_code >= 400:
            raise AppleError(r.status_code, _apple_reason(r))
        return r.json()

    def all(self, path: str, **params: Any) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        page = self.get(path, limit=200, **params)
        while True:
            out += page.get("data") or []
            nxt = (page.get("links") or {}).get("next")
            if not nxt:
                return out
            page = self.get(nxt)

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        r = self.s.post(API + path, json=body, timeout=60)
        if r.status_code >= 400:
            raise AppleError(r.status_code, _apple_reason(r))
        return r.json()


class AppleError(Exception):
    def __init__(self, status: int, reason: str):
        super().__init__(f"{status} {reason}")
        self.status = status


def _apple_reason(r: requests.Response) -> str:
    try:
        e = (r.json().get("errors") or [{}])[0]
        return f"{e.get('code', '')}: {e.get('title', '')}"[:160]
    except Exception:
        return "no detail"


def ensure_requests(apple: Apple, app_id: str) -> list[dict[str, Any]]:
    """Our report requests, creating the ONGOING one and the one-time history snapshot if they're missing."""
    have = apple.all(f"/v1/apps/{app_id}/analyticsReportRequests")
    kinds = {r["attributes"].get("accessType") for r in have if not r["attributes"].get("stoppedDueToInactivity")}
    for access in ("ONGOING", "ONE_TIME_SNAPSHOT"):
        if access in kinds:
            continue
        try:
            made = apple.post("/v1/analyticsReportRequests", {"data": {
                "type": "analyticsReportRequests", "attributes": {"accessType": access},
                "relationships": {"app": {"data": {"type": "apps", "id": app_id}}}}})
            have.append(made["data"])
            print(f"[apple] asked Apple for the {access} reports (first delivery takes 1-2 days)")
        except AppleError as exc:
            if exc.status == 403:
                print("[apple] Apple refused the report request: this API key isn't Admin. "
                      "Create an Admin key and save it as ASC_ANALYTICS_KEY_ID / ASC_ANALYTICS_KEY_P8.")
                raise SystemExit(1)
            print(f"[apple] could not create {access} request ({exc})")
    return have


def parse_tsv(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text), delimiter="\t"))


def _int(v: Any) -> int:
    try:
        return int(float(str(v).replace(",", "") or 0))
    except ValueError:
        return 0


def rows_for(instance_id: str, kind: str, detailed: bool, granularity: str, raw: Iterable[dict[str, str]]) -> list[dict[str, Any]]:
    """Apple's rows folded down to the fields we keep (summing rows that only differ by OS or app version)."""
    sums: dict[tuple, list[int | None]] = defaultdict(lambda: [0, None])
    for r in raw:
        vals = {}
        for col, names in FIELDS.items():
            vals[col] = next((str(r[n]).strip() for n in names if n in r and r[n] is not None), "")
            if vals[col].lower() == "null":
                vals[col] = ""
        if not vals["day"]:
            continue
        k = tuple(vals[c] for c in FIELDS)
        acc = sums[k]
        acc[0] = int(acc[0] or 0) + _int(r.get("Counts"))
        if r.get("Unique Counts") not in (None, ""):
            acc[1] = int(acc[1] or 0) + _int(r.get("Unique Counts"))
    out = []
    for k, (counts, uniq) in sums.items():
        row = dict(zip(FIELDS, k))
        key = hashlib.sha256("|".join([instance_id, kind, str(detailed), granularity, *k]).encode()).hexdigest()[:40]
        out.append({"key": key, "instance_id": instance_id, "report": kind, "detailed": detailed, "granularity": granularity,
                    **row, "counts": counts, "unique_counts": uniq})
    return out


def fetch_segment(url: str) -> str:
    r = requests.get(url, timeout=120)
    r.raise_for_status()
    data = r.content
    try:
        data = gzip.decompress(data)
    except OSError:
        pass
    return data.decode("utf-8", errors="replace")


def main(argv: list[str]) -> int:
    status_only = "--status" in argv
    from supabase import create_client

    db = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])

    def note(status: str, text: str) -> None:
        try:
            db.table("app_store_sync").upsert({"id": "apple", "ran_at": datetime.now(timezone.utc).isoformat(), "status": status, "note": text[:300]}).execute()
        except Exception as exc:
            print(f"[apple] could not save sync status ({type(exc).__name__}); has download-tracking.sql been run?")

    try:
        apple = Apple()
        reqs = ensure_requests(apple, APP_ID)
    except SystemExit:
        note("needs_admin_key", "Apple refused: the API key needs the Admin role to request reports.")
        raise
    except AppleError as exc:
        print(f"[apple] {exc}")
        note("error", str(exc))
        return 1

    done: set[str] = set()
    start = 0
    while True:  # instances already copied
        page = db.table("app_store_daily").select("instance_id").range(start, start + 999).execute().data or []
        done |= {p["instance_id"] for p in page}
        if len(page) < 1000:
            break
        start += 1000

    new_rows = instances = reports_seen = 0
    for req in reqs:
        for rep in apple.all(f"/v1/analyticsReportRequests/{req['id']}/reports"):
            name = rep["attributes"].get("name") or ""
            kind = report_kind(name)
            if not kind:
                continue
            reports_seen += 1
            detailed = "detail" in name.lower()
            for gran in (("DAILY", "WEEKLY", "MONTHLY") if detailed else ("DAILY",)):
                for inst in apple.all(f"/v1/analyticsReports/{rep['id']}/instances", **{"filter[granularity]": gran}):
                    if inst["id"] in done:
                        continue
                    instances += 1
                    if status_only:
                        continue
                    batch: list[dict[str, Any]] = []
                    for seg in apple.all(f"/v1/analyticsReportInstances/{inst['id']}/segments"):
                        url = seg["attributes"].get("url")
                        if url:
                            batch += rows_for(inst["id"], kind, detailed, gran, parse_tsv(fetch_segment(url)))
                    # same key across segments: keep one (sum)
                    merged: dict[str, dict[str, Any]] = {}
                    for b in batch:
                        if b["key"] in merged:
                            merged[b["key"]]["counts"] += b["counts"]
                        else:
                            merged[b["key"]] = b
                    rows = list(merged.values())
                    if not rows:  # an empty day: remember it so it isn't downloaded again
                        rows = [{"key": hashlib.sha256(inst["id"].encode()).hexdigest()[:40], "instance_id": inst["id"], "report": kind,
                                 "detailed": detailed, "granularity": gran, "day": "1970-01-01", "counts": 0}]
                    for i in range(0, len(rows), 500):
                        db.table("app_store_daily").upsert(rows[i:i + 500]).execute()
                    new_rows += len(rows)
                    done.add(inst["id"])
    if reports_seen == 0:
        msg = "Waiting on Apple: report requests are in, first reports usually arrive within 1-2 days."
        print(f"[apple] {msg}")
        note("waiting", msg)
        return 0
    msg = f"{reports_seen} reports, {instances} new periods, {new_rows} rows saved."
    print(f"[apple] {msg}")
    note("ok", msg)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
