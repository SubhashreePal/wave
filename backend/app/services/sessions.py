import hashlib
import re
import secrets
from collections import deque
from datetime import timedelta
from threading import Lock
from time import monotonic
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..core.errors import ApiError
from ..database.models import Job, Workspace
from .jobs import ACTIVE, as_utc, utcnow

IDLE = timedelta(hours=24)


class SessionLimiter:
    """Rolling one-minute window, bounded by the process-wide cap."""
    def __init__(self):
        self._lock = Lock()
        self._events = deque()

    def admit(self, address: str, per_ip: int, total: int):
        with self._lock:
            now = monotonic()
            while self._events and self._events[0][0] <= now - 60:
                self._events.popleft()
            if len(self._events) >= total or sum(ip == address for _, ip in self._events) >= per_ip:
                raise ApiError("RATE_LIMITED")
            self._events.append((now, address))


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def create_session(db: Session):
    token = secrets.token_urlsafe(32)
    now = utcnow()
    row = Workspace(session_hash=digest(token), last_seen_at=now, expires_at=now + IDLE,
                    live_enabled=False)
    db.add(row)
    db.flush()
    return row, token


class Expired(ApiError):
    """Signals the locked workspace that needs a cleanup job."""
    def __init__(self, workspace: Workspace):
        super().__init__("SESSION_EXPIRED")
        self.workspace = workspace


def authenticate(db: Session, token: str | None) -> Workspace:
    if not token or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise ApiError("SESSION_REQUIRED")
    row = db.scalar(select(Workspace).where(
        Workspace.session_hash == digest(token), Workspace.deleted_at.is_(None)
    ).with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise ApiError("SESSION_REQUIRED")
    now = utcnow()
    if min(as_utc(row.expires_at), as_utc(row.last_seen_at) + IDLE) <= now:
        raise Expired(row)
    row.last_seen_at = now
    row.expires_at = now + IDLE
    return row


def revoke(db: Session, workspace: Workspace) -> Job:
    """Caller holds the workspace row lock. Free the active slot before cleanup."""
    db.execute(update(Job).where(Job.workspace_id == workspace.id, Job.status.in_(ACTIVE)).values(
        status="failed", stage="revoked", lease_owner=None, lease_until=None,
        error_json={"code": "SESSION_EXPIRED", "message": "Workspace revoked.",
                    "retryable": False, "request_id": str(uuid4()), "details": {}}))
    workspace.deleted_at = utcnow()
    workspace.live_enabled = False
    job = Job(workspace_id=workspace.id, type="cleanup", status="queued")
    db.add(job)
    db.flush()
    return job
