"""Unit tests for Markdown, Slack, and JSON delivery notifiers."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from monday_briefing.delivery import (
    JSONNotifier,
    MarkdownFileNotifier,
    SlackWebhookNotifier,
)
from monday_briefing.interfaces import Notifier
from monday_briefing.models import (
    Briefing,
    BriefingSection,
    Domain,
    NoveltyStatus,
    RawItem,
    ScoredSignal,
    SourceTier,
)


def _sample_briefing() -> Briefing:
    end = datetime(2026, 12, 19, 6, 0, tzinfo=timezone.utc)
    start = end - timedelta(days=7)

    primary = RawItem(
        id="cve-1",
        title="CVE-2026-4401 EdgeProxy Active Exploitation",
        url="https://cisa.gov/kev/cve-2026-4401",
        canonical_url="https://cisa.gov/kev/cve-2026-4401",
        content="Active exploitation confirmed.",
        source_name="CISA KEV",
        source_tier=SourceTier.PRIMARY,
        domain_hint=Domain.CYBERSECURITY,
        published_at=end - timedelta(hours=12),
    )
    supporting = RawItem(
        id="blog-1",
        title="EdgeProxy Patch Analysis",
        url="https://eng.example.com/edgeproxy-patch",
        canonical_url="https://eng.example.com/edgeproxy-patch",
        content="Detailed analysis.",
        source_name="EngBlog",
        source_tier=SourceTier.VERIFIED_ENG,
        published_at=end - timedelta(hours=8),
    )
    sig = ScoredSignal(
        cluster_id="cluster-cve-1",
        primary_item=primary,
        supporting_items=[supporting],
        domain=Domain.CYBERSECURITY,
        credibility_score=0.98,
        technical_significance=0.91,
        production_impact=0.96,
        overall_score=0.95,
        novelty_status=NoveltyStatus.MATERIAL_UPDATE,
        prior_reference="Active exploitation confirmed since last week's advisory.",
        key_evidence=["CISA added CVE-2026-4401 to KEV."],
        action_items=["Upgrade EdgeProxy to 4.2.2 immediately."],
        executive_takeaway="Immediate EdgeProxy upgrade required due to active exploits.",
    )
    return Briefing(
        period_start=start,
        period_end=end,
        executive_summary="[UPDATE] CVE-2026-4401 now actively exploited.",
        sections=[
            BriefingSection(
                domain=Domain.CYBERSECURITY,
                title="Cybersecurity",
                summary="[UPDATE] Immediate EdgeProxy upgrade required.",
                signals=[sig],
            )
        ],
        total_items_ingested=25,
        total_items_suppressed_by_memory=6,
    )


def test_notifiers_conform_to_protocol(tmp_path: Path) -> None:
    assert isinstance(MarkdownFileNotifier(tmp_path / "out.md"), Notifier)
    assert isinstance(JSONNotifier(tmp_path / "out.json"), Notifier)
    assert isinstance(SlackWebhookNotifier("https://hooks.slack.com/services/T/B/X"), Notifier)


async def test_markdown_notifier_renders_sections_badges_and_stats(tmp_path: Path) -> None:
    briefing = _sample_briefing()
    out_file = tmp_path / "reports" / "monday.md"
    notifier = MarkdownFileNotifier(out_file)
    await notifier.send(briefing)

    text = out_file.read_text(encoding="utf-8")
    assert "## Executive Summary" in text
    assert "## Cybersecurity" in text
    assert "[UPDATE] CVE-2026-4401 EdgeProxy Active Exploitation" in text
    assert "Active exploitation confirmed since last week's advisory." in text
    assert "CISA added CVE-2026-4401 to KEV." in text
    assert "Upgrade EdgeProxy to 4.2.2 immediately." in text
    assert "Suppressed by Memory:** 6 items" in text
    assert "[EngBlog](https://eng.example.com/edgeproxy-patch)" in text


async def test_slack_webhook_notifier_posts_block_kit_payload() -> None:
    captured: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, text="ok")

    briefing = _sample_briefing()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        notifier = SlackWebhookNotifier(
            "https://hooks.slack.com/services/T00/B00/XXX",
            client=client,
        )
        await notifier.send(briefing)

    assert len(captured) == 1
    blocks = captured[0]["blocks"]
    assert isinstance(blocks, list)
    serialized = json.dumps(blocks)
    assert "Monday Engineering Briefing (2026-12-19)" in serialized
    assert "*[UPDATE]*" in serialized
    assert "https://cisa.gov/kev/cve-2026-4401" in serialized


async def test_json_notifier_writes_valid_briefing_json(tmp_path: Path) -> None:
    briefing = _sample_briefing()
    out_dir = tmp_path / "json_out"
    notifier = JSONNotifier(out_dir)
    await notifier.send(briefing)

    expected_file = out_dir / "briefing-2026-12-19.json"
    assert expected_file.exists()
    restored = Briefing.model_validate_json(expected_file.read_text(encoding="utf-8"))
    assert restored == briefing
