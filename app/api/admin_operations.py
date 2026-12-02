"""Administrator-only operational summary endpoint."""
from fastapi import APIRouter, Depends


def build_admin_operations_router(service, require_roles) -> APIRouter:
    router = APIRouter(tags=["Administration"])

    @router.get("/api/admin/operations/overview")
    def operations_overview(user=Depends(require_roles("ADMIN"))):
        return service.inspect()

    return router
