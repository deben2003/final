"""CSV import routes. The upload returns at once; parsing runs as a job."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, File, UploadFile, status
from fastapi.responses import FileResponse

from app.api.deps import SessionDep
from app.api.security import Principal, PrincipalDep, require_role
from app.models.enums import WRITE_ROLES
from app.schemas.import_job import ImportJobCreated, ImportJobRead
from app.services import import_service
from app.services.audit import Actor
from app.services.import_service import ImportService

router = APIRouter(prefix="/imports", tags=["imports"])

WriteDep = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ImportJobCreated,
    summary="Upload a customer CSV. Returns a job id at once.",
    responses={422: {"description": "File is too large or unreadable"}},
)
async def create_import(
    background: BackgroundTasks,
    session: SessionDep,
    principal: WriteDep,
    file: Annotated[UploadFile, File(description="CSV with an email column")],
) -> ImportJobCreated:
    actor = Actor(id=principal.user_id, label=principal.label)
    job = await ImportService(session).create_job(file, actor)
    background.add_task(import_service.process_import_job, job.id)
    return ImportJobCreated(id=job.id, status=job.status, filename=job.filename)


@router.get("", response_model=list[ImportJobRead], summary="List recent imports")
async def list_imports(
    session: SessionDep, principal: PrincipalDep, limit: int = 50
) -> list[ImportJobRead]:
    service = ImportService(session)
    jobs = await service.list_jobs(limit=max(1, min(limit, 200)))
    return [ImportJobRead.from_model(job) for job in jobs]


@router.get("/{job_id}", response_model=ImportJobRead, summary="Job status and counts")
async def get_import(
    job_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> ImportJobRead:
    return ImportJobRead.from_model(await ImportService(session).get(job_id))


@router.get(
    "/{job_id}/errors.csv",
    summary="Download the error report",
    response_class=FileResponse,
    responses={404: {"description": "No error rows for this job"}},
)
async def download_errors(
    job_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> FileResponse:
    path = await ImportService(session).error_report(job_id)
    return FileResponse(path, media_type="text/csv", filename=f"import-{job_id}-errors.csv")
