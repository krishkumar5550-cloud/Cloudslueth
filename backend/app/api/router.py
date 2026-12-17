from fastapi import APIRouter

from app.api.routes.auth import router as auth_router
from app.api.routes.datasets import router as datasets_router
from app.api.routes.detection import router as detection_router
from app.api.routes.health import router as health_router
from app.api.routes.incidents import router as incidents_router
from app.api.routes.investigations import router as investigations_router
from app.api.routes.remediation import router as remediation_router
from app.api.routes.telemetry import router as telemetry_router

api_router = APIRouter()
api_router.include_router(auth_router)
api_router.include_router(datasets_router)
api_router.include_router(health_router)
api_router.include_router(detection_router)
api_router.include_router(incidents_router)
api_router.include_router(investigations_router)
api_router.include_router(remediation_router)
api_router.include_router(telemetry_router)
