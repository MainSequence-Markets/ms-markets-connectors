"""Cross-provider HTTP shapes consumed by the TypeScript account explorer."""

import json

import pytest
from pydantic import ValidationError

from ms_markets_connectors.contracts.explorer import (
    AccountCapabilities,
    AccountHolding,
    AccountRecord,
    AddressRegistration,
    ExplorerCatalog,
    explorer_openapi,
)
from ms_markets_connectors.contracts.resources import AccountResponse, AddressAccountResponse

ROW = {
    "uid": "registration",
    "account_uid": "account",
    "account_name": "Example",
    "unique_identifier": "provider:testnet:example",
    "account_is_active": True,
    "is_paper": True,
}


def test_legacy_defaults_and_public_address_are_distinct():
    legacy = AccountRecord.model_validate(ROW).root
    assert isinstance(legacy, AccountResponse)
    assert legacy.credentials_stored and legacy.credential_source == "managed"
    raw = dict(ROW, credential_source="none", network="testnet", secret_key="private")
    account = AccountRecord.model_validate(raw).root
    assert isinstance(account, AddressAccountResponse)
    assert not account.credentials_stored and not account.credentials_removed
    assert "private" not in account.model_dump_json()
    with pytest.raises(ValidationError):
        AccountRecord.model_validate(dict(raw, credentials_stored=True))
    with pytest.raises(ValidationError):
        AccountRecord.model_validate(dict(ROW, credential_source="none"))


def test_address_input_rejects_identity_and_key_fields():
    valid = {"account_name": "Example", "network": "testnet", "address": "0x" + "a" * 40}
    assert AddressRegistration(**valid).model_dump() == valid
    for extra in ({"owner_uid": "other"}, {"secret_key": "private"}, {"address": "0x" + "b" * 64}):
        with pytest.raises(ValidationError):
            AddressRegistration(**(valid | extra))


def test_catalog_is_explicit_and_opt_in():
    assert ExplorerCatalog(capabilities=[]).accounts is None
    caps = AccountCapabilities(registration=True)
    public = caps.model_dump(by_alias=True)
    assert public["register"] is True and not public["list"]
    assert AccountCapabilities.model_validate(public) == caps
    with pytest.raises(ValidationError):
        AccountCapabilities.model_validate({"misspelled": True})


def test_holdings_preserve_precision_and_require_time_zone():
    row = {
        "account_uid": "account",
        "asset_identifier": "perp",
        "holdings_set_uid": "set",
        "quantity": "0.000000000000000000001",
        "direction": -1,
        "time_index": "2026-01-03T11:00:00Z",
    }
    assert AccountHolding(**row).quantity == row["quantity"]
    for change in ({"direction": 0}, {"time_index": "2026-01-01"}):
        with pytest.raises(ValidationError):
            AccountHolding(**(row | change))


def test_export_resolves_references_and_keeps_bodyless_sync():
    schema = explorer_openapi()
    assert schema == json.loads(json.dumps(schema))
    paths = schema["paths"]
    for suffix in ("", "/latest"):
        params = paths["/v1/accounts/{account_uid}/holdings" + suffix]["get"]["parameters"]
        asset = next(item for item in params if item["name"] == "asset_identifier")
        assert asset["schema"] == {"type": "array", "items": {"type": "string"}}
        assert asset["style"] == "form" and asset["explode"]
    sync = paths["/v1/accounts/{account_uid}/actions/sync"]["post"]
    assert "requestBody" not in sync
    lookup = paths["/v1/operations/{operation_uid}"]["get"]
    assert sync["responses"]["202"] == sync["responses"]["200"] == lookup["responses"]["200"]

    def walk(item):
        if isinstance(item, dict):
            if "$ref" in item:
                assert item["$ref"].startswith("#/components/schemas/")
                assert item["$ref"].split("/")[-1] in schema["components"]["schemas"]
            for value in item.values():
                walk(value)
        if isinstance(item, list):
            for value in item:
                walk(value)

    walk(schema)


def test_watch_identity_and_write_only_wallet():
    from ms_markets_connectors.contracts.explorer import ApiWalletEnrollment
    from ms_markets_connectors.services.address import scoped_address_key
    from ms_markets_connectors.services.ownership import AccountOwner

    address = "0x" + "ab" * 20

    def key(user, network, addr=address):
        return scoped_address_key(
            AccountOwner.main_sequence_user(user), market="perps", network=network, address=addr
        )

    assert key("one", "testnet") == key("one", "testnet", "0x" + address[2:].upper())
    assert len({key(u, n) for u in ("one", "two") for n in ("mainnet", "testnet")}) == 4
    secret = "f" * 64
    form = {
        "network": "testnet",
        "address": address,
        "api_wallet_address": "0x" + "cd" * 20,
        "api_wallet_private_key": secret,
    }
    wallet = ApiWalletEnrollment(**form)
    assert secret not in repr(wallet) + wallet.model_dump_json()
    with pytest.raises(ValidationError):
        ApiWalletEnrollment(**form, owner="one")
    assert explorer_openapi()["components"]["schemas"]["ApiWalletEnrollment"]["properties"][
        "api_wallet_private_key"
    ]["writeOnly"]
