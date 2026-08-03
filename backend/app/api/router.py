from fastapi import APIRouter

from app.api import (
    config,
    documents,
    evidence,
    graph,
    health,
    import_batches,
    imports,
    jobs,
    qa,
    research_memory,
)

api_router = APIRouter()
api_router.include_router(imports.router)
api_router.include_router(import_batches.router)
api_router.include_router(jobs.router)
api_router.include_router(documents.router)
api_router.include_router(qa.router)
api_router.include_router(research_memory.router)
api_router.include_router(evidence.router)
api_router.include_router(graph.router)
api_router.include_router(config.router)
api_router.include_router(health.router)
