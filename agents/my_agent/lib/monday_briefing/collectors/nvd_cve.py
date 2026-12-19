"""NVD API 2.0 CVE collector."""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from monday_briefing.collectors.base import (
    canonicalize_url,
    fetch_with_retries,
    is_within_window,
    make_item_id,
    parse_datetime,
)
from monday_briefing.models import Domain, RawItem, SourceTier

logger = logging.getLogger(__name__)


def _extract_cvss(cve: dict[str, Any]) -> tuple[float | None, str | None]:
    metrics = cve.get("metrics") or {}
    for key in ("cvssMetricV31", "cvssMetricV30", "cvssMetricV2"):
        entries = metrics.get(key)
        if isinstance(entries, list) and entries:
            primary = next(
                (e for e in entries if e.get("type") == "Primary"),
                entries[0],
            )
            cvss_data = primary.get("cvssData") or {}
            score = cvss_data.get("baseScore")
            severity = primary.get("baseSeverity") or cvss_data.get("baseSeverity")
            if score is not None:
                return float(score), str(severity) if severity else None
    return None, None


def _extract_english_description(cve: dict[str, Any]) -> str:
    descriptions = cve.get("descriptions") or []
    for entry in descriptions:
        if entry.get("lang") == "en" and entry.get("value"):
            return str(entry["value"]).strip()
    if descriptions and descriptions[0].get("value"):
        return str(descriptions[0]["value"]).strip()
    return ""


class NVDCVECollector:
    """Fetches recent high-severity CVEs from the NIST NVD API 2.0."""

    def __init__(
        self,
        *,
        min_cvss_score: float = 7.5,
        api_key: str | None = None,
        base_url: str = "https://services.nvd.nist.gov/rest/json/cves/2.0",
        results_per_page: int = 100,
        timeout_seconds: float = 30.0,
        max_retries: int = 3,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.min_cvss_score = min_cvss_score
        self.api_key = api_key if api_key is not None else os.getenv("NVD_API_KEY")
        self.base_url = base_url
        self.results_per_page = results_per_page
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self._external_client = client

    async def fetch(
        self,
        since_hours: int,
        *,
        now: datetime | None = None,
    ) -> list[RawItem]:
        """Fetch CVEs published within `since_hours` meeting `min_cvss_score`."""
        ref_now = parse_datetime(now) or datetime.now(timezone.utc)
        start = ref_now - timedelta(hours=since_hours)

        params = {
            "pubStartDate": start.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "pubEndDate": ref_now.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "resultsPerPage": self.results_per_page,
        }
        headers: dict[str, str] = {}
        if self.api_key:
            headers["apiKey"] = self.api_key

        try:
            if self._external_client is not None:
                response = await fetch_with_retries(
                    self._external_client,
                    self.base_url,
                    headers=headers,
                    params=params,
                    max_retries=self.max_retries,
                )
            else:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    response = await fetch_with_retries(
                        client,
                        self.base_url,
                        headers=headers,
                        params=params,
                        max_retries=self.max_retries,
                    )
            payload: dict[str, Any] = response.json()
        except Exception as exc:
            logger.warning("NVD CVE fetch failed: %s", exc)
            return []

        items: list[RawItem] = []
        for vuln in payload.get("vulnerabilities") or []:
            cve = vuln.get("cve") or {}
            cve_id = str(cve.get("id") or "").strip()
            if not cve_id:
                continue

            cvss_score, severity = _extract_cvss(cve)
            if cvss_score is None or cvss_score < self.min_cvss_score:
                continue

            published_at = parse_datetime(cve.get("published"))
            if published_at is None or not is_within_window(
                published_at, since_hours, now=ref_now
            ):
                continue

            url = f"https://nvd.nist.gov/vuln/detail/{cve_id}"
            canonical = canonicalize_url(url)
            description = _extract_english_description(cve)

            items.append(
                RawItem(
                    id=make_item_id("NVD", canonical, cve_id),
                    title=f"{cve_id} (CVSS {cvss_score:.1f}): {description[:100]}".rstrip(),
                    url=url,
                    canonical_url=canonical,
                    content=description,
                    source_name="NIST NVD",
                    source_tier=SourceTier.PRIMARY,
                    domain_hint=Domain.CYBERSECURITY,
                    published_at=published_at,
                    metadata={
                        "cve_id": cve_id,
                        "cvss_score": cvss_score,
                        "severity": severity,
                    },
                )
            )

        return items
