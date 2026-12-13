"""SQL for templates and their versions."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.template import Template, TemplateVersion


class TemplateRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, template_id: uuid.UUID, *, with_versions: bool = True) -> Template | None:
        stmt = select(Template).where(Template.id == template_id)
        if with_versions:
            stmt = stmt.options(selectinload(Template.versions))
        return await self.session.scalar(stmt)

    async def get_by_name(self, name: str) -> Template | None:
        return await self.session.scalar(select(Template).where(Template.name == name))

    async def list_all(self, *, limit: int = 100) -> list[Template]:
        return list(
            (
                await self.session.scalars(
                    select(Template)
                    .options(selectinload(Template.versions))
                    .order_by(Template.created_at.desc())
                    .limit(limit)
                )
            ).all()
        )

    async def get_version(self, version_id: uuid.UUID) -> TemplateVersion | None:
        return await self.session.get(TemplateVersion, version_id)

    async def next_version_number(self, template_id: uuid.UUID) -> int:
        highest = await self.session.scalar(
            select(TemplateVersion.version)
            .where(TemplateVersion.template_id == template_id)
            .order_by(TemplateVersion.version.desc())
            .limit(1)
        )
        return int(highest or 0) + 1

    async def save(self, template: Template | None = None) -> None:
        await self.session.commit()

    async def delete(self, template: Template) -> None:
        await self.session.delete(template)
        await self.session.commit()
