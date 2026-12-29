# ADR 0036 — Share broker connector contracts and workflows in ms-markets-connectors

## Status

Accepted on 2026-12-29 for [MainSequence-Markets](https://github.com/MainSequence-Markets).
The [implementation plan](../implementation_tasks/0036_ms_markets_connectors.md) covers
the library, Markets, Alpaca and Binance. This decision records the target architecture.
See [the migration guide](../migration.md) for the adoption sequence and compatibility limits.

| Identity | Decision |
| --- | --- |
| GitHub owner and repository | `MainSequence-Markets/ms-markets-connectors` |
| Python distribution | `ms-markets-connectors` |
| Python import | `ms_markets_connectors` |
| Delivery | Independently versioned Python wheel and source distribution |
| First adopters | `MainSequence-Markets/alpaca-backend` and `MainSequence-Markets/binance-backend` |

On adoption this replaces the import decision in [ADR 0010](https://github.com/MainSequence-Markets/alpaca-backend/blob/main/docs/adrs/0010_shared_ms_markets_http_contracts.md).
It keeps the durable operation, account, portfolio and publication rules of
[ADR 0023](https://github.com/MainSequence-Markets/alpaca-backend/blob/main/docs/adrs/0023_account_sync_sizes_and_allocates_funds.md),
[ADR 0028](https://github.com/MainSequence-Markets/alpaca-backend/blob/main/docs/adrs/0028_every_portfolio_belongs_to_one_account.md) and
[ADR 0031](https://github.com/MainSequence-Markets/alpaca-backend/blob/main/docs/adrs/0031_markets_series_are_published_not_shared.md).
It records a follow-up to [Markets #183](https://github.com/MainSequence-Markets/MainSequenceMarkets/issues/183)
and an amendment to [Binance ADR 0025](https://github.com/MainSequence-Markets/binance-backend/blob/477b0b823eafdfef2c71788cf6fd88ecdc674e59/docs/adr/0025-binance-connector-backend.md).
Those repositories record their own adoption.

## Context

An application asks a connector to synchronize an account. The connector authenticates
the caller, reads the broker, resolves held instruments, publishes a snapshot, sizes
the target and asks Markets to allocate it. The application polls the connector for the
result. Markets owns the registered account, holdings set and allocation transaction.
The connector owns the operation that coordinates them.

Alpaca and Binance implement the same 80 HTTP method and path pairs. Their current
contracts have eight expected venue differences and one API version discrepancy.
Comparing source after replacing the provider name found 33 matching Python modules
with 5,569 lines, excluding migrations and package initializers. More importantly,
two matching order endpoints behave differently when a caller retries a recorded
order whose broker lookup now returns no record. A shared schema alone cannot prevent
that divergence.

[Command Center's Python package](https://github.com/mainsequence-sdk/command-center-sdk/tree/main/command-center-python)
now supplies the cross-application HTTP infrastructure. The reviewed Markets change
leaves only the account sync protocol in `msm.api.http`. Its two paths are served by
the connector applications. No Markets library implementation outside that module
uses the protocol. This makes account sync the first small, independently testable
contract to move.

## Decision

### Separate the two directions of communication

```mermaid
flowchart TD
    Consumer[Application] -->|ConnectorClient or HTTP| API[Alpaca or Binance API]
    Site[Provider site] -->|Existing v1 HTTP| API
    Agent[Requester-bound Agent] --> MCP[Provider MCP allowlist]
    API --> UseCases[Shared workflows inside the provider process]
    MCP --> UseCases
    Jobs[Provider CLI and Jobs] --> UseCases
    UseCases --> Adapter[Provider adapter]
    Adapter --> Broker[Broker or exchange]
    UseCases --> Store[Provider-owned stores and updater classes]
    UseCases --> Markets[Existing MarketsClient and Markets recipes]
    Markets -->|Markets API| Backend[ms-markets-backend]
```

Each connector installs the shared code in its own application image. The library
has no HTTP deployment, workload identity, scheduler, namespace, migration Job or
credential store. The diagram shows supported call paths. Each entry point still
limits the operations it may invoke.

| Owner | Public responsibility |
| --- | --- |
| `mainsequence-command-center` | Collections, discovery, bulk actions, generic errors, observable operations and progress events. Its FastAPI helpers are optional. |
| `ms-markets` | Markets domain types and client, including `AccountVirtualFundAllocationLine`, registry access, financial policies and portfolio recipes. |
| `ms-markets-backend` | Markets API routes and transactions, publication and migration of Markets-owned data. |
| `ms-markets-connectors` | Connector-facing contracts, typed consumer client, reusable application workflows, adapter interfaces and conformance tests. |
| Each provider | Composition, supported features, permissions, authorization configuration, credential binding, venue I/O, financial conventions, concrete stores and deployment artifacts. |
| Main Sequence SDK, MetaTables and TAU | Verified request identity and release transport, table access and encryption, Job transport and Agent runtime. |

The new distribution depends on the public Markets and Command Center types.
Neither Markets repository imports the connector distribution. Command Center
has no dependency on either financial package. Broker SDKs stay in provider
projects. An application importing the connector client must not initialize a
broker, install an API, start a Markets runtime or discover a deployment on import.

### Move the complete account sync protocol

The canonical import becomes `ms_markets_connectors.contracts.account_sync`.
Move the three constants and five models together, with their tests, examples and
documentation. Remove the old package after consumers switch. Keep one implementation
and no permanent forwarding modules.

| Public names | Meaning |
| --- | --- |
| `ACCOUNT_SYNC_ACTION`, `ACCOUNT_SYNC_PATH`, `OPERATION_PATH` | Action name, sync endpoint and operation lookup endpoint |
| `AccountSyncRequest`, `AccountSyncOperation` | Stored request and typed `ObservableOperation` for one authorized account |
| `AccountSyncResult` | Snapshot reference, UTC observation time, row count and optional allocation result |
| `AccountSyncAllocationDeferred`, `AccountSyncPendingRebalance` | Why allocation is waiting and which portfolios have pending rebalances |

Preserve the following public behavior.

- `POST /v1/accounts/{account_uid}/actions/sync` takes no body. A refusal is an HTTP
  error. A started operation returns a terminal success or failure with HTTP 200,
  or a queued operation with HTTP 202 if the provider implements queuing.
- `GET /v1/operations/{operation_uid}` reads the durable owner-scoped record. Unknown
  and inaccessible records both return 404. Polling never resubmits a sync.
- A successful result identifies the requested account. Snapshot fields remain
  required, including a nullable holdings set UID. Preserve `position_set_uid`,
  `allocation_applied`, `lines`, `allocation_deferred` and provider `extra`.
  Preserve the existing capture-only representation and both sites' current keys.
- Use the Markets allocation line directly. Keep request validation strict and the
  reviewed result's tolerance for new response fields. Preserve the existing wire
  shape when serializing missing optional fields. A pending first rebalance is a
  successful capture. A later failure never undoes published holdings.

### Compose capabilities independently

Put immutable request and response types under `contracts`, the consumer-facing
`ConnectorClient` under `client`, Python protocols under `providers`, and reusable
orchestration under `services`. HTTP, CLI, Jobs and MCP are adapters to those
services. Applications compose only the capabilities they support.

| Provider interface | What a new integration supplies |
| --- | --- |
| `InstrumentCatalog` | Batch resolution, stable native identity, supported uses, calendar, settlement and individual failures |
| `AccountReader` | External account verification and complete dated balances and positions |
| `PriceSource` | Valuation instrument mapping, final bars and missing coverage per requested window |
| `PortfolioPolicy` | Pricing, annualization, calendar, accounting and lifecycle inputs for the Markets recipe |
| `ExecutionHistory` | Idempotent import of fills reported by a broker |
| `ExecutionVenue` | Terms, lookup, submission, reconciliation and cancellation for authorized callers |

An integration that consumes account reports can implement the first two and
execution history without implementing live order entry or portfolios. A listed
instrument may be ineligible for trading, pricing or both. Keep the held asset,
price instrument, tradable instrument, settlement currency and quantity unit
distinct. Capability discovery describes installation support. Account permissions
and instrument eligibility are checked for each request.

### Share decisions and preserve provider authority

- Centralize verified owner comparisons, durable operation transitions, batch
  resolution, sync sequencing, configuration and JobRun handling, portfolio
  lifecycle and order replay decisions. Inject provider policies and persistence.
- Preserve the authoritative SDK caller and requester. A trusted gateway can
  vouch for a person only under the provider's existing policy. Keep credentials
  encrypted locally. The library receives a provider-bound reader. Agent tools
  receive no key values and cannot submit or cancel trades.
- Bind an order's immutable economic intent to its account and client order ID.
  Reject changed terms. A missing remote lookup for a known order is insufficient
  evidence to place it again. Reconcile ambiguous outcomes before any new send.
  The provider's execution service remains the only broker submission boundary.
- Keep physical table names, migration histories, signal UIDs, updater identities,
  concrete import paths and workflow Job keys stable. Extract algorithms behind
  these bindings. A connector publishes through Markets and accesses only its
  own private tables. The package introduces no shared application database.

## Alternatives and consequences

| Option | Assessment |
| --- | --- |
| Keep copying the Alpaca implementation | Cheap for a first integration, but equivalent schemas already hide different retry behavior. |
| Keep connector HTTP contracts in `ms-markets` | Convenient for consumers that already install Markets. Both connectors gate Jobs on the Markets library version deployed by the Markets API. A connector-only fix would inherit that rollout dependency. |
| Add a central connector service to the Markets API | Adds a deployment and authorization boundary for venue credentials and makes independent broker releases harder. |
| Use an independent library | Adds a package and compatibility matrix. Teams can release common fixes independently and exercise every provider against the same behavioral tests. |

Package versions, provider API release numbers and the shared wire contract are
separate. Versioned fixtures must protect existing sites and clients throughout
the migration. The two providers can roll back independently. A change to financial
schema or storage identity requires its own migration review.

The [implementation plan](../implementation_tasks/0036_ms_markets_connectors.md)
defines the order of changes, compatibility tests and rollback criteria.
