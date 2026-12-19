"""Core Pydantic domain models for the Monday Briefing SDK."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum, IntEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator


class Domain(str, Enum):
    """Primary technical domains covered by the Monday Briefing."""

    ARTIFICIAL_INTELLIGENCE = "artificial_intelligence"
    SOFTWARE_ENGINEERING = "software_engineering"
    CYBERSECURITY = "cybersecurity"
    TECHNOLOGY_INFRASTRUCTURE = "technology_infrastructure"


class SourceTier(IntEnum):
    """Evidence hierarchy tier for ingested sources (lower number = higher authority)."""

    PRIMARY = 1  # CVEs, RFCs, official release notes, papers, postmortems
    VERIFIED_ENG = 2  # Engineering blogs and technical deep-dives
    COMMUNITY = 3  # Commentary, newsletters, and aggregators


class NoveltyStatus(str, Enum):
    """Novelty classification relative to prior briefings and seen items."""

    NEW = "new"
    REPEAT = "repeat"
    MATERIAL_UPDATE = "material_update"


class RawItem(BaseModel):
    """A single raw intelligence item ingested from a collector."""

    id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    url: str = Field(..., min_length=1)
    canonical_url: str | None = None
    content: str = ""
    source_name: str = Field(..., min_length=1)
    source_tier: SourceTier
    domain_hint: Domain | None = None
    published_at: datetime
    metadata: dict[str, Any] = Field(default_factory=dict)


class ScoredSignal(BaseModel):
    """A clustered, scored, and evidence-grounded signal ready for briefing synthesis."""

    cluster_id: str = Field(..., min_length=1)
    primary_item: RawItem
    supporting_items: list[RawItem] = Field(default_factory=list)
    domain: Domain
    credibility_score: float = Field(..., ge=0.0, le=1.0)
    technical_significance: float = Field(..., ge=0.0, le=1.0)
    production_impact: float = Field(..., ge=0.0, le=1.0)
    overall_score: float = Field(..., ge=0.0, le=1.0)
    novelty_status: NoveltyStatus
    prior_reference: str | None = None
    key_evidence: list[str] = Field(default_factory=list)
    action_items: list[str] = Field(default_factory=list)
    executive_takeaway: str = Field(..., min_length=1)


class BriefingSection(BaseModel):
    """A domain-scoped section within a Monday Briefing."""

    domain: Domain
    title: str = Field(..., min_length=1)
    summary: str = ""
    signals: list[ScoredSignal] = Field(default_factory=list)


class Briefing(BaseModel):
    """The complete Monday morning research briefing artifact."""

    id: str = Field(default_factory=lambda: str(uuid4()))
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    period_start: datetime
    period_end: datetime
    executive_summary: str = Field(..., min_length=1)
    sections: list[BriefingSection] = Field(default_factory=list)
    total_items_ingested: int = Field(0, ge=0)
    total_items_suppressed_by_memory: int = Field(0, ge=0)

    @model_validator(mode="after")
    def validate_period_bounds(self) -> Briefing:
        """Ensure the briefing coverage window is chronologically valid."""
        if self.period_end < self.period_start:
            raise ValueError("period_end must be greater than or equal to period_start")
        return self
