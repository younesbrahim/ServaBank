"""Administrator-only security posture overview endpoint."""
from fastapi import APIRouter, Depends, HTTPException, Query


def build_security_monitoring_router(service, require_roles) -> APIRouter:
    router = APIRouter(tags=["Security monitoring"])

    @router.get("/api/admin/security/overview")
    def security_overview(
        hours: int = Query(24, ge=1, le=168),
        user=Depends(require_roles("ADMIN")),
    ):
        try:
            return service.inspect(hours=hours)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    return router
