"""News probe (League AI checks > news_probe): which free public feeds carry postgame injury news, and what shape.

Public NFL news only (headlines, blurbs, play text). No league data. Prints sizes, keys and a few samples.
"""
from __future__ import annotations

import json
import os
import re
import sys

import requests

H = {"User-Agent": "Mozilla/5.0 (compatible; LegacyDynasty/1.0)"}
EVENT = os.environ.get("PROBE_EVENT", "401873091")  # SEA at SF, week 12 2026


def get(url: str, as_json: bool = True):
    try:
        r = requests.get(url, headers=H, timeout=20)
        print(f"\n== {url}\n   status {r.status_code}, {len(r.content)} bytes")
        if r.status_code != 200:
            return None
        return r.json() if as_json else r.text
    except Exception as exc:
        print(f"\n== {url}\n   failed {type(exc).__name__}")
        return None


def main() -> int:
    d = get("https://site.api.espn.com/apis/site/v2/sports/football/nfl/news?team=25&limit=15")
    for a in (d or {}).get("articles", [])[:15]:
        print("  -", a.get("published"), a.get("type"), "|", a.get("headline"), "|", (a.get("description") or "")[:160], "| id", a.get("id") or (a.get("links", {}).get("api", {}).get("self", {}).get("href")))
    first = next((a for a in (d or {}).get("articles", []) if a.get("type") in ("Story", "HeadlineNews")), None)
    if first:
        api = (first.get("links", {}).get("api", {}).get("self", {}) or {}).get("href")
        if api:
            s = get(api)
            h = (s or {}).get("headlines", [{}])[0]
            print("   story keys:", list(h.keys())[:30])
            print("   story text:", re.sub(r"<[^>]+>", " ", h.get("story") or "")[:600])

    s = get(f"https://site.api.espn.com/apis/site/v2/sports/football/nfl/summary?event={EVENT}")
    if s:
        print("   summary keys:", list(s.keys()))
        print("   injuries:", json.dumps(s.get("injuries"))[:800])
        print("   news:", [(a.get("headline"), a.get("published")) for a in (s.get("news") or {}).get("articles", [])][:10])
        art = s.get("article") or {}
        print("   article:", art.get("headline"), "|", re.sub(r"<[^>]+>", " ", art.get("story") or "")[:400])
        plays = []
        for drive in (s.get("drives") or {}).get("previous", []):
            plays += drive.get("plays", [])
        hurt = [p.get("text") for p in plays if re.search(r"injur", p.get("text") or "", re.I)]
        print(f"   plays {len(plays)}, with 'injur': {len(hurt)}")
        for t in hurt[:12]:
            print("     *", t[:300])

    f = get("https://site.web.api.espn.com/apis/fantasy/v2/games/ffl/news/players?limit=40")
    feed = (f or {}).get("feed") or (f or {}).get("articles") or []
    print("   fantasy news keys:", list((f or {}).keys())[:10], "items", len(feed))
    for a in feed[:8]:
        print("  -", a.get("published") or a.get("lastModified"), "|", a.get("headline"), "|", (a.get("story") or a.get("description") or "")[:200])

    for url in ("https://news.google.com/rss/search?q=49ers+injury+when:2d&hl=en-US&gl=US&ceid=US:en",
                "https://www.49ers.com/rss/news", "https://www.ninersnation.com/rss/current.xml",
                "https://www.espn.com/espn/rss/nfl/news"):
        t = get(url, as_json=False)
        if t:
            titles = re.findall(r"<title>(.*?)</title>", t)[:8]
            print("   titles:", titles)
    return 0


if __name__ == "__main__":
    sys.exit(main())
