"""Account owners vouched for by trusted applications (ADR 0019).

The API is called through the SDK's real local request identity (``local_caller``), which also
attaches the request's ``baggage`` header to the OpenTelemetry context once the caller is
verified. ``CALLER_UID`` is the vouching caller on the allow-list; ``OTHER_CALLER_UID`` is not.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from adapter import provider
from callers import CALLER_UID, OTHER_CALLER_UID
from fastapi.testclient import TestClient
from owners import (
    ALLOW_LIST,
    GATEWAY_KEY,
    GATEWAY_UID,
    OTHER_PERSON_ID,
    PERSON,
    PERSON_ID,
    SEGMENT,
    UNTRUSTED_GATEWAY_UID,
    USER_KEY,
    baggage,
    registration,
)

from ms_markets_connectors.fastapi.resources import collection_response

stored_credential_values = provider.module("account.credentials").stored_credential_values
AccountOwnedByAnotherError = provider.module("account.ownership").AccountOwnedByAnotherError
AccountOwner = provider.module("account.ownership").AccountOwner
require_owner_may_register = provider.module("account.ownership").require_owner_may_register
VOUCHING_CALLERS_ENV = provider.module("api.app.caller_context").VOUCHING_CALLERS_ENV
VouchingCallersConfigurationError = provider.module(
    "api.app.caller_context"
).VouchingCallersConfigurationError
parse_vouching_callers = provider.module("api.app.caller_context").parse_vouching_callers
create_app = provider.module("api.app.main").create_app


def test_another_owners_account_is_refused_without_naming_the_owner() -> None:
    with pytest.raises(AccountOwnedByAnotherError) as refused:
        require_owner_may_register(registration(PERSON), AccountOwner.main_sequence_user("u-1"))
    assert GATEWAY_UID not in str(refused.value)
    assert PERSON_ID not in str(refused.value)


def test_a_rotation_never_writes_the_owner() -> None:
    values = stored_credential_values(
        SimpleNamespace(api_key="PKTEST", secret_key="SKTEST"),
        source="managed",
        updated_at=None,
        actor_user_uid=CALLER_UID,
    )
    assert "owner_gateway_uid" not in values
    assert "owner_user_uid" not in values


@pytest.mark.parametrize("raw", [None, "", "  ", "[]"])
def test_an_unset_or_empty_allow_list_trusts_no_caller(raw) -> None:
    assert parse_vouching_callers(raw) == {}


def test_an_allow_list_entry_names_its_keys_by_segment() -> None:
    [entry] = parse_vouching_callers(ALLOW_LIST).values()
    assert entry.caller_uid == CALLER_UID
    assert entry.gateway_uids == frozenset({GATEWAY_UID})
    assert (entry.gateway_key, entry.user_key) == (GATEWAY_KEY, USER_KEY)


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "{}",
        json.dumps([{"caller_uid": CALLER_UID, "segment": SEGMENT}]),
        json.dumps(
            [
                {
                    "caller_uid": CALLER_UID,
                    "segment": SEGMENT,
                    "gateway_uids": [GATEWAY_UID],
                    "extra": 1,
                }
            ]
        ),
        json.dumps([{"caller_uid": CALLER_UID, "segment": "Bad-Segment", "gateway_uids": ["g"]}]),
        json.dumps([{"caller_uid": CALLER_UID, "segment": SEGMENT, "gateway_uids": []}]),
        json.dumps([{"caller_uid": "", "segment": SEGMENT, "gateway_uids": ["g"]}]),
        json.dumps([{"caller_uid": CALLER_UID, "segment": SEGMENT, "gateway_uids": ["g"]}] * 2),
    ],
)
def test_a_malformed_allow_list_is_refused_without_quoting_it(raw) -> None:
    with pytest.raises(VouchingCallersConfigurationError) as refused:
        parse_vouching_callers(raw)
    assert CALLER_UID not in str(refused.value)


def test_a_malformed_allow_list_stops_application_creation(monkeypatch, local_caller) -> None:
    monkeypatch.setenv(VOUCHING_CALLERS_ENV, "[{")
    with pytest.raises(VouchingCallersConfigurationError):
        create_app()


def test_an_allow_listed_caller_acts_for_the_person_it_names(vouching) -> None:
    answer = vouching.client.get("/test/acting-owner", headers=vouching.headers(**baggage()))
    assert answer.status_code == 200
    assert answer.json() == {"gateway_uid": GATEWAY_UID, "user_uid": PERSON_ID}


def test_an_allow_listed_caller_without_context_acts_for_itself(vouching) -> None:
    answer = vouching.client.get("/test/acting-owner", headers=vouching.headers())
    assert answer.json() == {"gateway_uid": CALLER_UID, "user_uid": CALLER_UID}


def test_context_from_a_caller_outside_the_allow_list_is_never_used(vouching) -> None:
    answer = vouching.client.get("/test/acting-owner", headers=vouching.other_headers(**baggage()))
    assert answer.json() == {"gateway_uid": OTHER_CALLER_UID, "user_uid": OTHER_CALLER_UID}


def test_a_gateway_the_entry_does_not_allow_is_refused(vouching) -> None:
    answer = vouching.client.get(
        "/test/acting-owner",
        headers=vouching.headers(**baggage(gateway=UNTRUSTED_GATEWAY_UID)),
    )
    assert answer.status_code == 403
    assert answer.json()["detail"]["code"] == "caller_context_untrusted_gateway"
    assert UNTRUSTED_GATEWAY_UID not in answer.text
    assert PERSON_ID not in answer.text


@pytest.mark.parametrize(
    "context",
    [
        baggage(person=None),
        baggage(gateway=None),
        baggage(person=GATEWAY_UID),
        baggage(person="x" * 256),
    ],
    ids=["gateway-only", "person-only", "equal-values", "oversized"],
)
def test_an_incomplete_or_invalid_person_is_refused_never_the_callers_own(
    vouching, context
) -> None:
    answer = vouching.client.get("/test/acting-owner", headers=vouching.headers(**context))
    assert answer.status_code == 400
    assert answer.json()["detail"]["code"] == "caller_context_invalid"
    assert PERSON_ID not in answer.text


def test_a_requester_bound_call_ignores_the_context(vouching) -> None:
    with patch(f"{provider.package}.api.app.identity.requester_uid", return_value="person-uid"):
        answer = vouching.client.get("/test/acting-owner", headers=vouching.headers(**baggage()))
    assert answer.json() == {"gateway_uid": "person-uid", "user_uid": "person-uid"}


def test_the_listing_filters_on_the_exact_owner_pair(monkeypatch) -> None:
    list_account_registrations = provider.module("account.services").list_account_registrations

    statements: list[Any] = []
    monkeypatch.setattr(
        f"{provider.package}.runtime.start_markets_engine",
        lambda **kwargs: SimpleNamespace(context=object()),
    )
    monkeypatch.setattr(
        "msm.repositories.base.compile_markets_statement",
        lambda statement, **kwargs: statements.append(statement) or statement,
    )
    results = iter([{"rows": []}, {"rows": [{"count": 0}]}])
    monkeypatch.setattr(
        "msm.repositories.base.execute_markets_operation", lambda operation, **kwargs: next(results)
    )

    list_account_registrations(owner=PERSON)

    sql = str(statements[0].compile(compile_kwargs={"literal_binds": True}))
    assert f"owner_gateway_uid = '{GATEWAY_UID}'" in sql
    assert f"owner_user_uid = '{PERSON_ID}'" in sql


def test_an_external_person_lists_only_their_accounts(vouching) -> None:
    with patch(
        f"{provider.package}.api.app.routers.accounts.list_accounts",
        return_value=collection_response(items=[], total=0, limit=25, offset=0),
    ) as listing:
        scoped = vouching.client.get("/v1/accounts", headers=vouching.headers(**baggage()))
        other = vouching.client.get(
            "/v1/accounts",
            params={"owner_gateway_uid": GATEWAY_UID, "owner_user_uid": OTHER_PERSON_ID},
            headers=vouching.headers(**baggage()),
        )
    assert scoped.status_code == other.status_code == 200
    assert listing.call_count == 1
    assert listing.call_args.kwargs["owner"] == PERSON
    assert other.json()["items"] == []


def test_a_main_sequence_caller_may_filter_by_owner(vouching) -> None:
    with patch(
        f"{provider.package}.api.app.routers.accounts.list_accounts",
        return_value=collection_response(items=[], total=0, limit=25, offset=0),
    ) as listing:
        unfiltered = vouching.client.get("/v1/accounts", headers=vouching.other_headers())
        filtered = vouching.client.get(
            "/v1/accounts",
            params={"owner_gateway_uid": GATEWAY_UID, "owner_user_uid": PERSON_ID},
            headers=vouching.other_headers(),
        )
        half = vouching.client.get(
            "/v1/accounts",
            params={"owner_gateway_uid": GATEWAY_UID},
            headers=vouching.other_headers(),
        )
    assert (unfiltered.status_code, filtered.status_code, half.status_code) == (200, 200, 400)
    assert [call.kwargs["owner"] for call in listing.call_args_list] == [None, PERSON]


def _scoped_routes(client: TestClient, headers: dict[str, str]) -> dict[str, int]:
    selection = {"selection": {"mode": "explicit", "uids": ["account-uid"]}, "options": {}}
    order = {
        "batch_id": "batch-1",
        "orders": [
            {
                "client_order_id": "o-1",
                "asset_identifier": f"{provider.prefix}::11111111-1111-4111-8111-111111111111",
                "symbol": "AAPL",
                "side": "buy",
                "quantity": 1,
                "order_type": "market",
                "time_in_force": "day",
            }
        ],
    }
    return {
        "get": client.get("/v1/accounts/account-uid", headers=headers).status_code,
        "update": client.patch(
            "/v1/accounts/account-uid", json={"account_name": "x"}, headers=headers
        ).status_code,
        "delete": client.delete(
            "/v1/accounts/account-uid",
            params={"confirm": "DELETE account-uid"},
            headers=headers,
        ).status_code,
        "plan delete": client.post(
            "/v1/accounts/account-uid/actions/delete/preflight", headers=headers
        ).status_code,
        "remove keys": client.post(
            "/v1/accounts/account-uid/actions/remove-keys", headers=headers
        ).status_code,
        "refresh": client.post(
            "/v1/accounts/account-uid/actions/refresh", headers=headers
        ).status_code,
        "sync": client.post("/v1/accounts/account-uid/actions/sync", headers=headers).status_code,
        "remove keys of several": client.post(
            "/v1/accounts/actions/remove-keys", json=selection, headers=headers
        ).status_code,
        "capture": client.post(
            "/v1/accounts/actions/capture-holdings", json=selection, headers=headers
        ).status_code,
        "holdings": client.get("/v1/accounts/account-uid/holdings", headers=headers).status_code,
        "orders": client.post(
            "/v1/accounts/account-uid/orders/actions/submit", json=order, headers=headers
        ).status_code,
    }


def test_an_external_person_reaches_no_other_persons_account(vouching) -> None:
    others = registration(AccountOwner(gateway_uid=GATEWAY_UID, user_uid=OTHER_PERSON_ID))
    with (
        patch(
            f"{provider.package}.api.app.services.accounts.get_account_registration",
            return_value=others,
        ),
        patch(
            f"{provider.package}.api.app.services.accounts.get_account_registrations",
            return_value={"account-uid": others},
        ),
        patch(f"{provider.package}.api.app.routers.accounts.update_account") as update,
        patch(f"{provider.package}.api.app.routers.accounts.remove_keys") as remove,
        patch(
            f"{provider.package}.api.app.routers.accounts.remove_keys_of_accounts"
        ) as remove_several,
        patch(f"{provider.package}.api.app.routers.accounts.delete_account") as delete,
        patch(f"{provider.package}.api.app.routers.accounts.preflight_delete") as plan_delete,
        patch(f"{provider.package}.api.app.routers.accounts.refresh_account") as refresh,
        patch(f"{provider.package}.api.app.routers.accounts.sync_account") as sync,
        patch(f"{provider.package}.api.app.routers.accounts.capture_holdings") as capture,
        patch(f"{provider.package}.api.app.routers.orders.submit_orders") as submit,
    ):
        answers = _scoped_routes(vouching.client, vouching.headers(**baggage()))
    assert set(answers.values()) == {404}, answers
    for touched in (
        update,
        remove,
        remove_several,
        delete,
        plan_delete,
        refresh,
        sync,
        capture,
        submit,
    ):
        touched.assert_not_called()


def test_an_external_person_reaches_their_own_account(vouching) -> None:
    own = registration(PERSON)
    with (
        patch(
            f"{provider.package}.api.app.services.accounts.get_account_registration",
            return_value=own,
        ),
        patch(f"{provider.package}.api.app.routers.accounts.get_account", return_value=own),
    ):
        answer = vouching.client.get(
            "/v1/accounts/account-uid", headers=vouching.headers(**baggage())
        )
    assert answer.status_code == 200
    assert answer.json()["owner"]["user_uid"] == PERSON_ID


def test_calls_for_main_sequence_users_are_not_scoped(vouching) -> None:
    others = registration(PERSON)
    with (
        patch(
            f"{provider.package}.api.app.services.accounts.get_account_registration"
        ) as access_read,
        patch(f"{provider.package}.api.app.routers.accounts.get_account", return_value=others),
    ):
        answer = vouching.client.get("/v1/accounts/account-uid", headers=vouching.headers())
    assert answer.status_code == 200
    access_read.assert_not_called()
