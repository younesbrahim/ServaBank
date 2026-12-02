"""Application-service errors, independent of FastAPI and the legacy OOP module."""


class TransactionServiceError(Exception):
    """A business-rule failure translated by the API boundary."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class ApprovalServiceError(Exception):
    """A maker-checker workflow failure translated at the HTTP boundary."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class AuditServiceError(Exception):
    """A validation or visibility failure in audit search."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class ClientServiceError(Exception):
    """A client-management business-rule failure."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class NotificationServiceError(Exception):
    """A private notification operation failure."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
