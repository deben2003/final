"""Template routes: create, versions, preview."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import SessionDep
from app.api.security import Principal, PrincipalDep, require_role
from app.models.enums import WRITE_ROLES
from app.schemas.template import (
    TemplateCreate,
    TemplatePreview,
    TemplatePreviewRequest,
    TemplateRead,
    TemplateUpdate,
    TemplateVersionCreate,
    TemplateVersionRead,
)
from app.services.audit import Actor
from app.services.template_service import TemplateService

router = APIRouter(prefix="/templates", tags=["templates"])

WriteDep = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]


def _actor(principal: Principal) -> Actor:
    return Actor(id=principal.user_id, label=principal.label)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=TemplateRead,
    summary="Create a template and its first version",
    responses={422: {"description": "Template syntax is not valid"}},
)
async def create_template(
    payload: TemplateCreate, session: SessionDep, principal: WriteDep
) -> TemplateRead:
    template = await TemplateService(session).create(payload, _actor(principal))
    return TemplateRead.from_model(template)


@router.get("", response_model=list[TemplateRead], summary="List templates")
async def list_templates(
    session: SessionDep,
    principal: PrincipalDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[TemplateRead]:
    templates = await TemplateService(session).list_templates(limit=limit)
    return [TemplateRead.from_model(template) for template in templates]


@router.get("/{template_id}", response_model=TemplateRead, summary="Get a template")
async def get_template(
    template_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> TemplateRead:
    return TemplateRead.from_model(await TemplateService(session).get(template_id))


@router.patch(
    "/{template_id}", response_model=TemplateRead, summary="Rename or describe a template"
)
async def update_template(
    template_id: uuid.UUID, payload: TemplateUpdate, session: SessionDep, principal: WriteDep
) -> TemplateRead:
    template = await TemplateService(session).update(template_id, payload, _actor(principal))
    return TemplateRead.from_model(template)


@router.post(
    "/{template_id}/versions",
    status_code=status.HTTP_201_CREATED,
    response_model=TemplateVersionRead,
    summary="Add a version and make it current",
)
async def add_version(
    template_id: uuid.UUID,
    payload: TemplateVersionCreate,
    session: SessionDep,
    principal: WriteDep,
) -> TemplateVersionRead:
    version = await TemplateService(session).add_version(template_id, payload, _actor(principal))
    return TemplateVersionRead.from_model(version)


@router.get(
    "/{template_id}/versions",
    response_model=list[TemplateVersionRead],
    summary="Version history",
)
async def list_versions(
    template_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> list[TemplateVersionRead]:
    versions = await TemplateService(session).versions(template_id)
    return [TemplateVersionRead.from_model(version) for version in versions]


@router.post(
    "/{template_id}/preview",
    response_model=TemplatePreview,
    summary="Render against one customer. Missing variables are reported, not hidden.",
)
async def preview_template(
    template_id: uuid.UUID,
    payload: TemplatePreviewRequest,
    session: SessionDep,
    principal: PrincipalDep,
) -> TemplatePreview:
    version, subject, body, missing = await TemplateService(session).preview(
        template_id,
        customer_id=payload.customer_id,
        version_id=payload.version_id,
        extra_variables=payload.extra_variables,
    )
    return TemplatePreview(
        template_id=template_id,
        version_id=version.id,
        version=version.version,
        customer_id=payload.customer_id,
        subject=subject,
        body=body,
        missing_variables=missing,
    )
