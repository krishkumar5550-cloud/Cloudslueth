from fastapi import APIRouter

from app.api.routes.detection import router as detection_router
from app.api.routes.health import router as health_router
from app.api.routes.incidents import router as incidents_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(detection_router)
api_router.include_router(incidents_router)
