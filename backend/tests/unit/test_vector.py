from __future__ import annotations

import math

import pytest

from app.db.vector import (
    EmbeddingDimensionError,
    create_hnsw_index_sql,
    drop_hnsw_index_sql,
    hnsw_index_name,
    validate_embedding,
)


def test_valid_embedding_is_returned_as_floats() -> None:
    assert validate_embedding([1, 0, 0.5], 3) == [1.0, 0.0, 0.5]


@pytest.mark.parametrize("vector", [[0.1, 0.2], [0.1] * 4, []])
def test_wrong_dimension_rejected(vector: list[float]) -> None:
    with pytest.raises(EmbeddingDimensionError, match="expected 3"):
        validate_embedding(vector, 3)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_non_finite_values_rejected(bad: float) -> None:
    with pytest.raises(EmbeddingDimensionError, match="NaN or infinite"):
        validate_embedding([0.1, bad, 0.2], 3)


def test_zero_vector_rejected() -> None:
    # A zero vector has no direction; cosine distance to it is undefined.
    with pytest.raises(EmbeddingDimensionError, match="zero vector"):
        validate_embedding([0.0, 0.0, 0.0], 3)


def test_index_sql_is_partial_expression_index_for_dimension() -> None:
    sql = create_hnsw_index_sql(768)
    assert hnsw_index_name(768) == "ix_document_chunks_embedding_hnsw_768"
    assert "USING hnsw ((embedding::vector(768)) vector_cosine_ops)" in sql
    assert sql.endswith("WHERE embedding_dim = 768")
    assert "CONCURRENTLY" not in sql
    assert "CONCURRENTLY" in create_hnsw_index_sql(768, concurrently=True)
    assert drop_hnsw_index_sql(768) == "DROP INDEX IF EXISTS ix_document_chunks_embedding_hnsw_768"


@pytest.mark.parametrize("dim", [0, -1, 2001, "8; DROP TABLE users"])
def test_index_sql_rejects_invalid_dimensions(dim: object) -> None:
    # The dimension is interpolated into DDL, so only plain in-range ints are allowed.
    with pytest.raises(EmbeddingDimensionError):
        create_hnsw_index_sql(dim)  # type: ignore[arg-type]
