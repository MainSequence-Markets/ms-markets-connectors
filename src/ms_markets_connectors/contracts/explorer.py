"""Versioned account explorer wire contract. Emit JSON via python -m ...contracts.explorer."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal

from mainsequence_command_center import ResourceCollection
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, RootModel, SecretStr
from pydantic.json_schema import models_json_schema

from .account_management import (
    AccountDeleted,
    AccountDeletionReview,
    AccountKeyRequest,
    AccountKeyRequests,
    AccountKeysRemoved,
    AccountPatch,
    ManagedRegistration,
)
from .account_sync import ACCOUNT_SYNC_PATH, OPERATION_PATH, AccountSyncOperation
from .resources import (
    AccountResponse,
    AddressAccountResponse,
    CapabilityCatalogResponse,
    ResourceDiscoveryResponse,
)


class AccountAccess(BaseModel):
    """Authentication for reading and signing are independent capabilities."""

    read_auth: Literal["public_address", "api_key"]
    networks: list[Literal["mainnet", "testnet"]] = Field(default_factory=list)
    api_wallet_enrollment: bool = False
    trading_enabled: bool = False


class ApiWalletEnrollment(BaseModel):
    """Write-only delegated EVM credential, submitted separately from registration."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    network: Literal["testnet", "mainnet"]
    address: str = Field(pattern=r"^0x[0-9a-fA-F]{40}$")
    api_wallet_address: str = Field(pattern=r"^0x[0-9a-fA-F]{40}$")
    api_wallet_private_key: SecretStr = Field(
        exclude=True, repr=False, min_length=64, max_length=66
    )


class ConnectorConfiguration(BaseModel):
    """Optional server-supplied project metadata. Callers never choose the acting user."""

    organization_environment_uid: str | None = None
    organization_environment_name: str | None = None
    agent_uid: str | None = None
    request_user_uid: str | None = None
    account_access: AccountAccess | None = None
    account_family: str | None = None
    paper_environment: str | None = None
    migrated_market_data_profiles: list[str] | None = None


class AccountCapabilities(BaseModel):
    """Exact switches. Servers must also authorize each request."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    list: bool = False
    detail: bool = False
    registration: bool = Field(False, alias="register")
    latest: bool = False
    history: bool = False
    sync: bool = False
    recover: bool = False

    # Omit disabled additions for the original strict v1 readers.
    edit: bool = Field(False, exclude_if=lambda value: not value)
    activate: bool = Field(False, exclude_if=lambda value: not value)
    rotate: bool = Field(False, exclude_if=lambda value: not value)
    remove_keys: bool = Field(False, exclude_if=lambda value: not value)
    delete: bool = Field(False, exclude_if=lambda value: not value)
    key_requests: bool = Field(False, exclude_if=lambda value: not value)
    bulk_capture: bool = Field(False, exclude_if=lambda value: not value)
    bulk_remove_keys: bool = Field(False, exclude_if=lambda value: not value)

    @classmethod
    def managed(cls, *, key_requests: bool = False, bulk: bool = False):
        """Use only on providers implementing the complete managed account lifecycle."""
        return cls(
            list=True,
            detail=True,
            registration=True,
            latest=True,
            history=True,
            sync=True,
            edit=True,
            activate=True,
            rotate=True,
            remove_keys=True,
            delete=True,
            key_requests=key_requests,
            bulk_capture=bulk,
            bulk_remove_keys=bulk,
        )


class ExplorerCatalog(CapabilityCatalogResponse):
    """Omission preserves older catalogs. An explicit empty object disables everything."""

    accounts: AccountCapabilities | None = None


class AccountHolding(BaseModel):
    time_index: AwareDatetime
    account_uid: str
    asset_identifier: str
    asset_uid: str | None = None
    holdings_set_uid: str
    quantity: float | str | None
    direction: Literal[-1, 1]
    is_trade_snapshot: bool | None = None
    target_trade_time: datetime | None = None
    extra_details: dict[str, Any] | None = None


class AccountPage(ResourceCollection[AccountResponse | AddressAccountResponse]):
    pass


class HoldingsPage(ResourceCollection[AccountHolding]):
    pass


class RegistrationReview(BaseModel):
    """Public preflight summary. Credentials are only in the provider's request."""

    account_unique_identifier: str
    is_paper: bool
    equity: float | str | None = None
    cash: float | str | None = None
    cash_asset_identifiers_to_ensure: list[str] = Field(default_factory=list)
    would_write_holdings: int = Field(ge=0)
    unresolved_symbols: list[str]
    network: Literal["mainnet", "testnet"] | None = None
    address: str | None = None
    account_number: str | None = None
    status: str | None = None
    credential_source: str | None = None
    allowed: bool = True
    blockers: list[str] = Field(default_factory=list)


class AddressRegistration(BaseModel):
    """Example request for a public EVM address. Enrollment policy is server-owned."""

    model_config = ConfigDict(extra="forbid")
    account_name: str = Field(min_length=1, max_length=100)
    network: Literal["testnet", "mainnet"]
    address: str = Field(pattern=r"^0x[0-9a-fA-F]{40}$")


class AccountRecord(RootModel[AccountResponse | AddressAccountResponse]):
    """One public record, with provider-specific authentication metadata."""


_ACCOUNTS = "/v1/accounts"
_DETAIL = _ACCOUNTS + "/{account_uid}"
_HOLDINGS = _DETAIL + "/holdings"
_KEYS = _ACCOUNTS + "/key-requests"
_KEY = _KEYS + "/{key_request_uid}"

# Operation IDs also generate the TypeScript client's relative URLs.
ROUTES = {
    "configuration": ("get", "/v1/project-state/configuration", ConnectorConfiguration),
    "capabilities": ("get", "/v1/project-state/capabilities", ExplorerCatalog),
    "accounts": ("get", _ACCOUNTS, AccountPage),
    "discovery": ("get", _ACCOUNTS + "/discovery", ResourceDiscoveryResponse),
    "detail": ("get", _DETAIL, AccountRecord),
    "update": ("patch", _DETAIL, AccountRecord),
    "enrollApiWallet": ("post", _DETAIL + "/actions/enroll-api-wallet", AddressAccountResponse),
    "removeKeys": ("post", _DETAIL + "/actions/remove-keys", AccountKeysRemoved),
    "deletionReview": ("post", _DETAIL + "/actions/delete/preflight", AccountDeletionReview),
    "deleteAccount": ("delete", _DETAIL, AccountDeleted),
    "keyRequests": ("get", _KEYS, AccountKeyRequests),
    "keyRequest": ("get", _KEY, AccountKeyRequest),
    "cancelRequest": ("post", _KEY + "/actions/cancel", AccountKeyRequest),
    "preflight": ("post", _ACCOUNTS + "/registration/preflight", RegistrationReview),
    "register": ("post", _ACCOUNTS, AccountRecord),
    "latest": ("get", _HOLDINGS + "/latest", HoldingsPage),
    "latestDiscovery": ("get", _HOLDINGS + "/latest/discovery", ResourceDiscoveryResponse),
    "history": ("get", _HOLDINGS, HoldingsPage),
    "historyDiscovery": ("get", _HOLDINGS + "/discovery", ResourceDiscoveryResponse),
    "sync": ("post", ACCOUNT_SYNC_PATH, AccountSyncOperation),
    "operation": ("get", OPERATION_PATH, AccountSyncOperation),
    "recover": ("post", OPERATION_PATH + "/actions/recover", AccountSyncOperation),
}


def explorer_openapi() -> dict[str, Any]:
    """The union of optional provider capabilities, never an assertion of live availability."""
    models = {route[2] for route in ROUTES.values()} | {AddressRegistration}
    _, schema = models_json_schema(
        [(model, "serialization") for model in sorted(models, key=lambda m: m.__name__)]
        + [
            (ApiWalletEnrollment, "validation"),
            (ManagedRegistration, "validation"),
            (AccountPatch, "validation"),
        ],
        by_alias=True,
        ref_template="#/components/schemas/{model}",
    )
    definitions = schema["$defs"]
    paths: dict[str, Any] = {}
    for name, (method, path, model) in ROUTES.items():
        response = {
            "description": "Account connector response",
            "content": {
                "application/json": {"schema": {"$ref": f"#/components/schemas/{model.__name__}"}}
            },
        }
        operation: dict[str, Any] = {
            "operationId": name,
            "parameters": [
                {"in": "path", "name": part[1:-1], "required": True, "schema": {"type": "string"}}
                for part in path.split("/")
                if part.startswith("{")
            ],
            "responses": {"201" if name == "register" else "200": response},
        }
        if name in {"accounts", "history", "latest"}:
            fields = {"limit": "integer", "offset": "integer", "ordering": "string"}
            if name == "accounts":
                fields.update(search="string", is_paper="boolean", active="boolean")
            else:
                operation["parameters"].append(
                    {
                        "name": "asset_identifier",
                        "in": "query",
                        "style": "form",
                        "explode": True,
                        "schema": {"type": "array", "items": {"type": "string"}},
                    }
                )
            operation["parameters"].extend(
                {"name": key, "in": "query", "schema": {"type": kind}}
                for key, kind in fields.items()
            )
        if name in {"register", "preflight"}:
            operation["requestBody"] = {
                "required": True,
                "description": "Provider-defined registration fields. Never include an owner.",
                "content": {
                    "application/json": {"schema": {"type": "object", "additionalProperties": True}}
                },
            }
        if name in {"update", "enrollApiWallet"}:
            schema_name = "AccountPatch" if name == "update" else "ApiWalletEnrollment"
            operation["requestBody"] = {
                "required": True,
                "content": {
                    "application/json": {"schema": {"$ref": f"#/components/schemas/{schema_name}"}}
                },
            }
        if name == "deleteAccount":
            operation["parameters"].append(
                {
                    "name": "confirm",
                    "in": "query",
                    "required": True,
                    "description": "Exactly DELETE followed by a space and the account UID.",
                    "schema": {"type": "string"},
                }
            )
        if name == "sync":
            operation["responses"]["202"] = response
        paths.setdefault(path, {})[method] = operation
    return {
        "openapi": "3.1.0",
        "info": {"title": "Markets connector accounts", "version": "1.1.0"},
        "paths": paths,
        "components": {"schemas": definitions},
    }


if __name__ == "__main__":
    print(json.dumps(explorer_openapi(), indent=2, sort_keys=True, allow_nan=False))
