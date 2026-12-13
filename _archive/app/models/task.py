"""Tasks, comments, an append-only activity log, dependencies and templates."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    DDL,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    event,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


def _now() -> datetime:
    """Stamp in the app, so rows written in one transaction still have an order."""
    return datetime.now(UTC)


class TaskStatus(StrEnum):
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    DONE = "done"
    CANCELLED = "cancelled"


# The only place that knows which status moves are legal.
TASK_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.TODO: frozenset(
        {
            TaskStatus.IN_PROGRESS,
            TaskStatus.BLOCKED,
            TaskStatus.DONE,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.IN_PROGRESS: frozenset(
        {
            TaskStatus.TODO,
            TaskStatus.BLOCKED,
            TaskStatus.DONE,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.BLOCKED: frozenset({TaskStatus.TODO, TaskStatus.IN_PROGRESS, TaskStatus.CANCELLED}),
    TaskStatus.DONE: frozenset({TaskStatus.IN_PROGRESS, TaskStatus.CANCELLED}),
    TaskStatus.CANCELLED: frozenset({TaskStatus.TODO}),
}

TASK_STATUSES = tuple(status.value for status in TaskStatus)
TASK_PRIORITIES = ("low", "medium", "high")


def can_transition(current: str, target: TaskStatus) -> bool:
    try:
        source = TaskStatus(current)
    except ValueError:
        return False
    return target in TASK_TRANSITIONS[source]


class Task(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "tasks"

    campaign_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE")
    )
    template_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("task_templates.id", ondelete="SET NULL")
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="todo")
    priority: Mapped[str] = mapped_column(String(8), nullable=False, default="medium")
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column()

    comments: Mapped[list[TaskComment]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )
    dependencies: Mapped[list[TaskDependency]] = relationship(
        foreign_keys="TaskDependency.task_id",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('todo', 'in_progress', 'blocked', 'done', 'cancelled')",
            name="status_valid",
        ),
        CheckConstraint("priority IN ('low', 'medium', 'high')", name="priority_valid"),
        # One row per template item and campaign, so applying a template twice is safe.
        Index(
            "uq_tasks_campaign_template_title",
            "campaign_id",
            "template_id",
            "title",
            unique=True,
            postgresql_where=text("template_id IS NOT NULL"),
        ),
        Index("ix_tasks_campaign_status", "campaign_id", "status"),
        Index("ix_tasks_assignee_status", "assignee_id", "status"),
        Index("ix_tasks_due_at", "due_at"),
        Index("ix_tasks_created_at", "created_at"),
    )


class TaskComment(Base):
    """A note on a task. Written once, never edited."""

    __tablename__ = "task_comments"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    author_label: Mapped[str] = mapped_column(String(120), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, server_default=func.now(), nullable=False
    )

    task: Mapped[Task] = relationship(back_populates="comments")

    __table_args__ = (Index("ix_task_comments_task_created", "task_id", "created_at"),)


class TaskActivity(Base):
    """Append-only log. A database trigger rejects UPDATE and DELETE."""

    __tablename__ = "task_activity"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column()
    actor_label: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, server_default=func.now(), nullable=False
    )

    __table_args__ = (Index("ix_task_activity_task_created", "task_id", "created_at"),)


# Two statements, because the async driver prepares one statement per call.
APPEND_ONLY_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION task_activity_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'task_activity is append-only, operation rejected';
END;
$$ LANGUAGE plpgsql
"""

APPEND_ONLY_TRIGGER_SQL = """
CREATE TRIGGER trg_task_activity_append_only
BEFORE UPDATE OR DELETE ON task_activity
FOR EACH ROW EXECUTE FUNCTION task_activity_append_only()
"""

# So a database built by create_all, such as the test one, has the same guard
# as one built by Alembic. The migration adds the trigger itself.
for _statement in (APPEND_ONLY_FUNCTION_SQL, APPEND_ONLY_TRIGGER_SQL):
    event.listen(
        TaskActivity.__table__,
        "after_create",
        DDL(_statement).execute_if(dialect="postgresql"),
    )


class TaskDependency(Base):
    """`task_id` cannot be done before `depends_on_id` is done."""

    __tablename__ = "task_dependencies"

    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    depends_on_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        PrimaryKeyConstraint("task_id", "depends_on_id", name="pk_task_dependencies"),
        CheckConstraint("task_id <> depends_on_id", name="no_self_dependency"),
        Index("ix_task_dependencies_depends_on", "depends_on_id"),
    )


class TaskTemplate(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A named checklist. Items carry an offset in days from a base date."""

    __tablename__ = "task_templates"

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column()

    items: Mapped[list[TaskTemplateItem]] = relationship(
        back_populates="template", cascade="all, delete-orphan", lazy="selectin"
    )

    __table_args__ = (UniqueConstraint("name", name="uq_task_templates_name"),)


class TaskTemplateItem(Base):
    __tablename__ = "task_template_items"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("task_templates.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(8), nullable=False, default="medium")
    # Negative is allowed: some work starts before the launch date.
    due_offset_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    template: Mapped[TaskTemplate] = relationship(back_populates="items")

    __table_args__ = (
        UniqueConstraint("template_id", "title", name="uq_task_template_items_template_id_title"),
        CheckConstraint("due_offset_days >= -365 AND due_offset_days <= 365", name="offset_valid"),
        CheckConstraint("priority IN ('low', 'medium', 'high')", name="priority_valid"),
    )


__all__ = [
    "APPEND_ONLY_FUNCTION_SQL",
    "APPEND_ONLY_TRIGGER_SQL",
    "TASK_PRIORITIES",
    "TASK_STATUSES",
    "TASK_TRANSITIONS",
    "Task",
    "TaskActivity",
    "TaskComment",
    "TaskDependency",
    "TaskStatus",
    "TaskTemplate",
    "TaskTemplateItem",
    "can_transition",
]
