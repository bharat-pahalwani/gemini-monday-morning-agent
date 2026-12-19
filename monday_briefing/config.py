"""Configuration models, YAML loader, and environment variable expansion."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from monday_briefing.models import Domain, SourceTier

_ENV_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-(.*?))?\}")


def expand_env_vars(value: Any) -> Any:
    """Recursively expand `${VAR}` or `${VAR:-default}` in YAML config values."""
    if isinstance(value, str):
        return _ENV_VAR_RE.sub(
            lambda m: os.getenv(m.group(1), m.group(2) if m.group(2) is not None else ""),
            value,
        )
    if isinstance(value, list):
        return [expand_env_vars(item) for item in value]
    if isinstance(value, dict):
        return {k: expand_env_vars(v) for k, v in value.items()}
    return value


class ScoringWeights(BaseModel):
    """Weights used to compute a signal's overall score."""

    credibility: float = Field(0.30, ge=0.0, le=1.0)
    technical_significance: float = Field(0.35, ge=0.0, le=1.0)
    production_impact: float = Field(0.35, ge=0.0, le=1.0)


class LLMConfig(BaseModel):
    """Configuration for an OpenAI-compatible LLM provider."""

    model: str = "gpt-4o-mini"
    base_url: str = "https://api.openai.com/v1"
    api_key: str = Field(default_factory=lambda: os.getenv("OPENAI_API_KEY", ""))
    temperature: float = Field(0.1, ge=0.0, le=2.0)
    timeout_seconds: float = Field(60.0, gt=0.0)


class EmbedderConfig(BaseModel):
    """Configuration for the embedding backend (`openai` or `local`)."""

    provider: str = "local"
    model: str = "text-embedding-3-small"
    base_url: str = "https://api.openai.com/v1"
    api_key: str = Field(default_factory=lambda: os.getenv("OPENAI_API_KEY", ""))
    dimensions: int = Field(256, ge=16)


class RSSFeedConfig(BaseModel):
    """Single RSS/Atom feed definition."""

    name: str
    url: str
    tier: SourceTier = SourceTier.VERIFIED_ENG
    domain: Domain | None = None


class FollowedPersonConfig(BaseModel):
    """Individual engineer, researcher, or practitioner whose posts/repos to follow."""

    name: str
    feed_url: str | None = None
    tier: SourceTier = SourceTier.VERIFIED_ENG
    domain: Domain | None = None
    github_repos: list[str] = Field(default_factory=list)


class GitHubCollectorConfig(BaseModel):
    """Configuration for GitHubReleasesCollector."""

    repos: list[str] = Field(default_factory=list)
    include_advisories: bool = True
    token: str | None = Field(default_factory=lambda: os.getenv("GITHUB_TOKEN"))
    domain: Domain | None = Domain.SOFTWARE_ENGINEERING


class NVDCollectorConfig(BaseModel):
    """Configuration for NVDCVECollector."""

    enabled: bool = True
    min_cvss_score: float = Field(7.5, ge=0.0, le=10.0)
    api_key: str | None = Field(default_factory=lambda: os.getenv("NVD_API_KEY"))


class CollectorsConfig(BaseModel):
    """Collection of all configured source collectors."""

    rss: list[RSSFeedConfig] = Field(default_factory=list)
    people: list[FollowedPersonConfig] = Field(default_factory=list)
    github: GitHubCollectorConfig = Field(default_factory=GitHubCollectorConfig)
    nvd: NVDCollectorConfig = Field(default_factory=NVDCollectorConfig)


class DeliveryConfig(BaseModel):
    """Output targets for delivered briefings."""

    markdown_path: str | None = "briefings"
    json_path: str | None = None
    slack_webhook_url: str | None = Field(
        default_factory=lambda: os.getenv("SLACK_WEBHOOK_URL") or None
    )


class BriefingConfig(BaseModel):
    """Runtime configuration for a Monday Briefing agent run."""

    lookback_hours: int = Field(168, ge=1)
    max_signals_per_section: int = Field(4, ge=1)
    min_overall_score: float = Field(0.72, ge=0.0, le=1.0)
    novelty_similarity_threshold: float = Field(0.84, ge=0.0, le=1.0)
    cluster_similarity_threshold: float = Field(0.86, ge=0.0, le=1.0)
    memory_db_path: str = "data/monday_briefing_memory.db"
    memory_lookback_weeks: int = Field(8, ge=1)
    domains: list[Domain] = Field(default_factory=lambda: list(Domain))
    weights: ScoringWeights = Field(default_factory=ScoringWeights)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    embedder: EmbedderConfig = Field(default_factory=EmbedderConfig)
    collectors: CollectorsConfig = Field(default_factory=CollectorsConfig)
    delivery: DeliveryConfig = Field(default_factory=DeliveryConfig)


def load_config(path: str | Path | None = None) -> BriefingConfig:
    """Load BriefingConfig from a YAML file (with env expansion) or return defaults."""
    if path is None:
        return BriefingConfig()
    raw_text = Path(path).read_text(encoding="utf-8")
    raw_data = yaml.safe_load(raw_text) or {}
    expanded = expand_env_vars(raw_data)
    return BriefingConfig.model_validate(expanded)
