from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from typing import Literal, Protocol

Attendance = Literal["yes", "no", "unanswered"]


class DomainError(Exception):
    """Safe, user-facing error without upstream page or credential content."""


class LoginRequired(DomainError):
    pass


class SubmissionUncertain(DomainError):
    pass


@dataclass(frozen=True)
class Principal:
    user_id: str
    client_id: str
    scopes: frozenset[str]

    def require(self, scope: str) -> None:
        if scope not in self.scopes:
            raise DomainError(f"Missing required scope: {scope}")


@dataclass(frozen=True)
class Member:
    id: str
    name: str


@dataclass(frozen=True)
class Event:
    id: str
    member_id: str
    name: str
    starts_at: str
    ends_at: str
    location: str
    attendance: Attendance
    registration_open: bool
    deadline: str | None = None

    def fingerprint(self) -> str:
        # Every displayed fact and current attendance is bound to the approval.
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()


def checked_range(start: str, end: str) -> tuple[date, date]:
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError as exc:
        raise DomainError("Dates must use YYYY-MM-DD.") from exc
    if last < first or (last - first).days > 30:
        raise DomainError("Choose an inclusive date range of 1–31 days.")
    return first, last


def utc_now() -> float:
    return datetime.now(timezone.utc).timestamp()


class ClubAdapter(Protocol):
    async def members(self, user: str) -> list[Member]: ...
    async def events(self, user: str, member: str, start: date, end: date) -> list[Event]: ...
    async def event(self, user: str, member: str, event: str) -> Event: ...
    async def submit(self, user: str, member: str, event: str, target: str, expected: Event) -> None: ...
    async def verify(self, user: str, member: str, event: str) -> Event: ...
    async def disconnect(self, user: str) -> None: ...
    async def close(self) -> None: ...
