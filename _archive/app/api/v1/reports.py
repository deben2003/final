"""Report routes: request one, list them, download the CSV."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status
from fastapi.responses import FileResponse

from app.api.deps import SessionDep
from app.api.security import Principal, PrincipalDep, require_role
from app.models.enums import WRITE_ROLES
from app.schemas.report import ReportCreate, ReportCreated, ReportRead
from app.services.audit import Actor
from app.services.report_service import ReportService

router = APIRouter(prefix="/reports", tags=["reports"])

WriteDep = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ReportCreated,
    summary="Start a campaign summary report. Roles: admin, manager, marketer.",
)
async def create_report(
    payload: ReportCreate,
    background: BackgroundTasks,
    session: SessionDep,
    principal: WriteDep,
) -> ReportCreated:
    actor = Actor(id=principal.user_id, label=principal.label)
    service = ReportService(session)
    report = await service.create(payload, actor)
    background.add_task(service.run, report.id)
    return ReportCreated(id=report.id, status=report.status)


@router.get("", response_model=list[ReportRead], summary="Recent reports")
async def list_reports(
    session: SessionDep,
    principal: PrincipalDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ReportRead]:
    rows = await ReportService(session).list_reports(limit=limit)
    return [ReportRead.from_model(row) for row in rows]


@router.get("/{report_id}", response_model=ReportRead, summary="One report and its status")
async def get_report(
    report_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> ReportRead:
    return ReportRead.from_model(await ReportService(session).get(report_id))


@router.get(
    "/{report_id}/download",
    summary="Download the report CSV",
    response_class=FileResponse,
    responses={409: {"description": "The report is not ready"}},
)
async def download_report(
    report_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> FileResponse:
    path = await ReportService(session).download_path(report_id)
    return FileResponse(path, media_type="text/csv", filename=f"report-{report_id}.csv")
