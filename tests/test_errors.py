import json
import pytest
from mcp.server.fastmcp.exceptions import ToolError
from myclub_mcp.domain import DomainError, LoginRequired
from myclub_mcp.errors import AppError, classify, tool_errors


def test_app_error_is_domain_error_and_has_fields():
    e = AppError('WRITES_DISABLED', 'Live writes are disabled.', next='Enable writes in /account.', retryable=False)
    assert isinstance(e, DomainError)
    assert (e.code, e.message, e.next, e.retryable) == (
        'WRITES_DISABLED', 'Live writes are disabled.', 'Enable writes in /account.', False)


@pytest.mark.parametrize('exc,code', [
    (LoginRequired('Authentication required.'), 'LOGIN_REQUIRED'),
    (DomainError('Missing required scope: myclub:write'), 'WRITES_DISABLED'),
    (DomainError('Member could not be uniquely verified.'), 'MEMBER_NOT_UNIQUE'),
    (DomainError('PPJ page structure is unsupported.'), 'PAGE_UNSUPPORTED'),
    (DomainError('Registration is closed or the attendance controls are unavailable.'), 'REGISTRATION_CLOSED'),
    (DomainError('An earlier operation has an unknown result. Reconcile it before preparing another change.'), 'UNKNOWN_RESULT'),
    (DomainError('request_key was already used for a different action.'), 'REQUEST_KEY_CONFLICT'),
    (DomainError('Something unexpected'), 'UNEXPECTED'),
])
def test_classify_maps_safe_codes(exc, code):
    assert classify(exc).code == code


def test_classify_keeps_existing_app_error():
    e = AppError('CONNECTION_CHANGED', 'Connection changed.', retryable=True)
    assert classify(e) is e


async def test_tool_errors_raises_json_tool_error():
    @tool_errors
    async def boom():
        raise LoginRequired('Authentication required.')

    with pytest.raises(ToolError) as info:
        await boom()
    payload = json.loads(str(info.value))
    assert payload['code'] == 'LOGIN_REQUIRED'
    assert payload['message'] == 'Authentication required.'
    assert payload['retryable'] is False
    assert payload['next']
