import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session
from app.schemas import (
    ResearchMemoryOverviewResponse,
    ResearchMemoryTopicResponse,
    ResearchMemoryTraitResponse,
    ResearchMemoryTraitUpdateRequest,
)
from app.services.research_memory import ResearchMemoryService

router = APIRouter(prefix="/research-memory", tags=["research-memory"])


@router.get("", response_model=ResearchMemoryOverviewResponse)
async def get_overview(
    session: AsyncSession = Depends(get_session),
) -> ResearchMemoryOverviewResponse:
    service = ResearchMemoryService(session)
    overview = await service.overview()
    if overview["snapshot"] is None:
        overview = await service.refresh()
    return ResearchMemoryOverviewResponse.model_validate(overview)


@router.get("/topics", response_model=list[ResearchMemoryTopicResponse])
async def list_topics(
    session: AsyncSession = Depends(get_session),
) -> list[ResearchMemoryTopicResponse]:
    return [
        ResearchMemoryTopicResponse.model_validate(item)
        for item in await ResearchMemoryService(session).list_topics()
    ]


@router.get("/traits", response_model=list[ResearchMemoryTraitResponse])
async def list_traits(
    session: AsyncSession = Depends(get_session),
) -> list[ResearchMemoryTraitResponse]:
    return [
        ResearchMemoryTraitResponse.model_validate(item)
        for item in await ResearchMemoryService(session).list_traits()
    ]


@router.patch("/traits/{trait_id}", response_model=ResearchMemoryTraitResponse)
async def update_trait(
    trait_id: uuid.UUID,
    request: ResearchMemoryTraitUpdateRequest,
    session: AsyncSession = Depends(get_session),
) -> ResearchMemoryTraitResponse:
    try:
        result = await ResearchMemoryService(session).update_trait(
            trait_id,
            label=request.label,
            summary=request.summary,
            status=request.status,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ResearchMemoryTraitResponse.model_validate(result)


@router.delete("/traits/{trait_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_trait(
    trait_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> Response:
    try:
        await ResearchMemoryService(session).delete_trait(trait_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/refresh", response_model=ResearchMemoryOverviewResponse)
async def refresh_memory(
    session: AsyncSession = Depends(get_session),
) -> ResearchMemoryOverviewResponse:
    return ResearchMemoryOverviewResponse.model_validate(
        await ResearchMemoryService(session).refresh()
    )
