"""Resolution and frozen snapshots for document-scoped QA."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class MaterialScopeItem:
    document_id: str
    title: str
    document_version_id: str
    version_number: int
    selected_order: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class MaterialScope:
    items: tuple[MaterialScopeItem, ...]

    @property
    def document_ids(self) -> tuple[str, ...]:
        return tuple(item.document_id for item in self.items)

    @property
    def document_version_ids(self) -> tuple[str, ...]:
        return tuple(item.document_version_id for item in self.items)

    def to_list(self) -> list[dict[str, Any]]:
        return [item.to_dict() for item in self.items]


class MaterialScopeResolver(Protocol):
    async def resolve(self, document_ids: list[UUID]) -> MaterialScope | None: ...


class SQLAlchemyMaterialScopeResolver:
    def __init__(self, session: Any):
        self.session = session

    async def resolve(self, document_ids: list[UUID]) -> MaterialScope | None:
        if not document_ids:
            return None

        from sqlalchemy import select

        from app import models

        ordered_ids = list(dict.fromkeys(document_ids))
        rows = (
            await self.session.execute(
                select(models.Document, models.DocumentVersion)
                .join(
                    models.DocumentVersion,
                    models.DocumentVersion.id == models.Document.active_version_id,
                )
                .where(models.Document.id.in_(ordered_ids))
            )
        ).all()
        by_id = {document.id: (document, version) for document, version in rows}

        invalid: list[str] = []
        items: list[MaterialScopeItem] = []
        for selected_order, document_id in enumerate(ordered_ids):
            record = by_id.get(document_id)
            if record is None:
                invalid.append(str(document_id))
                continue
            document, version = record
            if (
                document.deleted_at is not None
                or document.status != models.DocumentStatus.READY
                or not version.is_active
                or document.active_version_id != version.id
            ):
                invalid.append(str(document_id))
                continue
            items.append(
                MaterialScopeItem(
                    document_id=str(document.id),
                    title=document.title,
                    document_version_id=str(version.id),
                    version_number=version.version_number,
                    selected_order=selected_order,
                )
            )

        if invalid:
            raise ValueError(
                "Material scope contains unavailable documents: " + ", ".join(invalid)
            )
        return MaterialScope(items=tuple(items))
