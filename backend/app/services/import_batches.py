"""Durable multi-source import batches built on document-atomic ingestion jobs."""

from __future__ import annotations

import builtins
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app import models
from app.config import Settings

from .ingestion import IngestionService


class ImportBatchService:
    def __init__(self, session: Any, settings: Settings):
        self.session = session
        self.settings = settings

    async def create(
        self,
        *,
        files: list[tuple[str, bytes, str | None]],
        urls: list[str],
    ) -> dict[str, Any]:
        if not files and not urls:
            raise ValueError("add at least one file or URL")
        if len(files) + len(urls) > 100:
            raise ValueError("a batch may contain at most 100 sources")

        batch = models.ImportBatch(
            status=models.ImportBatchStatus.QUEUED,
            total_items=len(files) + len(urls),
        )
        self.session.add(batch)
        await self.session.flush()
        items: list[models.ImportBatchItem] = []
        ordinal = 0
        for filename, _content, media_type in files:
            items.append(
                models.ImportBatchItem(
                    batch_id=batch.id,
                    ordinal=ordinal,
                    source_type=models.SourceType.LOCAL_FILE,
                    source_label=filename,
                    source_payload={"filename": filename, "media_type": media_type},
                )
            )
            ordinal += 1
        for url in urls:
            items.append(
                models.ImportBatchItem(
                    batch_id=batch.id,
                    ordinal=ordinal,
                    source_type=models.SourceType.URL,
                    source_label=url,
                    source_payload={"url": url},
                )
            )
            ordinal += 1
        self.session.add_all(items)
        await self.session.commit()

        ingestion = IngestionService(self.session, self.settings)
        for item, file_source in zip(items[: len(files)], files, strict=True):
            try:
                filename, content, media_type = file_source
                result = await ingestion.enqueue_file(
                    filename=filename,
                    content=content,
                    media_type=media_type,
                )
                if result.job_id is None:
                    raise ValueError("ingestion did not create a job")
                item.job_id = result.job_id
                item.status = models.JobStatus(result.status)
                item.error_message = None
            except Exception as exc:
                item.status = models.JobStatus.FAILED
                item.error_message = str(exc)[:4_000]
            await self.session.commit()

        for item, url in zip(items[len(files) :], urls, strict=True):
            try:
                result = await ingestion.enqueue_url(url)
                if result.job_id is None:
                    raise ValueError("ingestion did not create a job")
                item.job_id = result.job_id
                item.status = models.JobStatus(result.status)
                item.error_message = None
            except Exception as exc:
                item.status = models.JobStatus.FAILED
                item.error_message = str(exc)[:4_000]
            await self.session.commit()

        return await self.get(batch.id)

    async def get(self, batch_id: UUID) -> dict[str, Any]:
        batch = await self._load_batch(batch_id)
        if batch is None:
            raise LookupError("import batch not found")
        changed = await self._synchronize(batch)
        if changed:
            await self.session.commit()
            batch = await self._load_batch(batch_id)
            if batch is None:
                raise LookupError("import batch not found")
        return _batch_dict(batch)

    async def list(
        self, *, limit: int = 20
    ) -> tuple[builtins.list[dict[str, Any]], int]:
        total = int(await self.session.scalar(select(func.count(models.ImportBatch.id))) or 0)
        batches = await self._load_batches(limit=limit)
        changed = False
        for batch in batches:
            changed = await self._synchronize(batch) or changed
        if changed:
            await self.session.commit()
            batches = await self._load_batches(limit=limit)
        return [_batch_dict(batch) for batch in batches], total

    async def retry_item(self, item_id: UUID) -> dict[str, Any]:
        item = await self.session.scalar(
            select(models.ImportBatchItem)
            .where(models.ImportBatchItem.id == item_id)
            .options(selectinload(models.ImportBatchItem.job))
        )
        if item is None:
            raise LookupError("import batch item not found")
        if item.job is None:
            raise ValueError("this source failed before a retryable job was created")
        if item.job.status not in {
            models.JobStatus.FAILED,
            models.JobStatus.CANCELLED,
        }:
            raise ValueError("only failed or cancelled sources can be retried")
        item.job.status = models.JobStatus.QUEUED
        item.job.stage = "queued"
        item.job.progress = 0
        item.job.retry_count = 0
        item.job.error_code = None
        item.job.error_message = None
        item.job.started_at = None
        item.job.completed_at = None
        item.job.locked_at = None
        item.job.locked_by = None
        item.status = models.JobStatus.QUEUED
        item.error_message = None
        batch = await self.session.get(models.ImportBatch, item.batch_id)
        if batch is not None:
            batch.status = models.ImportBatchStatus.QUEUED
        await self.session.commit()
        return await self.get(item.batch_id)

    async def _load_batch(self, batch_id: UUID) -> models.ImportBatch | None:
        return cast(
            models.ImportBatch | None,
            await self.session.scalar(
                select(models.ImportBatch)
                .where(models.ImportBatch.id == batch_id)
                .options(
                    selectinload(models.ImportBatch.items).selectinload(
                        models.ImportBatchItem.job
                    )
                )
                .execution_options(populate_existing=True)
            ),
        )

    async def _load_batches(
        self, *, limit: int
    ) -> builtins.list[models.ImportBatch]:
        return builtins.list(
            (
                await self.session.scalars(
                    select(models.ImportBatch)
                    .options(
                        selectinload(models.ImportBatch.items).selectinload(
                            models.ImportBatchItem.job
                        )
                    )
                    .order_by(models.ImportBatch.updated_at.desc())
                    .limit(limit)
                    .execution_options(populate_existing=True)
                )
            ).all()
        )

    async def _synchronize(self, batch: models.ImportBatch) -> bool:
        changed = False
        statuses: list[models.JobStatus] = []
        for item in batch.items:
            status = item.job.status if item.job is not None else item.status
            error = item.job.error_message if item.job is not None else item.error_message
            if item.status != status:
                item.status = status
                changed = True
            if item.error_message != error:
                item.error_message = error
                changed = True
            statuses.append(status)
        aggregate = _aggregate_status(statuses)
        if batch.status != aggregate:
            batch.status = aggregate
            batch.updated_at = datetime.now(UTC)
            changed = True
        return changed


def _aggregate_status(statuses: list[models.JobStatus]) -> models.ImportBatchStatus:
    if not statuses:
        return models.ImportBatchStatus.QUEUED
    success = {models.JobStatus.SUCCEEDED, models.JobStatus.NO_OP}
    failure = {models.JobStatus.FAILED, models.JobStatus.CANCELLED}
    if all(status in success for status in statuses):
        return models.ImportBatchStatus.SUCCEEDED
    if all(status in failure for status in statuses):
        return models.ImportBatchStatus.FAILED
    if all(status in success | failure for status in statuses):
        return models.ImportBatchStatus.PARTIAL
    if any(status == models.JobStatus.RUNNING for status in statuses):
        return models.ImportBatchStatus.RUNNING
    return models.ImportBatchStatus.QUEUED


def _job_dict(job: models.IngestionJob) -> dict[str, Any]:
    return {
        "id": job.id,
        "document_id": job.document_id,
        "document_version_id": job.document_version_id,
        "kind": job.kind,
        "status": job.status,
        "stage": job.stage,
        "progress": job.progress,
        "stage_details": job.stage_details,
        "retry_count": job.retry_count,
        "error_code": job.error_code,
        "error_message": job.error_message,
        "queued_at": job.queued_at,
        "started_at": job.started_at,
        "completed_at": job.completed_at,
    }


def _batch_dict(batch: models.ImportBatch) -> dict[str, Any]:
    return {
        "id": batch.id,
        "status": batch.status,
        "total_items": batch.total_items,
        "created_at": batch.created_at,
        "updated_at": batch.updated_at,
        "items": [
            {
                "id": item.id,
                "batch_id": item.batch_id,
                "ordinal": item.ordinal,
                "source_type": item.source_type,
                "source_label": item.source_label,
                "status": item.status,
                "error_message": item.error_message,
                "job": _job_dict(item.job) if item.job is not None else None,
                "created_at": item.created_at,
                "updated_at": item.updated_at,
            }
            for item in batch.items
        ],
    }
