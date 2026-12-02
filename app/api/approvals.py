"""HTTP routes for maker-checker approval requests."""
from fastapi import APIRouter, Depends, HTTPException

from app.services.errors import ApprovalServiceError


def build_approvals_router(approval_service, require_roles) -> APIRouter:
    router = APIRouter(tags=["Approvals"])

    def execute(action, *args):
        try:
            return action(*args)
        except ApprovalServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/api/approvals")
    def list_approvals(status: str = "PENDING", user=Depends(require_roles("ADMIN", "MANAGER"))):
        return execute(approval_service.list_requests, status, user)

    @router.post("/api/approvals/{approval_id}/approve")
    def approve_transfer(approval_id: int, user=Depends(require_roles("ADMIN", "MANAGER"))):
        return execute(approval_service.approve, approval_id, user)

    @router.post("/api/approvals/{approval_id}/reject")
    def reject_transfer(approval_id: int, user=Depends(require_roles("ADMIN", "MANAGER"))):
        return execute(approval_service.reject, approval_id, user)

    return router
