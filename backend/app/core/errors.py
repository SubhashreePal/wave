from uuid import uuid4

from fastapi.responses import JSONResponse

from ..api.schemas import ErrorInfo, ErrorResponse

ERRORS = {
    "APPROVAL_CONFLICT": (409, "Patch decision or digest conflict."),
    "SNAPSHOT_STALE": (409, "Patch source is no longer current."),
    "UPSTREAM_INVALID_RESPONSE": (502, "Unable to verify upstream freshness."),
    "INVALID_GITHUB_URL": (400, "Expected a public GitHub repository root URL."),
    "IDEMPOTENCY_CONFLICT": (409, "This key was already used for a different request."),
    "QUOTA_EXHAUSTED": (429, "Usage limit reached."),
    "SESSION_REQUIRED": (401, "A valid session is required."),
    "SESSION_EXPIRED": (401, "The session has expired."),
    "INVALID_ORIGIN": (403, "Request origin is not allowed."),
    "LIVE_ACCESS_REQUIRED": (403, "Live access is disabled."),
    "RESOURCE_NOT_FOUND": (404, "Resource not found."),
    "SNAPSHOT_NOT_READY": (409, "Complete screened snapshot required."),
    "JOB_ALREADY_ACTIVE": (409, "A job is already active in this workspace."),
    "VALIDATION_ERROR": (422, "Request validation failed."),
    "RATE_LIMITED": (429, "Too many requests. Try again later."),
    "STORAGE_BUSY": (503, "Database connections are busy. Wait a few seconds, then refresh the workspace."),
    "STORAGE_UNAVAILABLE": (503, "Database request failed. Check services in the Session menu and retry."),
    "INTERNAL_ERROR": (500, "An internal error occurred."),
}


class ApiError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def problem(code: str, *, status: int | None = None):
    default, message = ERRORS[code]
    headers = {"Cache-Control": "no-store"}
    if code == "RATE_LIMITED":
        headers["Retry-After"] = "60"
    envelope = ErrorResponse(error=ErrorInfo(code=code, message=message,
                             retryable=default in (429, 503), request_id=uuid4()))
    return JSONResponse(envelope.model_dump(mode="json"), status_code=status or default, headers=headers)
