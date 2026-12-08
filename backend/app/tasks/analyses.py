"""Analysis jobs: run one analysis; recover stalled ones (cron)."""

from __future__ import annotations

import uuid
from contextlib import AsyncExitStack
from typing import Any

from arq import Retry
from langgraph.checkpoint.base import BaseCheckpointSaver

from app.ai.analysis.narrative import create_narrative_generator
from app.ai.embeddings import create_embedding_provider
from app.ai.graphs.analysis import AnalysisWorkflow
from app.ai.rag.retrieval import Retriever
from app.core.config import Settings
from app.services.analysis_runner import AnalysisRecovery, AnalysisRunner, postgres_checkpointer
from app.services.processing import RetryLater
from app.tasks.queue import TaskQueue


async def run_analysis(ctx: dict[str, Any], analysis_id: str) -> str:
    runner: AnalysisRunner = ctx["analysis_runner"]
    try:
        return await runner.run(uuid.UUID(analysis_id))
    except RetryLater as exc:
        raise Retry(defer=exc.defer_s) from exc


async def recover_analyses(ctx: dict[str, Any]) -> dict[str, int]:
    recovery: AnalysisRecovery = ctx["analysis_recovery"]
    return await recovery.run()


def build_analysis_context(
    ctx: dict[str, Any], settings: Settings, checkpointer: BaseCheckpointSaver[Any] | None
) -> None:
    """Needs `sessionmaker`, `redis` and `document_indexer` in ctx."""
    sessionmaker = ctx["sessionmaker"]
    workflow = AnalysisWorkflow(
        sessionmaker=sessionmaker,
        settings=settings,
        retriever=Retriever(embeddings=create_embedding_provider(settings), settings=settings),
        indexer=ctx.get("document_indexer"),
        narrator=create_narrative_generator(settings),
    )
    ctx["analysis_workflow"] = workflow
    ctx["analysis_runner"] = AnalysisRunner(
        sessionmaker=sessionmaker, settings=settings, workflow=workflow, checkpointer=checkpointer
    )
    ctx["analysis_recovery"] = AnalysisRecovery(
        sessionmaker=sessionmaker,
        queue=TaskQueue(ctx["redis"], settings.queue_name),
        settings=settings,
    )


async def open_checkpointer(ctx: dict[str, Any], settings: Settings) -> BaseCheckpointSaver[Any]:
    """Open the Postgres checkpointer for the worker's lifetime (closed by `close_checkpointer`)."""
    stack = AsyncExitStack()
    ctx["checkpointer_stack"] = stack
    return await stack.enter_async_context(postgres_checkpointer(settings))


async def close_checkpointer(ctx: dict[str, Any]) -> None:
    stack: AsyncExitStack | None = ctx.pop("checkpointer_stack", None)
    if stack is not None:
        await stack.aclose()
