"""SQL only. No business rules and no HTTP here."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Select, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.pagination import decode_cursor, encode_cursor
from app.models.customer import Customer, CustomerConsent, CustomerTag
from app.models.enums import SortOrder


class CustomerRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(
        self, customer_id: uuid.UUID, *, include_deleted: bool = False
    ) -> Customer | None:
        stmt = (
            select(Customer)
            .options(selectinload(Customer.tags), selectinload(Customer.consents))
            .where(Customer.id == customer_id)
        )
        if not include_deleted:
            stmt = stmt.where(Customer.deleted_at.is_(None))
        return await self.session.scalar(stmt)

    async def get_by_email(self, email: str, *, include_deleted: bool = False) -> Customer | None:
        stmt = select(Customer).where(func.lower(Customer.email) == email.lower())
        if not include_deleted:
            stmt = stmt.where(Customer.deleted_at.is_(None))
        return await self.session.scalar(stmt.order_by(Customer.created_at.desc()).limit(1))

    async def email_exists(self, email: str) -> bool:
        stmt = (
            select(Customer.id)
            .where(func.lower(Customer.email) == email.lower())
            .where(Customer.deleted_at.is_(None))
            .limit(1)
        )
        return await self.session.scalar(stmt) is not None

    def _filtered(
        self,
        *,
        q: str | None,
        tags: Sequence[str],
        channel: str | None,
        consent_status: str | None,
        include_deleted: bool,
    ) -> Select[Any]:
        stmt = select(Customer)
        if not include_deleted:
            stmt = stmt.where(Customer.deleted_at.is_(None))

        if q:
            pattern = f"%{q.strip().lower()}%"
            stmt = stmt.where(
                or_(
                    func.lower(Customer.email).like(pattern),
                    func.lower(func.coalesce(Customer.first_name, "")).like(pattern),
                    func.lower(func.coalesce(Customer.last_name, "")).like(pattern),
                    func.lower(
                        func.coalesce(Customer.first_name, "")
                        + " "
                        + func.coalesce(Customer.last_name, "")
                    ).like(pattern),
                )
            )

        for tag in tags:
            stmt = stmt.where(
                Customer.id.in_(select(CustomerTag.customer_id).where(CustomerTag.tag == tag))
            )

        if channel and consent_status:
            stmt = stmt.where(
                Customer.id.in_(
                    select(CustomerConsent.customer_id).where(
                        CustomerConsent.channel == channel,
                        CustomerConsent.status == consent_status,
                    )
                )
            )
        return stmt

    @staticmethod
    def _keyset(sort: SortOrder, cursor: str | None) -> Any:
        if sort in (SortOrder.NEWEST, SortOrder.OLDEST):
            left = tuple_(Customer.created_at, Customer.id)
            if cursor is None:
                return None
            created_at, raw_id = decode_cursor(cursor, sort.value)
            right = tuple_(datetime.fromisoformat(created_at), uuid.UUID(raw_id))
            return left < right if sort is SortOrder.NEWEST else left > right

        left = tuple_(func.lower(Customer.email), Customer.id)
        if cursor is None:
            return None
        email, raw_id = decode_cursor(cursor, sort.value)
        right = tuple_(email, uuid.UUID(raw_id))
        return left > right if sort is SortOrder.EMAIL_ASC else left < right

    @staticmethod
    def _order_by(sort: SortOrder) -> list[Any]:
        if sort is SortOrder.NEWEST:
            return [Customer.created_at.desc(), Customer.id.desc()]
        if sort is SortOrder.OLDEST:
            return [Customer.created_at.asc(), Customer.id.asc()]
        if sort is SortOrder.EMAIL_ASC:
            return [func.lower(Customer.email).asc(), Customer.id.asc()]
        return [func.lower(Customer.email).desc(), Customer.id.desc()]

    @staticmethod
    def cursor_for(sort: SortOrder, customer: Customer) -> str:
        if sort in (SortOrder.NEWEST, SortOrder.OLDEST):
            return encode_cursor(sort.value, [customer.created_at, customer.id])
        return encode_cursor(sort.value, [customer.email.lower(), customer.id])

    async def list_page(
        self,
        *,
        q: str | None = None,
        tags: Sequence[str] = (),
        channel: str | None = None,
        consent_status: str | None = None,
        include_deleted: bool = False,
        sort: SortOrder = SortOrder.NEWEST,
        cursor: str | None = None,
        limit: int = 20,
    ) -> tuple[list[Customer], str | None, bool]:
        stmt = self._filtered(
            q=q,
            tags=tags,
            channel=channel,
            consent_status=consent_status,
            include_deleted=include_deleted,
        )
        keyset = self._keyset(sort, cursor)
        if keyset is not None:
            stmt = stmt.where(keyset)
        stmt = (
            stmt.options(selectinload(Customer.tags), selectinload(Customer.consents))
            .order_by(*self._order_by(sort))
            .limit(limit + 1)
        )
        rows: list[Customer] = list((await self.session.scalars(stmt)).all())
        has_more = len(rows) > limit
        page: list[Customer] = rows[:limit]
        next_cursor = self.cursor_for(sort, page[-1]) if has_more and page else None
        return page, next_cursor, has_more

    async def add(self, customer: Customer) -> Customer:
        self.session.add(customer)
        await self.session.flush()
        return customer

    async def soft_delete(self, customer: Customer) -> None:
        customer.deleted_at = datetime.now(UTC)
        await self.session.commit()
