"""Pydantic request schemas for financial operation endpoints."""
from pydantic import Field
from app.schemas.requests import StrictRequestModel


class OperationIn(StrictRequestModel):
    source_account_id: int = Field(gt=0)
    amount: str = Field(min_length=1, max_length=24)
    description: str = Field(default="", max_length=200)
    destination_account_id: int | None = Field(default=None, gt=0)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=80)
