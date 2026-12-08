"""Operational commands.

python -m app.cli check-config              validate env and print a safe summary
python -m app.cli vector-status             chunks per embedding model/dimension + indexes
python -m app.cli ensure-vector-index [--dim N]   create the HNSW index for a dimension
python -m app.cli drop-vector-index --dim N       drop an index no longer used
python -m app.cli reembed [--limit N] [--dry-run] queue indexing for documents whose chunks
                                                  are missing or from another model/dim/text
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from sqlalchemy import text

from app.ai.config import AnalysisConfig
from app.core.config import ConfigurationError, Settings, get_settings
from app.core.redis import create_arq_redis
from app.db.session import create_engine, create_sessionmaker, session_scope
from app.db.vector import create_hnsw_index_sql, drop_hnsw_index_sql, indexed_dimensions


def _check_config(settings: Settings) -> int:
    config = AnalysisConfig.from_settings(settings)
    print(f"env:               {settings.env.value}")
    print(f"llm:               {settings.llm_provider.value}/{settings.llm_model}")
    print(
        f"embeddings:        {settings.embedding_provider.value}/{settings.embedding_model} "
        f"(dim {settings.embedding_dim})"
    )
    print(f"prompt version:    {config.prompt_version}")
    print(f"scoring version:   {config.scoring_version}")
    print(f"config hash:       {config.config_hash}")
    print("configuration OK")
    return 0


async def _vector_status(settings: Settings) -> int:
    engine = create_engine(settings)
    try:
        async with engine.connect() as conn:
            rows = (
                await conn.execute(
                    text(
                        "SELECT embedding_model, embedding_dim, count(*) FROM document_chunks "
                        "GROUP BY 1, 2 ORDER BY 3 DESC"
                    )
                )
            ).all()
            dims = await indexed_dimensions(conn)
    finally:
        await engine.dispose()
    print(f"configured: {settings.embedding_model} (dim {settings.embedding_dim})")
    print(f"HNSW indexes for dimensions: {sorted(dims) or 'none'}")
    for model, dim, count in rows:
        marker = (
            ""
            if (model, dim) == (settings.embedding_model, settings.embedding_dim)
            else (
                "  <- not the configured model; re-embed or delete"
                if model
                else "  <- not embedded"
            )
        )
        print(f"  {model or '(none)'} @ {dim or '-'}: {count} chunks{marker}")
    if settings.embedding_dim not in dims:
        print("WARNING: no index for the configured dimension; run ensure-vector-index")
        return 1
    return 0


async def _run_ddl(settings: Settings, sql: str) -> None:
    # CONCURRENTLY cannot run inside a transaction block.
    engine = create_engine(settings)
    try:
        async with engine.connect() as conn:
            conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
            await conn.execute(text(sql))
    finally:
        await engine.dispose()


async def _reembed(settings: Settings, *, limit: int, dry_run: bool) -> int:
    """One pass: mark outdated documents pending and enqueue them (the worker embeds)."""
    from app.models.enums import DocumentType
    from app.repositories.indexing import IndexingRepository
    from app.services.dispatch import ProcessingDispatcher
    from app.tasks.queue import TaskQueue

    engine = create_engine(settings)
    redis = create_arq_redis(settings)
    model, dim = settings.embedding_model, settings.embedding_dim
    try:
        sessionmaker = create_sessionmaker(engine)
        dispatcher = ProcessingDispatcher(
            sessionmaker=sessionmaker, queue=TaskQueue(redis, settings.queue_name)
        )
        for document_type in DocumentType:
            async with session_scope(sessionmaker) as session:
                ids = await IndexingRepository(session, document_type).outdated(
                    model=model, dim=dim, limit=limit
                )
            queued = 0
            if not dry_run:
                for document_id in ids:
                    if await dispatcher.request_indexing(
                        document_type, document_id, model=model, dim=dim
                    ):
                        queued += 1
            action = f"would queue {len(ids)}" if dry_run else f"queued {queued}"
            print(f"{document_type.value}: {len(ids)} outdated, {action}")
    finally:
        await redis.aclose()
        await engine.dispose()
    print(f"target: {settings.embedding_provider.value}/{model} (dim {dim})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check-config")
    sub.add_parser("vector-status")
    ensure = sub.add_parser("ensure-vector-index")
    ensure.add_argument("--dim", type=int, help="defaults to EMBEDDING_DIM")
    drop = sub.add_parser("drop-vector-index")
    drop.add_argument("--dim", type=int, required=True)
    reembed = sub.add_parser("reembed")
    reembed.add_argument("--limit", type=int, default=1000, help="per document type")
    reembed.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    try:
        settings = get_settings()
    except ConfigurationError as exc:
        print(exc, file=sys.stderr)
        return 2

    if args.command == "check-config":
        return _check_config(settings)
    if args.command == "vector-status":
        return asyncio.run(_vector_status(settings))
    if args.command == "ensure-vector-index":
        dim = args.dim or settings.embedding_dim
        asyncio.run(_run_ddl(settings, create_hnsw_index_sql(dim, concurrently=True)))
        print(f"HNSW index for dimension {dim} is present")
        return 0
    if args.command == "drop-vector-index":
        if args.dim == settings.embedding_dim:
            print("Refusing to drop the index for the configured EMBEDDING_DIM.", file=sys.stderr)
            return 1
        asyncio.run(_run_ddl(settings, drop_hnsw_index_sql(args.dim, concurrently=True)))
        print(f"HNSW index for dimension {args.dim} dropped")
        return 0
    if args.command == "reembed":
        return asyncio.run(_reembed(settings, limit=args.limit, dry_run=args.dry_run))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
