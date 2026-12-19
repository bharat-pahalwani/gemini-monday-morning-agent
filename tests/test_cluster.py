"""Unit tests for cross-source event clustering."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from monday_briefing.models import Domain, RawItem, SourceTier
from monday_briefing.pipeline.cluster import cluster_items


def _item(
    item_id: str,
    *,
    title: str,
    url: str,
    tier: SourceTier,
    hours_ago: int = 1,
    content: str = "Technical details",
) -> RawItem:
    return RawItem(
        id=item_id,
        title=title,
        url=url,
        content=content,
        source_name=f"source-{item_id}",
        source_tier=tier,
        domain_hint=Domain.CYBERSECURITY,
        published_at=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
        - timedelta(hours=hours_ago),
    )


async def test_cluster_items_empty_input() -> None:
    assert await cluster_items([]) == []


async def test_cluster_items_selects_most_primary_source_regardless_of_order() -> None:
    community_item = _item(
        "hn",
        title="Discussion: Critical bug in KernelNet",
        url="https://news.ycombinator.com/item?id=1",
        tier=SourceTier.COMMUNITY,
        hours_ago=1,
    )
    eng_blog_item = _item(
        "blog",
        title="Deep dive on the KernelNet bug",
        url="https://eng.example.com/kernelnet-bug",
        tier=SourceTier.VERIFIED_ENG,
        hours_ago=2,
    )
    primary_advisory = _item(
        "cve",
        title="CVE-2026-5555 KernelNet Advisory",
        url="https://nvd.nist.gov/vuln/detail/CVE-2026-5555",
        tier=SourceTier.PRIMARY,
        hours_ago=3,
    )
    unrelated_release = _item(
        "rel",
        title="Python 3.15 alpha 3 released",
        url="https://python.org/downloads/release/python-3150a3/",
        tier=SourceTier.PRIMARY,
        hours_ago=1,
    )

    # First 3 share high-similarity embeddings; 4th is orthogonal
    embeddings = [
        [0.98, 0.20, 0.0],
        [0.99, 0.14, 0.0],
        [1.00, 0.00, 0.0],
        [0.00, 0.00, 1.0],
    ]

    clusters = await cluster_items(
        [community_item, eng_blog_item, primary_advisory, unrelated_release],
        embeddings=embeddings,
        similarity_threshold=0.86,
    )

    assert len(clusters) == 2

    kernel_cluster = next(c for c in clusters if c.primary_item.id == "cve")
    assert kernel_cluster.primary_item.source_tier is SourceTier.PRIMARY
    assert {s.id for s in kernel_cluster.supporting_items} == {"hn", "blog"}

    other_cluster = next(c for c in clusters if c.primary_item.id == "rel")
    assert other_cluster.supporting_items == []


async def test_cluster_items_merges_exact_canonical_urls() -> None:
    item_a = _item(
        "a",
        title="Release v1.0",
        url="https://github.com/org/repo/releases/tag/v1.0?utm_source=x",
        tier=SourceTier.COMMUNITY,
    )
    item_b = _item(
        "b",
        title="Release v1.0 official",
        url="https://github.com/org/repo/releases/tag/v1.0/",
        tier=SourceTier.PRIMARY,
    )

    # Even with orthogonal vectors, identical canonical URLs are clustered together
    clusters = await cluster_items(
        [item_a, item_b],
        embeddings=[[1.0, 0.0], [0.0, 1.0]],
        similarity_threshold=0.86,
    )
    assert len(clusters) == 1
    assert clusters[0].primary_item.id == "b"
    assert [s.id for s in clusters[0].supporting_items] == ["a"]
