"""Customer business rules. No FastAPI imports here."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError, ValidationFailedError
from app.events.outbox import record_event
from app.models.customer import Customer, CustomerConsent, CustomerTag
from app.models.enums import SortOrder
from app.models.event import CUSTOMER_SIGNED_UP
from app.repositories.customer_repo import CustomerRepository
from app.schemas.customer import ConsentIn, CustomerCreate, CustomerUpdate
from app.services.audit import Actor, record_audit


class CustomerService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = CustomerRepository(session)

    async def get(self, customer_id: uuid.UUID) -> Customer:
        customer = await self.repo.get_by_id(customer_id)
        if customer is None:
            raise NotFoundError("Customer not found.", code="CUSTOMER_NOT_FOUND")
        return customer

    async def list(
        self,
        *,
        q: str | None = None,
        tags: list[str] | None = None,
        channel: str | None = None,
        consent_status: str | None = None,
        include_deleted: bool = False,
        sort: SortOrder = SortOrder.NEWEST,
        cursor: str | None = None,
        limit: int = 20,
    ) -> tuple[list[Customer], str | None, bool]:
        if (channel is None) != (consent_status is None):
            raise ValidationFailedError(
                "Pass both channel and consent, or neither.", code="INVALID_CONSENT_FILTER"
            )
        return await self.repo.list_page(
            q=q,
            tags=tags or [],
            channel=channel,
            consent_status=consent_status,
            include_deleted=include_deleted,
            sort=sort,
            cursor=cursor,
            limit=limit,
        )

    async def create(self, payload: CustomerCreate, actor: Actor | None = None) -> Customer:
        if await self.repo.email_exists(payload.email):
            raise ConflictError("A customer with this email already exists.", code="EMAIL_CONFLICT")
        customer = Customer(
            email=payload.email,
            first_name=payload.first_name,
            last_name=payload.last_name,
            phone=payload.phone,
            custom_attributes=payload.custom_attributes,
        )
        tags = sorted(set(payload.tags))
        consent_map = {item.channel: item.status for item in payload.consents}
        for tag in tags:
            customer.tags.append(CustomerTag(tag=tag))
        self._apply_consents(customer, payload.consents)
        self.session.add(customer)
        try:
            await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError(
                "A customer with this email already exists.", code="EMAIL_CONFLICT"
            ) from exc

        record_audit(
            self.session,
            actor=actor,
            action="create",
            target_type="customer",
            target_id=customer.id,
            changes={"email": customer.email, "tags": tags, "consents": consent_map},
        )
        # Same transaction: a committed customer always has a signup event,
        # and a rolled back one leaves none.
        record_event(
            self.session,
            kind=CUSTOMER_SIGNED_UP,
            aggregate_type="customer",
            aggregate_id=customer.id,
            payload={"email": customer.email, "tags": tags, "consents": consent_map},
        )
        await self.session.commit()
        await self.session.refresh(customer, attribute_names=["tags", "consents"])
        return customer

    async def update(
        self, customer_id: uuid.UUID, payload: CustomerUpdate, actor: Actor | None = None
    ) -> Customer:
        customer = await self.get(customer_id)
        fields = payload.model_fields_set
        changes: dict[str, str] = {}

        if "email" in fields and payload.email is not None and payload.email != customer.email:
            if await self.repo.email_exists(payload.email):
                raise ConflictError(
                    "Another live customer already uses this email.", code="EMAIL_CONFLICT"
                )
            changes["email"] = f"{customer.email} -> {payload.email}"
            customer.email = payload.email

        for name in ("first_name", "last_name", "phone", "custom_attributes"):
            if name in fields:
                setattr(customer, name, getattr(payload, name))

        if payload.tags is not None:
            customer.tags = [CustomerTag(tag=tag) for tag in payload.tags]

        if payload.consents is not None:
            self._apply_consents(customer, payload.consents)

        try:
            await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError(
                "Another live customer already uses this email.", code="EMAIL_CONFLICT"
            ) from exc

        record_audit(
            self.session,
            actor=actor,
            action="update",
            target_type="customer",
            target_id=customer.id,
            changes={"fields": sorted(fields), **changes},
        )
        await self.session.commit()
        await self.session.refresh(customer, attribute_names=["tags", "consents", "updated_at"])
        return customer

    async def soft_delete(self, customer_id: uuid.UUID, actor: Actor | None = None) -> None:
        customer = await self.get(customer_id)
        await self.repo.soft_delete(customer)
        record_audit(
            self.session,
            actor=actor,
            action="delete",
            target_type="customer",
            target_id=customer.id,
            changes={"email": customer.email},
        )
        await self.session.commit()

    @staticmethod
    def _apply_consents(customer: Customer, consents: Sequence[ConsentIn]) -> None:
        existing = {consent.channel: consent for consent in customer.consents}
        for item in consents:
            current = existing.get(item.channel)
            if current is None:
                customer.consents.append(
                    CustomerConsent(channel=item.channel, status=item.status, source=item.source)
                )
            else:
                current.status = item.status
                if item.source is not None:
                    current.source = item.source
