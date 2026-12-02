"""HTTP routes for deposit, withdrawal and account-to-account transfers."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

from app.api.schemas import OperationIn
from app.services.errors import TransactionServiceError


def build_operations_router(transaction_service, require_roles) -> APIRouter:
    """Create the operations router with app-level policy and service dependencies."""
    router = APIRouter(tags=["Banking operations"])

    def execute(operation, body, user):
        try:
            result = operation(body, user)
        except TransactionServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        if result.status_code == 202:
            return JSONResponse(status_code=202, content=result.payload)
        return result.payload

    @router.post("/api/operations/deposit")
    def deposit(body: OperationIn, user=Depends(require_roles("ADMIN", "MANAGER", "TELLER"))):
        return execute(transaction_service.deposit, body, user)

    @router.post("/api/operations/withdraw")
    def withdraw(body: OperationIn, user=Depends(require_roles("ADMIN", "MANAGER", "TELLER"))):
        return execute(transaction_service.withdraw, body, user)

    @router.post("/api/operations/transfer")
    def transfer(body: OperationIn, user=Depends(require_roles("ADMIN", "MANAGER", "TELLER"))):
        return execute(transaction_service.transfer, body, user)

    return router
