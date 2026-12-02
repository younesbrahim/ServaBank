"""Administrator-only, read-only account-to-ledger reconciliation endpoint."""
from fastapi import APIRouter, Depends


def build_account_reconciliation_router(service, require_roles) -> APIRouter:
    router = APIRouter(tags=["Financial integrity"])

    @router.get("/api/admin/accounts/reconciliation")
    def reconcile_accounts(user=Depends(require_roles("ADMIN"))):
        return service.inspect()

    return router
