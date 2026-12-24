"""Errors that are safe to show to an API caller."""


class AgentGuardError(Exception):
    status_code = 400
    code = "bad_request"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class NotFound(AgentGuardError):
    status_code = 404
    code = "not_found"

    # One wording for "missing" and "not yours", so IDs cannot be probed.
    def __init__(self, message: str = "No such record, or not yours to use."):
        super().__init__(message)


class Unauthenticated(AgentGuardError):
    status_code = 401
    code = "unauthenticated"


class Forbidden(AgentGuardError):
    status_code = 403
    code = "forbidden"


class Conflict(AgentGuardError):
    status_code = 409
    code = "conflict"


class RateLimited(AgentGuardError):
    status_code = 429
    code = "rate_limited"


class PaymentRejected(AgentGuardError):
    status_code = 502
    code = "payment_provider_rejected"
