"""Strict request-body base model for externally supplied API input."""
from pydantic import BaseModel, ConfigDict


class StrictRequestModel(BaseModel):
    """Reject undeclared fields without silently changing credential strings."""

    model_config = ConfigDict(extra="forbid")
