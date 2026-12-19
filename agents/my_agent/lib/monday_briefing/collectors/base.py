"""Shared HTTP retry, URL canonicalization, and date-filtering helpers for collectors."""

from __future__ import annotations

import asyncio
import calendar
import hashlib
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from monday_briefing.memory.sqlite_memory import normalize_url

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


def canonicalize_url(url: str) -> str:
    """Canonicalize a URL by stripping tracking parameters, fragments, and trailing slashes."""
    return normalize_url(url)


def make_item_id(source_name: str, canonical_url: str, fallback_key: str = "") -> str:
    """Generate a deterministic, collision-resistant RawItem ID."""
    seed = f"{source_name.strip().lower()}::{canonical_url}::{fallback_key}".encode("utf-8")
    return hashlib.sha256(seed).hexdigest()[:24]


def parse_datetime(value: str | time.struct_time | datetime | None) -> datetime | None:
    """Parse an ISO-8601 string, RFC 2822 string, or struct_time into a UTC datetime."""
    if value is None:
        return None

    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    if isinstance(value, time.struct_time):
        timestamp = calendar.timegm(value)
        return datetime.fromtimestamp(timestamp, tz=timezone.utc)

    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        iso_candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
        try:
            parsed = datetime.fromisoformat(iso_candidate)
            return parse_datetime(parsed)
        except ValueError:
            pass

        try:
            parsed = parsedate_to_datetime(text)
            return parse_datetime(parsed)
        except (TypeError, ValueError):
            return None

    return None


def is_within_window(
    published_at: datetime,
    since_hours: int,
    *,
    now: datetime | None = None,
) -> bool:
    """Return True if `published_at` falls within the last `since_hours` hours."""
    if since_hours <= 0:
        raise ValueError("since_hours must be positive")
    ref_now = parse_datetime(now) or datetime.now(timezone.utc)
    pub_utc = parse_datetime(published_at)
    if pub_utc is None:
        return False
    cutoff = ref_now - timedelta(hours=since_hours)
    return pub_utc >= cutoff


async def fetch_with_retries(
    client: httpx.AsyncClient,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    max_retries: int = 3,
    base_delay: float = 0.5,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> httpx.Response:
    """Perform an async HTTP GET with exponential backoff on transient failures."""
    last_exc: Exception | None = None

    for attempt in range(max_retries):
        try:
            response = await client.get(url, headers=headers, params=params)
            if response.status_code in _RETRYABLE_STATUS_CODES:
                if attempt == max_retries - 1:
                    response.raise_for_status()
                await sleep_fn(base_delay * (2**attempt))
                continue
            response.raise_for_status()
            return response
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            last_exc = exc
            if attempt == max_retries - 1:
                raise
            await sleep_fn(base_delay * (2**attempt))

    if last_exc is not None:
        raise last_exc
    raise RuntimeError(f"Failed to fetch {url} after {max_retries} attempts")
