from fastapi import APIRouter

from app.api.v1 import (
    auth,
    customers,
    segments,
    templates,
    campaigns,
    messages,
)

router = APIRouter(prefix="/api/v1")

router.include_router(auth.router)
router.include_router(customers.router)
router.include_router(segments.router)
router.include_router(templates.router)
router.include_router(campaigns.router)
router.include_router(messages.router)