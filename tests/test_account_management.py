import pytest
from pydantic import ValidationError

from ms_markets_connectors.contracts.account_management import (
    AccountKeyRequest,
    AccountPatch,
    ManagedRegistration,
)
from ms_markets_connectors.contracts.explorer import AccountCapabilities, explorer_openapi

KEYS = {"source": "managed", "api_key": "test-key", "secret_key": "test-secret"}


def test_managed_keys_are_write_only_and_owner_is_never_an_input():
    body = {"account_name": "demo", "environment": "paper", "credentials": KEYS}
    model = ManagedRegistration.model_validate(body)
    assert model.credentials.api_key.get_secret_value() == "test-key"
    for text in [str(model), repr(model), model.model_dump_json()]:
        assert "test-key" not in text and "test-secret" not in text
    with pytest.raises(ValidationError) as error:
        ManagedRegistration.model_validate(body | {"owner": "forbidden"})
    assert "test-secret" not in str(error.value)
    for value in ("test-key", " ", ""):
        with pytest.raises(ValidationError):
            ManagedRegistration.model_validate(body | {"credentials": KEYS | {"secret_key": value}})


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"account_name": " "},
        {"account_is_active": None},
        {"account_is_active": 1},
        {"owner_uid": "x"},
        {"key_request_uid": "x", "account_name": "test"},
        {"credentials": {"api_key": "partial"}},
        {"credentials": None},
    ],
)
def test_patch_requires_an_explicit_change(body):
    with pytest.raises(ValidationError):
        AccountPatch.model_validate(body)


def test_partial_patch_keeps_false_and_does_not_send_other_fields():
    patch = AccountPatch(account_is_active=False)
    assert patch.model_dump(exclude_unset=True) == {"account_is_active": False}
    assert AccountPatch.model_validate({"credentials": KEYS, "key_request_uid": "request"})


def test_registration_gets_its_account_on_completion_and_rotation_always_has_one():
    data = {
        "uid": "request",
        "action": "register",
        "account_name": None,
        "environment": "paper",
        "status": "pending",
        "account_uid": None,
        "completed_at": None,
        "created_at": "2026-01-01T10:00:00Z",
        "expires_at": "2026-01-01T11:00:00Z",
    }
    assert AccountKeyRequest.model_validate(data)
    completed = data | {"status": "completed", "completed_at": "2026-01-01T10:15:00Z"}
    assert AccountKeyRequest.model_validate(completed | {"account_uid": "new"}).account_uid == "new"
    with pytest.raises(ValidationError):
        AccountKeyRequest.model_validate(completed)
    for patch in (
        {"account_uid": "x"},
        {"account_uid": ""},
        {"account_uid": "x", "status": "cancelled"},
        {"action": "rotate", "account_uid": " "},
        {"action": "rotate"},
        {"api_key": "unexpected"},
        {"expires_at": "2026-01-01T11:00:00"},
    ):
        with pytest.raises(ValidationError):
            AccountKeyRequest.model_validate(data | patch)
    assert AccountKeyRequest.model_validate(data | {"action": "rotate", "account_uid": "x"})


def test_managed_features_are_opt_in_and_old_reader_shape_is_unchanged():
    old = AccountCapabilities(list=True).model_dump(by_alias=True)
    assert set(old) == {"list", "detail", "register", "latest", "history", "sync", "recover"}
    flags = AccountCapabilities.managed(bulk=True).model_dump(by_alias=True)
    assert flags["bulk_remove_keys"] and flags["activate"] and flags["delete"]
    assert "key_requests" not in flags
    assert AccountCapabilities.managed(key_requests=True).key_requests


def test_management_paths_and_write_only_schema():
    api = explorer_openapi()
    detail = api["paths"]["/v1/accounts/{account_uid}"]
    assert detail["patch"]["operationId"] == "update"
    assert detail["delete"]["parameters"][-1]["name"] == "confirm"
    assert detail["delete"]["parameters"][-1]["required"] is True
    models = api["components"]["schemas"]
    assert models["AccountPatch"]["additionalProperties"] is False
    for field in ("api_key", "secret_key"):
        assert models["ManagedCredentials"]["properties"][field]["writeOnly"] is True
