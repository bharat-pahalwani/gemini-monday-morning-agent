"""JSON export delivery notifier for downstream pipelines."""

from __future__ import annotations

from pathlib import Path

from monday_briefing.models import Briefing


class JSONNotifier:
    """Writes the full Briefing Pydantic payload as formatted JSON."""

    def __init__(self, output_path: str | Path) -> None:
        self.output_path = Path(output_path)

    async def send(self, briefing: Briefing) -> None:
        """Serialize `briefing` to JSON and write it to `output_path`."""
        target = self.output_path
        if target.suffix.lower() != ".json":
            target = target / f"briefing-{briefing.period_end:%Y-%m-%d}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(briefing.model_dump_json(indent=2), encoding="utf-8")
