from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_session
from app.models import (
    Document,
    DocumentStatus,
    DocumentVersion,
    QASession,
    QATurn,
    QATurnSearchDocument,
    QATurnSearchTerm,
)
from app.providers import ProviderRegistry
from app.schemas import (
    QAAskRequest,
    QAMaterialScopeItem,
    QAMaterialSuggestion,
    QAMaterialSuggestionList,
    QAResponse,
    QASearchHitResponse,
    QASearchResponse,
    QASessionCreateRequest,
    QASessionDetailResponse,
    QASessionListResponse,
    QASessionSummaryResponse,
    QATurnResponse,
)
from app.services.qa import _search_terms
from app.services.runtime_config import runtime_settings

router = APIRouter(prefix="/qa", tags=["qa"])


@router.post("/ask", response_model=QAResponse)
async def ask_question(
    request: QAAskRequest, session: AsyncSession = Depends(get_session)
) -> QAResponse:
    from app.services.qa import QAService

    try:
        providers = ProviderRegistry.from_settings(runtime_settings(get_settings()))
        result = await QAService(session, providers).ask(
            request.question,
            include_model_prior=request.include_model_prior,
            session_id=request.session_id,
            document_ids=request.document_ids,
        )
        return QAResponse.model_validate(result)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/materials", response_model=QAMaterialSuggestionList)
async def suggest_materials(
    q: str = Query(default="", max_length=500),
    limit: int = Query(default=10, ge=1, le=30),
    session: AsyncSession = Depends(get_session),
) -> QAMaterialSuggestionList:
    """Return READY QA materials using title-only progressive matching."""

    term = q.strip().casefold()
    normalized_title = func.lower(Document.title)
    rank = case(
        (normalized_title == term, 0),
        (normalized_title.startswith(term, autoescape=True), 1),
        else_=2,
    )
    statement = (
        select(Document, DocumentVersion)
        .join(DocumentVersion, DocumentVersion.id == Document.active_version_id)
        .where(
            Document.deleted_at.is_(None),
            Document.status == DocumentStatus.READY,
            DocumentVersion.is_active.is_(True),
        )
    )
    if term:
        statement = statement.where(normalized_title.contains(term, autoescape=True))
    rows = (
        await session.execute(
            statement.order_by(rank, Document.created_at.desc(), Document.id).limit(limit)
        )
    ).all()
    return QAMaterialSuggestionList(
        items=[
            QAMaterialSuggestion(
                document_id=document.id,
                title=document.title,
                document_version_id=version.id,
                version_number=version.version_number,
                source_label=document.original_filename or document.source_uri or document.title,
            )
            for document, version in rows
        ]
    )


@router.get("/turns/{turn_id}", response_model=QATurnResponse)
async def get_turn(
    turn_id: uuid.UUID, session: AsyncSession = Depends(get_session)
) -> QATurnResponse:
    turn = await session.get(QATurn, turn_id)
    if turn is None:
        raise HTTPException(status_code=404, detail="QA turn not found.")
    return _turn_response(turn)


@router.post(
    "/sessions",
    response_model=QASessionSummaryResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_session(
    request: QASessionCreateRequest,
    session: AsyncSession = Depends(get_session),
) -> QASessionSummaryResponse:
    qa_session = QASession(title=request.title.strip() if request.title else None)
    session.add(qa_session)
    await session.commit()
    return QASessionSummaryResponse(
        id=qa_session.id,
        title=qa_session.title,
        turn_count=0,
        created_at=qa_session.created_at,
        updated_at=qa_session.updated_at,
        last_turn_at=None,
    )


@router.get("/sessions", response_model=QASessionListResponse)
async def list_sessions(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> QASessionListResponse:
    turn_count = func.count(QATurn.id)
    last_turn_at = func.max(QATurn.created_at)
    total = int(await session.scalar(select(func.count(QASession.id))) or 0)
    rows = (
        await session.execute(
            select(
                QASession,
                turn_count.label("turn_count"),
                last_turn_at.label("last_turn_at"),
            )
            .outerjoin(QATurn, QATurn.qa_session_id == QASession.id)
            .group_by(QASession.id)
            .order_by(
                last_turn_at.desc().nullslast(),
                QASession.updated_at.desc(),
            )
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return QASessionListResponse(
        items=[
            QASessionSummaryResponse(
                id=qa_session.id,
                title=qa_session.title,
                turn_count=int(count or 0),
                created_at=qa_session.created_at,
                updated_at=qa_session.updated_at,
                last_turn_at=last_at,
            )
            for qa_session, count, last_at in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/sessions/{session_id}", response_model=QASessionDetailResponse)
async def get_session_detail(
    session_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> QASessionDetailResponse:
    qa_session = await session.get(QASession, session_id)
    if qa_session is None:
        raise HTTPException(status_code=404, detail="QA session not found.")
    turns = list(
        (
            await session.scalars(
                select(QATurn)
                .where(QATurn.qa_session_id == session_id)
                .order_by(QATurn.created_at, QATurn.id)
            )
        ).all()
    )
    return QASessionDetailResponse(
        id=qa_session.id,
        title=qa_session.title,
        turn_count=len(turns),
        created_at=qa_session.created_at,
        updated_at=qa_session.updated_at,
        last_turn_at=turns[-1].created_at if turns else None,
        turns=[_turn_response(turn) for turn in turns],
    )


@router.get("/sessions/{session_id}/turns", response_model=list[QATurnResponse])
async def list_session_turns(
    session_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> list[QATurnResponse]:
    if await session.get(QASession, session_id) is None:
        raise HTTPException(status_code=404, detail="QA session not found.")
    turns = (
        await session.scalars(
            select(QATurn)
            .where(QATurn.qa_session_id == session_id)
            .order_by(QATurn.created_at, QATurn.id)
        )
    ).all()
    return [_turn_response(turn) for turn in turns]


@router.get("/search", response_model=QASearchResponse)
async def search_turns(
    q: str = Query(min_length=1, max_length=500),
    limit: int = Query(default=30, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
) -> QASearchResponse:
    terms = sorted(set(_search_terms(q)))
    if not terms:
        return QASearchResponse(items=[], total=0)
    score = func.sum(QATurnSearchTerm.weight)
    rows = (
        await session.execute(
            select(
                QATurn,
                QASession,
                QATurnSearchDocument,
                score.label("score"),
            )
            .join(QATurnSearchTerm, QATurnSearchTerm.turn_id == QATurn.id)
            .join(QATurnSearchDocument, QATurnSearchDocument.turn_id == QATurn.id)
            .join(QASession, QASession.id == QATurn.qa_session_id)
            .where(QATurnSearchTerm.term.in_(terms))
            .group_by(QATurn.id, QASession.id, QATurnSearchDocument.turn_id)
            .order_by(score.desc(), QATurn.created_at.desc())
            .limit(limit)
        )
    ).all()
    items = [
        QASearchHitResponse(
            turn_id=turn.id,
            session_id=turn.qa_session_id,
            session_title=qa_session.title,
            question=turn.question,
            snippet=(document.answer_text or document.conflict_text or turn.question)[
                :320
            ],
            score=float(row_score or 0),
            created_at=turn.created_at,
        )
        for turn, qa_session, document, row_score in rows
    ]
    return QASearchResponse(items=items, total=len(items))


def _turn_response(turn: QATurn) -> QATurnResponse:
    answer = turn.answer_payload or {}
    return QATurnResponse(
        turn_id=turn.id,
        session_id=turn.qa_session_id,
        question=turn.question,
        include_model_prior=turn.include_model_prior,
        status=turn.status.value,
        knowledge_base_answer=answer.get("knowledge_base_answer", turn.knowledge_base_answer),
        conflicts=answer.get("conflicts", turn.conflicts),
        coverage_note=answer.get("coverage_note", turn.coverage_note or ""),
        model_prior_supplement=answer.get("model_prior_supplement", turn.model_prior_supplement),
        retrieved_subgraph=answer.get("retrieved_subgraph", turn.retrieved_subgraph),
        audit=turn.audit_payload,
        material_scope=[
            QAMaterialScopeItem.model_validate(item)
            for item in (turn.material_scope or [])
        ],
        cross_material_synthesis=bool(
            answer.get("cross_material_synthesis")
            or turn.audit_payload.get("cross_material_synthesis")
        ),
        created_at=turn.created_at,
        completed_at=turn.completed_at,
    )
