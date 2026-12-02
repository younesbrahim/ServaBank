"""Administrator-only read-only ledger reconciliation endpoint."""
from fastapi import APIRouter, Depends


def build_ledger_integrity_router(service, require_roles) -> APIRouter:
    router = APIRouter(tags=["Financial integrity"])

    @router.get("/api/admin/ledger/integrity")
    def inspect_ledger(user=Depends(require_roles("ADMIN"))):
        return service.inspect()

    return router
