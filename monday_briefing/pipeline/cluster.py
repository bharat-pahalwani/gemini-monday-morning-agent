"""Cross-source event clustering using embedding cosine similarity."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence

import numpy as np
from pydantic import BaseModel, Field

from monday_briefing.collectors.base import canonicalize_url, parse_datetime
from monday_briefing.interfaces import Embedder
from monday_briefing.memory.embeddings import DeterministicLocalEmbedder
from monday_briefing.models import RawItem


class ItemCluster(BaseModel):
    """A group of RawItems covering the same underlying technical event."""

    cluster_id: str
    primary_item: RawItem
    supporting_items: list[RawItem] = Field(default_factory=list)


def _item_text(item: RawItem) -> str:
    return f"{item.title.strip()}\n{item.content.strip()}".strip()


def _normalize_vector(vec: Sequence[float]) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float64)
    norm = float(np.linalg.norm(arr))
    if norm > 0.0:
        arr = arr / norm
    return arr


async def cluster_items(
    items: Sequence[RawItem],
    *,
    embedder: Embedder | None = None,
    embeddings: Sequence[list[float]] | None = None,
    similarity_threshold: float = 0.86,
) -> list[ItemCluster]:
    """Cluster RawItems covering the same event and select the most primary source."""
    if not items:
        return []

    if embeddings is not None:
        if len(embeddings) != len(items):
            raise ValueError("embeddings length must match items length")
        raw_vectors = list(embeddings)
    else:
        active_embedder = embedder or DeterministicLocalEmbedder()
        raw_vectors = await active_embedder.embed([_item_text(item) for item in items])

    norm_vectors = [_normalize_vector(vec) for vec in raw_vectors]

    clusters: list[dict[str, object]] = []
    for item, vec in zip(items, norm_vectors, strict=True):
        canonical = canonicalize_url(item.canonical_url or item.url)

        matched_cluster: dict[str, object] | None = None
        for cluster in clusters:
            urls: set[str] = cluster["urls"]  # type: ignore[assignment]
            if canonical in urls:
                matched_cluster = cluster
                break

        if matched_cluster is None:
            best_sim = -1.0
            for cluster in clusters:
                centroid: np.ndarray = cluster["centroid"]  # type: ignore[assignment]
                if vec.size == 0 or centroid.size == 0 or vec.size != centroid.size:
                    continue
                sim = float(np.dot(vec, centroid))
                if sim > best_sim:
                    best_sim = sim
                    matched_cluster = cluster

            if matched_cluster is None or best_sim < similarity_threshold:
                clusters.append(
                    {
                        "items": [item],
                        "vectors": [vec],
                        "centroid": vec,
                        "urls": {canonical},
                    }
                )
                continue

        cluster_items_list: list[RawItem] = matched_cluster["items"]  # type: ignore[assignment]
        cluster_vecs: list[np.ndarray] = matched_cluster["vectors"]  # type: ignore[assignment]
        cluster_urls: set[str] = matched_cluster["urls"]  # type: ignore[assignment]
        cluster_items_list.append(item)
        cluster_vecs.append(vec)
        cluster_urls.add(canonical)
        matched_cluster["centroid"] = _normalize_vector(np.mean(cluster_vecs, axis=0))

    result: list[ItemCluster] = []
    for cluster in clusters:
        members: list[RawItem] = cluster["items"]  # type: ignore[assignment]
        sorted_members = sorted(
            members,
            key=lambda m: (
                int(m.source_tier),
                parse_datetime(m.published_at) or m.published_at,
                -len(m.content),
                m.id,
            ),
        )
        primary = sorted_members[0]
        supporting = sorted_members[1:]
        cid = f"cluster-{hashlib.sha256(primary.id.encode('utf-8')).hexdigest()[:12]}"
        result.append(
            ItemCluster(
                cluster_id=cid,
                primary_item=primary,
                supporting_items=supporting,
            )
        )

    return result
