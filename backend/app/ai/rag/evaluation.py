"""Retrieval quality metrics (Recall@K, Precision@K, MRR) for the eval dataset.

Relevance is judged per retrieved chunk by the dataset: a chunk is relevant to
a query if its text contains one of the query's `relevant` markers (so the
judgement does not depend on how a document happens to be chunked). Each
marker counts once, so Recall@K is "what share of the expected facts appear in
the top K", and Precision@K is "what share of the top K are relevant".
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class QueryScore:
    query: str
    recall: float
    precision: float
    reciprocal_rank: float


def _fold(text: str) -> str:
    # PDF text wraps lines anywhere, so compare with whitespace collapsed.
    return " ".join(text.casefold().split())


def _relevant_markers(content: str, markers: Sequence[str]) -> set[str]:
    folded = _fold(content)
    return {m for m in markers if _fold(m) in folded}


def score_query(query: str, retrieved: Sequence[str], markers: Sequence[str], k: int) -> QueryScore:
    """`retrieved` are chunk texts in rank order; `markers` define relevance."""
    top = list(retrieved)[:k]
    if not markers:
        raise ValueError("a query needs at least one relevant marker")
    found: set[str] = set()
    relevant_hits = 0
    first_rank: int | None = None
    for rank, content in enumerate(top, start=1):
        hit = _relevant_markers(content, markers)
        if hit:
            relevant_hits += 1
            found |= hit
            if first_rank is None:
                first_rank = rank
    return QueryScore(
        query=query,
        recall=len(found) / len(set(markers)),
        precision=relevant_hits / k,
        reciprocal_rank=1.0 / first_rank if first_rank else 0.0,
    )


@dataclass(frozen=True, slots=True)
class EvalSummary:
    k: int
    recall_at_k: float
    precision_at_k: float
    mrr: float
    per_query: list[QueryScore]


def summarize(scores: Sequence[QueryScore], k: int) -> EvalSummary:
    n = len(scores) or 1
    return EvalSummary(
        k=k,
        recall_at_k=sum(s.recall for s in scores) / n,
        precision_at_k=sum(s.precision for s in scores) / n,
        mrr=sum(s.reciprocal_rank for s in scores) / n,
        per_query=list(scores),
    )
