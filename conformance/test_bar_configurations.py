from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from adapter import provider

from ms_markets_connectors.contracts.resources import BarConfigurationUpdateRequest

AccountOwner = provider.module("account.ownership").AccountOwner
BarConfigurationCreateRequest = provider.module("api.app.schemas").BarConfigurationCreateRequest
create_api_configuration = provider.module(
    "api.app.services.bar_configurations"
).create_configuration
get_api_configuration = provider.module("api.app.services.bar_configurations").get_configuration
update_api_configuration = provider.module(
    "api.app.services.bar_configurations"
).update_configuration
_holdings_sets = provider.module("holdings.services")._holdings_sets
BarsConfiguration = provider.symbol("market_data.configurations", "{title}BarsConfiguration")
BarsConfigurationAssetTable = provider.symbol(
    "market_data.configurations", "{title}BarsConfigurationAssetTable"
)
BarsConfigurationTable = provider.symbol(
    "market_data.configurations", "{title}BarsConfigurationTable"
)
_replace_memberships = provider.module("market_data.configurations")._replace_memberships

OWNER = AccountOwner.main_sequence_user("33333333-3333-4333-8333-333333333333")


def _typed_configuration_row() -> BarsConfiguration:
    return BarsConfiguration(
        uid=uuid.UUID("11111111-1111-4111-8111-111111111111"),
        name="Daily bars",
        description="Daily account holdings",
        enabled=True,
        scheduled=True,
        account_uid=uuid.UUID("22222222-2222-4222-8222-222222222222"),
        asset_source="account_holdings",
        asset_uids=[],
        frequency_id="1d",
        feed=provider.feed,
        adjustment=provider.adjustment,
        created_at=datetime(2026, 9, 5, tzinfo=UTC),
        updated_at=datetime(2026, 9, 5, tzinfo=UTC),
    )


def test_api_service_projects_typed_configuration_rows_for_create_get_and_update() -> None:
    row = _typed_configuration_row()
    create_request = BarConfigurationCreateRequest(
        name=row.name,
        description=row.description,
        enabled=row.enabled,
        account_uid=str(row.account_uid),
        asset_source=row.asset_source,
        asset_uids=[],
        frequency_id=row.frequency_id,
        feed=row.feed,
        adjustment=row.adjustment,
    )

    with (
        patch(
            f"{provider.package}.api.app.services.bar_configurations.create_bar_configuration",
            return_value=row,
        ),
        patch(
            f"{provider.package}.api.app.services.bar_configurations.get_bar_configuration",
            return_value=row,
        ),
        patch(
            f"{provider.package}.api.app.services.bar_configurations.update_bar_configuration",
            return_value=row,
        ),
        patch(
            f"{provider.package}.api.app.services.bar_configurations.require_owner_may_configure_account"
        ) as require_owner,
    ):
        created = create_api_configuration(create_request, owner=OWNER)
        retrieved = get_api_configuration(str(row.uid))
        updated = update_api_configuration(
            str(row.uid),
            BarConfigurationUpdateRequest(name="Updated"),
            owner=OWNER,
        )

    # Create checks the account it names; an update without one checks the feed's own account,
    # whose owner alone changes it (ADR 0028).
    assert [(str(item.args[0]), item.args[1]) for item in require_owner.call_args_list] == [
        (str(row.account_uid), OWNER),
        (str(row.account_uid), OWNER),
    ]
    assert created.uid == str(row.uid)
    assert retrieved is not None and retrieved.account_uid == str(row.account_uid)
    assert updated.asset_uids == []


def test_explicit_asset_memberships_use_one_bulk_upsert_and_one_stale_delete() -> None:
    configuration_uid = uuid.UUID("11111111-1111-4111-8111-111111111111")
    asset_uids = [uuid.UUID(int=index + 1) for index in range(503)]
    context = object()
    returned_rows = [
        {"configuration_uid": str(configuration_uid), "asset_uid": str(asset_uid)}
        for asset_uid in asset_uids
    ]

    with (
        patch(
            "msm.bootstrap.resolve_runtime",
            return_value=SimpleNamespace(context=context),
        ),
        patch(
            "msm.repositories.crud.bulk_upsert_model",
            return_value={"rows": returned_rows},
        ) as bulk_upsert,
        patch(
            "msm.repositories.base.compile_markets_statement",
            return_value="delete-stale-operation",
        ) as compile_statement,
        patch("msm.repositories.base.execute_markets_operation") as execute_operation,
    ):
        _replace_memberships(configuration_uid, asset_uids)

    bulk_upsert.assert_called_once_with(
        context,
        model=BarsConfigurationAssetTable,
        values=[
            {"configuration_uid": configuration_uid, "asset_uid": asset_uid}
            for asset_uid in asset_uids
        ],
        conflict_columns=("configuration_uid", "asset_uid"),
    )
    assert len(bulk_upsert.call_args.kwargs["values"]) == 503
    compile_statement.assert_called_once()
    execute_operation.assert_called_once_with("delete-stale-operation", context=context)


def test_account_holdings_window_is_inclusive_and_selects_the_newest_set() -> None:
    from msm.api.accounts import AccountHoldingsSet

    boundary = datetime(2026, 9, 3, 12, tzinfo=UTC)
    account_uid = uuid.uuid4()
    calls: list[dict] = []
    with patch.object(
        AccountHoldingsSet,
        "filter",
        classmethod(lambda cls, **kw: calls.append(kw) or []),
    ):
        _holdings_sets(account_uid, as_of=boundary, since=boundary - timedelta(days=30), limit=1)

    assert calls == [
        {
            "account_uid": str(account_uid),
            "time_index__lte": boundary,
            "time_index__gte": boundary - timedelta(days=30),
            "order_by": ["-time_index", "-uid"],
            "limit": 1,
        }
    ]


def _update_dependencies(current: BarsConfiguration):
    module = f"{provider.package}.market_data.configurations"
    return (
        patch(f"{module}.get_bar_configuration", return_value=current),
        patch(f"{module}._validate_references"),
        patch(f"{module}._replace_memberships"),
        patch(f"{module}._configuration_asset_uids", return_value=[]),
        patch.object(
            BarsConfiguration,
            "update",
            side_effect=lambda uid, values: current.model_copy(update=values),
        ),
    )


def test_a_scheduled_only_update_skips_the_scope_checks() -> None:
    update_bar_configuration = provider.module(
        "market_data.configurations"
    ).update_bar_configuration

    current = _typed_configuration_row().model_copy(update={"asset_uids": [uuid.uuid4()]})
    get, validate, replace, read_members, update = _update_dependencies(current)
    with (
        get,
        validate as validate_references,
        replace as replace_memberships,
        read_members as read_memberships,
        update as stored,
    ):
        updated = update_bar_configuration(current.uid, scheduled=False)

    validate_references.assert_not_called()
    replace_memberships.assert_not_called()
    read_memberships.assert_not_called()
    [call] = stored.call_args_list
    assert set(call.args[1]) == {"scheduled", "updated_at"}
    assert call.args[1]["scheduled"] is False
    assert (updated.scheduled, updated.enabled, updated.asset_uids) == (
        False,
        True,
        current.asset_uids,
    )


def test_an_update_with_other_fields_stores_scheduled_beside_them() -> None:
    update_bar_configuration = provider.module(
        "market_data.configurations"
    ).update_bar_configuration

    current = _typed_configuration_row()
    get, validate, replace, read_members, update = _update_dependencies(current)
    with get, validate as validate_references, replace, read_members, update as stored:
        update_bar_configuration(current.uid, name="Renamed", scheduled=False)

    validate_references.assert_called_once()
    values = stored.call_args.args[1]
    assert (values["name"], values["scheduled"]) == ("Renamed", False)


def test_the_list_filters_on_scheduled() -> None:
    list_bar_configurations = provider.module("market_data.configurations").list_bar_configurations

    with (
        patch(f"{provider.package}.runtime.account_runtime_models", return_value=[]),
        patch(f"{provider.package}.runtime.start_markets_engine"),
        patch("msm.bootstrap.resolve_runtime", return_value=SimpleNamespace(context=object())),
        patch("msm.repositories.base.compile_markets_statement") as compile_statement,
        patch(
            "msm.repositories.base.execute_markets_operation",
            side_effect=[{"rows": []}, {"rows": [{"count": 0}]}],
        ),
        patch(
            f"{provider.package}.market_data.configurations."
            "_configuration_asset_uids_by_configuration",
            return_value={},
        ),
    ):
        assert list_bar_configurations(scheduled=False) == ([], 0)

    page = compile_statement.call_args_list[0].args[0]
    sql = " ".join(str(page.compile(compile_kwargs={"literal_binds": True})).split())
    assert f"{BarsConfigurationTable.__table__.name}.scheduled = false" in sql
