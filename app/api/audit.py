"""HTTP routes for branch-scoped audit search."""
from fastapi import APIRouter, Depends, HTTPException, Query

from app.services.errors import AuditServiceError


def build_audit_router(audit_service, require_roles) -> APIRouter:
    router = APIRouter(tags=["Audit"])

    @router.get("/api/audit")
    def audit_logs(
        limit: int = Query(50, ge=1, le=100),
        offset: int = Query(0, ge=0),
        action: str | None = Query(default=None, max_length=80),
        entity_type: str | None = Query(default=None, max_length=40),
        q: str | None = Query(default=None, max_length=120),
        date_from: str | None = Query(default=None),
        date_to: str | None = Query(default=None),
        user=Depends(require_roles("ADMIN", "MANAGER")),
    ):
        try:
            return audit_service.search(
                user=user, limit=limit, offset=offset, action=action,
                entity_type=entity_type, q=q, date_from=date_from, date_to=date_to,
            )
        except AuditServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return router
