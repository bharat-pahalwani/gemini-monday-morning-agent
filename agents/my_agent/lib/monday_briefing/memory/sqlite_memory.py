"""SQLite-backed persistent anti-repetition memory store."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import numpy as np

from monday_briefing.interfaces import Embedder, LLMProvider
from monday_briefing.models import NoveltyStatus, RawItem, ScoredSignal

_TRACKING_QUERY_PARAMS = frozenset({"fbclid", "gclid", "mc_cid", "mc_eid"})

_NOVELTY_SYSTEM_PROMPT = (
    "You are an editorial deduplication judge for a weekly engineering research "
    "briefing. Compare a candidate item against a previously published briefing "
    "signal. Classify as REPEAT if it covers the same story, rehash, or secondary "
    "commentary without new actionable facts. Classify as MATERIAL_UPDATE only if "
    "there is a concrete new development such as a security patch, active "
    "exploitation, GA release, benchmark retraction, or breaking change."
)

_NOVELTY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "classification": {
            "type": "string",
            "enum": ["REPEAT", "MATERIAL_UPDATE"],
        },
        "prior_reference": {
            "type": "string",
            "description": (
                "Concise explanation of what changed since the prior briefing "
                "(for MATERIAL_UPDATE) or which prior item it duplicates (for REPEAT)."
            ),
        },
    },
    "required": ["classification", "prior_reference"],
    "additionalProperties": False,
}


def normalize_url(url: str) -> str:
    """Normalize a URL by removing tracking parameters, fragments, and trailing slashes."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    path = parts.path.rstrip("/")

    filtered_query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_QUERY_PARAMS
    ]
    filtered_query.sort()
    query = urlencode(filtered_query)

    return urlunsplit((scheme, netloc, path, query, ""))


def compute_content_hash(item: RawItem) -> str:
    """Compute a deterministic SHA-256 hash of an item's normalized title and content."""
    payload = f"{item.title.strip()}\n{item.content.strip()}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    a = np.asarray(vec_a, dtype=np.float64)
    b = np.asarray(vec_b, dtype=np.float64)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom == 0.0:
        return 0.0
    return float(np.dot(a, b) / denom)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _item_embedding_text(item: RawItem) -> str:
    return f"{item.title.strip()}\n{item.content.strip()}".strip()


class SQLiteMemoryStore:
    """Persistent SQLite MemoryStore enforcing cross-week novelty."""

    def __init__(
        self,
        db_path: str | Path = ":memory:",
        *,
        llm: LLMProvider | None = None,
        embedder: Embedder | None = None,
        lookback_weeks: int = 8,
    ) -> None:
        if lookback_weeks < 1:
            raise ValueError("lookback_weeks must be >= 1")
        self.db_path = str(db_path)
        self.llm = llm
        self.embedder = embedder
        self.lookback_weeks = lookback_weeks

        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS seen_items (
                    canonical_url TEXT PRIMARY KEY,
                    content_hash TEXT NOT NULL,
                    first_seen_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS published_signals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    briefing_id TEXT NOT NULL,
                    canonical_url TEXT NOT NULL,
                    title TEXT NOT NULL,
                    domain TEXT NOT NULL,
                    takeaway TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    embedding_json TEXT NOT NULL,
                    published_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_published_signals_published_at
                    ON published_signals (published_at);
                """
            )

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        self._conn.close()

    def __enter__(self) -> SQLiteMemoryStore:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    async def check_novelty(
        self,
        item: RawItem,
        embedding: list[float] | None = None,
        similarity_threshold: float = 0.84,
        *,
        now: datetime | None = None,
    ) -> tuple[NoveltyStatus, str | None]:
        """Evaluate whether `item` is new, a repeat, or a material update."""
        canonical = normalize_url(item.canonical_url or item.url)
        content_hash = compute_content_hash(item)

        # Step A: Exact URL + content hash lookup in seen_items
        row = self._conn.execute(
            "SELECT content_hash FROM seen_items WHERE canonical_url = ?",
            (canonical,),
        ).fetchone()
        if row is not None and row["content_hash"] == content_hash:
            return (NoveltyStatus.REPEAT, "exact_match")

        # Step B: Semantic similarity against published_signals within lookback_weeks
        candidate_vec = embedding
        if candidate_vec is None and self.embedder is not None:
            vectors = await self.embedder.embed([_item_embedding_text(item)])
            candidate_vec = vectors[0] if vectors else None

        if not candidate_vec:
            return (NoveltyStatus.NEW, None)

        ref_now = _ensure_utc(now or datetime.now(timezone.utc))
        cutoff = ref_now - timedelta(weeks=self.lookback_weeks)

        rows = self._conn.execute(
            """
            SELECT briefing_id, canonical_url, title, domain, takeaway,
                   evidence_json, embedding_json, published_at
            FROM published_signals
            """
        ).fetchall()

        best_row: sqlite3.Row | None = None
        best_similarity = -1.0

        for candidate_prior in rows:
            published_at = _ensure_utc(
                datetime.fromisoformat(candidate_prior["published_at"])
            )
            if published_at < cutoff:
                continue

            prior_vec = json.loads(candidate_prior["embedding_json"])
            similarity = _cosine_similarity(candidate_vec, prior_vec)
            if similarity > best_similarity:
                best_similarity = similarity
                best_row = candidate_prior

        if best_row is None or best_similarity < similarity_threshold:
            return (NoveltyStatus.NEW, None)

        # Step C: LLM comparison when similarity meets or exceeds threshold
        if self.llm is None:
            return (
                NoveltyStatus.REPEAT,
                f"Semantic match ({best_similarity:.2f}) with prior signal: {best_row['title']}",
            )

        prior_evidence = json.loads(best_row["evidence_json"])
        prompt = (
            "Prior published signal:\n"
            f"- Title: {best_row['title']}\n"
            f"- Domain: {best_row['domain']}\n"
            f"- Published at: {best_row['published_at']}\n"
            f"- URL: {best_row['canonical_url']}\n"
            f"- Takeaway: {best_row['takeaway']}\n"
            f"- Evidence: {json.dumps(prior_evidence)}\n\n"
            "Candidate item:\n"
            f"- Title: {item.title}\n"
            f"- Source: {item.source_name} (tier {int(item.source_tier)})\n"
            f"- Published at: {_ensure_utc(item.published_at).isoformat()}\n"
            f"- URL: {canonical}\n"
            f"- Content: {item.content}\n"
        )

        verdict = await self.llm.complete_json(
            system=_NOVELTY_SYSTEM_PROMPT,
            prompt=prompt,
            schema=_NOVELTY_SCHEMA,
        )
        classification = str(verdict.get("classification", "REPEAT")).strip().upper()
        prior_reference = str(verdict.get("prior_reference", "")).strip()

        if classification == "MATERIAL_UPDATE":
            return (
                NoveltyStatus.MATERIAL_UPDATE,
                prior_reference or f"Material update to prior signal: {best_row['title']}",
            )

        return (
            NoveltyStatus.REPEAT,
            prior_reference or f"Duplicate of prior signal: {best_row['title']}",
        )

    async def record_seen_raw(
        self,
        item: RawItem,
        embedding: list[float] | None = None,
    ) -> None:
        """Persist or update a raw item's canonical URL and content hash in `seen_items`."""
        del embedding
        canonical = normalize_url(item.canonical_url or item.url)
        content_hash = compute_content_hash(item)
        first_seen_at = _ensure_utc(item.published_at).isoformat()

        with self._conn:
            self._conn.execute(
                """
                INSERT INTO seen_items (canonical_url, content_hash, first_seen_at)
                VALUES (?, ?, ?)
                ON CONFLICT(canonical_url) DO UPDATE SET
                    content_hash = excluded.content_hash
                """,
                (canonical, content_hash, first_seen_at),
            )

    async def record_published(
        self,
        signal: ScoredSignal,
        embedding: list[float] | None = None,
        *,
        briefing_id: str = "default",
    ) -> None:
        """Persist a published signal to `published_signals` and mark its primary item seen."""
        vec = embedding
        if vec is None and self.embedder is not None:
            vectors = await self.embedder.embed([_item_embedding_text(signal.primary_item)])
            vec = vectors[0] if vectors else []

        canonical = normalize_url(
            signal.primary_item.canonical_url or signal.primary_item.url
        )
        published_at = _ensure_utc(signal.primary_item.published_at).isoformat()

        with self._conn:
            self._conn.execute(
                """
                INSERT INTO published_signals (
                    briefing_id,
                    canonical_url,
                    title,
                    domain,
                    takeaway,
                    evidence_json,
                    embedding_json,
                    published_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    briefing_id,
                    canonical,
                    signal.primary_item.title,
                    signal.domain.value,
                    signal.executive_takeaway,
                    json.dumps(signal.key_evidence),
                    json.dumps(vec or []),
                    published_at,
                ),
            )

        await self.record_seen_raw(signal.primary_item, embedding=vec)

    def list_published(self, *, limit: int = 50) -> list[dict[str, Any]]:
        """Return recently published signals ordered from newest to oldest."""
        rows = self._conn.execute(
            """
            SELECT id, briefing_id, canonical_url, title, domain, takeaway, published_at
            FROM published_signals
            ORDER BY published_at DESC, id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]

    def prune_older_than(
        self,
        weeks: int,
        *,
        now: datetime | None = None,
    ) -> int:
        """Delete published_signals and seen_items older than `weeks` weeks."""
        if weeks < 1:
            raise ValueError("weeks must be >= 1")
        ref_now = _ensure_utc(now or datetime.now(timezone.utc))
        cutoff = ref_now - timedelta(weeks=weeks)

        removed = 0
        with self._conn:
            pub_rows = self._conn.execute(
                "SELECT id, published_at FROM published_signals"
            ).fetchall()
            old_pub_ids = [
                row["id"]
                for row in pub_rows
                if _ensure_utc(datetime.fromisoformat(row["published_at"])) < cutoff
            ]
            if old_pub_ids:
                placeholders = ",".join("?" for _ in old_pub_ids)
                cur = self._conn.execute(
                    f"DELETE FROM published_signals WHERE id IN ({placeholders})",
                    old_pub_ids,
                )
                removed += cur.rowcount

            seen_rows = self._conn.execute(
                "SELECT canonical_url, first_seen_at FROM seen_items"
            ).fetchall()
            old_urls = [
                row["canonical_url"]
                for row in seen_rows
                if _ensure_utc(datetime.fromisoformat(row["first_seen_at"])) < cutoff
            ]
            if old_urls:
                placeholders = ",".join("?" for _ in old_urls)
                cur = self._conn.execute(
                    f"DELETE FROM seen_items WHERE canonical_url IN ({placeholders})",
                    old_urls,
                )
                removed += cur.rowcount

        return removed
