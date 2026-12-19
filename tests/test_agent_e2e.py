"""End-to-end and component tests for SignalAnalyzer, BriefingSynthesizer, LLMProvider, and MondayBriefingAgent."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest

from monday_briefing.agent import MondayBriefingAgent
from monday_briefing.config import BriefingConfig
from monday_briefing.llm import OpenAICompatibleLLMProvider
from monday_briefing.memory import DeterministicLocalEmbedder, SQLiteMemoryStore
from monday_briefing.models import (
    Briefing,
    Domain,
    NoveltyStatus,
    RawItem,
    SourceTier,
)
from monday_briefing.pipeline import ItemCluster, SignalAnalyzer


class ScriptedLLMProvider:
    """Deterministic LLMProvider for offline E2E agent tests."""

    def __init__(self, *, novelty_classification: str = "REPEAT") -> None:
        self.novelty_classification = novelty_classification

    async def complete_json(
        self, system: str, prompt: str, schema: dict[str, Any]
    ) -> dict[str, Any]:
        # Novelty check call from SQLiteMemoryStore
        if "classification" in schema.get("properties", {}):
            if "active exploitation" in prompt.lower() or self.novelty_classification == "MATERIAL_UPDATE":
                return {
                    "classification": "MATERIAL_UPDATE",
                    "prior_reference": (
                        "Active exploitation confirmed and emergency patch 4.2.2 "
                        "released since last week's CVE-2026-4401 advisory."
                    ),
                }
            return {
                "classification": "REPEAT",
                "prior_reference": "Duplicate of prior week's published signal.",
            }

        # SignalAnalyzer call
        lower = prompt.lower()
        if "synergy" in lower or "marketing fluff" in lower:
            return {
                "domain": Domain.ARTIFICIAL_INTELLIGENCE.value,
                "credibility_score": 0.25,
                "technical_significance": 0.20,
                "production_impact": 0.15,
                "key_evidence": ["Promotional vendor announcement without benchmarks."],
                "action_items": ["No action required."],
                "executive_takeaway": "Marketing announcement with no technical substance.",
            }

        if "cve-2026-4401" in lower:
            return {
                "domain": Domain.CYBERSECURITY.value,
                "credibility_score": 0.96,
                "technical_significance": 0.90,
                "production_impact": 0.95,
                "key_evidence": [
                    "Heap overflow in EdgeProxy HTTP/3 frame decoder affects 4.0-4.2.1."
                ],
                "action_items": ["Upgrade EdgeProxy to 4.2.2 on all edge ingress nodes."],
                "executive_takeaway": "Critical EdgeProxy HTTP/3 vulnerability requires immediate patching.",
            }

        return {
            "domain": Domain.TECHNOLOGY_INFRASTRUCTURE.value,
            "credibility_score": 0.92,
            "technical_significance": 0.88,
            "production_impact": 0.85,
            "key_evidence": [
                "PostgreSQL 17.2 fixes WAL replay stall under concurrent vacuum."
            ],
            "action_items": ["Schedule PostgreSQL 17.2 minor upgrade during next maintenance window."],
            "executive_takeaway": "PostgreSQL 17.2 resolves a production WAL replay stall.",
        }

    async def complete_text(self, system: str, prompt: str) -> str:
        lines = ["Weekly engineering briefing summary:"]
        for line in prompt.splitlines():
            if line.startswith("- "):
                lines.append(line)
        return "\n".join(lines)


class StaticCollector:
    """In-memory test collector returning predefined RawItems."""

    def __init__(self, items: list[RawItem]) -> None:
        self._items = items

    async def fetch(self, since_hours: int) -> list[RawItem]:
        return list(self._items)


class FailingCollector:
    """Test collector that always raises to verify failure isolation."""

    async def fetch(self, since_hours: int) -> list[RawItem]:
        raise RuntimeError("Upstream feed timeout")


class RecordingNotifier:
    """In-memory notifier capturing delivered Briefings."""

    def __init__(self) -> None:
        self.sent: list[Briefing] = []

    async def send(self, briefing: Briefing) -> None:
        self.sent.append(briefing)


class FailingNotifier:
    """Test notifier that raises to verify memory is not written on failed delivery."""

    async def send(self, briefing: Briefing) -> None:
        raise IOError("Slack webhook unavailable")


async def test_openai_compatible_llm_provider_mock_transport() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content.decode("utf-8"))
        if "response_format" in body:
            assert body["response_format"]["type"] == "json_schema"
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": '```json\n{"score": 0.9}\n```'}}
                    ]
                },
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Grounded summary."}}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenAICompatibleLLMProvider(
            api_key="test-key",
            base_url="https://api.example.com/v1",
            client=client,
        )
        parsed = await provider.complete_json(
            system="sys",
            prompt="usr",
            schema={"type": "object", "properties": {"score": {"type": "number"}}},
        )
        assert parsed == {"score": 0.9}
        text = await provider.complete_text(system="sys", prompt="usr")
        assert text == "Grounded summary."


async def test_signal_analyzer_source_tier_bonus_and_penalty() -> None:
    class FixedScoreLLM:
        async def complete_json(
            self, system: str, prompt: str, schema: dict[str, Any]
        ) -> dict[str, Any]:
            return {
                "domain": Domain.SOFTWARE_ENGINEERING.value,
                "credibility_score": 0.75,
                "technical_significance": 0.75,
                "production_impact": 0.75,
                "key_evidence": ["Observed benchmark delta of 12%."],
                "action_items": ["Evaluate in staging."],
                "executive_takeaway": "Moderate improvement observed.",
            }

        async def complete_text(self, system: str, prompt: str) -> str:
            return ""

    analyzer = SignalAnalyzer(FixedScoreLLM(), min_overall_score=0.72)
    now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)

    primary_cluster = ItemCluster(
        cluster_id="c-primary",
        primary_item=RawItem(
            id="p1",
            title="Official Release Notes",
            url="https://example.org/release",
            content="Official release",
            source_name="Vendor",
            source_tier=SourceTier.PRIMARY,
            published_at=now,
        ),
    )
    community_cluster = ItemCluster(
        cluster_id="c-community",
        primary_item=RawItem(
            id="c1",
            title="Unverified Rumor Post",
            url="https://forum.example.org/post",
            content="Someone said something",
            source_name="Forum",
            source_tier=SourceTier.COMMUNITY,
            published_at=now,
        ),
    )

    primary_sig = await analyzer.analyze_cluster(primary_cluster)
    community_sig = await analyzer.analyze_cluster(community_cluster)

    assert primary_sig is not None
    assert primary_sig.overall_score == pytest.approx(0.80, abs=1e-4)
    assert community_sig is None  # 0.75 - 0.12 = 0.63 < 0.72 threshold


async def test_week1_and_week2_end_to_end_agent_flow(tmp_path: Path) -> None:
    db_path = tmp_path / "agent_memory.db"
    week1_now = datetime(2026, 12, 12, 7, 0, tzinfo=timezone.utc)
    week2_now = week1_now + timedelta(days=7)

    pg_item = RawItem(
        id="pg-17-2",
        title="PostgreSQL 17.2 Released",
        url="https://www.postgresql.org/about/news/postgresql-172-released/",
        content="Fixes WAL replay stall under concurrent vacuum.",
        source_name="PostgreSQL",
        source_tier=SourceTier.PRIMARY,
        domain_hint=Domain.TECHNOLOGY_INFRASTRUCTURE,
        published_at=week1_now - timedelta(days=2),
    )
    cve_item_w1 = RawItem(
        id="cve-w1",
        title="CVE-2026-4401 EdgeProxy HTTP/3 frame decoder flaw",
        url="https://nvd.nist.gov/vuln/detail/CVE-2026-4401",
        content="Heap buffer overflow in EdgeProxy HTTP/3 frame decoder.",
        source_name="NIST NVD",
        source_tier=SourceTier.PRIMARY,
        domain_hint=Domain.CYBERSECURITY,
        published_at=week1_now - timedelta(days=1),
    )
    fluff_item = RawItem(
        id="fluff-1",
        title="10X Your AI Synergy Today!",
        url="https://hype.example.com/synergy",
        content="Marketing fluff with zero benchmarks or technical details.",
        source_name="HypeWire",
        source_tier=SourceTier.COMMUNITY,
        domain_hint=Domain.ARTIFICIAL_INTELLIGENCE,
        published_at=week1_now - timedelta(hours=5),
    )

    embedder = DeterministicLocalEmbedder(dimensions=256)
    llm = ScriptedLLMProvider()
    notifier_w1 = RecordingNotifier()

    with SQLiteMemoryStore(db_path, llm=llm, embedder=embedder) as memory_w1:
        agent_w1 = MondayBriefingAgent(
            collectors=[
                FailingCollector(),  # isolated failure
                StaticCollector([pg_item, cve_item_w1, fluff_item]),
            ],
            embedder=embedder,
            llm=llm,
            memory=memory_w1,
            notifiers=[notifier_w1],
            config=BriefingConfig(min_overall_score=0.72, max_signals_per_section=4),
        )
        briefing_w1 = await agent_w1.run(lookback_hours=168, now=week1_now)

    assert len(notifier_w1.sent) == 1
    assert briefing_w1.total_items_ingested == 3
    assert briefing_w1.total_items_suppressed_by_memory == 0
    w1_signals = [s for sec in briefing_w1.sections for s in sec.signals]
    # Fluff rejected; only pg_item and cve_item_w1 published
    assert len(w1_signals) == 2
    assert all(s.primary_item.id != "fluff-1" for s in w1_signals)

    # Week 2: pg_item repeats (exact match), cve gets active exploit update (MATERIAL_UPDATE)
    cve_update_w2 = RawItem(
        id="cve-w2-update",
        title="CVE-2026-4401 EdgeProxy HTTP/3 frame decoder active exploitation",
        url="https://cisa.gov/kev/cve-2026-4401",
        content=(
            "Heap buffer overflow in EdgeProxy HTTP/3 frame decoder now has "
            "active exploitation; emergency patch 4.2.2 released."
        ),
        source_name="CISA KEV",
        source_tier=SourceTier.PRIMARY,
        domain_hint=Domain.CYBERSECURITY,
        published_at=week2_now - timedelta(hours=10),
    )

    notifier_w2 = RecordingNotifier()
    with SQLiteMemoryStore(db_path, llm=llm, embedder=embedder) as memory_w2:
        agent_w2 = MondayBriefingAgent(
            collectors=[StaticCollector([pg_item, cve_update_w2])],
            embedder=embedder,
            llm=llm,
            memory=memory_w2,
            notifiers=[notifier_w2],
            config=BriefingConfig(
                min_overall_score=0.72,
                novelty_similarity_threshold=0.45,  # local hashed embedder similarity
            ),
        )
        briefing_w2 = await agent_w2.run(lookback_hours=168, now=week2_now)

    assert briefing_w2.total_items_ingested == 2
    assert briefing_w2.total_items_suppressed_by_memory == 1
    w2_signals = [s for sec in briefing_w2.sections for s in sec.signals]
    assert len(w2_signals) == 1
    updated_sig = w2_signals[0]
    assert updated_sig.novelty_status is NoveltyStatus.MATERIAL_UPDATE
    assert updated_sig.prior_reference is not None
    assert "[UPDATE]" in briefing_w2.executive_summary
    assert updated_sig.prior_reference in briefing_w2.executive_summary


async def test_memory_not_persisted_when_delivery_fails(tmp_path: Path) -> None:
    db_path = tmp_path / "failed_delivery.db"
    now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    pg_item = RawItem(
        id="pg-17-2",
        title="PostgreSQL 17.2 Released",
        url="https://www.postgresql.org/about/news/postgresql-172-released/",
        content="Fixes WAL replay stall under concurrent vacuum.",
        source_name="PostgreSQL",
        source_tier=SourceTier.PRIMARY,
        domain_hint=Domain.TECHNOLOGY_INFRASTRUCTURE,
        published_at=now - timedelta(hours=6),
    )

    embedder = DeterministicLocalEmbedder(dimensions=128)
    llm = ScriptedLLMProvider()

    with SQLiteMemoryStore(db_path, llm=llm, embedder=embedder) as memory:
        agent = MondayBriefingAgent(
            collectors=[StaticCollector([pg_item])],
            embedder=embedder,
            llm=llm,
            memory=memory,
            notifiers=[FailingNotifier()],
        )
        with pytest.raises(IOError, match="Slack webhook unavailable"):
            await agent.run(lookback_hours=168, now=now)

        # Because delivery failed, the item must NOT be recorded in memory
        status, ref = await memory.check_novelty(pg_item)
        assert status is NoveltyStatus.NEW
        assert ref is None
