"""Cloud Run ADK agent wired to the monday_briefing research SDK."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

_LIB_DIR = str(Path(__file__).resolve().parent / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)

from google import genai
from google.adk.agents import Agent
from google.genai import types

from monday_briefing.agent import MondayBriefingAgent
from monday_briefing.collectors import (
    GitHubReleasesCollector,
    NVDCVECollector,
    RSSCollector,
)
from monday_briefing.config import BriefingConfig, load_config
from monday_briefing.delivery import render_markdown
from monday_briefing.memory import DeterministicLocalEmbedder, SQLiteMemoryStore
from monday_briefing.models import Domain, SourceTier

DEFAULT_MODEL = "gemini-3.5-flash-lite"


class GeminiLLMProvider:
    """LLMProvider backed by the Google GenAI SDK (uses GOOGLE_API_KEY)."""

    def __init__(self, *, model: str, api_key: str | None = None) -> None:
        self.model = model
        self.client = genai.Client(api_key=api_key or os.getenv("GOOGLE_API_KEY"))

    async def complete_json(
        self,
        system: str,
        prompt: str,
        schema: dict[str, Any],
    ) -> dict[str, Any]:
        schema_prompt = (
            f"{prompt}\n\nRespond strictly with valid JSON matching this schema:\n"
            f"{json.dumps(schema)}"
        )
        config = types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            temperature=0.1,
        )
        response = await asyncio.to_thread(
            self.client.models.generate_content,
            model=self.model,
            contents=schema_prompt,
            config=config,
        )
        text = (response.text or "{}").strip()
        if text.startswith("```"):
            lines = text.splitlines()[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            text = "\n".join(lines).strip()
        return dict(json.loads(text))

    async def complete_text(self, system: str, prompt: str) -> str:
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=0.2,
        )
        response = await asyncio.to_thread(
            self.client.models.generate_content,
            model=self.model,
            contents=prompt,
            config=config,
        )
        return (response.text or "").strip()


def _default_collectors(config: BriefingConfig):
    feeds = [
        (feed.name, feed.url, feed.tier, feed.domain)
        for feed in config.collectors.rss
    ]
    for person in config.collectors.people:
        if person.feed_url:
            feeds.append((person.name, person.feed_url, person.tier, person.domain))

    if not feeds:
        feeds = [
            (
                "Cloudflare Engineering Blog",
                "https://blog.cloudflare.com/rss/",
                SourceTier.VERIFIED_ENG,
                Domain.TECHNOLOGY_INFRASTRUCTURE,
            ),
            (
                "Kubernetes Blog",
                "https://kubernetes.io/feed.xml",
                SourceTier.PRIMARY,
                Domain.TECHNOLOGY_INFRASTRUCTURE,
            ),
            (
                "Simon Willison",
                "https://simonwillison.net/atom/everything/",
                SourceTier.VERIFIED_ENG,
                Domain.ARTIFICIAL_INTELLIGENCE,
            ),
            (
                "Julia Evans",
                "https://jvns.ca/atom.xml",
                SourceTier.VERIFIED_ENG,
                Domain.SOFTWARE_ENGINEERING,
            ),
        ]

    repos = list(config.collectors.github.repos) or [
        "pydantic/pydantic",
        "kubernetes/kubernetes",
    ]
    for person in config.collectors.people:
        repos.extend(person.github_repos)

    return [
        RSSCollector(feeds),
        GitHubReleasesCollector(
            list(dict.fromkeys(repos)),
            domain_hint=config.collectors.github.domain,
            token=config.collectors.github.token,
            include_advisories=config.collectors.github.include_advisories,
        ),
        NVDCVECollector(
            min_cvss_score=config.collectors.nvd.min_cvss_score,
            api_key=config.collectors.nvd.api_key,
        ),
    ]


async def generate_monday_briefing(
    lookback_hours: int = 168,
    dry_run: bool = False,
) -> str:
    """Run the Monday Briefing research pipeline and return the Markdown briefing.

    Args:
        lookback_hours: How many hours back to fetch releases, CVEs, and engineering posts.
        dry_run: If True, do not persist results to the anti-repetition memory database.

    Returns:
        A formatted Markdown engineering research briefing.
    """
    local_cfg = Path(__file__).parent / "config.yaml"
    config = load_config(local_cfg) if local_cfg.exists() else BriefingConfig()
    db_path = os.getenv("MONDAY_BRIEFING_DB", "/tmp/monday_briefing_memory.db")
    model_name = os.getenv("AGENT_MODEL", DEFAULT_MODEL)

    llm = GeminiLLMProvider(model=model_name)
    embedder = DeterministicLocalEmbedder(dimensions=config.embedder.dimensions)
    collectors = _default_collectors(config)

    with SQLiteMemoryStore(
        db_path,
        llm=llm,
        embedder=embedder,
        lookback_weeks=config.memory_lookback_weeks,
    ) as memory:
        agent = MondayBriefingAgent(
            collectors=collectors,
            embedder=embedder,
            llm=llm,
            memory=memory,
            config=config,
        )
        briefing = await agent.run(lookback_hours=lookback_hours, dry_run=dry_run)

    return render_markdown(briefing)


def create_agent(model: str | None = None) -> Agent:
    """Create the ADK agent using the requested model or AGENT_MODEL env var."""
    selected_model = model or os.getenv("AGENT_MODEL", DEFAULT_MODEL)
    return Agent(
        name="my_agent",
        model=selected_model,
        description=(
            "Monday Briefing research assistant that collects, deduplicates, "
            "scores, and synthesizes high-signal engineering and security updates."
        ),
        instruction=(
            "You are the Monday Briefing intelligent research assistant for software "
            "engineers, tech leads, and production system owners. When the user asks "
            "for a briefing, weekly update, latest engineering/security news, or "
            "morning briefing, call the `generate_monday_briefing` tool and present "
            "its Markdown briefing clearly."
        ),
        tools=[generate_monday_briefing],
    )


root_agent = create_agent()
