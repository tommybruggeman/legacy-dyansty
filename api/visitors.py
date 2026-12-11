"""How people find the app, and what they do before they're in the league. Read by the Owner activity console's
Downloads tab (api/console/console.html); only accounts in app_activity_viewers can read any of it.

Three sources, all stored in our own database (supabase/migrations/20261236_download_tracking.sql):
- Apple's daily App Store numbers (app_store_daily), copied by scripts/app_store_analytics.py.
- Visitors: the app gives each install an anonymous id and, while signed out, logs screens, time, sign-in
  attempts and the optional "How did you find us?" answer (POST /visitor/events, no sign-in needed).
- Our share link: GET /get?src=reddit logs the click (source tag, referring page, a salted visitor hash) and sends
  the person on to the App Store with Apple's ct= campaign token too.
"""
from __future__ import annotations

import hashlib
import os
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping
from urllib.parse import quote

APP_STORE_URL = "https://apps.apple.com/app/id6827836037"
MAX_EVENTS = 100

# A small per-network limit on the open endpoints (one server instance; resets as it scales, which is fine).
_hits: dict[str, list[float]] = defaultdict(list)


def allow(ip: str, per_minute: int = 30) -> bool:
    now = time.time()
    recent = [t for t in _hits[ip] if now - t < 60]
    if len(recent) >= per_minute:
        _hits[ip] = recent
        return False
    recent.append(now)
    _hits[ip] = recent
    if len(_hits) > 5000:
        _hits.clear()
    return True


def client_ip(headers: Mapping[str, str], fallback: str | None) -> str:
    fwd = headers.get("x-forwarded-for") or ""
    return (fwd.split(",")[0].strip() or fallback or "")[:64]


def clean_src(src: str | None) -> str:
    s = "".join(c for c in (src or "").lower() if c.isalnum() or c in "-_.")[:40]
    return s or "direct"


def visitor_hash(ip: str, ua: str) -> str:
    salt = os.getenv("VISITOR_SALT") or os.getenv("SUPABASE_ANON_KEY") or "legacy"
    return hashlib.sha256(f"{salt}|{ip}|{ua}".encode()).hexdigest()[:16]


def device_of(ua: str) -> str:
    u = ua or ""
    for k, v in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Macintosh", "Mac"), ("Windows", "Windows")):
        if k in u:
            return v
    return "Other"


def store_url(src: str) -> str:
    """Apple counts ct= only with the provider token (pt) from App Store Connect's campaign link builder."""
    pt = os.getenv("ASC_PROVIDER_TOKEN", "").strip()
    q = f"?ct={quote(src)}" + (f"&pt={quote(pt)}" if pt else "") + "&mt=8"
    return APP_STORE_URL + q


def log_click(client: Any, *, src: str, referer: str, ip: str, ua: str, lang: str) -> None:
    try:
        client.rpc("log_link_click", {"p_src": src, "p_referer": (referer or "")[:300], "p_visitor": visitor_hash(ip, ua),
                                      "p_device": device_of(ua), "p_lang": (lang or "").split(",")[0][:40]}).execute()
    except Exception as exc:
        print(f"VISITOR_CLICK_ERROR {type(exc).__name__}", flush=True)


def save_events(client: Any, *, install_id: str, profile: Mapping[str, Any], events: list[Mapping[str, Any]]) -> int:
    iid = "".join(c for c in str(install_id or "") if c.isalnum() or c == "-")[:64]
    if len(iid) < 8:
        return 0
    keep = {k: str(profile.get(k))[:64] for k in ("build", "version", "os", "device", "locale", "tz") if profile.get(k)}
    batch = []
    for e in list(events)[:MAX_EVENTS]:
        batch.append({"kind": str(e.get("kind") or "screen")[:30], "screen": str(e.get("screen") or "")[:120] or None,
                      "seconds": int(e.get("seconds") or 0), "at": e.get("at"), "detail": e.get("detail")})
    try:
        return int(client.rpc("log_visitor", {"p_install": iid, "p_profile": keep, "p_events": batch}).execute().data or 0)
    except Exception as exc:
        print(f"VISITOR_LOG_ERROR {type(exc).__name__}", flush=True)
        return 0


# ---------- the console's view ----------

def _all(query_fn) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    start = 0
    while True:
        page = query_fn().range(start, start + 999).execute().data or []
        out += page
        if len(page) < 1000:
            return out
        start += 1000


def load(client: Any, days: int) -> dict[str, list[dict[str, Any]]]:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    since_day = since[:10]
    got: dict[str, list[dict[str, Any]]] = {}
    for name, fn in {
        "apple": lambda: client.table("app_store_daily").select(
            "report,detailed,granularity,day,event,engagement,source_type,source_info,campaign,page_type,page_title,territory,device,counts,unique_counts")
            .gte("day", since_day).order("day"),
        "sync": lambda: client.table("app_store_sync").select("ran_at,status,note"),
        "visitors": lambda: client.table("app_visitors").select("*").gte("last_seen", since).order("first_seen"),
        "events": lambda: client.table("app_visitor_events").select("install_id,at,kind,screen,seconds,detail").gte("at", since).order("at"),
        "clicks": lambda: client.table("app_link_clicks").select("at,src,referer,visitor,device,lang").gte("at", since).order("at"),
    }.items():
        try:
            got[name] = _all(fn)
        except Exception as exc:  # tables not created yet: the tab says so instead of failing
            print(f"VISITOR_READ_ERROR {name} {type(exc).__name__}", flush=True)
            got[name] = []
            got.setdefault("_missing", []).append({"table": name})
    return got


def build(data: Mapping[str, list[dict[str, Any]]], *, owners: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Everything the Downloads tab draws. The page does its own grouping by day/week; this keeps it compact."""
    apple = [r for r in data.get("apple") or [] if str(r.get("day") or "") >= "2020-01-01"]
    daily = [r for r in apple if r.get("granularity") == "DAILY" and not r.get("detailed")]
    detailed = [r for r in apple if r.get("detailed")]
    # Referrers and campaigns: use the longest period Apple had (weekly/monthly pass the 5-person bar more often).
    refs: dict[tuple, int] = Counter()
    best = {}
    for r in detailed:
        if r.get("report") != "downloads" or not (r.get("source_info") or r.get("campaign")):
            continue
        g = r.get("granularity") or "DAILY"
        rank = {"MONTHLY": 3, "WEEKLY": 2, "DAILY": 1}.get(g, 0)
        best[g] = rank
    top_gran = max(best, key=best.get) if best else None
    for r in detailed:
        if r.get("report") == "downloads" and (r.get("granularity") or "DAILY") == top_gran and (r.get("source_info") or r.get("campaign")):
            refs[(r.get("source_type") or "", r.get("source_info") or "", r.get("campaign") or "", r.get("event") or "")] += int(r.get("counts") or 0)

    ev_by: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in data.get("events") or []:
        ev_by[e["install_id"]].append(e)
    visitors = []
    for v in data.get("visitors") or []:
        evs = ev_by.get(v["install_id"], [])
        uid = v.get("user_id")
        member = owners.get(str(uid)) if uid else None
        tries = [e for e in evs if e["kind"] == "sign_in"]
        visitors.append({
            "id": v["install_id"][-6:], "first": v.get("first_seen"), "last": v.get("last_seen"),
            "who": (member.get("name") or "League owner") if member else ("Signed in (not in this league)" if uid else "Visitor"),
            "member": bool(member), "device": v.get("device") or "", "os": v.get("os") or "", "build": v.get("build") or "",
            "locale": v.get("locale") or "", "tz": v.get("tz") or "",
            "found_via": v.get("found_via") or "", "found_words": v.get("found_words") or "",
            "opens": sum(1 for e in evs if e["kind"] == "app_open"),
            "seconds": sum(int(e.get("seconds") or 0) for e in evs if e["kind"] == "screen"),
            "sign_in_tries": len(tries), "sign_in_failed": sum(1 for e in tries if not (e.get("detail") or {}).get("ok")),
            "help_taps": sum(1 for e in evs if e["kind"] == "tap_link"),
            "steps": [[e["at"], e["kind"], e.get("screen") or "", int(e.get("seconds") or 0), e.get("detail")] for e in evs[-60:]],
        })
    clicks = data.get("clicks") or []
    by_src: dict[str, dict[str, Any]] = {}
    for c in clicks:
        s = by_src.setdefault(c.get("src") or "direct", {"src": c.get("src") or "direct", "clicks": 0, "people": set(), "refs": Counter()})
        s["clicks"] += 1
        s["people"].add(c.get("visitor"))
        if c.get("referer"):
            s["refs"][c["referer"].split("/")[2] if "://" in c["referer"] else c["referer"]] += 1
    sync = (data.get("sync") or [{}])[0] if data.get("sync") else {}
    return {
        "apple": [[r["day"], r.get("report"), r.get("event") or "", r.get("engagement") or "", r.get("source_type") or "",
                   r.get("page_type") or "", r.get("territory") or "", r.get("device") or "", int(r.get("counts") or 0),
                   r.get("unique_counts")] for r in daily],
        "referrers": [[k[0], k[1], k[2], k[3], n] for k, n in sorted(refs.items(), key=lambda kv: -kv[1])],
        "referrer_period": top_gran,
        "visitors": visitors,
        "clicks": [[c["at"], c.get("src") or "direct", c.get("referer") or "", c.get("device") or "", c.get("lang") or "", c.get("visitor") or ""] for c in clicks],
        "sources": [{"src": s["src"], "clicks": s["clicks"], "people": len(s["people"]), "refs": s["refs"].most_common(3)} for s in
                    sorted(by_src.values(), key=lambda s: -s["clicks"])],
        "sync": sync, "missing": [m["table"] for m in data.get("_missing") or []],
        "share_base": "/get?src=",
    }
