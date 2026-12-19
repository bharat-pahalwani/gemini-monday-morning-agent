"""Grounded Briefing synthesis from accepted ScoredSignals."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime

from monday_briefing.interfaces import LLMProvider
from monday_briefing.models import (
    Briefing,
    BriefingSection,
    Domain,
    NoveltyStatus,
    ScoredSignal,
)

_SYNTH_SYSTEM_PROMPT = (
    "You are writing the executive summary for a Monday morning engineering "
    "research briefing. Ground every statement strictly in the provided signals "
    "and their listed URLs. Never invent facts, metrics, CVEs, or URLs that are "
    "not present in the input. For any signal marked [UPDATE], explicitly preserve "
    "the [UPDATE] label and explain what changed using its prior_reference."
)

_DOMAIN_TITLES: dict[Domain, str] = {
    Domain.ARTIFICIAL_INTELLIGENCE: "Artificial Intelligence",
    Domain.SOFTWARE_ENGINEERING: "Software Engineering",
    Domain.CYBERSECURITY: "Cybersecurity",
    Domain.TECHNOLOGY_INFRASTRUCTURE: "Technology Infrastructure",
}


def _format_signal_for_prompt(signal: ScoredSignal) -> str:
    prefix = "[UPDATE] " if signal.novelty_status is NoveltyStatus.MATERIAL_UPDATE else ""
    url = signal.primary_item.canonical_url or signal.primary_item.url
    lines = [
        f"- {prefix}{signal.primary_item.title} (score={signal.overall_score:.2f}, domain={signal.domain.value})",
        f"  URL: {url}",
        f"  Takeaway: {signal.executive_takeaway}",
    ]
    if signal.novelty_status is NoveltyStatus.MATERIAL_UPDATE and signal.prior_reference:
        lines.append(f"  prior_reference: {signal.prior_reference}")
    lines.append(f"  Evidence: {'; '.join(signal.key_evidence)}")
    lines.append(f"  Actions: {'; '.join(signal.action_items)}")
    return "\n".join(lines)


def _build_section_summary(signals: Sequence[ScoredSignal]) -> str:
    if not signals:
        return "No signals met the quality and novelty threshold for this period."
    parts: list[str] = []
    for sig in signals:
        prefix = "[UPDATE] " if sig.novelty_status is NoveltyStatus.MATERIAL_UPDATE else ""
        if sig.novelty_status is NoveltyStatus.MATERIAL_UPDATE and sig.prior_reference:
            parts.append(f"{prefix}{sig.executive_takeaway} (Prior: {sig.prior_reference})")
        else:
            parts.append(f"{prefix}{sig.executive_takeaway}")
    return " ".join(parts)


class BriefingSynthesizer:
    """Synthesizes a grounded Briefing from accepted, novelty-checked ScoredSignals."""

    def __init__(
        self,
        llm: LLMProvider,
        *,
        domains: Sequence[Domain] | None = None,
    ) -> None:
        self.llm = llm
        self.domains = list(domains) if domains is not None else list(Domain)

    async def synthesize(
        self,
        signals: Sequence[ScoredSignal],
        *,
        period_start: datetime,
        period_end: datetime,
        total_items_ingested: int,
        total_items_suppressed_by_memory: int,
    ) -> Briefing:
        """Group signals into domain sections and synthesize a grounded executive summary."""
        grouped: dict[Domain, list[ScoredSignal]] = defaultdict(list)
        for signal in signals:
            grouped[signal.domain].append(signal)

        sections: list[BriefingSection] = []
        ordered_signals: list[ScoredSignal] = []

        for domain in self.domains:
            domain_signals = sorted(
                grouped.get(domain, []),
                key=lambda s: s.overall_score,
                reverse=True,
            )
            ordered_signals.extend(domain_signals)
            sections.append(
                BriefingSection(
                    domain=domain,
                    title=_DOMAIN_TITLES.get(
                        domain, domain.value.replace("_", " ").title()
                    ),
                    summary=_build_section_summary(domain_signals),
                    signals=domain_signals,
                )
            )

        if not ordered_signals:
            executive_summary = (
                f"No new or materially updated signals met the threshold "
                f"({total_items_ingested} items ingested, "
                f"{total_items_suppressed_by_memory} suppressed by memory)."
            )
        else:
            context = "\n\n".join(
                _format_signal_for_prompt(sig) for sig in ordered_signals
            )
            prompt = (
                f"Briefing window: {period_start.isoformat()} to {period_end.isoformat()}\n"
                f"Total ingested: {total_items_ingested}, suppressed by memory: {total_items_suppressed_by_memory}\n\n"
                "Accepted signals:\n"
                f"{context}\n\n"
                "Write a concise, high-signal executive summary (3-6 sentences) strictly "
                "grounded in the accepted signals above."
            )
            executive_summary = await self.llm.complete_text(
                system=_SYNTH_SYSTEM_PROMPT,
                prompt=prompt,
            )
            executive_summary = self._ensure_update_labels(
                executive_summary, ordered_signals
            )

        return Briefing(
            period_start=period_start,
            period_end=period_end,
            executive_summary=executive_summary,
            sections=sections,
            total_items_ingested=total_items_ingested,
            total_items_suppressed_by_memory=total_items_suppressed_by_memory,
        )

    @staticmethod
    def _ensure_update_labels(
        summary: str,
        signals: Sequence[ScoredSignal],
    ) -> str:
        updates = [
            s for s in signals if s.novelty_status is NoveltyStatus.MATERIAL_UPDATE
        ]
        if not updates:
            return summary

        additions: list[str] = []
        for sig in updates:
            has_tag = "[UPDATE]" in summary
            has_ref = bool(sig.prior_reference and sig.prior_reference in summary)
            if not (has_tag and has_ref):
                ref_text = sig.prior_reference or "Material update to prior briefing."
                additions.append(f"[UPDATE] {sig.primary_item.title}: {ref_text}")

        if not additions:
            return summary
        return f"{summary.rstrip()}\n\n" + "\n".join(additions)
