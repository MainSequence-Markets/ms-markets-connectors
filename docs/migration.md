# Provider authoring and migration

## Ownership

| Package | Responsibility |
| --- | --- |
| `mainsequence_command_center` | Collection, discovery, observable operation, pagination and bulk contracts. Its FastAPI helpers map errors. |
| `msm.api`, `msm.client` and `msm_portfolios` | Markets row types, atomic writes, allocations and portfolio recipes. |
| `ms_markets_connectors` | Provider HTTP contracts, polling, workflow decisions, reusable CLI and tool schemas, bounded Markets access. |
| Provider application | Caller identity, ownership decisions at the request boundary, secrets, concrete venue adapters, private storage, order placement, Jobs and Agent allowlist. |

Install the new connector distribution before changing imports. Replace
`from msm.api.http import AccountSyncOperation` with
`from ms_markets_connectors.contracts.account_sync import AccountSyncOperation`.
The two paths, request, result, deferred allocation, pending rebalance, action and operation
are exported by that module. In OpenAPI, follow the JSON response reference of
`POST /v1/accounts/{account_uid}/actions/sync` and verify that it agrees with
`GET /v1/operations/{operation_uid}`. The component name changed from
`AccountSyncOperationResponse` to `AccountSyncOperation`. The two endpoints
share a response model. Import generic models directly from
`mainsequence_command_center`, errors from its `fastapi` module, and table
impacts from `metatables`. Legacy tabular frames belong to the serving application.

The new client consumes the existing v1 JSON. Account sync validates UUID-shaped
identifiers and aware timestamps. It accepts a capture-only result or allocation lines,
including an explicitly deferred rebalance. It preserves absence of an optional fund
identifier. Command Center 0.1.0 defines the current discovery text constraints and
requires a step in an observable operation. Provider API versions are independently
reported in project configuration and OpenAPI. Authorization and persistence remain
with each provider. A refusal is an HTTP error. A failed operation is a pollable result.

## Implement a provider

1. Implement only the ports needed from `providers`. Resolve a batch of stable native
   identifiers to instruments. Keep price and trading identifiers separate. Attach
   the provider's actual units, currency and calendar.
2. Use `services.registration` and `services.sync` with an authorized snapshot reader,
   durable operation store, clock, sizing and allocation callbacks. Check the owner
   before opening keys. Never log the callback inputs. Pass the configured Markets
   client supplier to `services.transactions.MarketsTransactions`. Read and write
   bounded key lists through `services.markets`.
3. Supply the actual calendar, precision, feed, settlement and performance
   annualization. Share scope validation, weight handling, series operations and
   Job selection. Keep the concrete updater classes, table names and Job launchers
   in the provider so existing persisted configurations continue to resolve.
4. Compose the v1 response models, FastAPI helpers, CLI groups and a manually
   approved Agent catalog. Keep raw credentials and trading out of Agent tools.
   Only publish capabilities the adapter implements. Providers choose their own
   runtime and workflow declarations.
5. Exercise the installed wheel with local authenticated test clients, plus the
   provider's broker doubles. Compare routes, status codes, CLI and Agent manifests
   against a reviewed baseline. The packaged fixtures cover both initial providers.
   `testing.surface` can generate a new provider's own baseline.

A report-only adapter can supply a catalog, an account snapshot and fill history.

```python
from ms_markets_connectors.providers import Provider

def import_statement(report, account_uid, insert_once):
    adapter = Provider(catalog=report, accounts=report, history=report)
    assert adapter.capabilities() == ("catalog", "accounts", "history")
    snapshot = adapter.accounts.snapshot(account_uid)
    imported = adapter.import_history(account_uid, insert_once=insert_once)
    return snapshot, imported
```

The store must insert each pair of account and native fill ID at most once.
The [executable example](https://github.com/MainSequence-Markets/ms-markets-connectors/blob/development/tests/test_workflows.py) replays the same statement.
There is no trading, bar, portfolio or Agent registration in that example.

## Where tests belong

Use three levels of verification.

| Scope | Location | Example |
| --- | --- | --- |
| Connector library | `tests/` | Run scheduling, failure handling and the performance calculation once using local doubles. |
| Behavior required of both adapters | `conformance/` | Exercise the same authenticated API, MCP, CLI, account sync and portfolio checks on each installed provider. |
| Exchange or deployment choice | Provider repository | Verify credentials, exchange orders, table migrations, deployment files and the selected annualization factor. |

From a provider checkout, run the common suite in its environment with a sibling
library checkout. Each process must have one provider installed. The tests use
the provider's Agent card and skill directory, a local identity server and
in-memory Markets and venue responses.

```sh
.venv/bin/python -I -m pytest -q -o pythonpath= ../ms-markets-connectors/conformance
```

The provider wheel matrix installs the candidate library over each provider's
locked version. The ordinary library test command needs neither provider.
The conformance suite ships in the source distribution only. A new provider
adds its package and profile to the test adapter and a pinned revision to the
matrix. Keep new shared assertions in a single test and pass venue-specific
expectations through the adapter.

## Execution and recovery

The shared code validates intent, reserves identities and constructs ledger payloads.
A provider submits orders only through its authorized execution service. A fresh
batch uses a create-only Markets manager and deterministic account-scoped order UIDs.
The provider persists the terms and checks the actual account rows in a single
bounded read before sending. A collision, partial reservation or mismatched intent
blocks placement. Historical batches keep their stored UIDs. The broker lookup
can recover a lost acknowledgement. A missing lookup leaves a pending order
unresolved and preserves known fills. Investigate unresolved reservations with
the broker. Never start a new batch to retry uncertain delivery.

A definitive rejection with no acknowledgement retains the providers' explicit
retry behavior. The library has no concurrent submission engine. The database
has no separate unique constraint on historical account and client order ID pairs.
Avoid mixed-version writers and concurrent retries of a previously rejected order.
A stronger cross-version guarantee would require separate storage review.

## Rollout and rollback

Both providers use the same release series, `>=0.1.1,<0.2`, with exact artifacts
in their locks. Alpaca started on Markets 6.6.0 and Binance on 6.6.3. Both migrated provider
locks select 6.6.3. The Markets API stays on 6.6.3 while the 6.6.4 development changes are
under review. Test both applications against the candidate separately. Keep the
Markets API at least as new as the Markets version selected by its calling Jobs.

Other observed consumers still importing the retired HTTP package include
IBKR 3.4.0, Hunch and Valmer 3.0.2 and Markets Analytics 6.6.1 (Markets lock
versions). Migrate their generic imports and application-specific frames before
refreshing their locks. No dependency on this connector library is needed for
generic collections alone.

For a provider rollback restore its preceding image and lock together. First
drain active Jobs and reconcile any submitted or reserved orders. Older code
must never resend a reservation as a fresh order. No migration of private
tables, secrets, schedules or portfolio identifiers is needed for this change.
