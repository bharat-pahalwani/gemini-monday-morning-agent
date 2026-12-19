"""GitHub Releases and Security Advisories collector."""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from datetime import datetime, timezone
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


class GitHubReleasesCollector:
    """Fetches recent releases and security advisories for GitHub repositories."""

    def __init__(
        self,
        repos: Sequence[str],
        *,
        domain_hint: Domain | None = Domain.SOFTWARE_ENGINEERING,
        token: str | None = None,
        include_advisories: bool = True,
        base_url: str = "https://api.github.com",
        timeout_seconds: float = 20.0,
        max_retries: int = 3,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.repos = [repo.strip("/") for repo in repos]
        self.domain_hint = domain_hint
        self.token = token if token is not None else os.getenv("GITHUB_TOKEN")
        self.include_advisories = include_advisories
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self._external_client = client

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    async def fetch(
        self,
        since_hours: int,
        *,
        now: datetime | None = None,
    ) -> list[RawItem]:
        """Fetch releases and security advisories published within `since_hours`."""
        ref_now = parse_datetime(now) or datetime.now(timezone.utc)
        items: list[RawItem] = []

        if self._external_client is not None:
            for repo in self.repos:
                items.extend(
                    await self._fetch_repo(self._external_client, repo, since_hours, ref_now)
                )
        else:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                for repo in self.repos:
                    items.extend(await self._fetch_repo(client, repo, since_hours, ref_now))

        return items

    async def _fetch_repo(
        self,
        client: httpx.AsyncClient,
        repo: str,
        since_hours: int,
        ref_now: datetime,
    ) -> list[RawItem]:
        results: list[RawItem] = []
        results.extend(await self._fetch_releases(client, repo, since_hours, ref_now))
        if self.include_advisories:
            results.extend(await self._fetch_advisories(client, repo, since_hours, ref_now))
        return results

    async def _fetch_releases(
        self,
        client: httpx.AsyncClient,
        repo: str,
        since_hours: int,
        ref_now: datetime,
    ) -> list[RawItem]:
        url = f"{self.base_url}/repos/{repo}/releases"
        try:
            response = await fetch_with_retries(
                client,
                url,
                headers=self._headers(),
                params={"per_page": 20},
                max_retries=self.max_retries,
            )
            releases: list[dict[str, Any]] = response.json()
        except Exception as exc:
            logger.warning("GitHub releases fetch failed for %s: %s", repo, exc)
            return []

        items: list[RawItem] = []
        source_name = f"GitHub:{repo}"
        for rel in releases:
            if rel.get("draft"):
                continue
            html_url = str(rel.get("html_url") or "").strip()
            tag = str(rel.get("tag_name") or "").strip()
            title = str(rel.get("name") or tag).strip()
            published_at = parse_datetime(rel.get("published_at") or rel.get("created_at"))
            if not html_url or not title or published_at is None:
                continue
            if not is_within_window(published_at, since_hours, now=ref_now):
                continue

            canonical = canonicalize_url(html_url)
            items.append(
                RawItem(
                    id=make_item_id(source_name, canonical, str(rel.get("id", tag))),
                    title=f"{repo} {title}".strip(),
                    url=html_url,
                    canonical_url=canonical,
                    content=str(rel.get("body") or "").strip(),
                    source_name=source_name,
                    source_tier=SourceTier.PRIMARY,
                    domain_hint=self.domain_hint,
                    published_at=published_at,
                    metadata={
                        "kind": "release",
                        "repo": repo,
                        "tag_name": tag,
                        "prerelease": bool(rel.get("prerelease", False)),
                    },
                )
            )
        return items

    async def _fetch_advisories(
        self,
        client: httpx.AsyncClient,
        repo: str,
        since_hours: int,
        ref_now: datetime,
    ) -> list[RawItem]:
        url = f"{self.base_url}/repos/{repo}/security-advisories"
        try:
            response = await fetch_with_retries(
                client,
                url,
                headers=self._headers(),
                params={"per_page": 20},
                max_retries=self.max_retries,
            )
            advisories: list[dict[str, Any]] = response.json()
        except Exception as exc:
            logger.warning("GitHub advisories fetch failed for %s: %s", repo, exc)
            return []

        items: list[RawItem] = []
        source_name = f"GitHubAdvisory:{repo}"
        for adv in advisories:
            html_url = str(adv.get("html_url") or "").strip()
            ghsa_id = str(adv.get("ghsa_id") or "").strip()
            summary = str(adv.get("summary") or ghsa_id).strip()
            published_at = parse_datetime(adv.get("published_at") or adv.get("updated_at"))
            if not html_url or not summary or published_at is None:
                continue
            if not is_within_window(published_at, since_hours, now=ref_now):
                continue

            canonical = canonicalize_url(html_url)
            items.append(
                RawItem(
                    id=make_item_id(source_name, canonical, ghsa_id),
                    title=f"[{ghsa_id or repo}] {summary}".strip(),
                    url=html_url,
                    canonical_url=canonical,
                    content=str(adv.get("description") or "").strip(),
                    source_name=source_name,
                    source_tier=SourceTier.PRIMARY,
                    domain_hint=Domain.CYBERSECURITY,
                    published_at=published_at,
                    metadata={
                        "kind": "security_advisory",
                        "repo": repo,
                        "ghsa_id": ghsa_id,
                        "cve_id": adv.get("cve_id"),
                        "severity": adv.get("severity"),
                    },
                )
            )
        return items
