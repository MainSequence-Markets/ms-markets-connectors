from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from adapter import provider

MARKETS_API_GATE = provider.module("migrations.schema_gate").MARKETS_API_GATE
ProviderSchemaState = provider.module("migrations.schema_gate").ProviderSchemaState
SchemaState = provider.module("migrations.schema_gate").SchemaState
applied_revisions = provider.module("migrations.schema_gate").applied_revisions
code_head_revision = provider.module("migrations.schema_gate").code_head_revision
load_provider = provider.module("migrations.schema_gate").load_provider
markets_api_state = provider.module("migrations.schema_gate").markets_api_state
schema_state = provider.module("migrations.schema_gate").schema_state
script_directory = provider.module("migrations.schema_gate").script_directory
skip_if_schema_behind = provider.module("migrations.schema_gate").skip_if_schema_behind

MSM = "msm_migrations:migration"
APP = f"{provider.package}.migrations:migration"


def _heads() -> dict[str, str]:
    return {ref: code_head_revision(script_directory(load_provider(ref))) for ref in (MSM, APP)}


@pytest.mark.parametrize(
    ("deployed", "behind"),
    [("2.2.13", True), ("3.0.0", False), ("3.0.0.dev4", False), ("3.1.0", False)],
)
def test_a_behind_markets_deployment_blocks_the_run_even_when_ours_is_current(
    deployed, behind
) -> None:
    heads = _heads()

    state = schema_state(
        read_applied=lambda migration: (heads[APP],),
        read_markets=lambda: markets_api_state(
            read_version=lambda: deployed, required=lambda: "3.0.0"
        ),
    )

    assert [provider.provider for provider in state.providers] == [MARKETS_API_GATE, APP]
    assert [provider.behind for provider in state.providers] == [behind, False]
    assert state.behind is behind


def test_the_markets_release_is_read_from_the_markets_api_health_route() -> None:
    JOB_WAKE_SECONDS = provider.module("dependencies").JOB_WAKE_SECONDS
    markets_api_version = provider.module("migrations.schema_gate").markets_api_version

    client = MagicMock()
    # ms-markets-backend's own version is `version`; the ms-markets release is apart.
    client.request.return_value = {
        "status": "ok",
        "service": "apps/v1",
        "version": "1.1.1",
        "ms_markets_version": "6.6.1",
    }
    with patch(f"{provider.package}.dependencies.markets_client", return_value=client) as found:
        assert markets_api_version() == "6.6.1"

    # A Job waits out a Markets API that is waking (ADR 0020, decision 5).
    found.assert_called_once_with(discovery_timeout=JOB_WAKE_SECONDS)
    client.request.assert_called_once_with("GET", "/health")


def test_behind_schema_skips_and_names_the_provider() -> None:
    messages: list[str] = []
    state = SchemaState(
        providers=(
            ProviderSchemaState(provider=MSM, applied=("x",), code_head="x", behind=False),
            ProviderSchemaState(provider=APP, applied=("0014",), code_head="0015", behind=True),
        )
    )

    assert skip_if_schema_behind("Signal Job", read_state=lambda: state, emit=messages.append)
    assert f"{APP} at 0014, code at 0015" in messages[0]
    assert MSM not in messages[0]


def test_current_schema_runs_silently() -> None:
    messages: list[str] = []
    state = SchemaState(
        providers=(
            ProviderSchemaState(provider=APP, applied=("0015",), code_head="0015", behind=False),
        )
    )

    assert not skip_if_schema_behind("Signal Job", read_state=lambda: state, emit=messages.append)
    assert messages == []


@pytest.mark.parametrize("registrations", [[], [SimpleNamespace(provisioning_status="reserved")]])
def test_unfinalized_version_table_means_no_applied_revision(registrations) -> None:
    import metatables

    with (
        patch.object(metatables.MetaTable, "filter", return_value=registrations),
        patch.object(metatables.MetaTable, "execute_operation") as execute,
    ):
        assert applied_revisions(load_provider(APP)) == ()

    # A reserved table may not physically exist yet, so it is never queried.
    execute.assert_not_called()
