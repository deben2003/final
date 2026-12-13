
"""Business logic for marketing campaigns."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import (
    ConflictError,
    NotFoundError,
    ValidationFailedError,
)
from app.models.campaign import Campaign, CampaignStatus
from app.models.customer import Customer
from app.models.message import Message, QUEUED
from app.models.segment import Segment
from app.models.template import Template
from app.repositories.campaign_repo import CampaignRepository
from app.repositories.message_repo import MessageRepository
from app.repositories.segment_repo import SegmentRepository
from app.schemas.campaign import (
    CampaignCreate,
    CampaignLaunchResult,
    CampaignRead,
    CampaignUpdate,
)


class CampaignService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.campaigns = CampaignRepository(session)
        self.messages = MessageRepository(session)
        self.segments = SegmentRepository(session)

    async def get(self, campaign_id: uuid.UUID) -> Campaign:
        campaign = await self.campaigns.get(campaign_id)

        if campaign is None:
            raise NotFoundError("Campaign not found.")

        return campaign

    async def list_campaigns(
        self,
        limit: int = 100,
    ) -> list[Campaign]:
        return await self.campaigns.list_all(limit=limit)

    async def list_with_counts(
        self,
        limit: int = 100,
    ) -> list[CampaignRead]:
        campaigns = await self.campaigns.list_all(limit=limit)

        results = []

        for campaign in campaigns:
            count = await self.messages.count_for_campaign(campaign.id)

            results.append(
                CampaignRead.from_model(
                    campaign,
                    recipient_count=count,
                )
            )

        return results

    async def create(
        self,
        payload: CampaignCreate,
        created_by: uuid.UUID | None = None,
    ) -> Campaign:
        name = payload.name.strip()

        if not name:
            raise ValidationFailedError("Campaign name cannot be empty.")

        existing = await self.campaigns.get_by_name(name)

        if existing is not None:
            raise ConflictError("A campaign with this name already exists.")

        segment = await self.segments.get(payload.segment_id)

        if segment is None:
            raise NotFoundError("Segment not found.")

        template = await self.session.get(Template, payload.template_id)

        if template is None:
            raise NotFoundError("Template not found.")

        if template.channel != payload.channel:
            raise ValidationFailedError(
                "Campaign channel must match the template channel."
            )

        if payload.channel == "push":
            raise ValidationFailedError(
                "Push campaigns are not supported because customers "
                "do not currently have push device tokens."
            )

        campaign = Campaign(
            name=name,
            description=payload.description,
            channel=payload.channel,
            status=CampaignStatus.DRAFT.value,
            segment_id=payload.segment_id,
            template_id=payload.template_id,
            created_by=created_by,
        )

        self.session.add(campaign)
        await self.session.commit()
        await self.session.refresh(campaign)

        return campaign

    async def update(
        self,
        campaign_id: uuid.UUID,
        payload: CampaignUpdate,
    ) -> Campaign:
        campaign = await self.get(campaign_id)

        if campaign.status != CampaignStatus.DRAFT.value:
            raise ConflictError(
                "Only draft campaigns can be updated."
            )

        changes = payload.model_dump(exclude_unset=True)

        if not changes:
            return campaign

        for field in ("name", "channel", "segment_id", "template_id"):
            if field in changes and changes[field] is None:
                raise ValidationFailedError(
                    f"{field} cannot be null."
                )

        if "name" in changes:
            changes["name"] = changes["name"].strip()

            if not changes["name"]:
                raise ValidationFailedError(
                    "Campaign name cannot be empty."
                )

            existing = await self.campaigns.get_by_name(changes["name"])

            if existing is not None and existing.id != campaign.id:
                raise ConflictError(
                    "A campaign with this name already exists."
                )

        segment_id = changes.get("segment_id", campaign.segment_id)
        template_id = changes.get("template_id", campaign.template_id)
        channel = changes.get("channel", campaign.channel)

        segment = await self.segments.get(segment_id)

        if segment is None:
            raise NotFoundError("Segment not found.")

        template = await self.session.get(Template, template_id)

        if template is None:
            raise NotFoundError("Template not found.")

        if template.channel != channel:
            raise ValidationFailedError(
                "Campaign channel must match the template channel."
            )

        if channel == "push":
            raise ValidationFailedError(
                "Push campaigns are not supported yet."
            )

        for field, value in changes.items():
            setattr(campaign, field, value)

        await self.session.commit()
        await self.session.refresh(campaign)

        return campaign

    async def launch(
        self,
        campaign_id: uuid.UUID,
    ) -> CampaignLaunchResult:
        campaign = await self.campaigns.get_for_update(campaign_id)

        if campaign is None:
            raise NotFoundError("Campaign not found.")

        if campaign.status != CampaignStatus.DRAFT.value:
            raise ConflictError(
                "Only draft campaigns can be launched."
            )

        segment = await self.session.get(
            Segment,
            campaign.segment_id,
        )

        if segment is None:
            raise NotFoundError("Campaign segment not found.")

        template = await self.session.get(
            Template,
            campaign.template_id,
        )

        if template is None:
            raise NotFoundError("Campaign template not found.")

        if template.channel != campaign.channel:
            raise ValidationFailedError(
                "Campaign channel must match the template channel."
            )

        if campaign.channel == "push":
            raise ValidationFailedError(
                "Push campaigns are not supported yet."
            )

        # Find customers matching the segment and granted consent.
        stmt = self.segments.member_query(
            segment.rules,
            campaign.channel,
        )

        # SMS messages require a phone number.
        if campaign.channel == "sms":
            stmt = stmt.where(Customer.phone.is_not(None))

        result = await self.session.scalars(stmt)
        customers = list(result.all())

        messages = []

        for customer in customers:
            recipient_address = (
                customer.email
                if campaign.channel == "email"
                else customer.phone
            )

            if not recipient_address:
                continue

            messages.append(
                Message(
                    campaign_id=campaign.id,
                    customer_id=customer.id,
                    channel=campaign.channel,
                    recipient_address=recipient_address,
                    subject=template.subject,
                    body=template.body,
                    status=QUEUED,
                )
            )

        # Create messages and update the campaign in one transaction.
        await self.messages.create_many(messages)

        campaign.status = CampaignStatus.RUNNING.value
        campaign.launched_at = datetime.now(UTC)

        await self.session.commit()
        await self.session.refresh(campaign)

        campaign_read = CampaignRead.from_model(
            campaign,
            recipient_count=len(messages),
        )

        return CampaignLaunchResult(
            campaign=campaign_read,
            audience_total=len(customers),
            messages_created=len(messages),
        )

    async def get_with_count(
        self,
        campaign_id: uuid.UUID,
    ) -> CampaignRead:
        campaign = await self.get(campaign_id)

        message_count = await self.messages.count_for_campaign(
            campaign.id
        )

        return CampaignRead.from_model(
            campaign,
            recipient_count=message_count,
        )
