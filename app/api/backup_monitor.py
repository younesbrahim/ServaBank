"""Administrator-only, read-only backup health endpoint."""
from fastapi import APIRouter, Depends


def build_backup_monitor_router(service, require_roles) -> APIRouter:
    router = APIRouter(tags=["Backup and recovery"])

    @router.get("/api/admin/backups/overview")
    def backup_overview(user=Depends(require_roles("ADMIN"))):
        return service.inspect()

    return router
