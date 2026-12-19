"""RSS/Atom feed collector implementing the Collector protocol."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

import feedparser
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

FeedSpec = tuple[str, str, SourceTier, Domain | None]


def _extract_entry_content(entry: Any) -> str:
    content_list = entry.get("content")
    if isinstance(content_list, list) and content_list:
        first = content_list[0]
        if isinstance(first, dict) and first.get("value"):
            return str(first["value"]).strip()
    summary = entry.get("summary") or entry.get("description") or ""
    return str(summary).strip()


def _extract_entry_datetime(entry: Any) -> datetime | None:
    for key in ("published_parsed", "updated_parsed", "published", "updated"):
        parsed = parse_datetime(entry.get(key))
        if parsed is not None:
            return parsed
    return None


class RSSCollector:
    """Fetches and normalizes entries from configured RSS/Atom feeds."""

    def __init__(
        self,
        feeds: Sequence[FeedSpec],
        *,
        timeout_seconds: float = 20.0,
        max_retries: int = 3,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.feeds = list(feeds)
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self._external_client = client

    async def fetch(
        self,
        since_hours: int,
        *,
        now: datetime | None = None,
    ) -> list[RawItem]:
        """Fetch recent items across all configured RSS/Atom feeds."""
        ref_now = parse_datetime(now) or datetime.now(timezone.utc)
        items: list[RawItem] = []

        if self._external_client is not None:
            for spec in self.feeds:
                items.extend(
                    await self._fetch_feed(self._external_client, spec, since_hours, ref_now)
                )
        else:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds, follow_redirects=True
            ) as client:
                for spec in self.feeds:
                    items.extend(await self._fetch_feed(client, spec, since_hours, ref_now))

        return items

    async def _fetch_feed(
        self,
        client: httpx.AsyncClient,
        spec: FeedSpec,
        since_hours: int,
        ref_now: datetime,
    ) -> list[RawItem]:
        source_name, feed_url, source_tier, domain_hint = spec
        try:
            response = await fetch_with_retries(
                client,
                feed_url,
                max_retries=self.max_retries,
            )
        except Exception as exc:
            logger.warning("RSS feed fetch failed for %s (%s): %s", source_name, feed_url, exc)
            return []

        parsed = feedparser.parse(response.text)
        collected: list[RawItem] = []

        for entry in parsed.entries:
            url = str(entry.get("link") or "").strip()
            title = str(entry.get("title") or "").strip()
            if not url or not title:
                continue

            published_at = _extract_entry_datetime(entry)
            if published_at is None or not is_within_window(
                published_at, since_hours, now=ref_now
            ):
                continue

            canonical = canonicalize_url(url)
            entry_id = str(entry.get("id") or entry.get("guid") or "")
            collected.append(
                RawItem(
                    id=make_item_id(source_name, canonical, entry_id),
                    title=title,
                    url=url,
                    canonical_url=canonical,
                    content=_extract_entry_content(entry),
                    source_name=source_name,
                    source_tier=source_tier,
                    domain_hint=domain_hint,
                    published_at=published_at,
                    metadata={"feed_url": feed_url},
                )
            )

        return collected
