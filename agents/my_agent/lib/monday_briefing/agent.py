"""High-level orchestrator for the Monday Briefing AI Agent SDK."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

from monday_briefing.collectors.base import canonicalize_url, parse_datetime
from monday_briefing.config import BriefingConfig
from monday_briefing.interfaces import (
    Collector,
    Embedder,
    LLMProvider,
    MemoryStore,
    Notifier,
)
from monday_briefing.memory.sqlite_memory import compute_content_hash
from monday_briefing.models import Briefing, Domain, NoveltyStatus, RawItem, ScoredSignal
from monday_briefing.pipeline.analyzer import SignalAnalyzer
from monday_briefing.pipeline.cluster import cluster_items
from monday_briefing.pipeline.synthesizer import BriefingSynthesizer

logger = logging.getLogger(__name__)


def _deduplicate_raw_items(items: Sequence[RawItem]) -> list[RawItem]:
    """Deduplicate identical items by (canonical_url, content_hash), keeping most primary."""
    best_by_key: dict[tuple[str, str], RawItem] = {}
    for item in items:
        key = (
            canonicalize_url(item.canonical_url or item.url),
            compute_content_hash(item),
        )
        existing = best_by_key.get(key)
        if existing is None or (
            int(item.source_tier),
            parse_datetime(item.published_at) or item.published_at,
        ) < (
            int(existing.source_tier),
            parse_datetime(existing.published_at) or existing.published_at,
        ):
            best_by_key[key] = item
    return list(best_by_key.values())


def _signal_embedding_text(signal: ScoredSignal) -> str:
    item = signal.primary_item
    return f"{item.title.strip()}\n{item.content.strip()}".strip()


class MondayBriefingAgent:
    """Coordinates collection, clustering, analysis, memory, synthesis, and delivery."""

    def __init__(
        self,
        *,
        collectors: Sequence[Collector],
        embedder: Embedder,
        llm: LLMProvider,
        memory: MemoryStore,
        notifiers: Sequence[Notifier] = (),
        config: BriefingConfig | None = None,
        analyzer: SignalAnalyzer | None = None,
        synthesizer: BriefingSynthesizer | None = None,
    ) -> None:
        self.collectors = list(collectors)
        self.embedder = embedder
        self.llm = llm
        self.memory = memory
        self.notifiers = list(notifiers)
        self.config = config or BriefingConfig()
        self.analyzer = analyzer or SignalAnalyzer(
            llm,
            weights=self.config.weights,
            min_overall_score=self.config.min_overall_score,
        )
        self.synthesizer = synthesizer or BriefingSynthesizer(
            llm,
            domains=self.config.domains,
        )

    async def run(
        self,
        lookback_hours: int = 168,
        *,
        dry_run: bool = False,
        now: datetime | None = None,
    ) -> Briefing:
        """Execute a full briefing pipeline run and persist memory only after delivery."""
        period_end = parse_datetime(now) or datetime.now(timezone.utc)
        period_start = period_end - timedelta(hours=lookback_hours)

        # 1. Concurrently run all collectors, isolating individual failures
        raw_items = await self._collect_all(lookback_hours)
        total_items_ingested = len(raw_items)

        # 2. Deduplicate identical raw items
        deduped_items = _deduplicate_raw_items(raw_items)

        # 3. Cluster cross-source events
        clusters = await cluster_items(
            deduped_items,
            embedder=self.embedder,
            similarity_threshold=self.config.cluster_similarity_threshold,
        )

        # 4. Analyze & filter low-signal clusters
        analyzed_signals = await self.analyzer.analyze_clusters(clusters)

        # 5. Check MemoryStore novelty for each analyzed signal
        signal_vectors: list[list[float]] = []
        if analyzed_signals:
            signal_vectors = await self.embedder.embed(
                [_signal_embedding_text(sig) for sig in analyzed_signals]
            )

        novel_signals_with_vecs: list[tuple[ScoredSignal, list[float]]] = []
        suppressed_count = 0

        for signal, vec in zip(analyzed_signals, signal_vectors, strict=True):
            novelty_status, prior_ref = await self.memory.check_novelty(
                signal.primary_item,
                embedding=vec,
                similarity_threshold=self.config.novelty_similarity_threshold,
            )
            if novelty_status is NoveltyStatus.REPEAT:
                suppressed_count += 1
                continue

            if novelty_status is NoveltyStatus.MATERIAL_UPDATE:
                signal = signal.model_copy(
                    update={
                        "novelty_status": NoveltyStatus.MATERIAL_UPDATE,
                        "prior_reference": prior_ref,
                    }
                )
            novel_signals_with_vecs.append((signal, vec))

        # 6. Rank & cap signals per domain
        selected_with_vecs = self._rank_and_cap(novel_signals_with_vecs)
        selected_signals = [sig for sig, _ in selected_with_vecs]

        # 7. Synthesize grounded Briefing
        briefing = await self.synthesizer.synthesize(
            selected_signals,
            period_start=period_start,
            period_end=period_end,
            total_items_ingested=total_items_ingested,
            total_items_suppressed_by_memory=suppressed_count,
        )

        # 8. Deliver via all Notifiers before persisting to memory
        for notifier in self.notifiers:
            await notifier.send(briefing)

        # 9. Persist published signals and seen raw items only after delivery succeeds
        if not dry_run:
            for signal, vec in selected_with_vecs:
                await self.memory.record_published(signal, embedding=vec)

            for item in deduped_items:
                await self.memory.record_seen_raw(item)

        return briefing

    async def _collect_all(self, lookback_hours: int) -> list[RawItem]:
        if not self.collectors:
            return []

        results = await asyncio.gather(
            *(collector.fetch(lookback_hours) for collector in self.collectors),
            return_exceptions=True,
        )

        collected: list[RawItem] = []
        for collector, outcome in zip(self.collectors, results, strict=True):
            if isinstance(outcome, BaseException):
                logger.warning(
                    "Collector %s failed and was isolated: %s",
                    type(collector).__name__,
                    outcome,
                )
                continue
            collected.extend(outcome)
        return collected

    def _rank_and_cap(
        self,
        signals_with_vecs: Sequence[tuple[ScoredSignal, list[float]]],
    ) -> list[tuple[ScoredSignal, list[float]]]:
        by_domain: dict[Domain, list[tuple[ScoredSignal, list[float]]]] = defaultdict(list)
        for pair in signals_with_vecs:
            by_domain[pair[0].domain].append(pair)

        capped: list[tuple[ScoredSignal, list[float]]] = []
        for domain in self.config.domains:
            ranked = sorted(
                by_domain.get(domain, []),
                key=lambda pair: pair[0].overall_score,
                reverse=True,
            )
            capped.extend(ranked[: self.config.max_signals_per_section])
        return capped
