"""Registration, key lifetimes and wire behavior shared by every venue."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from mainsequence_command_center import ResourceCollection as Collection
from mainsequence_command_center import ResourceDiscovery

from ms_markets_connectors.contracts.resources import (
    AccountResponse,
    ResourceCollection,
    ResourceDiscoveryResponse,
)
from ms_markets_connectors.services.bars import validate_configuration_scope
from ms_markets_connectors.services.execution import batch_status
from ms_markets_connectors.services.keys import effective_status
from ms_markets_connectors.services.ownership import (
    AccountOwner,
    OwnerPolicy,
    is_claim_by_external_person,
    registered_owner,
)

MEMBER = AccountOwner.main_sequence_user("member")
PERSON = AccountOwner("gateway", "person")
POLICY = OwnerPolicy(owned_by_another=PermissionError, without_owner=LookupError)


def test_collection_and_discovery_use_command_center_types():
    assert issubclass(ResourceCollection, Collection)
    assert issubclass(ResourceDiscoveryResponse, ResourceDiscovery)


@pytest.mark.parametrize("owner", [None, MEMBER, PERSON])
def test_owner_round_trip_and_public_fields(owner):
    row = {
        "uid": "row",
        "account_uid": "account",
        "unique_identifier": "ref",
        "account_name": "name",
        "account_is_active": True,
        "is_paper": True,
        "credential_source": "imported",
        "credentials_stored": True,
    }
    private = {
        "api_key",
        "secret_key",
        "api_secret",
        "api_key_secret_name",
        "api_key_fingerprint",
        "raw_account_payload",
    }
    row.update(dict.fromkeys(private, "private"))
    row.update(owner.column_values() if owner else {"owner_gateway_uid": "incomplete"})
    assert registered_owner(row) == owner
    public = AccountResponse.model_validate(row).model_dump(mode="json")
    assert public["owner"] == (
        {"gateway_uid": owner.gateway_uid, "user_uid": owner.user_uid} if owner else None
    )
    assert public["credential_source"] == "imported" and public["credentials_stored"]
    assert private.isdisjoint(public)
    assert "private" not in str(public)


@pytest.mark.parametrize("registration", [None, {"account_uid": "legacy"}])
def test_unowned_rows_can_be_claimed_but_cannot_own_portfolios(registration):
    for principal in (PERSON, MEMBER):
        POLICY.require_owner_may_register(registration, principal)
        POLICY.require_owner_may_configure(registration, principal)
        assert is_claim_by_external_person(registration, principal) == principal.is_external
    assert not is_claim_by_external_person(registration, None)
    if registration is None:
        POLICY.require_account_owner(None, MEMBER)  # Missing account is handled by the caller.
    else:
        with pytest.raises(LookupError):
            POLICY.require_account_owner(registration, MEMBER)


def test_gateway_and_user_are_both_part_of_the_owner():
    row = PERSON.column_values()
    assert PERSON.is_external and not MEMBER.is_external
    assert not is_claim_by_external_person(row, PERSON)
    for check in (
        POLICY.require_owner_may_register,
        POLICY.require_owner_may_configure,
        POLICY.require_account_owner,
    ):
        check(row, PERSON)
        for other in (
            MEMBER,
            AccountOwner("different", "person"),
            AccountOwner("gateway", "other"),
        ):
            with pytest.raises(PermissionError):
                check(row, other)


def test_only_pending_key_requests_expire_at_the_deadline():
    deadline = datetime(2026, 1, 1, tzinfo=UTC)
    pending = SimpleNamespace(status="pending", expires_at=deadline)
    assert effective_status(pending, now=deadline - timedelta(microseconds=1)) == "pending"
    assert effective_status(pending, now=deadline) == "expired"
    pending.status = "completed"
    assert effective_status(pending, now=deadline + timedelta(days=1)) == "completed"


def test_bar_sources_are_mutually_exclusive():
    asset = uuid4()
    assert validate_configuration_scope(
        asset_source=" ASSETS ", asset_uids=[asset, str(asset)]
    ) == ("assets", [asset])
    assert validate_configuration_scope(asset_source="account_holdings", asset_uids=None) == (
        "account_holdings",
        [],
    )
    assert validate_configuration_scope(
        asset_source="portfolios", asset_uids=None, portfolio_owned=True
    ) == ("portfolios", [])
    for source, uids, owned in [
        ("assets", [], False),
        ("universe", None, False),
        ("account_holdings", None, True),
        ("portfolios", [asset], True),
    ]:
        with pytest.raises(ValueError):
            validate_configuration_scope(
                asset_source=source, asset_uids=uids, portfolio_owned=owned
            )


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        ([], "failed"),
        (["submitted"], "submitted"),
        (["filled"], "filled"),
        (["filled", "submitted"], "partially_filled"),
        (["filled", "rejected"], "partially_filled"),
        (["rejected", "rejected"], "rejected"),
        (["cancelled", "expired"], "failed"),
    ],
)
def test_batch_outcome_uses_terminal_state_and_filled_quantity(statuses, expected):
    records = [
        SimpleNamespace(status=s, terminal=s != "submitted", filled_quantity=int(s == "filled"))
        for s in statuses
    ]
    assert batch_status(records) == expected
