"""Tasks: status rules, comments, activity, dependencies and templates."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError, ValidationFailedError
from app.models.campaign import Campaign
from app.models.task import (
    TASK_TRANSITIONS,
    Task,
    TaskActivity,
    TaskComment,
    TaskDependency,
    TaskStatus,
    TaskTemplate,
    TaskTemplateItem,
    can_transition,
)
from app.repositories.campaign_repo import CampaignRepository
from app.repositories.task_repo import TaskRepository
from app.schemas.task import (
    TaskCommentCreate,
    TaskCreate,
    TaskTemplateCreate,
    TaskTemplateItemInput,
    TaskUpdate,
)
from app.services.audit import SYSTEM_ACTOR, Actor


def dependency_path(
    edges: dict[uuid.UUID, set[uuid.UUID]], start: uuid.UUID, target: uuid.UUID
) -> list[uuid.UUID] | None:
    """Shortest chain from `start` to `target` following "depends on" edges."""
    parents: dict[uuid.UUID, uuid.UUID | None] = {start: None}
    queue = [start]
    while queue:
        node = queue.pop(0)
        if node == target:
            path: list[uuid.UUID] = []
            cursor: uuid.UUID | None = node
            while cursor is not None:
                path.append(cursor)
                cursor = parents[cursor]
            return list(reversed(path))
        for nxt in sorted(edges.get(node, ()), key=str):
            if nxt not in parents:
                parents[nxt] = node
                queue.append(nxt)
    return None


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


class TaskService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = TaskRepository(session)
        self.campaigns = CampaignRepository(session)

    # -- reads ---------------------------------------------------------

    async def get(self, task_id: uuid.UUID) -> Task:
        task = await self.repo.get(task_id)
        if task is None:
            raise NotFoundError("Task not found.", code="TASK_NOT_FOUND")
        return task

    async def detail(self, task_id: uuid.UUID) -> tuple[Task, list[Task], list[Task], int]:
        task = await self.get(task_id)
        return (
            task,
            await self.repo.dependencies_of(task_id),
            await self.repo.dependents_of(task_id),
            await self.repo.comment_count(task_id),
        )

    async def list_tasks(
        self,
        *,
        campaign_id: uuid.UUID | None = None,
        status: str | None = None,
        assignee_id: uuid.UUID | None = None,
        overdue: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Task], int]:
        return await self.repo.list_page(
            campaign_id=campaign_id,
            status=status,
            assignee_id=assignee_id,
            overdue_before=datetime.now(UTC) if overdue else None,
            limit=limit,
            offset=offset,
        )

    async def comments(self, task_id: uuid.UUID) -> list[TaskComment]:
        await self.get(task_id)
        return await self.repo.comments(task_id)

    async def activity(self, task_id: uuid.UUID) -> list[TaskActivity]:
        await self.get(task_id)
        return await self.repo.activity(task_id)

    # -- writes --------------------------------------------------------

    async def create(self, payload: TaskCreate, actor: Actor | None) -> Task:
        if payload.campaign_id is not None:
            await self._ensure_campaign(payload.campaign_id)
        await self._ensure_assignee(payload.assignee_id)
        task = Task(
            title=payload.title.strip(),
            description=payload.description,
            campaign_id=payload.campaign_id,
            priority=payload.priority,
            assignee_id=payload.assignee_id,
            due_at=_aware(payload.due_at) if payload.due_at else None,
            status=TaskStatus.TODO.value,
            created_by=actor.id if actor else None,
        )
        self.session.add(task)
        await self.session.flush()
        self._log(task.id, actor, "created", {"title": task.title, "status": task.status})
        await self.session.commit()
        return await self.get(task.id)

    async def update(self, task_id: uuid.UUID, payload: TaskUpdate, actor: Actor | None) -> Task:
        task = await self.get(task_id)
        fields = payload.model_fields_set
        if "assignee_id" in fields:
            await self._ensure_assignee(payload.assignee_id)
            task.assignee_id = payload.assignee_id
        if "title" in fields and payload.title:
            task.title = payload.title.strip()
        if "description" in fields:
            task.description = payload.description
        if "priority" in fields and payload.priority is not None:
            task.priority = payload.priority
        if "due_at" in fields:
            task.due_at = _aware(payload.due_at) if payload.due_at else None

        if fields:
            self._log(task.id, actor, "updated", {"fields": sorted(fields)})
        await self.session.commit()
        return await self.get(task.id)

    async def set_status(self, task_id: uuid.UUID, target: str, actor: Actor | None) -> Task:
        task = await self.get_for_update(task_id)
        try:
            wanted = TaskStatus(target)
        except ValueError as exc:
            raise ValidationFailedError(
                "Unknown task status.", code="TASK_STATUS_UNKNOWN", details={"status": target}
            ) from exc

        if task.status == wanted.value:
            return task
        if not can_transition(task.status, wanted):
            allowed = sorted(status.value for status in TASK_TRANSITIONS[TaskStatus(task.status)])
            raise ConflictError(
                f"A task cannot move from {task.status} to {wanted.value}.",
                code="TASK_INVALID_TRANSITION",
                details={"from": task.status, "to": wanted.value, "allowed": allowed},
            )

        if wanted is TaskStatus.DONE:
            open_rows = await self.repo.open_dependencies(task.id)
            if open_rows:
                raise ConflictError(
                    "The task cannot be done before its dependencies are done.",
                    code="TASK_DEPENDENCIES_OPEN",
                    details={
                        "open": [
                            {"id": str(row.id), "title": row.title, "status": row.status}
                            for row in open_rows
                        ]
                    },
                )

        previous = task.status
        task.status = wanted.value
        task.completed_at = datetime.now(UTC) if wanted is TaskStatus.DONE else None
        self._log(
            task.id,
            actor,
            "status_changed",
            {"from": previous, "to": wanted.value},
        )
        await self.session.commit()
        return await self.get(task.id)

    async def add_comment(
        self, task_id: uuid.UUID, payload: TaskCommentCreate, actor: Actor | None
    ) -> TaskComment:
        task = await self.get(task_id)
        who = actor or SYSTEM_ACTOR
        comment = TaskComment(
            task_id=task.id, author_id=who.id, author_label=who.label, body=payload.body.strip()
        )
        self.session.add(comment)
        self._log(task.id, actor, "commented", {"preview": comment.body[:80]})
        await self.session.commit()
        await self.session.refresh(comment)
        return comment

    async def add_dependency(
        self, task_id: uuid.UUID, depends_on_id: uuid.UUID, actor: Actor | None
    ) -> None:
        task = await self.get(task_id)
        other = await self.get(depends_on_id)
        if depends_on_id == task_id:
            raise ValidationFailedError(
                "A task cannot depend on itself.", code="TASK_SELF_DEPENDENCY"
            )
        if task.campaign_id is not None and other.campaign_id != task.campaign_id:
            raise ValidationFailedError(
                "Dependencies must stay inside one campaign.",
                code="TASK_DEPENDENCY_OTHER_CAMPAIGN",
            )
        if await self.repo.dependency_exists(task_id, depends_on_id):
            return

        await self.repo.lock_dependencies()
        edges = await self.repo.all_edges()
        path = dependency_path(edges, depends_on_id, task_id)
        if path is not None:
            raise ConflictError(
                "This dependency would make a cycle.",
                code="TASK_DEPENDENCY_CYCLE",
                details={"path": [str(task_id), *[str(row) for row in path]]},
            )

        self.session.add(TaskDependency(task_id=task_id, depends_on_id=depends_on_id))
        self._log(task.id, actor, "dependency_added", {"depends_on_id": str(depends_on_id)})
        await self.session.commit()

    async def remove_dependency(
        self, task_id: uuid.UUID, depends_on_id: uuid.UUID, actor: Actor | None
    ) -> None:
        task = await self.get(task_id)
        if not await self.repo.dependency_exists(task_id, depends_on_id):
            raise NotFoundError("That dependency does not exist.", code="TASK_DEPENDENCY_NOT_FOUND")
        await self.repo.delete_dependency(task_id, depends_on_id)
        self._log(task.id, actor, "dependency_removed", {"depends_on_id": str(depends_on_id)})
        await self.session.commit()

    # -- templates -----------------------------------------------------

    async def create_template(
        self, payload: TaskTemplateCreate, actor: Actor | None
    ) -> TaskTemplate:
        if await self.repo.template_by_name(payload.name) is not None:
            raise ConflictError(
                "A task template with this name already exists.", code="TASK_TEMPLATE_NAME_CONFLICT"
            )
        titles = [item.title.strip().lower() for item in payload.items]
        if len(set(titles)) != len(titles):
            raise ValidationFailedError(
                "Template item titles must be unique.", code="TASK_TEMPLATE_DUPLICATE_ITEM"
            )

        template = TaskTemplate(
            name=payload.name.strip(),
            description=payload.description,
            created_by=actor.id if actor else None,
        )
        template.items = [
            self._template_item(item, position) for position, item in enumerate(payload.items)
        ]
        self.session.add(template)
        await self.session.commit()
        return await self.get_template(template.id)

    async def get_template(self, template_id: uuid.UUID) -> TaskTemplate:
        template = await self.repo.get_template(template_id)
        if template is None:
            raise NotFoundError("Task template not found.", code="TASK_TEMPLATE_NOT_FOUND")
        return template

    async def list_templates(self, *, limit: int = 100) -> list[TaskTemplate]:
        return await self.repo.list_templates(limit=limit)

    async def instantiate(
        self,
        template_id: uuid.UUID,
        campaign_id: uuid.UUID,
        base_date: datetime | None,
        actor: Actor | None,
    ) -> tuple[TaskTemplate, Campaign, datetime, list[Task], int]:
        """Create one task per item, dated from the base date.

        The base date is the campaign launch date, because the work is planned
        around it. A draft campaign falls back to its schedule, then to now.
        """
        template = await self.get_template(template_id)
        campaign = await self._ensure_campaign(campaign_id)
        base = self._base_date(campaign, base_date)

        existing = await self.repo.template_titles(campaign.id, template.id)
        created: list[Task] = []
        for item in sorted(template.items, key=lambda row: row.position):
            if item.title in existing:
                continue
            due_at = base + timedelta(days=item.due_offset_days)
            task = Task(
                title=item.title,
                description=item.description,
                campaign_id=campaign.id,
                template_id=template.id,
                priority=item.priority,
                due_at=due_at,
                status=TaskStatus.TODO.value,
                created_by=actor.id if actor else None,
            )
            self.session.add(task)
            await self.session.flush()
            self._log(
                task.id,
                actor,
                "instantiated",
                {"template_id": str(template.id), "due_at": due_at.isoformat()},
            )
            created.append(task)

        skipped = len(template.items) - len(created)
        await self.session.commit()
        rows = [await self.get(task.id) for task in created]
        return template, campaign, base, rows, skipped

    # -- helpers -------------------------------------------------------

    async def get_for_update(self, task_id: uuid.UUID) -> Task:
        task = await self.repo.get_for_update(task_id)
        if task is None:
            raise NotFoundError("Task not found.", code="TASK_NOT_FOUND")
        return task

    async def _ensure_campaign(self, campaign_id: uuid.UUID) -> Campaign:
        campaign = await self.campaigns.get(campaign_id)
        if campaign is None:
            raise NotFoundError("Campaign not found.", code="CAMPAIGN_NOT_FOUND")
        return campaign

    async def _ensure_assignee(self, assignee_id: uuid.UUID | None) -> None:
        if assignee_id is None:
            return
        if not await self.repo.user_exists(assignee_id):
            raise ValidationFailedError(
                "The assignee is not an active user.", code="TASK_ASSIGNEE_UNKNOWN"
            )

    @staticmethod
    def _base_date(campaign: Campaign, explicit: datetime | None) -> datetime:
        if explicit is not None:
            return _aware(explicit)
        if campaign.launched_at is not None:
            return _aware(campaign.launched_at)
        if campaign.scheduled_at is not None:
            return _aware(campaign.scheduled_at)
        return datetime.now(UTC)

    @staticmethod
    def _template_item(item: TaskTemplateItemInput, position: int) -> TaskTemplateItem:
        return TaskTemplateItem(
            title=item.title.strip(),
            description=item.description,
            priority=item.priority,
            due_offset_days=item.due_offset_days,
            position=position,
        )

    def _log(
        self,
        task_id: uuid.UUID,
        actor: Actor | None,
        kind: str,
        detail: dict[str, Any] | None = None,
    ) -> None:
        who = actor or SYSTEM_ACTOR
        self.session.add(
            TaskActivity(
                task_id=task_id,
                actor_id=who.id,
                actor_label=who.label,
                kind=kind,
                detail=detail or {},
            )
        )


__all__ = ["TaskService", "dependency_path"]
