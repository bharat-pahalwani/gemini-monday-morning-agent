"""Unit tests for monday_briefing.models and monday_briefing.interfaces."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from pydantic import ValidationError

from monday_briefing.interfaces import (
    Collector,
    Embedder,
    LLMProvider,
    MemoryStore,
    Notifier,
)
from monday_briefing.models import (
    Briefing,
    BriefingSection,
    Domain,
    NoveltyStatus,
    RawItem,
    ScoredSignal,
    SourceTier,
)


def _sample_raw_item(**overrides: Any) -> RawItem:
    defaults: dict[str, Any] = {
        "id": "cve-2026-0001",
        "title": "Critical TLS parser bug in OpenSSL 3.x",
        "url": "https://openssl.org/news/secadv/20261214.txt?utm_source=rss",
        "canonical_url": "https://openssl.org/news/secadv/20261214.txt",
        "content": "Out-of-bounds read in X.509 certificate chain verification.",
        "source_name": "OpenSSL Security Advisories",
        "source_tier": SourceTier.PRIMARY,
        "domain_hint": Domain.CYBERSECURITY,
        "published_at": datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc),
        "metadata": {"cve": "CVE-2026-0001"},
    }
    defaults.update(overrides)
    return RawItem(**defaults)


def _sample_scored_signal(**overrides: Any) -> ScoredSignal:
    defaults: dict[str, Any] = {
        "cluster_id": "cluster-openssl-tls",
        "primary_item": _sample_raw_item(),
        "supporting_items": [],
        "domain": Domain.CYBERSECURITY,
        "credibility_score": 0.98,
        "technical_significance": 0.90,
        "production_impact": 0.95,
        "overall_score": 0.94,
        "novelty_status": NoveltyStatus.NEW,
        "prior_reference": None,
        "key_evidence": ["Affects OpenSSL 3.0 through 3.3 during X.509 verification."],
        "action_items": ["Patch OpenSSL to 3.3.2 on internet-facing TLS terminators."],
        "executive_takeaway": "High-severity TLS parser flaw requires immediate patching.",
    }
    defaults.update(overrides)
    return ScoredSignal(**defaults)


def test_enums_and_source_tier_hierarchy() -> None:
    assert Domain.ARTIFICIAL_INTELLIGENCE.value == "artificial_intelligence"
    assert Domain.SOFTWARE_ENGINEERING.value == "software_engineering"
    assert Domain.CYBERSECURITY.value == "cybersecurity"
    assert Domain.TECHNOLOGY_INFRASTRUCTURE.value == "technology_infrastructure"

    assert SourceTier.PRIMARY == 1
    assert SourceTier.VERIFIED_ENG == 2
    assert SourceTier.COMMUNITY == 3
    assert SourceTier.PRIMARY < SourceTier.VERIFIED_ENG < SourceTier.COMMUNITY

    assert NoveltyStatus.NEW.value == "new"
    assert NoveltyStatus.REPEAT.value == "repeat"
    assert NoveltyStatus.MATERIAL_UPDATE.value == "material_update"


def test_raw_item_serialization_roundtrip() -> None:
    item = _sample_raw_item()
    payload = item.model_dump_json()
    restored = RawItem.model_validate_json(payload)
    assert restored == item
    assert restored.source_tier is SourceTier.PRIMARY
    assert restored.domain_hint is Domain.CYBERSECURITY


def test_raw_item_defaults() -> None:
    item = RawItem(
        id="item-1",
        title="Release v2.0",
        url="https://example.com/v2",
        source_name="Example Engineering",
        source_tier=SourceTier.VERIFIED_ENG,
        published_at=datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc),
    )
    assert item.canonical_url is None
    assert item.content == ""
    assert item.domain_hint is None
    assert item.metadata == {}


@pytest.mark.parametrize(
    "score_field",
    [
        "credibility_score",
        "technical_significance",
        "production_impact",
        "overall_score",
    ],
)
@pytest.mark.parametrize("invalid_value", [-0.01, 1.01, -1.0, 2.5])
def test_scored_signal_rejects_out_of_bounds_scores(
    score_field: str, invalid_value: float
) -> None:
    with pytest.raises(ValidationError):
        _sample_scored_signal(**{score_field: invalid_value})


@pytest.mark.parametrize("boundary_value", [0.0, 1.0])
def test_scored_signal_accepts_boundary_scores(boundary_value: float) -> None:
    signal = _sample_scored_signal(
        credibility_score=boundary_value,
        technical_significance=boundary_value,
        production_impact=boundary_value,
        overall_score=boundary_value,
    )
    assert signal.overall_score == boundary_value


def test_briefing_serialization_and_period_validation() -> None:
    start = datetime(2026, 12, 12, 0, 0, tzinfo=timezone.utc)
    end = start + timedelta(days=7)
    signal = _sample_scored_signal()
    section = BriefingSection(
        domain=Domain.CYBERSECURITY,
        title="Cybersecurity",
        summary="One critical TLS advisory requires action.",
        signals=[signal],
    )
    briefing = Briefing(
        period_start=start,
        period_end=end,
        executive_summary="Patch OpenSSL 3.x across edge proxies.",
        sections=[section],
        total_items_ingested=42,
        total_items_suppressed_by_memory=11,
    )

    payload = briefing.model_dump_json()
    restored = Briefing.model_validate_json(payload)
    assert restored == briefing
    assert restored.total_items_ingested == 42
    assert restored.total_items_suppressed_by_memory == 11

    with pytest.raises(ValidationError):
        Briefing(
            period_start=end,
            period_end=start,
            executive_summary="Invalid period",
        )

    with pytest.raises(ValidationError):
        Briefing(
            period_start=start,
            period_end=end,
            executive_summary="Negative counts",
            total_items_ingested=-1,
        )


def test_protocol_runtime_checkable_conformance() -> None:
    class DummyCollector:
        async def fetch(self, since_hours: int) -> list[RawItem]:
            return []

    class DummyEmbedder:
        async def embed(self, texts: list[str]) -> list[list[float]]:
            return [[0.0] for _ in texts]

    class DummyLLM:
        async def complete_json(
            self, system: str, prompt: str, schema: dict[str, Any]
        ) -> dict[str, Any]:
            return {}

        async def complete_text(self, system: str, prompt: str) -> str:
            return ""

    class DummyMemory:
        async def check_novelty(
            self,
            item: RawItem,
            embedding: list[float] | None = None,
            similarity_threshold: float = 0.85,
        ) -> tuple[NoveltyStatus, str | None]:
            return (NoveltyStatus.NEW, None)

        async def record_published(
            self, signal: ScoredSignal, embedding: list[float] | None = None
        ) -> None:
            return None

        async def record_seen_raw(
            self, item: RawItem, embedding: list[float] | None = None
        ) -> None:
            return None

    class DummyNotifier:
        async def send(self, briefing: Briefing) -> None:
            return None

    assert isinstance(DummyCollector(), Collector)
    assert isinstance(DummyEmbedder(), Embedder)
    assert isinstance(DummyLLM(), LLMProvider)
    assert isinstance(DummyMemory(), MemoryStore)
    assert isinstance(DummyNotifier(), Notifier)
