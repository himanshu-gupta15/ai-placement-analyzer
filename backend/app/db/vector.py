"""pgvector helpers that keep the schema independent of one embedding size.

`document_chunks.embedding` is an unsized `vector` column, paired with
`embedding_dim` and `embedding_model`. A CHECK constraint guarantees
`vector_dims(embedding) = embedding_dim`. Approximate-nearest-neighbour search
uses one partial HNSW expression index per dimension:

    CREATE INDEX ix_document_chunks_embedding_hnsw_<dim> ON document_chunks
    USING hnsw ((embedding::vector(<dim>)) vector_cosine_ops)
    WHERE embedding_dim = <dim>;

Queries must cast and filter the same way (`embedding::vector(<dim>)`,
`embedding_dim = <dim>`) for the planner to use the index. Changing the embedding
model therefore needs no column migration: create the index for the new size
and re-embed (see docs/EMBEDDINGS.md).
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.config import MAX_INDEXABLE_EMBEDDING_DIM

HNSW_INDEX_PREFIX = "ix_document_chunks_embedding_hnsw_"  # keep in sync with the SQL below


class EmbeddingDimensionError(ValueError):
    """An embedding vector does not match the configured/declared dimension."""


def validate_embedding(vector: Sequence[float], expected_dim: int) -> list[float]:
    """Return the vector as a list of floats, or raise if it is unusable.

    Called before every insert so a misconfigured provider fails loudly instead
    of writing vectors that silently never match a query.
    """
    if len(vector) != expected_dim:
        raise EmbeddingDimensionError(
            f"embedding has {len(vector)} dimensions, expected {expected_dim}"
        )
    values = [float(v) for v in vector]
    if not all(math.isfinite(v) for v in values):
        raise EmbeddingDimensionError("embedding contains NaN or infinite values")
    if not any(values):
        raise EmbeddingDimensionError("embedding is a zero vector")
    return values


def _check_dim(dim: int) -> int:
    if not isinstance(dim, int) or not 1 <= dim <= MAX_INDEXABLE_EMBEDDING_DIM:
        raise EmbeddingDimensionError(
            f"dimension must be an integer between 1 and {MAX_INDEXABLE_EMBEDDING_DIM}"
        )
    return dim


def hnsw_index_name(dim: int) -> str:
    return f"{HNSW_INDEX_PREFIX}{_check_dim(dim)}"


def create_hnsw_index_sql(dim: int, *, concurrently: bool = False) -> str:
    dim = _check_dim(dim)
    keyword = "CONCURRENTLY " if concurrently else ""
    return (
        f"CREATE INDEX {keyword}IF NOT EXISTS {hnsw_index_name(dim)} "
        f"ON document_chunks USING hnsw ((embedding::vector({dim})) vector_cosine_ops) "
        f"WHERE embedding_dim = {dim}"
    )


def drop_hnsw_index_sql(dim: int, *, concurrently: bool = False) -> str:
    keyword = "CONCURRENTLY " if concurrently else ""
    return f"DROP INDEX {keyword}IF EXISTS {hnsw_index_name(dim)}"


_INDEXED_DIMENSIONS_SQL = (
    "SELECT c.relname FROM pg_index i "
    "JOIN pg_class c ON c.oid = i.indexrelid "
    "WHERE c.relname LIKE 'ix_document_chunks_embedding_hnsw_%' AND i.indisvalid"
)


def indexed_dimensions_sql() -> str:
    """SQL listing the names of valid per-dimension HNSW indexes."""
    return _INDEXED_DIMENSIONS_SQL


async def indexed_dimensions(conn: AsyncConnection) -> set[int]:
    """Dimensions that currently have a valid HNSW index."""
    rows = await conn.execute(text(indexed_dimensions_sql()))
    dims: set[int] = set()
    for (name,) in rows:
        suffix = name.removeprefix(HNSW_INDEX_PREFIX)
        if suffix.isdigit():
            dims.add(int(suffix))
    return dims
