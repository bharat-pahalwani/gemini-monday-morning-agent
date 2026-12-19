"""Pluggable subsystem Protocol interfaces for the Monday Briefing SDK."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from monday_briefing.models import Briefing, NoveltyStatus, RawItem, ScoredSignal


@runtime_checkable
class Collector(Protocol):
    """Fetches raw intelligence items from an external or local source."""

    async def fetch(self, since_hours: int) -> list[RawItem]:
        """Collect items published within the last `since_hours` hours."""
        ...


@runtime_checkable
class Embedder(Protocol):
    """Generates dense vector embeddings for semantic clustering and memory lookup."""

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one embedding vector per input text in order."""
        ...


@runtime_checkable
class LLMProvider(Protocol):
    """Abstraction over structured and free-form LLM completions."""

    async def complete_json(
        self,
        system: str,
        prompt: str,
        schema: dict[str, Any],
    ) -> dict[str, Any]:
        """Generate a JSON object conforming to `schema`."""
        ...

    async def complete_text(self, system: str, prompt: str) -> str:
        """Generate a plain-text or markdown completion."""
        ...


@runtime_checkable
class MemoryStore(Protocol):
    """Tracks previously seen items and published signals to enforce novelty."""

    async def check_novelty(
        self,
        item: RawItem,
        embedding: list[float] | None = None,
        similarity_threshold: float = 0.85,
    ) -> tuple[NoveltyStatus, str | None]:
        """Evaluate whether `item` is new, a repeat, or a material update."""
        ...

    async def record_published(
        self,
        signal: ScoredSignal,
        embedding: list[float] | None = None,
    ) -> None:
        """Persist a published signal for future deduplication and update tracking."""
        ...

    async def record_seen_raw(
        self,
        item: RawItem,
        embedding: list[float] | None = None,
    ) -> None:
        """Persist a raw item that was ingested and evaluated."""
        ...


@runtime_checkable
class Notifier(Protocol):
    """Delivers a completed Briefing to a downstream channel or sink."""

    async def send(self, briefing: Briefing) -> None:
        """Deliver `briefing` to the configured destination."""
        ...
