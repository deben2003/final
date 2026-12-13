"""Templates: versions, sandboxed render, missing variable report."""

from __future__ import annotations

import uuid
from typing import Any

from jinja2 import TemplateSyntaxError, meta
from jinja2.exceptions import SecurityError
from jinja2.sandbox import SandboxedEnvironment
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError, ValidationFailedError
from app.models.customer import Customer
from app.models.template import Template, TemplateVersion
from app.repositories.customer_repo import CustomerRepository
from app.repositories.template_repo import TemplateRepository
from app.schemas.template import TemplateCreate, TemplateUpdate, TemplateVersionCreate
from app.services.audit import Actor, record_audit

_env = SandboxedEnvironment(autoescape=False)


def _parse(source: str, what: str) -> None:
    try:
        _env.parse(source)
    except TemplateSyntaxError as exc:
        raise ValidationFailedError(
            f"The template {what} has a syntax error.",
            code="INVALID_TEMPLATE",
            details={"line": exc.lineno, "error": exc.message},
        ) from exc


def _declared_variables(source: str) -> set[str]:
    return set(meta.find_undeclared_variables(_env.parse(source)))


def customer_context(customer: Customer) -> dict[str, Any]:
    """The variables a template may use for one customer."""
    attributes = dict(customer.custom_attributes or {})
    return {
        "customer_id": str(customer.id),
        "email": customer.email,
        "first_name": customer.first_name or "",
        "last_name": customer.last_name or "",
        "full_name": " ".join(part for part in (customer.first_name, customer.last_name) if part),
        "phone": customer.phone or "",
        "tags": [tag.tag for tag in customer.tags],
        "custom": attributes,
        "custom_attributes": attributes,
    }


def render_template(
    subject: str | None, body: str, context: dict[str, Any]
) -> tuple[str | None, str, list[str]]:
    """Render subject and body. Missing variables become [[missing:name]]."""
    declared = _declared_variables(body)
    if subject:
        declared |= _declared_variables(subject)
    missing = sorted(name for name in declared if name not in context)
    filled = {**context, **{name: f"[[missing:{name}]]" for name in missing}}
    try:
        rendered_body = _env.from_string(body).render(**filled)
        rendered_subject = _env.from_string(subject).render(**filled) if subject else None
    except SecurityError as exc:
        raise ValidationFailedError(
            "This template uses a feature that is not allowed.",
            code="UNSAFE_TEMPLATE",
        ) from exc
    return rendered_subject, rendered_body, missing


class TemplateService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = TemplateRepository(session)
        self.customers = CustomerRepository(session)

    async def get(self, template_id: uuid.UUID) -> Template:
        template = await self.repo.get(template_id)
        if template is None:
            raise NotFoundError("Template not found.", code="TEMPLATE_NOT_FOUND")
        return template

    async def list_templates(self, *, limit: int = 100) -> list[Template]:
        return await self.repo.list_all(limit=limit)

    async def create(self, payload: TemplateCreate, actor: Actor | None) -> Template:
        _parse(payload.body, "body")
        if payload.subject:
            _parse(payload.subject, "subject")
        if await self.repo.get_by_name(payload.name) is not None:
            raise ConflictError("A template with this name already exists.", code="NAME_CONFLICT")

        template = Template(
            id=uuid.uuid4(),
            name=payload.name.strip(),
            channel=payload.channel,
            description=payload.description,
            created_by=actor.id if actor else None,
        )
        version = TemplateVersion(
            id=uuid.uuid4(),
            template_id=template.id,
            version=1,
            subject=payload.subject,
            body=payload.body,
            created_by=actor.id if actor else None,
        )
        template.current_version_id = version.id
        self.session.add(template)
        self.session.add(version)
        await self.session.flush()
        record_audit(
            self.session,
            actor=actor,
            action="create",
            target_type="template",
            target_id=template.id,
            changes={"name": template.name, "version": 1},
        )
        await self.session.commit()
        return await self.get(template.id)

    async def update(
        self, template_id: uuid.UUID, payload: TemplateUpdate, actor: Actor | None
    ) -> Template:
        template = await self.get(template_id)
        fields = payload.model_fields_set
        if "name" in fields and payload.name and payload.name != template.name:
            other = await self.repo.get_by_name(payload.name)
            if other is not None and other.id != template.id:
                raise ConflictError(
                    "A template with this name already exists.", code="NAME_CONFLICT"
                )
            template.name = payload.name.strip()
        if "description" in fields:
            template.description = payload.description
        record_audit(
            self.session,
            actor=actor,
            action="update",
            target_type="template",
            target_id=template.id,
            changes={"fields": sorted(fields)},
        )
        await self.session.commit()
        return await self.get(template.id)

    async def add_version(
        self, template_id: uuid.UUID, payload: TemplateVersionCreate, actor: Actor | None
    ) -> TemplateVersion:
        template = await self.get(template_id)
        _parse(payload.body, "body")
        if payload.subject:
            _parse(payload.subject, "subject")
        number = await self.repo.next_version_number(template.id)
        version = TemplateVersion(
            id=uuid.uuid4(),
            template_id=template.id,
            version=number,
            subject=payload.subject,
            body=payload.body,
            created_by=actor.id if actor else None,
        )
        self.session.add(version)
        template.current_version_id = version.id
        await self.session.flush()
        record_audit(
            self.session,
            actor=actor,
            action="create",
            target_type="template_version",
            target_id=version.id,
            changes={"template_id": str(template.id), "version": number},
        )
        await self.session.commit()
        await self.session.refresh(version)
        return version

    async def versions(self, template_id: uuid.UUID) -> list[TemplateVersion]:
        template = await self.get(template_id)
        return sorted(template.versions, key=lambda item: item.version)

    async def preview(
        self,
        template_id: uuid.UUID,
        *,
        customer_id: uuid.UUID,
        version_id: uuid.UUID | None,
        extra_variables: dict[str, str] | None,
    ) -> tuple[TemplateVersion, str | None, str, list[str]]:
        template = await self.get(template_id)
        chosen: TemplateVersion | None = None
        if version_id is not None:
            chosen = next((item for item in template.versions if item.id == version_id), None)
            if chosen is None:
                raise NotFoundError(
                    "This template has no such version.", code="TEMPLATE_VERSION_NOT_FOUND"
                )
        else:
            chosen = next(
                (item for item in template.versions if item.id == template.current_version_id),
                None,
            )
        if chosen is None:
            raise NotFoundError(
                "The template has no version yet.", code="TEMPLATE_VERSION_NOT_FOUND"
            )

        customer = await self.customers.get_by_id(customer_id)
        if customer is None:
            raise NotFoundError("Customer not found.", code="CUSTOMER_NOT_FOUND")

        context = customer_context(customer)
        if extra_variables:
            context.update(extra_variables)
        subject, body, missing = render_template(chosen.subject, chosen.body, context)
        return chosen, subject, body, missing
