from __future__ import annotations

import json
from functools import wraps

from mcp.server.fastmcp.exceptions import ToolError

from .domain import DomainError, LoginRequired


class AppError(DomainError):
    """A safe, classified error with an actionable next step."""

    def __init__(self, code: str, message: str, *, next: str | None = None, retryable: bool = False):
        super().__init__(message)
        self.code, self.message, self.next, self.retryable = code, message, next, retryable


_RULES = (
    (('Authentication required',), 'LOGIN_REQUIRED', 'Open /account and connect myClub.'),
    (('Sign in to the account portal',), 'LOGIN_REQUIRED', 'Open /account and sign in.'),
    (('Connect myClub first',), 'LOGIN_REQUIRED', 'Open /account and connect myClub.'),
    (('Missing required scope: myclub:write', 'Live writes are disabled'), 'WRITES_DISABLED', 'Enable writes in /account (local) or ask the operator.'),
    (('Member could not be uniquely verified', 'No PPJ members could be verified'), 'MEMBER_NOT_UNIQUE', 'Reconnect myClub, then list members again.'),
    (('PPJ page structure is unsupported', 'Could not establish a complete training list'), 'PAGE_UNSUPPORTED', 'Retry once; if it persists, report the affected page.'),
    (('Registration is closed',), 'REGISTRATION_CLOSED', 'Choose another event.'),
    (('unknown result', 'Unknown result'), 'UNKNOWN_RESULT', 'Call reconcile_operation before preparing another change.'),
    (('request_key was already used',), 'REQUEST_KEY_CONFLICT', 'Use a new request_key for a different action.'),
    (('myClub returned a different member or event', 'Connection changed'), 'CONNECTION_CHANGED', 'List events again and use the new event id.'),
    (('Operation not found',), 'UNKNOWN_RESULT', 'Re-run list_events and prepare a new change.'),
)


def classify(exc: Exception) -> AppError:
    if isinstance(exc, AppError):
        return exc
    text = str(exc)
    for needles, code, next_step in _RULES:
        if any(needle in text for needle in needles):
            return AppError(code, text, next=next_step, retryable=code in {'PAGE_UNSUPPORTED'})
    return AppError('UNEXPECTED', text or 'Unexpected error.', next='Retry once; then check /account or reconcile the operation.', retryable=False)


def tool_errors(fn):
    """Wrap an MCP tool so safe errors become ToolError(isError=true) with a JSON code."""

    @wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except DomainError as exc:
            err = classify(exc)
            raise ToolError(json.dumps({'code': err.code, 'message': err.message, 'next': err.next, 'retryable': err.retryable})) from None

    return wrapper
