"""Unit tests for YAML config loading and CLI commands (run --dry-run, memory list/prune)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from monday_briefing.cli import (
    _build_collectors,
    main,
    memory_list_command,
    memory_prune_command,
    run_command,
)
from monday_briefing.collectors import GitHubReleasesCollector, RSSCollector
from monday_briefing.config import load_config
from monday_briefing.memory import SQLiteMemoryStore
from monday_briefing.models import (
    Domain,
    NoveltyStatus,
    RawItem,
    ScoredSignal,
    SourceTier,
)


class _FakeLLM:
    async def complete_json(
        self, system: str, prompt: str, schema: dict[str, Any]
    ) -> dict[str, Any]:
        return {
            "domain": Domain.SOFTWARE_ENGINEERING.value,
            "credibility_score": 0.90,
            "technical_significance": 0.88,
            "production_impact": 0.86,
            "key_evidence": ["Official release notes confirm fix."],
            "action_items": ["Upgrade dependency to v2.0.1."],
            "executive_takeaway": "Dependency v2.0.1 resolves connection pool leak.",
        }

    async def complete_text(self, system: str, prompt: str) -> str:
        return "Grounded CLI test summary."


class _FakeCollector:
    def __init__(self, item: RawItem) -> None:
        self._item = item

    async def fetch(self, since_hours: int) -> list[RawItem]:
        return [self._item]


def test_load_example_config_with_env_expansion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-123")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp-test-456")
    monkeypatch.setenv("NVD_API_KEY", "nvd-test-789")
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.com/services/A/B/C")

    cfg = load_config("config.example.yaml")
    assert cfg.lookback_hours == 168
    assert cfg.llm.api_key == "sk-test-123"
    assert cfg.collectors.github.token == "ghp-test-456"
    assert cfg.collectors.nvd.api_key == "nvd-test-789"
    assert cfg.delivery.slack_webhook_url == "https://hooks.slack.com/services/A/B/C"
    assert len(cfg.collectors.rss) == 3
    assert len(cfg.collectors.people) == 3
    assert cfg.collectors.people[0].name == "Simon Willison"

    collectors = _build_collectors(cfg)
    rss_collector = next(c for c in collectors if isinstance(c, RSSCollector))
    gh_collector = next(c for c in collectors if isinstance(c, GitHubReleasesCollector))
    assert len(rss_collector.feeds) == 6  # 3 rss + 3 followed people
    assert "pydantic/pydantic" in gh_collector.repos


async def test_cli_run_requires_llm_api_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    cfg_path = tmp_path / "empty_key.yaml"
    cfg_path.write_text("lookback_hours: 24\n", encoding="utf-8")

    with pytest.raises(ValueError, match="Missing LLM API key"):
        await run_command(config_path=str(cfg_path))


async def test_cli_run_dry_run_does_not_write_memory(tmp_path: Path) -> None:
    db_path = tmp_path / "memory.db"
    md_path = tmp_path / "briefing.md"
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(
        f"""
memory_db_path: {db_path.as_posix()}
delivery:
  markdown_path: {md_path.as_posix()}
  slack_webhook_url: ""
collectors:
  nvd:
    enabled: false
""",
        encoding="utf-8",
    )

    item = RawItem(
        id="rel-201",
        title="PoolLib v2.0.1 Released",
        url="https://github.com/org/poollib/releases/tag/v2.0.1",
        content="Fixes connection pool leak under high concurrency.",
        source_name="GitHub:org/poollib",
        source_tier=SourceTier.PRIMARY,
        domain_hint=Domain.SOFTWARE_ENGINEERING,
        published_at=datetime.now(timezone.utc) - timedelta(hours=3),
    )

    rc = await run_command(
        config_path=str(cfg_path),
        lookback_hours=168,
        dry_run=True,
        llm_override=_FakeLLM(),
        collectors_override=[_FakeCollector(item)],
    )
    assert rc == 0
    assert md_path.exists()

    # Memory must remain empty after --dry-run
    with SQLiteMemoryStore(db_path) as store:
        assert store.list_published() == []
        status, _ = await store.check_novelty(item)
        assert status is NoveltyStatus.NEW


async def test_cli_memory_list_and_prune(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = tmp_path / "memory.db"
    now = datetime.now(timezone.utc)
    old_item = RawItem(
        id="old-1",
        title="Old CVE from 20 weeks ago",
        url="https://nvd.nist.gov/vuln/detail/CVE-2026-0001",
        content="Old advisory.",
        source_name="NIST NVD",
        source_tier=SourceTier.PRIMARY,
        published_at=now - timedelta(weeks=20),
    )
    recent_item = RawItem(
        id="new-1",
        title="Recent Release from 1 week ago",
        url="https://github.com/org/repo/releases/tag/v1.0",
        content="Recent release.",
        source_name="GitHub",
        source_tier=SourceTier.PRIMARY,
        published_at=now - timedelta(weeks=1),
    )

    with SQLiteMemoryStore(db_path) as store:
        for item, dom in (
            (old_item, Domain.CYBERSECURITY),
            (recent_item, Domain.SOFTWARE_ENGINEERING),
        ):
            sig = ScoredSignal(
                cluster_id=f"c-{item.id}",
                primary_item=item,
                domain=dom,
                credibility_score=0.9,
                technical_significance=0.85,
                production_impact=0.85,
                overall_score=0.87,
                novelty_status=NoveltyStatus.NEW,
                key_evidence=["Evidence"],
                action_items=["Action"],
                executive_takeaway="Takeaway",
            )
            await store.record_published(sig, embedding=[1.0, 0.0])

    assert memory_list_command(db_path=str(db_path)) == 0
    listed_out = capsys.readouterr().out
    assert "Old CVE from 20 weeks ago" in listed_out
    assert "Recent Release from 1 week ago" in listed_out

    assert memory_prune_command(db_path=str(db_path), weeks=12) == 0
    prune_out = capsys.readouterr().out
    assert "Pruned 2 memory record(s)" in prune_out  # 1 published_signal + 1 seen_item

    assert main(["memory", "list", "--db", str(db_path)]) == 0
    listed_after = capsys.readouterr().out
    assert "Old CVE from 20 weeks ago" not in listed_after
    assert "Recent Release from 1 week ago" in listed_after
