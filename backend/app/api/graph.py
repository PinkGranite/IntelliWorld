from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session
from app.schemas import GraphNeighborhoodQuery, GraphNeighborhoodResponse

router = APIRouter(prefix="/graph", tags=["graph"])


@router.post("/neighborhood", response_model=GraphNeighborhoodResponse)
async def graph_neighborhood(
    request: GraphNeighborhoodQuery,
    session: AsyncSession = Depends(get_session),
) -> GraphNeighborhoodResponse:
    from app.services.graph_query import GraphQueryService

    try:
        result = await GraphQueryService(session).neighborhood(
            [str(item) for item in request.node_ids],
            max_hops=request.max_hops,
            max_nodes=request.max_nodes,
            max_edges=request.max_edges,
        )
        return GraphNeighborhoodResponse.model_validate(result.to_dict())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
