"""HTTP boundary for client and customer-access management."""
from fastapi import APIRouter, Depends, HTTPException, Query

from app.services.errors import ClientServiceError


def build_clients_router(client_service, require_roles, client_in, customer_access_in) -> APIRouter:
    router = APIRouter(tags=["Clients"])

    def execute(operation, *args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except ClientServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/api/clients")
    def list_clients(
        q: str = Query("", max_length=120),
        status: str = Query("ALL", pattern=r"^(ALL|ACTIVE|INACTIVE|SUSPENDED)$"),
        branch_id: int | None = Query(default=None, gt=0),
        limit: int = Query(1000, ge=1, le=1000),
        user=Depends(require_roles("ADMIN", "MANAGER", "TELLER")),
    ):
        return execute(client_service.list_clients, user=user, query=q, status=status, branch_id=branch_id, limit=limit)

    @router.post("/api/clients")
    def create_client(body: client_in, user=Depends(require_roles("ADMIN", "MANAGER", "TELLER"))):
        return execute(client_service.create_client, body=body, user=user)

    @router.post("/api/clients/{client_id}/access", status_code=201)
    def create_customer_access(
        client_id: int,
        body: customer_access_in,
        user=Depends(require_roles("ADMIN", "MANAGER", "TELLER")),
    ):
        return execute(client_service.create_customer_access, client_id=client_id, body=body, user=user)

    @router.put("/api/clients/{client_id}")
    def update_client(
        client_id: int,
        body: client_in,
        user=Depends(require_roles("ADMIN", "MANAGER")),
    ):
        return execute(client_service.update_client, client_id=client_id, body=body, user=user)

    return router
