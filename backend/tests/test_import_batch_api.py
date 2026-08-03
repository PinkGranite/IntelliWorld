from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import models
from app.config import Settings, get_settings
from app.database import Base, get_session
from app.main import app
from app.schemas import ImportResult
from app.services.import_batches import ImportBatchService
from app.services.ingestion import IngestionService


@pytest.mark.asyncio
async def test_mixed_batch_persists_items_and_retries_one_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    settings = Settings(environment="test", data_dir=tmp_path)

    async def fake_enqueue_url(
        ingestion: IngestionService, url: str
    ) -> ImportResult:
        document = models.Document(
            title=url.rsplit("/", 1)[-1],
            source_type=models.SourceType.URL,
            source_uri=url,
            status=models.DocumentStatus.PENDING,
        )
        ingestion.session.add(document)
        await ingestion.session.flush()
        job = models.IngestionJob(
            document_id=document.id,
            status=models.JobStatus.QUEUED,
            source_payload={"kind": "url", "url": url},
        )
        ingestion.session.add(job)
        await ingestion.session.commit()
        return ImportResult(job_id=job.id, document_id=document.id)

    monkeypatch.setattr(IngestionService, "enqueue_url", fake_enqueue_url)
    try:
        async with factory() as session:
            service = ImportBatchService(session, settings)
            batch = await service.create(
                files=[
                    ("one.md", b"# One\nA unique paper.", "text/markdown"),
                    ("two.md", b"# Two\nAnother unique paper.", "text/markdown"),
                ],
                urls=[
                    "https://example.org/three",
                    "https://example.org/four",
                ],
            )

            assert batch["total_items"] == 4
            assert len(batch["items"]) == 4
            assert all(item["job"] is not None for item in batch["items"])

            failed_item = batch["items"][0]
            job = await session.get(models.IngestionJob, failed_item["job"]["id"])
            assert job is not None
            job.status = models.JobStatus.FAILED
            job.retry_count = job.max_retries
            job.error_message = "simulated failure"
            await session.commit()

            synced = await service.get(batch["id"])
            assert synced["items"][0]["status"] == models.JobStatus.FAILED
            retried = await service.retry_item(failed_item["id"])
            assert retried["items"][0]["status"] == models.JobStatus.QUEUED
            assert retried["items"][1]["job"]["id"] == batch["items"][1]["job"]["id"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_import_batch_http_api_accepts_files_and_urls_and_restores_batch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    settings = Settings(environment="test", data_dir=tmp_path)

    async def fake_enqueue_url(
        ingestion: IngestionService, url: str
    ) -> ImportResult:
        document = models.Document(
            title=url.rsplit("/", 1)[-1],
            source_type=models.SourceType.URL,
            source_uri=url,
            status=models.DocumentStatus.PENDING,
        )
        ingestion.session.add(document)
        await ingestion.session.flush()
        job = models.IngestionJob(
            document_id=document.id,
            status=models.JobStatus.QUEUED,
            source_payload={"kind": "url", "url": url},
        )
        ingestion.session.add(job)
        await ingestion.session.commit()
        return ImportResult(job_id=job.id, document_id=document.id)

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    monkeypatch.setattr(IngestionService, "enqueue_url", fake_enqueue_url)
    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            created = await client.post(
                "/api/import-batches",
                files=[
                    ("files", ("one.md", b"# One\nSource one.", "text/markdown")),
                    ("files", ("two.md", b"# Two\nSource two.", "text/markdown")),
                ],
                data={
                    "urls": (
                        '["https://example.org/three",'
                        '"https://example.org/four"]'
                    )
                },
            )
            batch_id = created.json()["id"]
            restored = await client.get(f"/api/import-batches/{batch_id}")
            listed = await client.get("/api/import-batches")
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()

    assert created.status_code == 202
    assert created.json()["total_items"] == 4
    assert len(created.json()["items"]) == 4
    assert restored.status_code == 200
    assert restored.json()["id"] == batch_id
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["id"] == batch_id
