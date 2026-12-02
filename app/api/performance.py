"""Administrator-only API performance diagnostics."""
from fastapi import APIRouter, Depends


def build_performance_router(metrics, require_roles) -> APIRouter:
    router = APIRouter(tags=["Performance diagnostics"])

    @router.get("/api/admin/system/http-performance")
    def http_performance(user=Depends(require_roles("ADMIN"))):
        return metrics.snapshot()

    return router
