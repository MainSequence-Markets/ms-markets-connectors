"""Account owners vouched for by trusted applications (ADR 0019).

The API is called through the SDK's real local request identity (``local_caller``), which also
attaches the request's ``baggage`` header to the OpenTelemetry context once the caller is
verified. ``CALLER_UID`` is the vouching caller on the allow-list; ``OTHER_CALLER_UID`` is not.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from adapter import provider
from callers import CALLER_UID
from fastapi.testclient import TestClient

AccountOwner = provider.module("account.ownership").AccountOwner
VOUCHING_CALLERS_ENV = provider.module("api.app.caller_context").VOUCHING_CALLERS_ENV
acting_owner = provider.module("api.app.identity").acting_owner
create_app = provider.module("api.app.main").create_app

GATEWAY_UID = "77777777-7777-4777-8777-777777777777"
UNTRUSTED_GATEWAY_UID = "88888888-8888-4888-8888-888888888888"
PERSON_ID = "person-0001"
OTHER_PERSON_ID = "person-0002"
SEGMENT = "acme"
GATEWAY_KEY = f"mainsequence.{SEGMENT}.external_user_gateway"
USER_KEY = f"mainsequence.{SEGMENT}.external_user_uid"
PERSON = AccountOwner(gateway_uid=GATEWAY_UID, user_uid=PERSON_ID)
ALLOW_LIST = json.dumps(
    [{"caller_uid": CALLER_UID, "segment": SEGMENT, "gateway_uids": [GATEWAY_UID]}]
)


def baggage(gateway: str | None = GATEWAY_UID, person: str | None = PERSON_ID) -> dict[str, str]:
    members = [
        f"{key}={value}" for key, value in ((GATEWAY_KEY, gateway), (USER_KEY, person)) if value
    ]
    return {"baggage": ",".join(members)} if members else {}


def registration(owner: AccountOwner | None, uid: str = "account-uid") -> dict[str, Any]:
    return {
        "uid": uid,
        "account_uid": uid,
        "unique_identifier": f"123__{provider.prefix}_PAPER",
        "account_name": "Paper",
        "is_paper": True,
        "account_is_active": True,
        **(owner.column_values() if owner else {}),
    }


@pytest.fixture
def vouching(monkeypatch: pytest.MonkeyPatch, local_caller) -> SimpleNamespace:
    """The local caller is on the allow-list for one gateway; the other local caller is not."""
    monkeypatch.setenv(VOUCHING_CALLERS_ENV, ALLOW_LIST)
    app = create_app()

    @app.get("/test/acting-owner")
    def probe() -> dict[str, str]:
        owner = acting_owner()
        return {"gateway_uid": owner.gateway_uid, "user_uid": owner.user_uid}

    return SimpleNamespace(
        client=TestClient(app),
        headers=lambda **extra: {**local_caller.headers, **extra},
        other_headers=lambda **extra: {**local_caller.other_headers, **extra},
    )
