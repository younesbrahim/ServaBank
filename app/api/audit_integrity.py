"""Administrator-only read-only verification of the audit hash chain."""
from fastapi import APIRouter, Depends, Query
from app.database import managed_connection
from app.services.audit_chain import verify_audit_chain


def build_audit_integrity_router(require_roles):
    router = APIRouter(tags=["Audit integrity"])

    @router.get("/api/admin/audit/integrity")
    def audit_integrity(limit: int = Query(100000, ge=1, le=500000), user=Depends(require_roles("ADMIN"))):
        with managed_connection() as con:
            return verify_audit_chain(con, limit=limit)

    return router
