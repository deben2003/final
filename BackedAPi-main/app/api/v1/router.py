from fastapi import APIRouter

from app.api.v1 import api_keys, auth, customers

router = APIRouter(prefix="/api/v1")

router.include_router(auth.router)
router.include_router(api_keys.router)
router.include_router(customers.router)
