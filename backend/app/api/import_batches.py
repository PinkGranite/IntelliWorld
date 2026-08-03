import json
import uuid

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.database import get_session
from app.schemas import ImportBatchListResponse, ImportBatchResponse
from app.services.import_batches import ImportBatchService

router = APIRouter(prefix="/import-batches", tags=["import-batches"])


@router.post(
    "",
    response_model=ImportBatchResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_batch(
    files: list[UploadFile] = File(default=[]),
    urls: str = Form(default="[]"),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> ImportBatchResponse:
    try:
        parsed_urls = json.loads(urls)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=422, detail="urls must be a JSON array") from exc
    if not isinstance(parsed_urls, list) or not all(
        isinstance(url, str) and url.strip() for url in parsed_urls
    ):
        raise HTTPException(status_code=422, detail="urls must contain non-empty strings")

    file_payloads: list[tuple[str, bytes, str | None]] = []
    for upload in files:
        content = await upload.read(settings.max_upload_bytes + 1)
        if len(content) > settings.max_upload_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"{upload.filename or 'file'} exceeds the upload limit",
            )
        file_payloads.append(
            (upload.filename or "upload", content, upload.content_type)
        )
    try:
        result = await ImportBatchService(session, settings).create(
            files=file_payloads,
            urls=[url.strip() for url in parsed_urls],
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ImportBatchResponse.model_validate(result)


@router.get("", response_model=ImportBatchListResponse)
async def list_batches(
    limit: int = Query(default=20, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> ImportBatchListResponse:
    items, total = await ImportBatchService(session, settings).list(limit=limit)
    return ImportBatchListResponse(
        items=[ImportBatchResponse.model_validate(item) for item in items],
        total=total,
    )


@router.get("/{batch_id}", response_model=ImportBatchResponse)
async def get_batch(
    batch_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> ImportBatchResponse:
    try:
        result = await ImportBatchService(session, settings).get(batch_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return ImportBatchResponse.model_validate(result)


@router.post(
    "/items/{item_id}/retry",
    response_model=ImportBatchResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def retry_batch_item(
    item_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> ImportBatchResponse:
    try:
        result = await ImportBatchService(session, settings).retry_item(item_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ImportBatchResponse.model_validate(result)
