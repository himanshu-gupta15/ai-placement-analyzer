"""Retrieval evaluation: Recall@K, Precision@K and MRR over a fixed dataset.

Runs the real pipeline (upload -> process -> chunk -> embed -> pgvector + full
text -> hybrid retrieval) on tests/fixtures/rag/eval_dataset.json. With the
offline hashing provider the thresholds below guard against regressions in
chunking, fusion and filtering; with a real provider, run it with `-s` to read
the report (the thresholds still apply).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.rag.evaluation import score_query, summarize
from app.core.config import Settings
from tests.integration.document_helpers import JOBS, run_document_jobs, upload_resume, verified_user

DATASET = Path(__file__).resolve().parents[1] / "fixtures" / "rag" / "eval_dataset.json"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "documents"

# Floors for the hashing provider; a real embedding model should do better.
MIN_RECALL = 0.9
MIN_MRR = 0.85
MIN_PRECISION = 0.25


async def test_retrieval_quality_on_eval_dataset(
    client: httpx.AsyncClient,
    session: AsyncSession,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    dataset: dict[str, Any] = json.loads(DATASET.read_text(encoding="utf-8"))
    k = int(dataset["k"])
    _, s = await verified_user(client, session)
    for fixture in dataset["corpus"]["resumes"]:
        assert (await upload_resume(client, s, fixture)).status_code == 202
    for item in dataset["corpus"]["job_descriptions"]:
        text = (FIXTURES / item).read_text(encoding="utf-8") if item.endswith(".txt") else item
        response = await client.post(JOBS, json={"text": text}, headers=s.headers())
        assert response.status_code == 202, response.text
    await run_document_jobs(settings, sessionmaker)

    scores = []
    for case in dataset["queries"]:
        body: dict[str, Any] = {"query": case["query"], "top_k": k}
        if case.get("document_type"):
            body["document_type"] = case["document_type"]
        response = await client.post("/api/v1/search", json=body, headers=s.headers())
        assert response.status_code == 200, response.text
        retrieved = [r["content"] for r in response.json()["results"]]
        scores.append(score_query(case["query"], retrieved, case["relevant"], k))

    summary = summarize(scores, k)
    print(f"\nRAG eval (k={k}, {settings.embedding_provider.value}/{settings.embedding_model})")
    for score in summary.per_query:
        print(
            f"  R@{k}={score.recall:.2f} P@{k}={score.precision:.2f} "
            f"RR={score.reciprocal_rank:.2f}  {score.query}"
        )
    print(
        f"  mean Recall@{k}={summary.recall_at_k:.3f} Precision@{k}={summary.precision_at_k:.3f} "
        f"MRR={summary.mrr:.3f}"
    )
    assert summary.recall_at_k >= MIN_RECALL
    assert summary.mrr >= MIN_MRR
    assert summary.precision_at_k >= MIN_PRECISION
