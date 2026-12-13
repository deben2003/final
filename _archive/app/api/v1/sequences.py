"""Sequence routes: create, enroll, list, and advance due enrollments."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import SessionDep
from app.api.security import Principal, PrincipalDep, require_role
from app.models.enums import MANAGER_ROLES, WRITE_ROLES
from app.schemas.sequence import (
    AdvanceResultRead,
    EnrollmentCreate,
    EnrollmentList,
    EnrollmentRead,
    EnrollmentStop,
    SequenceCreate,
    SequenceRead,
)
from app.services.audit import Actor
from app.services.sequence_service import SequenceService

router = APIRouter(prefix="/sequences", tags=["sequences"])

WriteDep = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]
ManagerDep = Annotated[Principal, Depends(require_role(*MANAGER_ROLES))]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SequenceRead,
    summary="Create a sequence from ordered steps",
)
async def create_sequence(
    payload: SequenceCreate, session: SessionDep, principal: WriteDep
) -> SequenceRead:
    actor = Actor(id=principal.user_id, label=principal.label)
    sequence = await SequenceService(session).create(payload, actor)
    return SequenceRead.from_model(sequence)


@router.get("", response_model=list[SequenceRead], summary="List sequences")
async def list_sequences(
    session: SessionDep,
    principal: PrincipalDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[SequenceRead]:
    rows = await SequenceService(session).list_sequences(limit=limit)
    return [SequenceRead.from_model(row) for row in rows]


@router.post(
    "/advance",
    response_model=AdvanceResultRead,
    summary="Fire every due step once. Roles: admin, manager.",
)
async def advance_sequences(
    session: SessionDep,
    principal: ManagerDep,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
) -> AdvanceResultRead:
    result = await SequenceService(session).advance(limit=limit)
    return AdvanceResultRead(advanced=result.advanced, completed=result.completed)


@router.get("/{sequence_id}", response_model=SequenceRead, summary="One sequence")
async def get_sequence(
    sequence_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> SequenceRead:
    sequence = await SequenceService(session).get(sequence_id)
    return SequenceRead.from_model(sequence)


@router.post(
    "/{sequence_id}/enroll",
    status_code=status.HTTP_201_CREATED,
    response_model=EnrollmentRead,
    summary="Enroll a customer. The first step is due after its delay.",
    responses={409: {"description": "The customer is already enrolled, or no steps exist"}},
)
async def enroll_customer(
    sequence_id: uuid.UUID,
    payload: EnrollmentCreate,
    session: SessionDep,
    principal: WriteDep,
) -> EnrollmentRead:
    enrollment = await SequenceService(session).enroll(sequence_id, payload.customer_id)
    return EnrollmentRead.from_model(enrollment)


@router.get(
    "/{sequence_id}/enrollments",
    response_model=EnrollmentList,
    summary="Enrollments with their persisted cursor",
)
async def list_enrollments(
    sequence_id: uuid.UUID,
    session: SessionDep,
    principal: PrincipalDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> EnrollmentList:
    rows, total = await SequenceService(session).enrollments(
        sequence_id, limit=limit, offset=offset
    )
    return EnrollmentList(
        items=[EnrollmentRead.from_model(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/{sequence_id}/enrollments/{customer_id}/stop",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Stop one enrollment",
)
async def stop_enrollment(
    sequence_id: uuid.UUID,
    customer_id: uuid.UUID,
    payload: EnrollmentStop,
    session: SessionDep,
    principal: WriteDep,
) -> Response:
    await SequenceService(session).stop(sequence_id, customer_id, payload.reason)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
