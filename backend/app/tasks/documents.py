"""Document processing jobs and their maintenance crons."""

from __future__ import annotations

import uuid
from typing import Any

from arq import Retry

from app.models.enums import DocumentType
from app.services.files import FileLifecycle
from app.services.indexing import DocumentIndexer
from app.services.processing import DocumentProcessor, RetryLater
from app.services.recovery import DocumentRecovery


async def process_document(ctx: dict[str, Any], kind: str, document_id: str) -> str:
    processor: DocumentProcessor = ctx["document_processor"]
    try:
        return await processor.process(
            DocumentType(kind), uuid.UUID(document_id), job_id=str(ctx["job_id"])
        )
    except RetryLater as exc:
        raise Retry(defer=exc.defer_s) from exc


async def index_document(ctx: dict[str, Any], kind: str, document_id: str) -> str:
    indexer: DocumentIndexer = ctx["document_indexer"]
    try:
        return await indexer.index(DocumentType(kind), uuid.UUID(document_id))
    except RetryLater as exc:
        raise Retry(defer=exc.defer_s) from exc


async def recover_stalled_documents(ctx: dict[str, Any]) -> dict[str, int]:
    recovery: DocumentRecovery = ctx["document_recovery"]
    return await recovery.run()


async def purge_deleted_files(ctx: dict[str, Any]) -> int:
    files: FileLifecycle = ctx["file_lifecycle"]
    return await files.purge_due()
