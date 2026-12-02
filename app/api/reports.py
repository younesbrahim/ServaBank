"""HTTP routes for financial statistics and ledger verification."""
from fastapi import APIRouter, Depends, Query, HTTPException


def build_reports_router(reporting_service, require_roles) -> APIRouter:
    router = APIRouter(tags=["Reports"])

    @router.get("/api/ledger/verify/balance")
    def verify_ledger(
        limit: int = Query(100, ge=1, le=1000),
        offset: int = Query(0, ge=0),
        user=Depends(require_roles("ADMIN", "MANAGER")),
    ):
        try:
            return reporting_service.verify_ledger(user, limit=limit, offset=offset)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/stats")
    def stats(user=Depends(require_roles("ADMIN", "MANAGER"))):
        return reporting_service.stats(user)

    return router
