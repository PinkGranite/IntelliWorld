from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import models
from app.config import Settings, get_settings
from app.database import SessionFactory, init_database
from app.providers import ProviderRegistry
from app.services.ingestion import process_job

logger = logging.getLogger("intelliworld.worker")


class IngestionWorker:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        registry: ProviderRegistry | None = None,
        worker_id: str | None = None,
        poll_seconds: float = 1,
        stale_lock_minutes: int = 30,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.registry = registry
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}"
        self.poll_seconds = poll_seconds
        self.stale_lock_minutes = stale_lock_minutes
        self.stop_event = asyncio.Event()

    async def run(self) -> None:
        await self.recover_stale_jobs()
        logger.info("ingestion worker %s started", self.worker_id)
        while not self.stop_event.is_set():
            job_id = await self.claim_next_job()
            if job_id is None:
                try:
                    await asyncio.wait_for(self.stop_event.wait(), timeout=self.poll_seconds)
                except TimeoutError:
                    pass
                continue
            try:
                registry = self.registry
                if registry is None:
                    from app.services.runtime_config import runtime_settings

                    registry = ProviderRegistry.from_settings(runtime_settings(self.settings))
                await process_job(
                    self.session_factory,
                    job_id,
                    self.settings,
                    registry,
                )
            except Exception:
                logger.exception("ingestion job %s failed", job_id)
        logger.info("ingestion worker %s stopped", self.worker_id)

    async def claim_next_job(self) -> UUID | None:
        async with self.session_factory() as session:
            async with session.begin():
                statement = (
                    select(models.IngestionJob)
                    .where(
                        or_(
                            models.IngestionJob.status == models.JobStatus.QUEUED,
                            (
                                (models.IngestionJob.status == models.JobStatus.FAILED)
                                & (
                                    models.IngestionJob.retry_count
                                    < models.IngestionJob.max_retries
                                )
                            ),
                        ),
                        models.IngestionJob.kind.in_(
                            [models.JobKind.INGEST, models.JobKind.REPROCESS]
                        ),
                    )
                    .order_by(models.IngestionJob.queued_at, models.IngestionJob.id)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
                job = await session.scalar(statement)
                if job is None:
                    return None
                job.status = models.JobStatus.RUNNING
                job.stage = "claimed"
                job.started_at = job.started_at or datetime.now(UTC)
                job.completed_at = None
                job.locked_at = datetime.now(UTC)
                job.locked_by = self.worker_id
                job.error_code = None
                job.error_message = None
                job_id = job.id
            return job_id

    async def recover_stale_jobs(self) -> int:
        cutoff = datetime.now(UTC) - timedelta(minutes=self.stale_lock_minutes)
        async with self.session_factory() as session:
            result = await session.execute(
                update(models.IngestionJob)
                .where(
                    models.IngestionJob.status == models.JobStatus.RUNNING,
                    models.IngestionJob.locked_at.is_not(None),
                    models.IngestionJob.locked_at < cutoff,
                )
                .values(
                    status=models.JobStatus.QUEUED,
                    stage="queued",
                    locked_at=None,
                    locked_by=None,
                    error_code="stale_worker_lock",
                    error_message="Recovered after a worker stopped unexpectedly.",
                )
            )
            await session.commit()
            recovered = int(getattr(result, "rowcount", 0) or 0)
        if recovered:
            logger.warning("recovered %s stale ingestion jobs", recovered)
        return recovered

    def stop(self) -> None:
        self.stop_event.set()


async def run_worker(settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    if settings.database_auto_create:
        await init_database()
    worker = IngestionWorker(
        session_factory=SessionFactory,
        settings=settings,
        poll_seconds=float(os.getenv("IW_WORKER_POLL_SECONDS", "1")),
        stale_lock_minutes=int(os.getenv("IW_WORKER_STALE_LOCK_MINUTES", "30")),
    )
    loop = asyncio.get_running_loop()
    for signal_name in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signal_name, worker.stop)
        except NotImplementedError:
            pass
    await worker.run()


def main() -> None:
    logging.basicConfig(
        level=os.getenv("IW_LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
