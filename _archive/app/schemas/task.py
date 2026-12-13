"""Task requests and responses."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.task import Task, TaskActivity, TaskComment, TaskTemplate, TaskTemplateItem

Priority = Literal["low", "medium", "high"]
TaskStatusName = Literal["todo", "in_progress", "blocked", "done", "cancelled"]


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    campaign_id: uuid.UUID | None = None
    priority: Priority = "medium"
    assignee_id: uuid.UUID | None = None
    due_at: datetime | None = None


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    priority: Priority | None = None
    assignee_id: uuid.UUID | None = None
    due_at: datetime | None = None


class TaskStatusUpdate(BaseModel):
    status: TaskStatusName


class TaskCommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


class TaskDependencyCreate(BaseModel):
    depends_on_id: uuid.UUID


class TaskTemplateItemInput(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    priority: Priority = "medium"
    due_offset_days: int = Field(default=0, ge=-365, le=365)


class TaskTemplateCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=5000)
    items: list[TaskTemplateItemInput] = Field(min_length=1, max_length=50)


class TaskInstantiate(BaseModel):
    campaign_id: uuid.UUID
    base_date: datetime | None = None


class TaskRead(BaseModel):
    id: uuid.UUID
    campaign_id: uuid.UUID | None
    template_id: uuid.UUID | None
    title: str
    description: str | None
    status: str
    priority: str
    assignee_id: uuid.UUID | None
    due_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(cls, task: Task) -> TaskRead:
        return cls(
            id=task.id,
            campaign_id=task.campaign_id,
            template_id=task.template_id,
            title=task.title,
            description=task.description,
            status=task.status,
            priority=task.priority,
            assignee_id=task.assignee_id,
            due_at=task.due_at,
            completed_at=task.completed_at,
            created_at=task.created_at,
            updated_at=task.updated_at,
        )


class TaskLink(BaseModel):
    id: uuid.UUID
    title: str
    status: str


class TaskDetail(TaskRead):
    depends_on: list[TaskLink]
    blocks: list[TaskLink]
    comment_count: int

    @classmethod
    def build(
        cls,
        task: Task,
        *,
        depends_on: list[Task],
        blocks: list[Task],
        comment_count: int,
    ) -> TaskDetail:
        base = TaskRead.from_model(task)
        return cls(
            **base.model_dump(),
            depends_on=[
                TaskLink(id=row.id, title=row.title, status=row.status) for row in depends_on
            ],
            blocks=[TaskLink(id=row.id, title=row.title, status=row.status) for row in blocks],
            comment_count=comment_count,
        )


class TaskList(BaseModel):
    items: list[TaskRead]
    total: int
    limit: int
    offset: int


class TaskCommentRead(BaseModel):
    id: uuid.UUID
    task_id: uuid.UUID
    author_id: uuid.UUID | None
    author_label: str
    body: str
    created_at: datetime

    @classmethod
    def from_model(cls, comment: TaskComment) -> TaskCommentRead:
        return cls(
            id=comment.id,
            task_id=comment.task_id,
            author_id=comment.author_id,
            author_label=comment.author_label,
            body=comment.body,
            created_at=comment.created_at,
        )


class TaskActivityRead(BaseModel):
    id: uuid.UUID
    task_id: uuid.UUID
    actor_id: uuid.UUID | None
    actor_label: str
    kind: str
    detail: dict[str, object]
    created_at: datetime

    @classmethod
    def from_model(cls, activity: TaskActivity) -> TaskActivityRead:
        return cls(
            id=activity.id,
            task_id=activity.task_id,
            actor_id=activity.actor_id,
            actor_label=activity.actor_label,
            kind=activity.kind,
            detail=activity.detail,
            created_at=activity.created_at,
        )


class TaskTemplateItemRead(BaseModel):
    id: uuid.UUID
    title: str
    description: str | None
    priority: str
    due_offset_days: int
    position: int

    @classmethod
    def from_model(cls, item: TaskTemplateItem) -> TaskTemplateItemRead:
        return cls(
            id=item.id,
            title=item.title,
            description=item.description,
            priority=item.priority,
            due_offset_days=item.due_offset_days,
            position=item.position,
        )


class TaskTemplateRead(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    items: list[TaskTemplateItemRead]
    created_at: datetime

    @classmethod
    def from_model(cls, template: TaskTemplate) -> TaskTemplateRead:
        return cls(
            id=template.id,
            name=template.name,
            description=template.description,
            items=[
                TaskTemplateItemRead.from_model(item)
                for item in sorted(template.items, key=lambda row: row.position)
            ],
            created_at=template.created_at,
        )


class TaskTemplateInstantiation(BaseModel):
    template_id: uuid.UUID
    campaign_id: uuid.UUID
    base_date: datetime
    created: int
    skipped: int
    tasks: list[TaskRead]
