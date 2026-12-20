from api import visitors
from scripts import app_store_analytics as asa


def test_report_kind_matches_apple_names():
    assert asa.report_kind("App Downloads Standard") == "downloads"
    assert asa.report_kind("App Store Discovery and Engagement Detailed") == "discovery"
    assert asa.report_kind("App Store Pre-orders Detailed") is None
    assert asa.report_kind("App Store Installation and Deletion Standard") == "installs"
    assert asa.report_kind("App Crashes") is None


def test_rows_for_sums_rows_that_differ_only_by_os():
    raw = asa.parse_tsv(
        "Date\tApp Name\tDownload Type\tApp Version\tDevice\tPlatform Version\tSource Type\tPage Type\tTerritory\tCounts\n"
        "2026-12-09\tLegacy\tFirst-time download\t1.0.1\tiPhone\tiOS 26.1\tApp Store search\tNo page\tUS\t1\n"
        "2026-12-09\tLegacy\tFirst-time download\t1.0.1\tiPhone\tiOS 26.2\tApp Store search\tNo page\tUS\t2\n"
        "2026-12-09\tLegacy\tRedownload\t1.0.1\tiPhone\tiOS 26.2\tWeb referrer\tProduct page\tUS\t1\n")
    rows = asa.rows_for("inst1", "downloads", False, "DAILY", raw)
    first = [r for r in rows if r["event"] == "First-time download"]
    assert len(rows) == 2 and first[0]["counts"] == 3 and first[0]["source_type"] == "App Store search"
    assert rows_keys_stable(rows) == rows_keys_stable(asa.rows_for("inst1", "downloads", False, "DAILY", raw))


def rows_keys_stable(rows):
    return sorted(r["key"] for r in rows)


def test_share_link_tag_and_store_url(monkeypatch):
    monkeypatch.delenv("ASC_PROVIDER_TOKEN", raising=False)
    assert visitors.clean_src("Reddit!<script>") == "redditscript"
    assert visitors.clean_src(None) == "direct"
    assert visitors.store_url("reddit").startswith("https://apps.apple.com/app/id6827836037?ct=reddit")
    monkeypatch.setenv("ASC_PROVIDER_TOKEN", "123")
    assert "&pt=123" in visitors.store_url("reddit")
    assert visitors.visitor_hash("1.2.3.4", "ua") == visitors.visitor_hash("1.2.3.4", "ua")
    assert visitors.device_of("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)") == "iPhone"


def test_allow_limits_per_minute():
    visitors._hits.clear()
    assert all(visitors.allow("x", per_minute=3) for _ in range(3))
    assert not visitors.allow("x", per_minute=3)


def test_build_marks_members_and_counts_sign_ins():
    data = {
        "apple": [{"day": "2026-12-09", "report": "downloads", "detailed": False, "granularity": "DAILY", "event": "First-time download",
                   "source_type": "App Store search", "counts": 1},
                  {"day": "1970-01-01", "report": "downloads", "detailed": False, "granularity": "DAILY", "counts": 0},
                  {"day": "2026-12-01", "report": "downloads", "detailed": True, "granularity": "MONTHLY", "event": "First-time download",
                   "source_type": "Web referrer", "source_info": "reddit.com", "counts": 7}],
        "visitors": [{"install_id": "aaaaaaaa-1", "first_seen": "2026-12-09T10:00:00Z", "found_via": "App Store search", "found_words": "dynasty salary cap"},
                     {"install_id": "bbbbbbbb-2", "first_seen": "2026-12-09T11:00:00Z", "user_id": "u1"}],
        "events": [{"install_id": "aaaaaaaa-1", "at": "2026-12-09T10:00:00Z", "kind": "sign_in", "detail": {"ok": False, "domain": "gmail.com"}},
                   {"install_id": "aaaaaaaa-1", "at": "2026-12-09T10:01:00Z", "kind": "screen", "seconds": 90},
                   {"install_id": "aaaaaaaa-1", "at": "2026-12-09T10:02:00Z", "kind": "tap_link", "detail": {"link": "help"}}],
        "clicks": [{"at": "2026-12-09T09:00:00Z", "src": "reddit", "referer": "https://www.reddit.com/r/DynastyFF/x", "visitor": "v1"},
                   {"at": "2026-12-09T09:05:00Z", "src": "reddit", "referer": "", "visitor": "v1"}],
        "sync": [{"status": "ok"}],
    }
    out = visitors.build(data, owners={"u1": {"name": "Tommy"}})
    assert len(out["apple"]) == 1
    assert out["referrers"] == [["Web referrer", "reddit.com", "", "First-time download", 7]] and out["referrer_period"] == "MONTHLY"
    stranger, member = out["visitors"]
    assert stranger["who"] == "Visitor" and stranger["sign_in_failed"] == 1 and stranger["seconds"] == 90 and stranger["help_taps"] == 1
    assert stranger["found_words"] == "dynasty salary cap"
    assert member["who"] == "Tommy" and member["member"]
    assert out["sources"][0]["clicks"] == 2 and out["sources"][0]["people"] == 1 and out["sources"][0]["refs"] == [("www.reddit.com", 1)]
