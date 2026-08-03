from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session
from app.models import (
    Assertion,
    Document,
    DocumentVersion,
    EvidenceSpan,
    ExtractionRun,
    KnowledgeEdge,
    KnowledgeNode,
)
from app.schemas import EdgeSummary, EvidenceResponse

router = APIRouter(prefix="/evidence", tags=["evidence"])


@router.get("/{evidence_id}", response_model=EvidenceResponse)
async def get_evidence(
    evidence_id: uuid.UUID,
    assertion_id: uuid.UUID | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
) -> EvidenceResponse:
    result = await session.execute(
        select(EvidenceSpan, DocumentVersion, Document)
        .join(
            DocumentVersion,
            DocumentVersion.id == EvidenceSpan.document_version_id,
        )
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(EvidenceSpan.id == evidence_id)
    )
    row = result.one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Evidence span not found.")
    evidence, version, document = row

    assertion_statement = select(Assertion).where(Assertion.evidence_span_id == evidence.id)
    if assertion_id is not None:
        assertion_statement = assertion_statement.where(Assertion.id == assertion_id)
    else:
        # A single excerpt may ground both a node mention and a semantic edge.
        # Prefer the edge assertion when callers do not identify the exact
        # assertion so the evidence view can still show a useful relationship.
        assertion_statement = assertion_statement.order_by(
            Assertion.knowledge_edge_id.is_not(None).desc(),
            Assertion.created_at.desc(),
        )
    assertion = await session.scalar(assertion_statement.limit(1))
    if assertion_id is not None and assertion is None:
        raise HTTPException(
            status_code=404,
            detail="Assertion does not exist or is not grounded by this evidence span.",
        )
    graph_path: list[EdgeSummary] = []
    run_metadata = None
    if assertion is not None:
        run = await session.get(ExtractionRun, assertion.extraction_run_id)
        if run is not None:
            run_metadata = {
                "id": str(run.id),
                "stage": run.stage.value,
                "provider": run.provider,
                "model": run.model_id,
                "prompt_version": run.prompt_version,
                "schema_version": run.schema_version,
            }
        if assertion.knowledge_edge_id is not None:
            edge = await session.get(KnowledgeEdge, assertion.knowledge_edge_id)
            if edge is not None:
                source_node = await session.get(KnowledgeNode, edge.source_node_id)
                target_node = await session.get(KnowledgeNode, edge.target_node_id)
                graph_path.append(
                    EdgeSummary(
                        id=edge.id,
                        source_node_id=edge.source_node_id,
                        target_node_id=edge.target_node_id,
                        source_name=(
                            source_node.canonical_name if source_node is not None else None
                        ),
                        target_name=(
                            target_node.canonical_name if target_node is not None else None
                        ),
                        predicate=edge.predicate,
                        raw_predicate=edge.raw_predicate,
                        qualifiers=edge.qualifiers,
                    )
                )

    return EvidenceResponse(
        id=evidence.id,
        document_id=document.id,
        document_version_id=version.id,
        document_title=document.title,
        source_type=document.source_type,
        media_type=document.media_type,
        original_filename=document.original_filename,
        source_uri=document.source_uri,
        content_url=(
            f"/api/documents/{document.id}/content?version_id={version.id}"
            if version.storage_path
            else None
        ),
        version_number=version.version_number,
        page_number=evidence.page_number,
        heading_path=evidence.heading_path,
        char_start=evidence.char_start,
        char_end=evidence.char_end,
        quote=evidence.quote,
        locator=evidence.locator,
        assertion_id=assertion.id if assertion is not None else None,
        assertion_status=assertion.status if assertion is not None else None,
        graph_path=graph_path,
        extraction_run=run_metadata,
    )
