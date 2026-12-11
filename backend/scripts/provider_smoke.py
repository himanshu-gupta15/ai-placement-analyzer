"""Smoke test of the configured *real* AI provider: one extraction, one embedding batch.

    LLM_PROVIDER=openai LLM_MODEL=... OPENAI_API_KEY=... \\
    EMBEDDING_PROVIDER=openai EMBEDDING_MODEL=text-embedding-3-small EMBEDDING_DIM=1536 \\
    uv run python -m scripts.provider_smoke

Uses the production factories, so it exercises exactly the code the worker runs.
Costs a few thousand tokens. Prints the model, latency, token usage and vector size;
never prints keys or the model's raw output. Exit code 0 only if both calls succeed
and their results pass our validation.
"""

from __future__ import annotations

import asyncio
import sys
import time

import structlog

from app.ai.embeddings import create_embedding_provider
from app.ai.providers import create_extractor
from app.core.config import EmbeddingProvider, LLMProvider, get_settings
from app.core.logging import configure_logging

JOB = """Senior Backend Engineer, Acme Analytics (Remote)
Requirements:
- 5+ years of Python
- PostgreSQL and Redis in production
- Docker and Kubernetes
Nice to have: AWS, Terraform
Responsibilities: design APIs, mentor engineers, own on-call for core services."""


async def main() -> int:
    settings = get_settings()
    configure_logging("INFO", json_logs=False)
    if (
        settings.llm_provider is LLMProvider.FAKE
        or settings.embedding_provider is EmbeddingProvider.FAKE
    ):
        print("Configure real providers first (LLM_PROVIDER / EMBEDDING_PROVIDER are 'fake').")
        return 2
    print(f"LLM:        {settings.llm_provider.value} / {settings.llm_model}")
    embedding = f"{settings.embedding_provider.value} / {settings.embedding_model}"
    print(f"Embeddings: {embedding} @ {settings.embedding_dim}")

    ok = True
    started = time.perf_counter()
    try:
        with structlog.testing.capture_logs() as logs:
            job = await create_extractor(settings).extract_job(JOB)
        usage = next((e for e in logs if e.get("event") == "llm_call"), {})
        skills = [r.skill or r.text for r in job.required_skills]
        print(
            f"extraction: ok in {time.perf_counter() - started:.1f}s; "
            f"{len(job.required_skills)} required / {len(job.preferred_skills)} preferred; "
            f"skills {skills[:6]}; "
            f"tokens in/out {usage.get('input_tokens')}/{usage.get('output_tokens')}"
        )
        ok &= len(job.required_skills) >= 3
    except Exception as exc:
        print(f"extraction: FAILED ({type(exc).__name__}: {getattr(exc, 'kind', '')})")
        ok = False

    started = time.perf_counter()
    try:
        embeddings = create_embedding_provider(settings)
        vectors = await embeddings.embed_documents(["Python and PostgreSQL", "Kubernetes on AWS"])
        query = await embeddings.embed_query("python developer")
        dims = {len(v) for v in [*vectors, query]}
        print(f"embeddings: ok in {time.perf_counter() - started:.1f}s; sizes {dims}")
        ok &= dims == {settings.embedding_dim}
    except Exception as exc:
        print(f"embeddings: FAILED ({type(exc).__name__}: {getattr(exc, 'kind', '')})")
        ok = False
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
