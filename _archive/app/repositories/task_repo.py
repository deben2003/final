"""SQL for tasks, their log rows, dependencies and templates."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.auth import User
from app.models.task import (
    Task,
    TaskActivity,
    TaskComment,
    TaskDependency,
    TaskTemplate,
)

CLOSED_STATUSES = ("done", "cancelled")


class TaskRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # -- tasks ---------------------------------------------------------

    async def get(self, task_id: uuid.UUID) -> Task | None:
        # A select, not session.get: a fresh row refreshes expired server columns.
        return await self.session.scalar(select(Task).where(Task.id == task_id))

    async def get_for_update(self, task_id: uuid.UUID) -> Task | None:
        return await self.session.scalar(
            select(Task)
            .where(Task.id == task_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def list_page(
        self,
        *,
        campaign_id: uuid.UUID | None = None,
        status: str | None = None,
        assignee_id: uuid.UUID | None = None,
        overdue_before: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Task], int]:
        stmt = select(Task)
        count_stmt = select(func.count()).select_from(Task)
        conditions: list[Any] = []
        if campaign_id is not None:
            conditions.append(Task.campaign_id == campaign_id)
        if status is not None:
            conditions.append(Task.status == status)
        if assignee_id is not None:
            conditions.append(Task.assignee_id == assignee_id)
        if overdue_before is not None:
            conditions.append(Task.due_at < overdue_before)
            conditions.append(Task.status.not_in(CLOSED_STATUSES))
        for condition in conditions:
            stmt = stmt.where(condition)
            count_stmt = count_stmt.where(condition)
        total = int(await self.session.scalar(count_stmt) or 0)
        rows = await self.session.scalars(
            stmt.order_by(Task.due_at.asc().nulls_last(), Task.created_at)
            .limit(limit)
            .offset(offset)
        )
        return list(rows.all()), total

    # -- dependencies --------------------------------------------------

    async def all_edges(self) -> dict[uuid.UUID, set[uuid.UUID]]:
        """The whole graph. Small table, one read, used for the cycle check."""
        rows = await self.session.execute(
            select(TaskDependency.task_id, TaskDependency.depends_on_id)
        )
        edges: dict[uuid.UUID, set[uuid.UUID]] = {}
        for task_id, depends_on_id in rows:
            edges.setdefault(task_id, set()).add(depends_on_id)
        return edges

    async def lock_dependencies(self) -> None:
        """Serialise dependency writes so two adds cannot both pass the cycle check."""
        await self.session.execute(text("LOCK TABLE task_dependencies IN EXCLUSIVE MODE"))

    async def dependency_exists(self, task_id: uuid.UUID, depends_on_id: uuid.UUID) -> bool:
        found = await self.session.scalar(
            select(TaskDependency.task_id).where(
                TaskDependency.task_id == task_id,
                TaskDependency.depends_on_id == depends_on_id,
            )
        )
        return found is not None

    async def delete_dependency(self, task_id: uuid.UUID, depends_on_id: uuid.UUID) -> None:
        await self.session.execute(
            delete(TaskDependency).where(
                TaskDependency.task_id == task_id,
                TaskDependency.depends_on_id == depends_on_id,
            )
        )

    async def dependencies_of(self, task_id: uuid.UUID) -> list[Task]:
        return list(
            (
                await self.session.scalars(
                    select(Task)
                    .join(TaskDependency, TaskDependency.depends_on_id == Task.id)
                    .where(TaskDependency.task_id == task_id)
                    .order_by(Task.created_at, Task.id)
                )
            ).all()
        )

    async def dependents_of(self, task_id: uuid.UUID) -> list[Task]:
        return list(
            (
                await self.session.scalars(
                    select(Task)
                    .join(TaskDependency, TaskDependency.task_id == Task.id)
                    .where(TaskDependency.depends_on_id == task_id)
                    .order_by(Task.created_at, Task.id)
                )
            ).all()
        )

    async def open_dependencies(self, task_id: uuid.UUID) -> list[Task]:
        return [row for row in await self.dependencies_of(task_id) if row.status != "done"]

    # -- comments and activity ----------------------------------------

    async def comments(self, task_id: uuid.UUID) -> list[TaskComment]:
        return list(
            (
                await self.session.scalars(
                    select(TaskComment)
                    .where(TaskComment.task_id == task_id)
                    .order_by(TaskComment.created_at, TaskComment.id)
                )
            ).all()
        )

    async def comment_count(self, task_id: uuid.UUID) -> int:
        return (
            await self.session.scalar(
                select(func.count()).select_from(TaskComment).where(TaskComment.task_id == task_id)
            )
        ) or 0

    async def activity(self, task_id: uuid.UUID) -> list[TaskActivity]:
        return list(
            (
                await self.session.scalars(
                    select(TaskActivity)
                    .where(TaskActivity.task_id == task_id)
                    .order_by(TaskActivity.created_at, TaskActivity.id)
                )
            ).all()
        )

    # -- templates -----------------------------------------------------

    async def get_template(self, template_id: uuid.UUID) -> TaskTemplate | None:
        return await self.session.scalar(
            select(TaskTemplate)
            .options(selectinload(TaskTemplate.items))
            .where(TaskTemplate.id == template_id)
        )

    async def template_by_name(self, name: str) -> TaskTemplate | None:
        return await self.session.scalar(
            select(TaskTemplate).where(func.lower(TaskTemplate.name) == name.strip().lower())
        )

    async def list_templates(self, *, limit: int = 100) -> list[TaskTemplate]:
        return list(
            (
                await self.session.scalars(
                    select(TaskTemplate)
                    .options(selectinload(TaskTemplate.items))
                    .order_by(TaskTemplate.created_at.desc())
                    .limit(limit)
                )
            ).all()
        )

    async def template_titles(self, campaign_id: uuid.UUID, template_id: uuid.UUID) -> set[str]:
        rows = await self.session.scalars(
            select(Task.title).where(
                Task.campaign_id == campaign_id, Task.template_id == template_id
            )
        )
        return set(rows.all())

    # -- users ---------------------------------------------------------

    async def user_exists(self, user_id: uuid.UUID) -> bool:
        found = await self.session.scalar(
            select(User.id).where(User.id == user_id, User.is_active.is_(True))
        )
        return found is not None
