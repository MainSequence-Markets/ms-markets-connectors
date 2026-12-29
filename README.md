# ms-markets-connectors

Use one typed Python client for the [Alpaca](https://github.com/MainSequence-Markets/alpaca-backend)
and [Binance](https://github.com/MainSequence-Markets/binance-backend) APIs. Build a new
provider with the same account, holdings, bars, portfolio and operation contracts.
The library runs inside the caller or provider process.

## Install

Use Python 3.13. The first release is available as a
[GitHub wheel](https://github.com/MainSequence-Markets/ms-markets-connectors/releases/tag/v0.1.0).
Install the same artifact as the provider locks with this command.

```sh
python -m pip install "ms-markets-connectors @ https://github.com/MainSequence-Markets/ms-markets-connectors/releases/download/v0.1.0/ms_markets_connectors-0.1.0-py3-none-any.whl#sha256=266873afb5ea970a91489ace481e7d9c9bd67687344936046bc19c74de1bd8bb"
```

For FastAPI routes and analytical portfolios, use
`ms-markets-connectors[fastapi,portfolios]` in place of the package name
before `@`. The client needs neither extra.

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

Run `uv sync --locked --all-extras`, then `uv run --all-extras pytest -q`.
The suite uses broker doubles and synthetic records. Build with `uv build`.
See [LICENSE](LICENSE) for PolyForm Shield 1.0.0 terms.
