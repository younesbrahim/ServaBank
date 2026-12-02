"""HTTP routes for teller opening, daily cash movement and cash reconciliation."""
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field
from app.schemas.requests import StrictRequestModel
from app.services.cash import CashServiceError

class CashOpenIn(StrictRequestModel):
    opening_amount: str = Field(min_length=1, max_length=24)
    currency: str = Field(default="DZD", pattern=r"^[A-Z]{3}$")

class CashCloseIn(StrictRequestModel):
    actual_amount: str = Field(min_length=1, max_length=24)
    note: str = Field(default='', max_length=500)


def build_cash_router(service, current_user, require_roles):
    router = APIRouter(tags=["Daily cash"])
    def execute(fn, *args):
        try:
            return fn(*args)
        except CashServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get('/api/cash/sessions/current')
    def current(currency: str = Query(default='DZD', pattern=r'^[A-Z]{3}$'), user=Depends(require_roles('ADMIN','MANAGER','TELLER'))):
        return execute(service.current, user, currency)

    @router.get('/api/cash/sessions')
    def sessions(session_date: str | None = Query(default=None, max_length=10), limit: int = Query(100, ge=1, le=300), user=Depends(require_roles('ADMIN','MANAGER'))):
        return execute(service.list, user, session_date, limit)

    @router.post('/api/cash/sessions/open', status_code=201)
    def open_session(body: CashOpenIn, user=Depends(require_roles('MANAGER','TELLER'))):
        return execute(service.open, user, body.opening_amount, body.currency)

    @router.post('/api/cash/sessions/{session_id}/close')
    def close_session(session_id: int, body: CashCloseIn, user=Depends(require_roles('ADMIN','MANAGER','TELLER'))):
        return execute(service.close, user, session_id, body.actual_amount, body.note)

    return router
