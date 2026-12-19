"""Command-line interface for the Monday Briefing SDK."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from collections.abc import Sequence

from monday_briefing.agent import MondayBriefingAgent
from monday_briefing.collectors import (
    GitHubReleasesCollector,
    NVDCVECollector,
    RSSCollector,
)
from monday_briefing.config import BriefingConfig, load_config
from monday_briefing.delivery import (
    JSONNotifier,
    MarkdownFileNotifier,
    SlackWebhookNotifier,
)
from monday_briefing.interfaces import Collector, Embedder, LLMProvider, Notifier
from monday_briefing.llm import OpenAICompatibleLLMProvider
from monday_briefing.memory import (
    DeterministicLocalEmbedder,
    OpenAICompatibleEmbedder,
    SQLiteMemoryStore,
)


def _build_collectors(config: BriefingConfig) -> list[Collector]:
    collectors: list[Collector] = []
    feeds = [
        (feed.name, feed.url, feed.tier, feed.domain)
        for feed in config.collectors.rss
    ]
    for person in config.collectors.people:
        if person.feed_url:
            feeds.append((person.name, person.feed_url, person.tier, person.domain))
    if feeds:
        collectors.append(RSSCollector(feeds))

    repos = list(config.collectors.github.repos)
    for person in config.collectors.people:
        repos.extend(person.github_repos)
    if repos:
        collectors.append(
            GitHubReleasesCollector(
                list(dict.fromkeys(repos)),
                domain_hint=config.collectors.github.domain,
                token=config.collectors.github.token,
                include_advisories=config.collectors.github.include_advisories,
            )
        )
    if config.collectors.nvd.enabled:
        collectors.append(
            NVDCVECollector(
                min_cvss_score=config.collectors.nvd.min_cvss_score,
                api_key=config.collectors.nvd.api_key,
            )
        )
    return collectors


def _build_embedder(config: BriefingConfig) -> Embedder:
    if config.embedder.provider == "openai" and config.embedder.api_key:
        return OpenAICompatibleEmbedder(
            api_key=config.embedder.api_key,
            model=config.embedder.model,
            base_url=config.embedder.base_url,
        )
    return DeterministicLocalEmbedder(dimensions=config.embedder.dimensions)


def _build_notifiers(config: BriefingConfig) -> list[Notifier]:
    notifiers: list[Notifier] = []
    if config.delivery.markdown_path:
        notifiers.append(MarkdownFileNotifier(config.delivery.markdown_path))
    if config.delivery.json_path:
        notifiers.append(JSONNotifier(config.delivery.json_path))
    if config.delivery.slack_webhook_url:
        notifiers.append(SlackWebhookNotifier(config.delivery.slack_webhook_url))
    return notifiers


async def run_command(
    *,
    config_path: str | None = None,
    lookback_hours: int | None = None,
    dry_run: bool = False,
    llm_override: LLMProvider | None = None,
    collectors_override: Sequence[Collector] | None = None,
    notifiers_override: Sequence[Notifier] | None = None,
) -> int:
    """Execute the `run` subcommand."""
    config = load_config(config_path)
    if llm_override is None and not config.llm.api_key:
        raise ValueError(
            "Missing LLM API key: set OPENAI_API_KEY or configure llm.api_key in config.yaml."
        )
    hours = lookback_hours if lookback_hours is not None else config.lookback_hours
    embedder = _build_embedder(config)
    llm = llm_override or OpenAICompatibleLLMProvider(config.llm)
    collectors = (
        list(collectors_override)
        if collectors_override is not None
        else _build_collectors(config)
    )
    notifiers = (
        list(notifiers_override)
        if notifiers_override is not None
        else _build_notifiers(config)
    )

    with SQLiteMemoryStore(
        config.memory_db_path,
        llm=llm,
        embedder=embedder,
        lookback_weeks=config.memory_lookback_weeks,
    ) as memory:
        agent = MondayBriefingAgent(
            collectors=collectors,
            embedder=embedder,
            llm=llm,
            memory=memory,
            notifiers=notifiers,
            config=config,
        )
        briefing = await agent.run(lookback_hours=hours, dry_run=dry_run)

    signal_count = sum(len(sec.signals) for sec in briefing.sections)
    mode = "DRY-RUN" if dry_run else "PUBLISHED"
    print(
        f"[{mode}] Briefing {briefing.id}: "
        f"{signal_count} signals, "
        f"{briefing.total_items_ingested} ingested, "
        f"{briefing.total_items_suppressed_by_memory} suppressed by memory."
    )
    return 0


def memory_list_command(*, db_path: str, limit: int = 50) -> int:
    """List recently published signals stored in memory."""
    with SQLiteMemoryStore(db_path) as memory:
        rows = memory.list_published(limit=limit)

    if not rows:
        print("No published signals in memory.")
        return 0

    for row in rows:
        print(
            f"{row['published_at']} | {row['domain']} | "
            f"{row['title']} ({row['canonical_url']})"
        )
    return 0


def memory_prune_command(*, db_path: str, weeks: int) -> int:
    """Prune memory entries older than `weeks` weeks."""
    with SQLiteMemoryStore(db_path) as memory:
        removed = memory.prune_older_than(weeks=weeks)
    print(f"Pruned {removed} memory record(s) older than {weeks} week(s).")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="monday-briefing",
        description="Intelligent, evidence-backed Monday morning engineering briefing agent.",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity (default: INFO).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="Run the briefing pipeline.")
    run_parser.add_argument(
        "--config",
        type=str,
        default=None,
        help="Path to YAML configuration file.",
    )
    run_parser.add_argument(
        "--lookback-hours",
        type=int,
        default=None,
        help="Override lookback window in hours (default from config or 168).",
    )
    run_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run pipeline and deliver outputs without writing to memory.",
    )

    memory_parser = subparsers.add_parser(
        "memory", help="Inspect or prune persistent anti-repetition memory."
    )
    memory_sub = memory_parser.add_subparsers(dest="memory_command", required=True)

    list_parser = memory_sub.add_parser("list", help="List published signals in memory.")
    list_parser.add_argument(
        "--db",
        type=str,
        default="data/monday_briefing_memory.db",
        help="Path to SQLite memory database.",
    )
    list_parser.add_argument("--limit", type=int, default=50)

    prune_parser = memory_sub.add_parser("prune", help="Prune old memory entries.")
    prune_parser.add_argument(
        "--weeks",
        type=int,
        default=12,
        help="Remove records older than this many weeks.",
    )
    prune_parser.add_argument(
        "--db",
        type=str,
        default="data/monday_briefing_memory.db",
        help="Path to SQLite memory database.",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if args.command == "run":
        return asyncio.run(
            run_command(
                config_path=args.config,
                lookback_hours=args.lookback_hours,
                dry_run=args.dry_run,
            )
        )

    if args.command == "memory":
        if args.memory_command == "list":
            return memory_list_command(db_path=args.db, limit=args.limit)
        if args.memory_command == "prune":
            return memory_prune_command(db_path=args.db, weeks=args.weeks)

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
