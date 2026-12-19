"""Unit tests for persistent anti-repetition memory and embedders."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest

from monday_briefing.interfaces import Embedder, MemoryStore
from monday_briefing.memory.embeddings import (
    DeterministicLocalEmbedder,
    OpenAICompatibleEmbedder,
)
from monday_briefing.memory.sqlite_memory import SQLiteMemoryStore, normalize_url
from monday_briefing.models import (
    Domain,
    NoveltyStatus,
    RawItem,
    ScoredSignal,
    SourceTier,
)


class StubLLMProvider:
    """Deterministic stub LLMProvider for testing novelty classification."""

    def __init__(self, response: dict[str, Any]) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    async def complete_json(
        self, system: str, prompt: str, schema: dict[str, Any]
    ) -> dict[str, Any]:
        self.calls.append({"system": system, "prompt": prompt, "schema": schema})
        return self.response

    async def complete_text(self, system: str, prompt: str) -> str:
        return ""


def _make_item(
    *,
    item_id: str = "item-1",
    title: str = "CVE-2026-4401: Remote code execution in EdgeProxy",
    url: str = "https://security.example.org/advisories/cve-2026-4401",
    content: str = "Improper bounds check in HTTP/3 frame decoder allows RCE.",
    source_name: str = "EdgeProxy Security",
    source_tier: SourceTier = SourceTier.PRIMARY,
    published_at: datetime | None = None,
) -> RawItem:
    return RawItem(
        id=item_id,
        title=title,
        url=url,
        content=content,
        source_name=source_name,
        source_tier=source_tier,
        domain_hint=Domain.CYBERSECURITY,
        published_at=published_at or datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc),
    )


def _make_signal(item: RawItem, takeaway: str) -> ScoredSignal:
    return ScoredSignal(
        cluster_id=f"cluster-{item.id}",
        primary_item=item,
        domain=Domain.CYBERSECURITY,
        credibility_score=0.95,
        technical_significance=0.92,
        production_impact=0.96,
        overall_score=0.94,
        novelty_status=NoveltyStatus.NEW,
        key_evidence=["HTTP/3 frame decoder bounds check flaw in EdgeProxy 4.x."],
        action_items=["Upgrade EdgeProxy to 4.2.1."],
        executive_takeaway=takeaway,
    )


def test_memory_and_embedder_protocol_conformance() -> None:
    store = SQLiteMemoryStore()
    try:
        assert isinstance(store, MemoryStore)
    finally:
        store.close()
    assert isinstance(DeterministicLocalEmbedder(), Embedder)
    assert isinstance(OpenAICompatibleEmbedder(api_key="test-key"), Embedder)


def test_normalize_url_strips_tracking_and_trailing_slash() -> None:
    raw = "HTTPS://Example.COM/posts/launch/?utm_source=hn&utm_medium=social&id=42&fbclid=abc#top"
    assert normalize_url(raw) == "https://example.com/posts/launch?id=42"


async def test_exact_duplicate_suppressed_across_runs(tmp_path: Path) -> None:
    db_file = tmp_path / "memory.db"
    item_week1 = _make_item(
        url="https://security.example.org/advisories/cve-2026-4401/",
    )

    with SQLiteMemoryStore(db_file) as store1:
        status, ref = await store1.check_novelty(item_week1)
        assert status is NoveltyStatus.NEW
        assert ref is None
        await store1.record_seen_raw(item_week1)

    # New store instance simulating next week's run with tracking params added
    item_week2 = _make_item(
        item_id="item-2",
        url="https://security.example.org/advisories/cve-2026-4401?utm_source=rss&utm_campaign=weekly",
    )
    with SQLiteMemoryStore(db_file) as store2:
        status, ref = await store2.check_novelty(item_week2)
        assert status is NoveltyStatus.REPEAT
        assert ref == "exact_match"


async def test_semantic_duplicate_suppressed_via_llm(tmp_path: Path) -> None:
    db_file = tmp_path / "memory.db"
    now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    prior_item = _make_item(published_at=now - timedelta(days=6))
    prior_signal = _make_signal(
        prior_item,
        "EdgeProxy 4.x has a critical HTTP/3 frame decoder RCE.",
    )
    shared_vec = [0.6, 0.8, 0.0]

    llm = StubLLMProvider(
        {
            "classification": "REPEAT",
            "prior_reference": "Covers the same EdgeProxy HTTP/3 RCE reported last week.",
        }
    )

    with SQLiteMemoryStore(db_file, llm=llm, lookback_weeks=8) as store:
        await store.record_published(
            prior_signal, embedding=shared_vec, briefing_id="briefing-w50"
        )

        # Different blog/URL covering the same story with high semantic similarity
        candidate = _make_item(
            item_id="blog-rehash",
            title="Understanding the EdgeProxy HTTP/3 RCE vulnerability",
            url="https://techblog.example.net/edgeproxy-rce-recap",
            content="A recap of last week's EdgeProxy HTTP/3 frame decoder issue.",
            source_name="TechBlog Weekly",
            source_tier=SourceTier.COMMUNITY,
            published_at=now - timedelta(days=1),
        )
        candidate_vec = [0.59, 0.807, 0.0]  # cosine similarity > 0.99

        status, ref = await store.check_novelty(
            candidate, embedding=candidate_vec, similarity_threshold=0.84, now=now
        )
        assert status is NoveltyStatus.REPEAT
        assert ref is not None and "EdgeProxy" in ref
        assert len(llm.calls) == 1


async def test_material_update_promoted_with_prior_reference(tmp_path: Path) -> None:
    db_file = tmp_path / "memory.db"
    now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    prior_item = _make_item(published_at=now - timedelta(days=7))
    prior_signal = _make_signal(
        prior_item,
        "EdgeProxy 4.x disclosed CVE-2026-4401 without known exploitation.",
    )

    llm = StubLLMProvider(
        {
            "classification": "MATERIAL_UPDATE",
            "prior_reference": (
                "CISA confirmed active in-the-wild exploitation and vendor released "
                "emergency patch 4.2.2 since last week's advisory."
            ),
        }
    )

    with SQLiteMemoryStore(db_file, llm=llm, lookback_weeks=8) as store:
        await store.record_published(
            prior_signal, embedding=[1.0, 0.0, 0.0], briefing_id="briefing-w50"
        )

        update_item = _make_item(
            item_id="cve-update",
            title="Active exploitation of CVE-2026-4401; emergency patch 4.2.2 released",
            url="https://cisa.gov/kev/cve-2026-4401",
            content="CISA added CVE-2026-4401 to KEV; EdgeProxy 4.2.2 fixes bypass.",
            source_name="CISA KEV",
            source_tier=SourceTier.PRIMARY,
            published_at=now - timedelta(hours=12),
        )
        status, ref = await store.check_novelty(
            update_item,
            embedding=[0.95, 0.31, 0.0],  # cosine similarity = 0.95 >= 0.84
            similarity_threshold=0.84,
            now=now,
        )
        assert status is NoveltyStatus.MATERIAL_UPDATE
        assert ref is not None and "active in-the-wild exploitation" in ref
        assert len(llm.calls) == 1


async def test_expiration_beyond_lookback_weeks(tmp_path: Path) -> None:
    db_file = tmp_path / "memory.db"
    now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    old_item = _make_item(published_at=now - timedelta(weeks=9))
    old_signal = _make_signal(old_item, "Old EdgeProxy advisory from 9 weeks ago.")

    llm = StubLLMProvider(
        {"classification": "REPEAT", "prior_reference": "Should not be called"}
    )

    with SQLiteMemoryStore(db_file, llm=llm, lookback_weeks=8) as store:
        await store.record_published(
            old_signal, embedding=[1.0, 0.0, 0.0], briefing_id="briefing-old"
        )

        new_candidate = _make_item(
            item_id="new-story",
            url="https://security.example.org/advisories/cve-2026-9999",
            published_at=now,
        )
        status, ref = await store.check_novelty(
            new_candidate,
            embedding=[1.0, 0.0, 0.0],
            similarity_threshold=0.84,
            now=now,
        )
        assert status is NoveltyStatus.NEW
        assert ref is None
        assert len(llm.calls) == 0


async def test_deterministic_local_embedder_behavior() -> None:
    embedder = DeterministicLocalEmbedder(dimensions=128)
    vecs = await embedder.embed(
        [
            "PostgreSQL 17 introduces streaming I/O for sequential scans",
            "PostgreSQL 17 streaming I/O improves sequential scan throughput",
            "Kubernetes Gateway API v1.2 stabilizes TLSRoute",
        ]
    )
    assert len(vecs) == 3
    assert len(vecs[0]) == 128
    assert pytest.approx(np.linalg.norm(vecs[0]), rel=1e-5) == 1.0

    sim_related = float(np.dot(vecs[0], vecs[1]))
    sim_unrelated = float(np.dot(vecs[0], vecs[2]))
    assert sim_related > sim_unrelated

    # Deterministic across calls
    vecs_again = await embedder.embed(
        ["PostgreSQL 17 introduces streaming I/O for sequential scans"]
    )
    assert vecs_again[0] == vecs[0]


async def test_openai_compatible_embedder_mock_transport() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/embeddings"
        payload = json.loads(request.content.decode("utf-8"))
        assert payload["model"] == "text-embedding-3-small"
        assert payload["input"] == ["first", "second"]
        # Return out-of-order indices to verify sorting by index
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": 1, "embedding": [0.0, 1.0]},
                    {"index": 0, "embedding": [1.0, 0.0]},
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        embedder = OpenAICompatibleEmbedder(
            api_key="test-key",
            base_url="https://api.example.com/v1",
            client=client,
        )
        assert await embedder.embed([]) == []
        vectors = await embedder.embed(["first", "second"])
        assert vectors == [[1.0, 0.0], [0.0, 1.0]]
