# ms-markets-connectors

Use one typed Python client for the [Alpaca](https://github.com/MainSequence-Markets/alpaca-backend)
and [Binance](https://github.com/MainSequence-Markets/binance-backend) APIs. Build a new
provider with the same account, holdings, bars, portfolio and operation contracts.
The library runs inside the caller or provider process.

## Install

Use Python 3.13. Install the [stable distribution](https://pypi.org/project/ms-markets-connectors/)
for client applications.

```sh
python -m pip install ms-markets-connectors
```

Providers serving FastAPI routes and running analytical portfolios can install
`ms-markets-connectors[fastapi,portfolios]`. To test the development release,
install `ms-markets-connectors` with `--pre`.

## Build a connector with the developer skills

From your provider repository, use the command installed with the library.
Preview first to see the installed version, the previous pin and the destination.

```sh
ms-markets-connectors onboard --path . --dry-run --json
ms-markets-connectors onboard --path .
```

The command refreshes four managed directories in `.agents/skills/` from the
running environment. They are `mainsequence`, `ms_markets`, `metatables` and
`ms_markets_connectors`. Keep local edits outside them. To refresh just this
library, run `ms-markets-connectors skills sync --path .`. Both commands work
offline. Importing the package never installs skills.

Start with `ms-connectors-build-provider` for a statement reader, then use
`ms-connectors-account-sync` for durable snapshots and `ms-connectors-expose-provider`
for an authenticated API. Add only the capabilities your provider supports.

- `ms-connectors-markets-runtime` covers storage, schema checks and interrupted publication.
- `ms-connectors-register-assets` covers instrument terms and signed holdings.
- `ms-connectors-operate-provider` covers release workflows, readiness and recovery.
- `ms-connectors-market-data` covers final candles, changing membership and replay.
- `ms-connectors-portfolios` covers account-owned signals, scheduled runs and retirement.
- `ms-connectors-execution` covers order reservations and recovery after a lost
  acknowledgement using a simulated venue.

The [provider guide](docs/migration.md#developer-skills) includes prompts and
commands to exercise all nine skills offline.

### Check a clean installation

Use the [clean installation and upgrade checklist](.agents/skills/ms_markets_connectors/ms-connectors-operate-provider/references/clean-install.md)
in each consumer. Check portable sources with
`python -m ms_markets_connectors.testing.portability FILE ...`.
Render one workflow at a time with
`python -m ms_markets_connectors.cli.deployment WORKFLOW --key KEY --portable`.
Save stdout to a different file for review. This disables new browser access
or removes navigation declarations. On upgrades use `--preserve-from PREVIOUS`
instead. For explicit changes supply trusted `--site-origin` values on FastAPI
or `--user` and `--team` values on the site. No command deploys a release.


## Read capabilities and sync an account

Pass an authenticated HTTP session with a fixed base URL. For a hosted release,
pass `ReleaseTransport(release, http_session)` instead. The SDK supplies identity
and records each call. Keep credentials outside request arguments.

```python
from ms_markets_connectors.client import ConnectorClient

def capture(session, account_uid):
    connector = ConnectorClient(session)
    print([feature.id for feature in connector.capabilities().features])
    operation = connector.sync_account(account_uid)
    # Save the operation UID before polling so a timed-out wait can resume.
    print(operation.operation_uid)
    return connector.wait(operation, timeout=60)
```

Sync writes a holdings snapshot and can allocate it against the current target.
Inspect the returned operation's status, result and error. Resume polling via
`connector.operation(operation_uid)`. A timeout does not imply a failed write.
The client never retries a submission or changes providers automatically.

## Further reading

- [Account sync payload and allocation](docs/account_sync.md)
- [Provider authoring and migration](docs/migration.md)
- [Architecture decision](docs/adrs/0036_ms_markets_connectors.md)
- [Implementation plan and release checks](docs/implementation_tasks/0036_ms_markets_connectors.md)

## Development

Changes land on `development`. Each push publishes the declared version with
a `.devN` suffix. A pull request from `development` into protected `main`
publishes a stable release on merge. See [Releasing](docs/releasing.md) for
the checks, tag, documentation deployment and next patch.

Run `uv sync --locked --all-extras`, then `uv run --all-extras pytest -q`.
The suite uses broker doubles and synthetic records. Build with `uv build`.
See [LICENSE](LICENSE) for PolyForm Shield 1.0.0 terms.
