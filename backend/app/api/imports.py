from dataclasses import asdict, is_dataclass
from typing import Any, cast

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.database import get_session
from app.schemas import ImportResult, URLImportRequest

router = APIRouter(prefix="/imports", tags=["imports"])


def _result_payload(result: Any) -> dict[str, Any]:
    if hasattr(result, "model_dump"):
        return cast(dict[str, Any], result.model_dump())
    if is_dataclass(result) and not isinstance(result, type):
        return asdict(result)
    if isinstance(result, dict):
        return result
    return {
        key: getattr(result, key)
        for key in (
            "job_id",
            "document_id",
            "document_version_id",
            "status",
            "duplicate",
            "message",
        )
        if hasattr(result, key)
    }


@router.post("/file", response_model=ImportResult, status_code=status.HTTP_202_ACCEPTED)
async def import_file(
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> ImportResult:
    content = await file.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File exceeds the {settings.max_upload_bytes}-byte limit.",
        )
    if not content:
        raise HTTPException(status_code=422, detail="Uploaded file is empty.")

    from app.services.ingestion import IngestionService

    try:
        result = await IngestionService(session, settings).enqueue_file(
            filename=file.filename or "upload",
            content=content,
            media_type=file.content_type,
        )
        return ImportResult.model_validate(_result_payload(result))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/url", response_model=ImportResult, status_code=status.HTTP_202_ACCEPTED)
async def import_url(
    request: URLImportRequest,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> ImportResult:
    from app.services.ingestion import IngestionService

    try:
        result = await IngestionService(session, settings).enqueue_url(str(request.url))
        return ImportResult.model_validate(_result_payload(result))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
