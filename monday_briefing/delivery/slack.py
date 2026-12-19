"""Slack Incoming Webhook Block Kit notifier."""

from __future__ import annotations

from typing import Any

import httpx

from monday_briefing.models import Briefing, NoveltyStatus


def build_slack_payload(briefing: Briefing) -> dict[str, Any]:
    """Format a Briefing into a concise Slack Block Kit message payload."""
    blocks: list[dict[str, Any]] = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": f"Monday Engineering Briefing ({briefing.period_end:%Y-%m-%d})",
            },
        },
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": (
                        f"*Ingested:* {briefing.total_items_ingested} | "
                        f"*Suppressed by Memory:* {briefing.total_items_suppressed_by_memory}"
                    ),
                }
            ],
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"*Executive Summary*\n{briefing.executive_summary[:2800]}",
            },
        },
    ]

    for section in briefing.sections:
        if not section.signals:
            continue
        blocks.append({"type": "divider"})
        lines: list[str] = [f"*{section.title}*"]
        for sig in section.signals:
            badge = "*[UPDATE]* " if sig.novelty_status is NoveltyStatus.MATERIAL_UPDATE else ""
            url = sig.primary_item.canonical_url or sig.primary_item.url
            lines.append(
                f"• {badge}<{url}|{sig.primary_item.title}> (`{sig.overall_score:.2f}`)\n"
                f"  _{sig.executive_takeaway}_"
            )
            if sig.novelty_status is NoveltyStatus.MATERIAL_UPDATE and sig.prior_reference:
                lines.append(f"  *Prior:* {sig.prior_reference}")
            if sig.action_items:
                lines.append(f"  *Action:* {sig.action_items[0]}")
        blocks.append(
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": "\n".join(lines)[:2900]},
            }
        )

    return {"blocks": blocks[:50]}


class SlackWebhookNotifier:
    """Delivers a formatted Block Kit briefing to a Slack Incoming Webhook."""

    def __init__(
        self,
        webhook_url: str,
        *,
        timeout_seconds: float = 15.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not webhook_url:
            raise ValueError("webhook_url must not be empty")
        self.webhook_url = webhook_url
        self.timeout_seconds = timeout_seconds
        self._external_client = client

    async def send(self, briefing: Briefing) -> None:
        """POST the Block Kit briefing payload to the configured Slack webhook."""
        payload = build_slack_payload(briefing)
        if self._external_client is not None:
            response = await self._external_client.post(
                self.webhook_url, json=payload, timeout=self.timeout_seconds
            )
        else:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.post(self.webhook_url, json=payload)
        response.raise_for_status()
