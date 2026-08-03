from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import PurePath

from anyio import Path
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_session
from app.models import (
    Assertion,
    AssertionStatus,
    Document,
    DocumentStatus,
    DocumentVersion,
    IngestionJob,
    JobKind,
    JobStatus,
)
from app.schemas import (
    DeletionResponse,
    DocumentDetail,
    DocumentListResponse,
    DocumentSummary,
    ImportResult,
    ReprocessRequest,
)

router = APIRouter(prefix="/documents", tags=["documents"])


@router.get("", response_model=DocumentListResponse)
async def list_documents(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    include_deleted: bool = False,
    q: str | None = Query(default=None, max_length=500),
    status_filter: DocumentStatus | None = Query(default=None, alias="status"),
    session: AsyncSession = Depends(get_session),
) -> DocumentListResponse:
    count_statement = select(func.count(Document.id))
    list_statement = select(Document)
    if not include_deleted:
        count_statement = count_statement.where(Document.deleted_at.is_(None))
        list_statement = list_statement.where(Document.deleted_at.is_(None))
    if status_filter is not None:
        count_statement = count_statement.where(Document.status == status_filter)
        list_statement = list_statement.where(Document.status == status_filter)
    if q and (term := q.strip()):
        pattern = f"%{term}%"
        search_condition = or_(
            Document.title.ilike(pattern),
            Document.source_uri.ilike(pattern),
            Document.original_filename.ilike(pattern),
        )
        count_statement = count_statement.where(search_condition)
        list_statement = list_statement.where(search_condition)
    total = await session.scalar(count_statement)
    result = await session.scalars(
        list_statement.order_by(Document.created_at.desc()).limit(limit).offset(offset)
    )
    return DocumentListResponse(
        items=[DocumentSummary.model_validate(item) for item in result.all()],
        total=int(total or 0),
        limit=limit,
        offset=offset,
    )


@router.get("/{document_id}", response_model=DocumentDetail)
async def get_document(
    document_id: uuid.UUID, session: AsyncSession = Depends(get_session)
) -> Document:
    result = await session.execute(
        select(Document).options(selectinload(Document.versions)).where(Document.id == document_id)
    )
    document = result.scalar_one_or_none()
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    return document


@router.get("/{document_id}/content", response_class=FileResponse)
async def get_document_content(
    document_id: uuid.UUID,
    version_id: uuid.UUID | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
) -> FileResponse:
    document = await session.get(Document, document_id)
    if document is None or document.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Active document not found.")
    selected_version_id = version_id or document.active_version_id
    if selected_version_id is None:
        raise HTTPException(status_code=404, detail="Document has no stored version.")
    version = await session.get(DocumentVersion, selected_version_id)
    if version is None or version.document_id != document.id:
        raise HTTPException(status_code=404, detail="Document version not found.")
    path = Path(version.storage_path)
    if not await path.is_file():
        raise HTTPException(status_code=410, detail="Stored source content is unavailable.")
    return FileResponse(
        str(path),
        media_type=version.media_type,
        filename=document.original_filename or PurePath(version.storage_path).name,
        content_disposition_type="inline",
    )


@router.post(
    "/{document_id}/reprocess",
    response_model=ImportResult,
    status_code=status.HTTP_202_ACCEPTED,
)
async def reprocess_document(
    document_id: uuid.UUID,
    request: ReprocessRequest,
    session: AsyncSession = Depends(get_session),
) -> ImportResult:
    document = await session.get(Document, document_id)
    if document is None or document.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Active document not found.")
    if document.active_version_id is None:
        raise HTTPException(status_code=409, detail="Document has no active version.")

    job = IngestionJob(
        document_id=document.id,
        document_version_id=document.active_version_id,
        kind=JobKind.REPROCESS,
        status=JobStatus.QUEUED,
        stage="queued",
        progress=0.0,
        source_payload={"force": request.force},
    )
    session.add(job)
    await session.commit()
    await session.refresh(job)
    return ImportResult(
        job_id=job.id,
        document_id=document.id,
        document_version_id=document.active_version_id,
        status=job.status.value,
        message="Document reprocessing queued.",
    )


@router.delete("/{document_id}", response_model=DeletionResponse)
async def delete_document(
    document_id: uuid.UUID, session: AsyncSession = Depends(get_session)
) -> DeletionResponse:
    document = await session.get(Document, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    if document.deleted_at is not None:
        return DeletionResponse(document_id=document.id, status="deleted", assertions_deactivated=0)

    version_ids = list(
        (
            await session.scalars(
                select(DocumentVersion.id).where(DocumentVersion.document_id == document.id)
            )
        ).all()
    )
    deactivated_count = 0
    if version_ids:
        result = await session.execute(
            update(Assertion)
            .where(
                Assertion.document_version_id.in_(version_ids),
                Assertion.status == AssertionStatus.ACTIVE,
            )
            .values(
                status=AssertionStatus.DEACTIVATED,
                deactivated_at=datetime.now(UTC),
            )
        )
        deactivated_count = int(getattr(result, "rowcount", 0) or 0)
        await session.execute(
            update(DocumentVersion)
            .where(DocumentVersion.id.in_(version_ids))
            .values(is_active=False)
        )
    document.status = DocumentStatus.DELETED
    document.deleted_at = datetime.now(UTC)
    document.active_version_id = None
    await session.commit()
    return DeletionResponse(
        document_id=document.id,
        status="deleted",
        assertions_deactivated=deactivated_count,
    )
