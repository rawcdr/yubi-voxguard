"""API route modules."""

from voxguard.api.routes.audit_jobs import router as audit_jobs_router
from voxguard.api.routes.calls import router as calls_router
from voxguard.api.routes.dashboard import router as dashboard_router
from voxguard.api.routes.evaluation_jobs import router as evaluation_jobs_router
from voxguard.api.routes.evaluations import router as evaluations_router
from voxguard.api.routes.health import router as health_router
from voxguard.api.routes.policies import router as policies_router

__all__ = [
    "audit_jobs_router",
    "calls_router",
    "dashboard_router",
    "evaluation_jobs_router",
    "evaluations_router",
    "health_router",
    "policies_router",
]
