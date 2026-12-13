"""Task routes: CRUD, status, comments, activity, dependencies and templates."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import SessionDep
from app.api.security import Principal, PrincipalDep, require_role
from app.models.enums import WRITE_ROLES
from app.schemas.task import (
    TaskActivityRead,
    TaskCommentCreate,
    TaskCommentRead,
    TaskCreate,
    TaskDependencyCreate,
    TaskDetail,
    TaskInstantiate,
    TaskList,
    TaskRead,
    TaskStatusUpdate,
    TaskTemplateCreate,
    TaskTemplateInstantiation,
    TaskTemplateRead,
    TaskUpdate,
)
from app.services.audit import Actor
from app.services.task_service import TaskService

router = APIRouter(prefix="/tasks", tags=["tasks"])
template_router = APIRouter(prefix="/task-templates", tags=["task-templates"])

WriteDep = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]
StatusQuery = Annotated[
    str | None, Query(alias="status", pattern="^(todo|in_progress|blocked|done|cancelled)$")
]


def _actor(principal: Principal) -> Actor:
    return Actor(id=principal.user_id, label=principal.label)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=TaskRead,
    summary="Create a task, optionally for a campaign",
)
async def create_task(payload: TaskCreate, session: SessionDep, principal: WriteDep) -> TaskRead:
    task = await TaskService(session).create(payload, _actor(principal))
    return TaskRead.from_model(task)


@router.get(
    "", response_model=TaskList, summary="List tasks by campaign, status, assignee or overdue"
)
async def list_tasks(
    session: SessionDep,
    principal: PrincipalDep,
    campaign_id: Annotated[uuid.UUID | None, Query()] = None,
    status_filter: StatusQuery = None,
    assignee_id: Annotated[uuid.UUID | None, Query()] = None,
    overdue: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> TaskList:
    items, total = await TaskService(session).list_tasks(
        campaign_id=campaign_id,
        status=status_filter,
        assignee_id=assignee_id,
        overdue=overdue,
        limit=limit,
        offset=offset,
    )
    return TaskList(
        items=[TaskRead.from_model(task) for task in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{task_id}",
    response_model=TaskDetail,
    summary="One task with its dependencies, dependents and comment count",
)
async def get_task(task_id: uuid.UUID, session: SessionDep, principal: PrincipalDep) -> TaskDetail:
    task, depends_on, blocks, comment_count = await TaskService(session).detail(task_id)
    return TaskDetail.build(task, depends_on=depends_on, blocks=blocks, comment_count=comment_count)


@router.patch(
    "/{task_id}",
    response_model=TaskRead,
    summary="Change title, description, priority, assignee or due date",
)
async def update_task(
    task_id: uuid.UUID, payload: TaskUpdate, session: SessionDep, principal: WriteDep
) -> TaskRead:
    task = await TaskService(session).update(task_id, payload, _actor(principal))
    return TaskRead.from_model(task)


@router.post(
    "/{task_id}/status",
    response_model=TaskRead,
    summary="Move the status. done needs every dependency done.",
    responses={409: {"description": "Illegal move, or a dependency is still open"}},
)
async def set_task_status(
    task_id: uuid.UUID, payload: TaskStatusUpdate, session: SessionDep, principal: WriteDep
) -> TaskRead:
    task = await TaskService(session).set_status(task_id, payload.status, _actor(principal))
    return TaskRead.from_model(task)


@router.post(
    "/{task_id}/comments",
    status_code=status.HTTP_201_CREATED,
    response_model=TaskCommentRead,
    summary="Add a comment. Comments cannot be edited.",
)
async def add_comment(
    task_id: uuid.UUID, payload: TaskCommentCreate, session: SessionDep, principal: WriteDep
) -> TaskCommentRead:
    comment = await TaskService(session).add_comment(task_id, payload, _actor(principal))
    return TaskCommentRead.from_model(comment)


@router.get(
    "/{task_id}/comments", response_model=list[TaskCommentRead], summary="Comments, oldest first"
)
async def list_comments(
    task_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> list[TaskCommentRead]:
    rows = await TaskService(session).comments(task_id)
    return [TaskCommentRead.from_model(row) for row in rows]


@router.get(
    "/{task_id}/activity",
    response_model=list[TaskActivityRead],
    summary="Append-only activity log, oldest first",
)
async def list_activity(
    task_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> list[TaskActivityRead]:
    rows = await TaskService(session).activity(task_id)
    return [TaskActivityRead.from_model(row) for row in rows]


@router.post(
    "/{task_id}/dependencies",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Add 'depends on'. A cycle is rejected with its path.",
    responses={409: {"description": "The edge would create a cycle"}},
)
async def add_dependency(
    task_id: uuid.UUID, payload: TaskDependencyCreate, session: SessionDep, principal: WriteDep
) -> Response:
    await TaskService(session).add_dependency(task_id, payload.depends_on_id, _actor(principal))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/{task_id}/dependencies/{depends_on_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a dependency",
)
async def remove_dependency(
    task_id: uuid.UUID,
    depends_on_id: uuid.UUID,
    session: SessionDep,
    principal: WriteDep,
) -> Response:
    await TaskService(session).remove_dependency(task_id, depends_on_id, _actor(principal))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@template_router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=TaskTemplateRead,
    summary="Create a task template. Offsets are days from a base date.",
)
async def create_template(
    payload: TaskTemplateCreate, session: SessionDep, principal: WriteDep
) -> TaskTemplateRead:
    template = await TaskService(session).create_template(payload, _actor(principal))
    return TaskTemplateRead.from_model(template)


@template_router.get("", response_model=list[TaskTemplateRead], summary="List task templates")
async def list_templates(
    session: SessionDep,
    principal: PrincipalDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[TaskTemplateRead]:
    rows = await TaskService(session).list_templates(limit=limit)
    return [TaskTemplateRead.from_model(row) for row in rows]


@template_router.get("/{template_id}", response_model=TaskTemplateRead, summary="One task template")
async def get_template(
    template_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> TaskTemplateRead:
    template = await TaskService(session).get_template(template_id)
    return TaskTemplateRead.from_model(template)


@template_router.post(
    "/{template_id}/instantiate",
    status_code=status.HTTP_201_CREATED,
    response_model=TaskTemplateInstantiation,
    summary="Create the tasks for a campaign, dated from its launch date",
)
async def instantiate_template(
    template_id: uuid.UUID,
    payload: TaskInstantiate,
    session: SessionDep,
    principal: WriteDep,
) -> TaskTemplateInstantiation:
    template, campaign, base, created, skipped = await TaskService(session).instantiate(
        template_id, payload.campaign_id, payload.base_date, _actor(principal)
    )
    return TaskTemplateInstantiation(
        template_id=template.id,
        campaign_id=campaign.id,
        base_date=base,
        created=len(created),
        skipped=skipped,
        tasks=[TaskRead.from_model(task) for task in created],
    )


__all__ = ["router", "template_router"]
