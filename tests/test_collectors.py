"""Unit tests for async collectors using mocked HTTP transport (no live network)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from monday_briefing.collectors import (
    GitHubReleasesCollector,
    NVDCVECollector,
    RSSCollector,
)
from monday_briefing.collectors.base import fetch_with_retries
from monday_briefing.interfaces import Collector
from monday_briefing.models import Domain, SourceTier

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def test_collectors_conform_to_protocol() -> None:
    assert isinstance(RSSCollector([]), Collector)
    assert isinstance(GitHubReleasesCollector(["org/repo"]), Collector)
    assert isinstance(NVDCVECollector(), Collector)


async def test_fetch_with_retries_recovers_from_transient_503() -> None:
    attempts = 0
    sleep_calls: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return httpx.Response(503, text="Service Unavailable")
        return httpx.Response(200, text="ok")

    async def fake_sleep(delay: float) -> None:
        sleep_calls.append(delay)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        resp = await fetch_with_retries(
            client,
            "https://example.com/health",
            max_retries=3,
            base_delay=0.1,
            sleep_fn=fake_sleep,
        )
        assert resp.text == "ok"
        assert attempts == 3
        assert sleep_calls == [0.1, 0.2]


async def test_fetch_with_retries_raises_after_exhaustion() -> None:
    async def fake_sleep(_delay: float) -> None:
        return None

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="Too Many Requests")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(httpx.HTTPStatusError):
            await fetch_with_retries(
                client,
                "https://example.com/rate-limited",
                max_retries=2,
                base_delay=0.01,
                sleep_fn=fake_sleep,
            )


async def test_rss_collector_parses_filters_and_isolates_failures() -> None:
    recent_pub = (NOW - timedelta(hours=12)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    old_pub = (NOW - timedelta(hours=200)).strftime("%a, %d %b %Y %H:%M:%S GMT")

    rss_xml = f"""<?xml version="1.0" encoding="UTF-8" ?>
    <rss version="2.0">
      <channel>
        <title>Systems Engineering Blog</title>
        <item>
          <title>Zero-copy WAL compaction in ProdDB</title>
          <link>https://eng.example.com/wal-compaction/?utm_source=rss</link>
          <guid>post-recent</guid>
          <pubDate>{recent_pub}</pubDate>
          <description>Reduced tail p99 latency by 42%.</description>
        </item>
        <item>
          <title>Old post outside lookback window</title>
          <link>https://eng.example.com/old-post</link>
          <guid>post-old</guid>
          <pubDate>{old_pub}</pubDate>
          <description>Should be filtered out.</description>
        </item>
      </channel>
    </rss>"""

    def handler(request: httpx.Request) -> httpx.Response:
        if "broken" in str(request.url):
            return httpx.Response(500, text="Server Error")
        return httpx.Response(200, text=rss_xml)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        collector = RSSCollector(
            feeds=[
                (
                    "Broken Feed",
                    "https://broken.example.com/rss.xml",
                    SourceTier.COMMUNITY,
                    Domain.SOFTWARE_ENGINEERING,
                ),
                (
                    "Systems Eng",
                    "https://eng.example.com/rss.xml",
                    SourceTier.VERIFIED_ENG,
                    Domain.TECHNOLOGY_INFRASTRUCTURE,
                ),
            ],
            max_retries=1,
            client=client,
        )
        items = await collector.fetch(since_hours=72, now=NOW)

    assert len(items) == 1
    item = items[0]
    assert item.title == "Zero-copy WAL compaction in ProdDB"
    assert item.canonical_url == "https://eng.example.com/wal-compaction"
    assert item.source_tier is SourceTier.VERIFIED_ENG
    assert item.domain_hint is Domain.TECHNOLOGY_INFRASTRUCTURE
    assert "42%" in item.content


async def test_github_releases_collector_fetches_releases_and_advisories() -> None:
    recent_iso = (NOW - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    old_iso = (NOW - timedelta(hours=300)).strftime("%Y-%m-%dT%H:%M:%SZ")
    seen_auth: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("authorization"))
        if request.url.path.endswith("/releases"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 101,
                        "tag_name": "v2.11.0",
                        "name": "v2.11.0",
                        "html_url": "https://github.com/pydantic/pydantic/releases/tag/v2.11.0",
                        "body": "Faster validation and JSON schema fixes.",
                        "draft": False,
                        "prerelease": False,
                        "published_at": recent_iso,
                    },
                    {
                        "id": 100,
                        "tag_name": "v2.10.0",
                        "name": "v2.10.0",
                        "html_url": "https://github.com/pydantic/pydantic/releases/tag/v2.10.0",
                        "body": "Older release.",
                        "draft": False,
                        "prerelease": False,
                        "published_at": old_iso,
                    },
                ],
            )
        if request.url.path.endswith("/security-advisories"):
            return httpx.Response(
                200,
                json=[
                    {
                        "ghsa_id": "GHSA-xxxx-yyyy-zzzz",
                        "cve_id": "CVE-2026-1234",
                        "summary": "ReDoS in custom validator",
                        "description": "Crafted input triggers quadratic regex backtracking.",
                        "severity": "high",
                        "html_url": "https://github.com/pydantic/pydantic/security/advisories/GHSA-xxxx-yyyy-zzzz",
                        "published_at": recent_iso,
                    }
                ],
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        collector = GitHubReleasesCollector(
            repos=["pydantic/pydantic"],
            token="ghp_testtoken",
            client=client,
        )
        items = await collector.fetch(since_hours=168, now=NOW)

    assert all(auth == "Bearer ghp_testtoken" for auth in seen_auth)
    assert len(items) == 2

    rel, adv = items
    assert rel.source_tier is SourceTier.PRIMARY
    assert rel.domain_hint is Domain.SOFTWARE_ENGINEERING
    assert rel.metadata["kind"] == "release"
    assert rel.metadata["tag_name"] == "v2.11.0"

    assert adv.source_tier is SourceTier.PRIMARY
    assert adv.domain_hint is Domain.CYBERSECURITY
    assert adv.metadata["ghsa_id"] == "GHSA-xxxx-yyyy-zzzz"


async def test_nvd_cve_collector_filters_by_min_cvss_score() -> None:
    recent_iso = (NOW - timedelta(hours=10)).strftime("%Y-%m-%dT%H:%M:%S.000")

    nvd_payload = {
        "vulnerabilities": [
            {
                "cve": {
                    "id": "CVE-2026-9001",
                    "published": recent_iso,
                    "descriptions": [
                        {
                            "lang": "en",
                            "value": "Heap buffer overflow in TLS handshake parser.",
                        }
                    ],
                    "metrics": {
                        "cvssMetricV31": [
                            {
                                "type": "Primary",
                                "cvssData": {"baseScore": 9.8, "baseSeverity": "CRITICAL"},
                            }
                        ]
                    },
                }
            },
            {
                "cve": {
                    "id": "CVE-2026-9002",
                    "published": recent_iso,
                    "descriptions": [
                        {"lang": "en", "value": "Minor information disclosure in debug header."}
                    ],
                    "metrics": {
                        "cvssMetricV31": [
                            {
                                "type": "Primary",
                                "cvssData": {"baseScore": 4.3, "baseSeverity": "MEDIUM"},
                            }
                        ]
                    },
                }
            },
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert "pubStartDate" in request.url.params
        assert "pubEndDate" in request.url.params
        assert request.headers.get("apiKey") == "nvd-secret"
        return httpx.Response(200, json=nvd_payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        collector = NVDCVECollector(
            min_cvss_score=7.5,
            api_key="nvd-secret",
            client=client,
        )
        items = await collector.fetch(since_hours=48, now=NOW)

    assert len(items) == 1
    item = items[0]
    assert item.source_tier is SourceTier.PRIMARY
    assert item.domain_hint is Domain.CYBERSECURITY
    assert item.metadata["cve_id"] == "CVE-2026-9001"
    assert item.metadata["cvss_score"] == 9.8
