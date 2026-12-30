from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from mainsequence_command_center import InMemoryOperationStore, OperationError

from ms_markets_connectors.client import (
    ConnectorClient,
    ConnectorError,
    InvalidResponse,
    OperationMismatch,
    ReleaseTransport,
)
from ms_markets_connectors.contracts.account_sync import AccountSyncRequest, AccountSyncResult


def operation():
    store = InMemoryOperationStore[AccountSyncRequest, AccountSyncResult](poll_after_ms=25)
    account = str(uuid4())
    queued = store.create(
        action="account_sync",
        owner_uid="caller",
        request=AccountSyncRequest(account_uid=account),
        steps=[("capture", "Capture")],
    )
    body = queued.model_dump(mode="json")
    store.start(queued.operation_uid, step_key="capture")
    failure = store.fail(
        queued.operation_uid, error=OperationError(code="unavailable", message="Unavailable")
    )
    return account, body, failure.model_dump(mode="json")


def response(code, data):
    return SimpleNamespace(status_code=code, json=lambda: data)


def test_explorer_client_preserves_switches_and_address_account_identity():
    transport = Mock()
    uid = str(uuid4())
    row = {
        "account_uid": uid,
        "uid": uid,
        "unique_identifier": "address:test",
        "account_name": "Reader",
        "is_paper": True,
        "account_is_active": True,
        "credential_source": "none",
        "network": "testnet",
    }
    transport.request.side_effect = [
        response(200, {"capabilities": [], "accounts": {"register": True, "rotate": False}}),
        response(200, row),
        response(200, row | {"account_uid": str(uuid4())}),
    ]
    client = ConnectorClient(transport)
    flags = client.capabilities().accounts
    assert flags.registration and not flags.rotate
    account = client.account(uid)
    assert account.network == "testnet" and not account.credentials_stored
    with pytest.raises(OperationMismatch):
        client.account(uid)


def test_poll_observes_terminal_failure_without_replaying():
    account, queued, failure = operation()
    transport = Mock()
    transport.request.side_effect = [response(202, queued), response(200, failure)]
    sleep = Mock()
    client = ConnectorClient(transport, sleep=sleep)
    result = client.wait(client.sync_account(account))
    assert result.error.code == "unavailable"
    sleep.assert_called_once_with(0.025)
    post, get = transport.request.call_args_list
    assert post.args == ("POST", f"/v1/accounts/{account}/actions/sync")
    assert post.kwargs == {"timeout": 60}
    assert get.args == ("GET", f"/v1/operations/{result.operation_uid}")


def test_deadline_and_cancellation_stop_before_poll():
    account, queued, _ = operation()
    transport = Mock()
    transport.request.return_value = response(202, queued)
    client = ConnectorClient(transport)
    current = client.sync_account(account)
    with pytest.raises(TimeoutError):
        client.wait(current, timeout=0.01)
    with pytest.raises(InterruptedError):
        client.wait(current, cancelled=lambda: True)
    transport.request.assert_called_once()


def test_refusals_do_not_quote_the_response_or_follow_another_route():
    transport = Mock()
    transport.request.return_value = response(403, {"detail": "sensitive input"})
    with pytest.raises(ConnectorError) as e:
        ConnectorClient(transport).sync_account(uuid4())
    assert e.value.status == 403 and "sensitive" not in str(e.value)
    transport.request.assert_called_once()
    transport.request.return_value = response(200, {"detail": "sensitive input"})
    with pytest.raises(InvalidResponse) as e:
        ConnectorClient(transport).capabilities()
    assert "sensitive" not in str(e.value)


def test_identity_and_path_validation():
    _, queued, _ = operation()
    transport = Mock()
    transport.request.return_value = response(200, queued)
    client = ConnectorClient(transport)
    with pytest.raises(OperationMismatch):
        client.sync_account(uuid4())
    with pytest.raises(OperationMismatch):
        client.operation(uuid4())
    with pytest.raises(ValueError):
        client.account("../other")
    with pytest.raises(ValueError):
        client.discovery("../other")
    assert transport.request.call_count == 2


def test_release_auth_and_receipt_belong_to_sdk():
    call = SimpleNamespace(
        url="https://example.invalid/x", headers={"x-receipt": "opaque"}, record=Mock(), timeout=3
    )

    @contextmanager
    def authorize(method, path, timeout):
        assert (method, path, timeout) == ("GET", "/v1/project-state/capabilities", 15)
        yield call

    http = Mock()
    http.request.return_value = response(200, {"capabilities": []})
    client = ConnectorClient(ReleaseTransport(SimpleNamespace(call=authorize), http), timeout=15)
    assert client.capabilities().features == []
    http.request.assert_called_once_with("GET", call.url, headers=call.headers, timeout=3)
    call.record.assert_called_once_with(http.request.return_value)
