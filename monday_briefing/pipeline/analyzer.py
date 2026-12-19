"""Signal analysis, source-tier scoring adjustments, and evidence grounding."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from typing import Any

from monday_briefing.config import ScoringWeights
from monday_briefing.interfaces import LLMProvider
from monday_briefing.models import (
    Domain,
    NoveltyStatus,
    RawItem,
    ScoredSignal,
    SourceTier,
)
from monday_briefing.pipeline.cluster import ItemCluster

logger = logging.getLogger(__name__)

_ANALYZER_SYSTEM_PROMPT = (
    "You are a principal systems engineer and security analyst preparing an "
    "evidence-backed Monday morning briefing for engineering leaders and "
    "production system owners. Evaluate the provided event cluster strictly on "
    "facts present in the source material. Reject marketing hype, vague "
    "announcements, and unsubstantiated claims. Every key_evidence bullet and "
    "action_item must be concrete and directly grounded in the provided items."
)

_ANALYZER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "domain": {
            "type": "string",
            "enum": [d.value for d in Domain],
        },
        "credibility_score": {"type": "number", "minimum": 0.0, "maximum": 1.0},
        "technical_significance": {"type": "number", "minimum": 0.0, "maximum": 1.0},
        "production_impact": {"type": "number", "minimum": 0.0, "maximum": 1.0},
        "key_evidence": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 1,
        },
        "action_items": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 1,
        },
        "executive_takeaway": {"type": "string", "minLength": 1},
    },
    "required": [
        "domain",
        "credibility_score",
        "technical_significance",
        "production_impact",
        "key_evidence",
        "action_items",
        "executive_takeaway",
    ],
    "additionalProperties": False,
}


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _format_item_block(label: str, item: RawItem) -> str:
    return (
        f"[{label}] {item.title}\n"
        f"Source: {item.source_name} (tier={int(item.source_tier)}, domain_hint={item.domain_hint})\n"
        f"URL: {item.canonical_url or item.url}\n"
        f"Published: {item.published_at.isoformat()}\n"
        f"Content: {item.content[:2500]}\n"
    )


class SignalAnalyzer:
    """Evaluates clustered events, applies source-tier adjustments, and filters low-signal items."""

    def __init__(
        self,
        llm: LLMProvider,
        *,
        weights: ScoringWeights | None = None,
        min_overall_score: float = 0.72,
        primary_tier_bonus: float = 0.05,
        standalone_community_penalty: float = 0.12,
        max_concurrency: int = 5,
    ) -> None:
        self.llm = llm
        self.weights = weights or ScoringWeights()
        self.min_overall_score = min_overall_score
        self.primary_tier_bonus = primary_tier_bonus
        self.standalone_community_penalty = standalone_community_penalty
        self.max_concurrency = max_concurrency

    def _compute_overall_score(
        self,
        *,
        credibility: float,
        technical_significance: float,
        production_impact: float,
        cluster: ItemCluster,
    ) -> float:
        total_weight = (
            self.weights.credibility
            + self.weights.technical_significance
            + self.weights.production_impact
        )
        if total_weight <= 0.0:
            base = (credibility + technical_significance + production_impact) / 3.0
        else:
            base = (
                self.weights.credibility * credibility
                + self.weights.technical_significance * technical_significance
                + self.weights.production_impact * production_impact
            ) / total_weight

        adjustment = 0.0
        has_primary_backing = cluster.primary_item.source_tier is SourceTier.PRIMARY or any(
            item.source_tier is SourceTier.PRIMARY for item in cluster.supporting_items
        )
        if cluster.primary_item.source_tier is SourceTier.PRIMARY:
            adjustment += self.primary_tier_bonus
        elif (
            cluster.primary_item.source_tier is SourceTier.COMMUNITY
            and not has_primary_backing
        ):
            adjustment -= self.standalone_community_penalty

        return round(_clamp01(base + adjustment), 4)

    async def analyze_cluster(
        self,
        cluster: ItemCluster,
        *,
        novelty_status: NoveltyStatus = NoveltyStatus.NEW,
        prior_reference: str | None = None,
    ) -> ScoredSignal | None:
        """Analyze a single cluster and return a ScoredSignal if it meets quality thresholds."""
        blocks = [_format_item_block("PRIMARY", cluster.primary_item)]
        for idx, sup in enumerate(cluster.supporting_items[:5], start=1):
            blocks.append(_format_item_block(f"SUPPORTING_{idx}", sup))

        prompt = (
            "Evaluate the following clustered technical event and return a JSON "
            "assessment on credibility_score, technical_significance, and "
            "production_impact (each 0.0 to 1.0).\n\n"
            + "\n".join(blocks)
        )

        raw = await self.llm.complete_json(
            system=_ANALYZER_SYSTEM_PROMPT,
            prompt=prompt,
            schema=_ANALYZER_SCHEMA,
        )

        credibility = _clamp01(float(raw["credibility_score"]))
        tech_sig = _clamp01(float(raw["technical_significance"]))
        prod_impact = _clamp01(float(raw["production_impact"]))
        overall = self._compute_overall_score(
            credibility=credibility,
            technical_significance=tech_sig,
            production_impact=prod_impact,
            cluster=cluster,
        )

        if overall < self.min_overall_score:
            return None

        key_evidence = [str(b).strip() for b in raw.get("key_evidence", []) if str(b).strip()]
        action_items = [str(a).strip() for a in raw.get("action_items", []) if str(a).strip()]
        takeaway = str(raw.get("executive_takeaway") or "").strip()

        if not key_evidence or not action_items or not takeaway:
            return None

        domain_raw = raw.get("domain") or (
            cluster.primary_item.domain_hint.value
            if cluster.primary_item.domain_hint is not None
            else Domain.SOFTWARE_ENGINEERING.value
        )
        domain = Domain(domain_raw)

        return ScoredSignal(
            cluster_id=cluster.cluster_id,
            primary_item=cluster.primary_item,
            supporting_items=cluster.supporting_items,
            domain=domain,
            credibility_score=credibility,
            technical_significance=tech_sig,
            production_impact=prod_impact,
            overall_score=overall,
            novelty_status=novelty_status,
            prior_reference=prior_reference,
            key_evidence=key_evidence,
            action_items=action_items,
            executive_takeaway=takeaway,
        )

    async def analyze_clusters(
        self,
        clusters: Sequence[ItemCluster],
    ) -> list[ScoredSignal]:
        """Concurrently analyze clusters and return accepted ScoredSignals."""
        if not clusters:
            return []

        semaphore = asyncio.Semaphore(self.max_concurrency)

        async def _run_one(cluster: ItemCluster) -> ScoredSignal | None:
            async with semaphore:
                try:
                    return await self.analyze_cluster(cluster)
                except Exception as exc:
                    logger.warning(
                        "Signal analysis failed for cluster %s: %s",
                        cluster.cluster_id,
                        exc,
                    )
                    return None

        results = await asyncio.gather(*(_run_one(c) for c in clusters))
        return [sig for sig in results if sig is not None]
