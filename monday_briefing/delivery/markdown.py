"""Markdown file delivery notifier."""

from __future__ import annotations

from pathlib import Path

from monday_briefing.models import Briefing, NoveltyStatus, ScoredSignal


def render_markdown(briefing: Briefing) -> str:
    """Render a Briefing into a structured executive Markdown document."""
    lines: list[str] = [
        f"# Monday Engineering Briefing ({briefing.period_end:%Y-%m-%d})",
        "",
        (
            f"**Coverage Window:** {briefing.period_start:%Y-%m-%d %H:%M UTC} "
            f"to {briefing.period_end:%Y-%m-%d %H:%M UTC}  "
        ),
        (
            f"**Ingested:** {briefing.total_items_ingested} items | "
            f"**Suppressed by Memory:** {briefing.total_items_suppressed_by_memory} items"
        ),
        "",
        "## Executive Summary",
        "",
        briefing.executive_summary.strip(),
        "",
    ]

    for section in briefing.sections:
        lines.append(f"## {section.title}")
        lines.append("")
        if section.summary:
            lines.append(section.summary.strip())
            lines.append("")
        if not section.signals:
            continue

        for sig in section.signals:
            lines.extend(_render_signal(sig))

    return "\n".join(lines).rstrip() + "\n"


def _render_signal(sig: ScoredSignal) -> list[str]:
    badge = "[UPDATE] " if sig.novelty_status is NoveltyStatus.MATERIAL_UPDATE else ""
    primary_url = sig.primary_item.canonical_url or sig.primary_item.url
    out: list[str] = [
        f"### {badge}{sig.primary_item.title}",
        "",
        (
            f"- **Score:** {sig.overall_score:.2f} "
            f"(Credibility {sig.credibility_score:.2f} | "
            f"Tech {sig.technical_significance:.2f} | "
            f"Production {sig.production_impact:.2f})"
        ),
        f"- **Primary Source:** [{sig.primary_item.source_name}]({primary_url}) (Tier {int(sig.primary_item.source_tier)})",
    ]
    if sig.novelty_status is NoveltyStatus.MATERIAL_UPDATE and sig.prior_reference:
        out.append(f"- **Prior Reference:** {sig.prior_reference}")

    out.append(f"- **Takeaway:** {sig.executive_takeaway}")

    if sig.key_evidence:
        out.append("- **Key Evidence:**")
        for bullet in sig.key_evidence:
            out.append(f"  - {bullet}")

    if sig.action_items:
        out.append("- **Action Items:**")
        for action in sig.action_items:
            out.append(f"  - [ ] {action}")

    if sig.supporting_items:
        links = ", ".join(
            f"[{item.source_name}]({item.canonical_url or item.url})"
            for item in sig.supporting_items
        )
        out.append(f"- **Supporting Sources:** {links}")

    out.append("")
    return out


class MarkdownFileNotifier:
    """Writes a rendered Markdown briefing to a local file path."""

    def __init__(self, output_path: str | Path) -> None:
        self.output_path = Path(output_path)

    async def send(self, briefing: Briefing) -> None:
        """Render `briefing` as Markdown and write it to `output_path`."""
        target = self.output_path
        if target.suffix.lower() != ".md":
            target = target / f"briefing-{briefing.period_end:%Y-%m-%d}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(render_markdown(briefing), encoding="utf-8")
