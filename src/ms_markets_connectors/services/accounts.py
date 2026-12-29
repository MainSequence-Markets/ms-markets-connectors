"""Account registration, ownership, listing, key removal and refresh through authorized provider adapters."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from ms_markets_connectors.providers.identity import Venue
from ms_markets_connectors.services.holdings import validate_report
from ms_markets_connectors.services.markets import all_together, read_in_batches
from ms_markets_connectors.services.ownership import AccountOwner


def cash_asset_exists(identifier: str) -> bool:
    """Return whether the canonical cash-currency ``Asset`` already exists."""
    from msm.api.assets import Asset

    return Asset.get_by_unique_identifier(identifier) is not None


def ensure_cash_currency_asset(identifier: str) -> str:
    """Idempotently ensure one canonical ms-markets currency Asset.

    Cash is an account balance denominated in a shared currency, not a provider catalog asset.
    Consequently this writes only the built-in currency ``AssetType`` and ``Asset`` rows: it never
    creates a provider detail or ``CurrencySpot`` row.
    """
    from msm.api.assets import Asset, AssetType
    from msm.constants import ASSET_TYPE_CURRENCY, ASSET_TYPE_CURRENCY_DEFINITION

    currency_identifier = str(identifier).strip().upper()
    if not currency_identifier:
        raise ValueError("A cash currency Asset identifier is required.")
    AssetType.upsert(**ASSET_TYPE_CURRENCY_DEFINITION.as_payload())
    asset = Asset.upsert(
        unique_identifier=currency_identifier,
        asset_type=ASSET_TYPE_CURRENCY,
    )
    return str(asset.unique_identifier)


@dataclass(frozen=True, slots=True, kw_only=True)
class RegisterAccountPorts:
    """Dependencies of register_account. The provider supplies its own storage and policies."""

    save_details: Callable[..., dict[str, Any]]
    register_account_holdings: Callable[..., Any]
    resolve_account_registration_holdings: Callable[..., Any]
    AccountInUseError: type[Any]
    AccountRegistrationResultType: type[Any]
    enum_str: Callable[..., Any]
    build_account_unique_identifier: Callable[..., Any]
    read_account: Callable[..., Any]
    require_owner_may_register: Callable[..., Any]
    existing_registration: Callable[..., Any]
    written_registration: Callable[..., Any]
    claimed_account_in_use: Callable[..., Any]
    publish_flat: Callable[[uuid.UUID | str, dt.datetime], uuid.UUID] | None = None


def register_account(
    *,
    trading_client: Any,
    context: Any,
    detail_table: str,
    credential_source: str,
    paper: bool = True,
    account_name: str | None = None,
    owner: AccountOwner | None = None,
    snapshot_time: dt.datetime | None = None,
    cash_asset_identifier: str,
    ports: RegisterAccountPorts,
) -> Any:
    """Check ownership and publish the initial snapshot before persisting private details.

    The provider opens credentials, binds a client and saves encrypted values in its
    own store. This workflow receives only the client and a credential source label.
    """
    from msm.api.accounts import Account

    snapshot = ports.read_account(trading_client)
    account_model = snapshot.account

    if ports.publish_flat is not None:
        validate_report(snapshot)
    when = snapshot_time or dt.datetime.now(dt.UTC)
    unique_identifier = ports.build_account_unique_identifier(
        account_number=str(getattr(account_model, "account_number", "")), is_paper=paper
    )
    status = (ports.enum_str(getattr(account_model, "status", None)) or "").upper()

    from ms_markets_connectors.services.registration import register_snapshot

    existing = ports.existing_registration(context, unique_identifier)
    account, holdings = register_snapshot(
        existing=existing,
        owner=owner,
        identifier=unique_identifier,
        check_owner=ports.require_owner_may_register,
        in_use=ports.claimed_account_in_use,
        conflict=ports.AccountInUseError,
        resolve=lambda: ports.resolve_account_registration_holdings(
            trading_client=trading_client,
            positions=snapshot.positions,
            cash=getattr(account_model, "cash", None),
            cash_asset_identifier=cash_asset_identifier,
        ),
        account_values={
            "unique_identifier": unique_identifier,
            "account_name": account_name or unique_identifier,
            "is_paper": paper,
            "account_is_active": status == "ACTIVE",
        },
        register=ports.register_account_holdings,
        upsert_empty=Account.upsert,
        observed_at=when,
        publish_flat=ports.publish_flat,
    )

    values = _listing_values(account)
    if owner is not None:
        values.update(owner.column_values())
    detail_values = ports.save_details(account, snapshot, unique_identifier, when, values)

    return ports.AccountRegistrationResultType(
        account_unique_identifier=unique_identifier,
        account_uid=str(account.uid),
        is_paper=paper,
        detail_table=detail_table,
        holdings_rows=len(holdings.positions),
        credential_source=credential_source,
        registration=ports.written_registration(account, existing, detail_values),
    )


def _registration_details(
    context: Any, condition: Any, *, registration_columns: Callable[..., Any]
) -> dict[str, Any] | None:
    """One details row matching ``condition``, without the keys (``registration_columns``)."""
    from msm.api.base import operation_result_rows
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import select

    statement = select(*registration_columns()).where(condition).limit(1)
    rows = operation_result_rows(
        execute_markets_operation(
            compile_markets_statement(statement, context=context, operation="select"),
            context=context,
        )
    )
    return rows[0] if rows else None


def _existing_registration(
    context: Any,
    unique_identifier: str,
    *,
    ProviderAccountDetails: type[Any],
    registration_details: Callable[..., Any],
) -> dict[str, Any] | None:
    """The details row already recorded for this provider account identity, if any.

    It carries what registration checks, the owner and Secret references from before
    revision 0018, so this one read of this project's table is the only one. Markets is read only
    for an external person's claim of an account without a details row
    (``_claimed_account_in_use``).
    """
    return registration_details(
        context,
        ProviderAccountDetails.__table__.c.account_unique_identifier == unique_identifier,
    )


def _claimed_account_in_use(
    existing: dict[str, Any] | None,
    unique_identifier: str,
    *,
    provider_enabled_account_configurations: Callable[..., Any],
) -> bool:
    """Whether enabled configurations run on the account an external person would claim.

    Without a details row the Account can still exist, from a registration removed earlier, and
    configurations can still name it, so Markets is asked for it by identity.
    """
    if existing is not None:
        account_uid = existing.get("account_uid")
    else:
        from msm.api.accounts import Account

        account = Account.get_by_unique_identifier(unique_identifier)
        account_uid = account.uid if account is not None else None
    return account_uid is not None and bool(provider_enabled_account_configurations(account_uid))


@dataclass(frozen=True)
class AccountConfigurations:
    """The enabled configurations that run with one account's keys."""

    bar_uids: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.bar_uids)

    def __len__(self) -> int:
        return len(self.bar_uids)


def enabled_account_configurations(
    account_uid: uuid.UUID | str, *, bar_configurations_for_account: Callable[..., Any]
) -> AccountConfigurations:
    """The bar configurations that run with the account's keys: those still ``enabled``."""
    return AccountConfigurations(
        bar_uids=tuple(
            str(configuration.uid)
            for configuration in bar_configurations_for_account(account_uid)
            if configuration.enabled
        ),
    )


def _written_registration(
    account: Any,
    existing: dict[str, Any] | None,
    detail_values: dict[str, Any],
    *,
    ProviderAccountDetails: type[Any],
) -> dict[str, Any]:
    """The registration as just written, without the keys: what a registration read answers."""
    from metatables import EncryptedString

    sealed = {
        column.key
        for column in ProviderAccountDetails.__table__.columns
        if isinstance(column.type, EncryptedString)
    }
    detail = {
        **(existing or {}),
        **{key: value for key, value in detail_values.items() if key not in sealed},
        "account_uid": str(account.uid),
        "credentials_stored": True,
    }
    return _registration_row(account.model_dump(mode="json"), detail)


def plan_account(
    *,
    trading_client: Any,
    credential_source: str,
    paper: bool = True,
    cash_asset_identifier: str,
    asset_resolver: Callable[[Any], str | None] | None = None,
    enum_str: Callable[..., Any],
    build_account_holdings_rows: Callable[..., Any],
    build_account_unique_identifier: Callable[..., Any],
    read_account: Callable[..., Any],
    provider_resolve_held_assets: Callable[..., Any],
    provider_cash_asset_exists: Callable[..., Any],
    venue: Venue,
) -> dict[str, Any]:
    """Read-only dry run: resolve the account + holdings without writing anything.

    Attaches the runtime for read-only identity checks. Missing provider-native assets are reported
    as planned registrations; no asset, account, or holdings row is written, and the keys are
    stored only by execution.
    """
    snapshot = read_account(trading_client)
    account_model = snapshot.account
    unique_identifier = build_account_unique_identifier(
        account_number=str(getattr(account_model, "account_number", "")), is_paper=paper
    )
    resolution = None
    active_asset_resolver = asset_resolver
    if active_asset_resolver is None:
        resolution = provider_resolve_held_assets(
            trading_client=trading_client, positions=snapshot.positions
        )
        identifiers_by_position_id = resolution.identifiers_by_position_id

        def active_asset_resolver(position):
            return identifiers_by_position_id.get(id(position))

    cash_identifier = str(cash_asset_identifier).strip().upper()
    cash_asset_identifiers_to_ensure = (
        [] if provider_cash_asset_exists(cash_identifier) else [cash_identifier]
    )
    rows, unresolved_symbols = build_account_holdings_rows(
        positions=snapshot.positions,
        cash=getattr(account_model, "cash", None),
        resolve_asset=active_asset_resolver,
        currency_identifier=cash_identifier,
    )
    assets_to_register = sorted(
        str(venue.asset_id(asset)) for asset in (resolution.new_assets if resolution else [])
    )
    return {
        "account_unique_identifier": unique_identifier,
        "account_number": getattr(account_model, "account_number", None),
        "status": enum_str(getattr(account_model, "status", None)),
        "is_paper": paper,
        "credential_source": credential_source,
        "equity": getattr(account_model, "equity", None),
        "cash": getattr(account_model, "cash", None),
        "would_write_holdings": len(rows),
        "unresolved_symbols": unresolved_symbols,
        f"{venue.asset_id_field}s_to_register": assets_to_register,
        "cash_asset_identifiers_to_ensure": cash_asset_identifiers_to_ensure,
    }


def get_account_registration(
    account_uid: str,
    *,
    account_runtime_models: Callable[..., Any],
    start_markets_engine: Callable[..., Any],
    ProviderAccountDetails: type[Any],
    registration_details: Callable[..., Any],
) -> dict[str, Any] | None:
    """Return the ms-markets Account merged with its provider detail row.

    The row never carries the encrypted key columns, only the ``credentials_stored`` flag;
    The provider credential reader reads the
    keys when a provider client is built.
    """
    from msm.api.accounts import Account

    runtime = start_markets_engine(models=account_runtime_models())
    # The Markets account and this application's detail row are read together.
    account, detail = all_together(
        lambda: Account.get_by_uid(account_uid),
        lambda: registration_details(
            runtime.context,
            ProviderAccountDetails.__table__.c.account_uid == account_uid,
        ),
    )
    if account is None or detail is None:
        return None
    return _registration_row(account.model_dump(mode="json"), detail)


def get_account_registrations(
    account_uids: Iterable[str],
    *,
    account_runtime_models: Callable[..., Any],
    start_markets_engine: Callable[..., Any],
    ProviderAccountDetails: type[Any],
    registration_columns: Callable[..., Any],
) -> dict[str, dict[str, Any]]:
    """The registrations of several accounts, keyed by the uid as given.

    One details read for all of them (``account_uid IN``) and their Accounts from Markets in
    batches, never a read per account. An account without both is absent, as
    :func:`get_account_registration` answers None for it.
    """
    from msm.api.accounts import Account
    from msm.api.base import operation_result_rows
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import select

    requested = {str(uid): str(uuid.UUID(str(uid))) for uid in account_uids}
    runtime = start_markets_engine(models=account_runtime_models())
    details = ProviderAccountDetails.__table__
    statement = select(*registration_columns()).where(
        details.c.account_uid.in_([uuid.UUID(uid) for uid in set(requested.values())])
    )
    rows = operation_result_rows(
        execute_markets_operation(
            compile_markets_statement(statement, context=runtime.context, operation="select"),
            context=runtime.context,
        )
    )
    accounts = {
        str(account.uid): account.model_dump(mode="json")
        for account in read_in_batches(
            lambda batch: Account.filter(uid__in=batch, limit=len(batch)),
            [str(row["account_uid"]) for row in rows],
        )
    }
    registrations = {
        str(row["account_uid"]): _registration_row(accounts[str(row["account_uid"])], row)
        for row in rows
        if str(row["account_uid"]) in accounts
    }
    return {
        given: registrations[canonical]
        for given, canonical in requested.items()
        if canonical in registrations
    }


def _listing_values(account: Any) -> dict[str, Any]:
    """The Markets Account fields copied onto the details row for the listing (revision 0019)."""
    return {
        "account_name": getattr(account, "account_name", None),
        "account_is_active": getattr(account, "account_is_active", None),
    }


def _registration_row(account: dict[str, Any] | None, detail: dict[str, Any]) -> dict[str, Any]:
    """A registration: the Markets Account merged with its provider details row.

    Detail columns win except the listing copies, where the Account's own values are current.
    Without the Account (never expected: the details row cascades with it) the copies stand in.
    """
    account_uid = str(detail.get("account_uid"))
    core = dict(account or {})
    return {
        "unique_identifier": detail.get("account_unique_identifier"),
        **core,
        **detail,
        **{key: core[key] for key in ("account_name", "account_is_active") if key in core},
        "uid": account_uid,
        "account_uid": account_uid,
    }


@dataclass(frozen=True, slots=True, kw_only=True)
class ListAccountRegistrationsPorts:
    """Dependencies of list_account_registrations. The provider supplies its own storage and policies."""

    account_runtime_models: Callable[..., Any]
    start_markets_engine: Callable[..., Any]
    owner_gateway_column: str
    owner_user_column: str
    ProviderAccountDetails: type[Any]
    registration_columns: Callable[..., Any]


def list_account_registrations(
    *,
    limit: int = 25,
    offset: int = 0,
    search: str | None = None,
    active: bool | None = None,
    is_paper: bool | None = None,
    ordering: str = "account_name",
    owner: AccountOwner | None = None,
    uids: Iterable[str] | None = None,
    ports: ListAccountRegistrationsPorts,
) -> tuple[list[dict[str, Any]], int]:
    """Return paginated provider registrations, excluding unrelated ms-markets Accounts.

    Pages, filters, searches and orders on this project's details table, which carries the
    account identifier, paper flag and copies of the Account's name and active flag; the page's
    Accounts are then read from Markets in one batch (ms-markets ADR 0047, decision 4).
    ``owner`` keeps only the registrations recorded for that exact owner pair, and
    ``uids`` only those accounts.
    """
    from msm.api.accounts import Account
    from msm.api.base import operation_result_rows
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import func, or_, select

    runtime = ports.start_markets_engine(models=ports.account_runtime_models())
    details = ports.ProviderAccountDetails.__table__
    statement = select(*ports.registration_columns())
    if uids is not None:
        statement = statement.where(
            details.c.account_uid.in_([uuid.UUID(str(uid)) for uid in uids])
        )
    if active is not None:
        statement = statement.where(details.c.account_is_active == active)
    if is_paper is not None:
        statement = statement.where(details.c.is_paper == is_paper)
    if owner is not None:
        statement = statement.where(
            details.c[ports.owner_gateway_column] == owner.gateway_uid,
            details.c[ports.owner_user_column] == owner.user_uid,
        )
    if search:
        pattern = f"%{search.strip()}%"
        statement = statement.where(
            or_(
                details.c.account_name.ilike(pattern),
                details.c.account_unique_identifier.ilike(pattern),
            )
        )
    count_statement = select(func.count().label("count")).select_from(statement.subquery())
    descending = ordering.startswith("-")
    ordering_key = ordering.removeprefix("-")
    ordering_columns = {
        "account_name": details.c.account_name,
        "unique_identifier": details.c.account_unique_identifier,
    }
    if ordering_key not in ordering_columns:
        raise ValueError(f"Unsupported account ordering {ordering!r}.")
    ordering_column = ordering_columns[ordering_key]
    ordering_expression = ordering_column.desc() if descending else ordering_column.asc()
    page_statement = statement.order_by(ordering_expression, details.c.account_uid.asc())
    page_statement = page_statement.limit(limit).offset(offset)
    page_operation = compile_markets_statement(
        page_statement,
        context=runtime.context,
        operation="select",
    )
    count_operation = compile_markets_statement(
        count_statement,
        context=runtime.context,
        operation="select",
    )
    detail_rows = operation_result_rows(
        execute_markets_operation(page_operation, context=runtime.context)
    )
    count_rows = operation_result_rows(
        execute_markets_operation(count_operation, context=runtime.context)
    )
    total = int(count_rows[0].get("count", 0)) if count_rows else 0
    accounts = {
        str(account.uid): account.model_dump(mode="json")
        for account in read_in_batches(
            lambda batch: Account.filter(uid__in=batch, limit=len(batch)),
            [str(row["account_uid"]) for row in detail_rows],
        )
    }
    registrations = [
        _registration_row(accounts.get(str(row["account_uid"])), row) for row in detail_rows
    ]
    return registrations, total


def remove_account_keys(
    account_uid: str,
    *,
    actor_user_uid: str | None = None,
    cleared_credential_values: Callable[..., Any],
    write_stored_credentials: Callable[..., Any],
    account_runtime_models: Callable[..., Any],
    start_markets_engine: Callable[..., Any],
    provider_get_account_registration: Callable[..., Any],
    venue: Venue,
) -> dict[str, Any]:
    """Clear the account's keys; its owner, account, history, portfolios and feeds stay.

    Nothing is disabled or blocked: a run without keys fails with the ordinary error until the
    owner registers keys again (ADR 0028, decision 8).
    """
    current = provider_get_account_registration(account_uid)
    if current is None:
        raise LookupError(f"{venue.title} account registration {account_uid!s} does not exist.")
    runtime = start_markets_engine(models=account_runtime_models())
    write_stored_credentials(
        runtime.context,
        account_uid=account_uid,
        values=cleared_credential_values(
            updated_at=dt.datetime.now(dt.UTC).replace(microsecond=0),
            actor_user_uid=actor_user_uid,
        ),
    )
    return {"account_uid": str(account_uid), "keys_removed": True}


def remove_accounts_keys(
    account_uids: Iterable[str],
    *,
    actor_user_uid: str | None = None,
    cleared_credential_values: Callable[..., Any],
    account_runtime_models: Callable[..., Any],
    start_markets_engine: Callable[..., Any],
    ProviderAccountDetails: type[Any],
) -> list[dict[str, Any]]:
    """Clear the keys of several accounts in one update statement.

    What :func:`remove_account_keys` does for one account; the caller has read the selected
    registrations already (``get_account_registrations``), so nothing is read again here.
    """
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import update

    selected = [str(uid) for uid in account_uids]
    runtime = start_markets_engine(models=account_runtime_models())
    table = ProviderAccountDetails.__table__
    values = cleared_credential_values(
        updated_at=dt.datetime.now(dt.UTC).replace(microsecond=0),
        actor_user_uid=actor_user_uid,
    )
    statement = (
        update(ProviderAccountDetails)
        .where(table.c.account_uid.in_([uuid.UUID(uid) for uid in dict.fromkeys(selected)]))
        .values({getattr(ProviderAccountDetails, key): value for key, value in values.items()})
    )
    execute_markets_operation(
        compile_markets_statement(statement, context=runtime.context, operation="update"),
        context=runtime.context,
    )
    return [{"account_uid": uid, "keys_removed": True} for uid in selected]


def refresh_account(
    account_uid: str,
    *,
    client: Any | None = None,
    account_runtime_models: Callable[..., Any],
    start_markets_engine: Callable[..., Any],
    ProviderAccountDetails: type[Any],
    enum_str: Callable[..., Any],
    provider_build_account_detail_values: Callable[..., Any],
    provider_build_registered_account_client: Callable[..., Any],
    read_account: Callable[..., Any],
    provider_get_account_registration: Callable[..., Any],
    venue: Venue,
) -> dict[str, Any]:
    """Refresh account metadata and balances without creating a holdings snapshot."""
    from msm.api.accounts import Account
    from msm.repositories.crud import update_model

    registration = provider_get_account_registration(account_uid)
    if registration is None:
        raise LookupError(f"{venue.title} account registration {account_uid!s} does not exist.")
    active_client = client or provider_build_registered_account_client(registration)
    snapshot = read_account(active_client, include_positions=False)
    if str(getattr(snapshot.account, "id", "")) != str(registration[venue.account_id_field]):
        raise ValueError(
            f"The stored keys resolve to a different {venue.title} account than the registered row."
        )
    runtime = start_markets_engine(models=account_runtime_models())
    status = (enum_str(getattr(snapshot.account, "status", None)) or "").upper()
    account = Account.update(account_uid, account_is_active=(status == "ACTIVE"))
    values = provider_build_account_detail_values(
        account=snapshot.account,
        configuration=snapshot.configuration,
        unique_identifier=str(registration["unique_identifier"]),
        key_fingerprint=str(registration["api_key_fingerprint"]),
        is_paper=bool(registration["is_paper"]),
        snapshot_time=dt.datetime.now(dt.UTC).replace(microsecond=0),
        raw_account=snapshot.raw_account,
    )
    values.update(_listing_values(account))
    update_model(
        runtime.context,
        model=ProviderAccountDetails,
        uid=account_uid,
        values=values,
    )
    refreshed = provider_get_account_registration(account_uid)
    if refreshed is None:
        raise RuntimeError("Refreshed account registration could not be read back.")
    return refreshed


def resolve_unknown_positions(
    positions: list[Any],
    *,
    venue: Venue,
    lookup_key: Callable[[Any], str],
    read: Callable[..., Any],
    validate: Callable[..., None],
    identifier: Callable[[Any], str],
) -> tuple[dict[int, str], list[Any]]:
    """One catalog request for any misses, keeping every position but registering each asset once."""
    if not positions:
        return {}, []
    keys = [lookup_key(position) for position in positions]
    records = read(list(dict.fromkeys(keys)))
    identifiers = {}
    new_assets = {}
    for position, key in zip(positions, keys, strict=True):
        record = records.get(key)
        if record is None:
            continue
        validate(position, record)
        native_id = venue.asset_id(record)
        identifiers[id(position)] = identifier(native_id)
        new_assets[str(native_id)] = record
    return identifiers, list(new_assets.values())


def update_registration(
    account_uid: str,
    *,
    account_name: str | None,
    account_is_active: bool | None,
    venue: Venue,
    registration: Callable[..., Any],
    start: Callable[[], Any],
    details: type[Any],
    listing_values: Callable[..., Any],
    rotate: Callable[..., None] | None,
) -> dict[str, Any]:
    """Update listing metadata and delegate secret verification and rotation to the provider."""
    from msm.api.accounts import Account
    from msm.repositories.crud import update_model

    current = registration(account_uid)
    if current is None:
        raise LookupError(f"{venue.title} account registration {account_uid!s} does not exist.")
    context = start().context
    values = {
        key: value
        for key, value in {
            "account_name": account_name,
            "account_is_active": account_is_active,
        }.items()
        if value is not None
    }
    if values:
        account = Account.update(account_uid, values)
        update_model(context, model=details, uid=account_uid, values=listing_values(account))
    if rotate is not None:
        rotate(context, current)
    updated = registration(account_uid)
    if updated is None:
        raise RuntimeError("Updated account registration could not be read back.")
    return updated
