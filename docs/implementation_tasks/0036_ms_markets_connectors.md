# Implementation plan for ms-markets-connectors

[ADR 0036](../adrs/0036_ms_markets_connectors.md) · Accepted on 2026-12-29

**Outcome.** An application can discover and use a supported broker through one
typed client. A provider can implement a subset of capabilities without copying
Alpaca, installing another exchange's SDK, or deploying a second service. Both
existing backends keep their v1 contracts, account histories and deployment keys.
Markets finishes with **zero connector HTTP contracts**.

## Shared workflows in the 0.1.2 development series

The original 0.1.1 release provided the HTTP contracts and initial decisions.
The development series moves the workflows below behind those contracts.
A provider can use them independently. Import only the modules needed by the
application. For FastAPI and portfolio services install the corresponding
`fastapi` and `portfolios` extras.

| Workflow | Library entry point | Provider responsibility |
| --- | --- | --- |
| Catalog and registration | `services.catalog`, `asset_resolution`, `asset_registration.register_batch`, `operations.asset_calendars` | Native identifiers, eligibility, calendar choice, optional enrichment and private table bindings |
| Accounts | `services.accounts.register_account`, `key_requests`, `account_deletion` | Verify the caller and account, open the client, seal keys and return only public metadata |
| Holdings and allocation | `services.account_holdings`, `positions`, `allocation`, `sizing` | Broker balances, lots, contract multipliers, valuation and settlement currency |
| Bars | `services.bar_configurations`, `bar_updates`, `ingestion.ingest` | Updater identity, symbol bindings, client, entitlement, session cutoffs and frame normalization |
| Portfolios | `services.signal_definitions`, `signal_observations`, `portfolio_configurations`, `portfolio_lifecycle`, `portfolio_runs`, `rebalance_schedule` | Account scope, signal identity, table types, calendars, accounting, annualization and legacy relationships |
| Execution | `services.execution.prepare_submission`, `order_rows`, `order_batches` | Authorize, look up by native identity, reserve, place, cancel and persist through the provider execution service |
| Operations and HTTP | `operations.configuration_jobs`, `bar_updates`, `sync_records`, `registration_records`, `fastapi.portfolios`, `fastapi.account_sync` | Workflow names, schedules, runtime setup, identity, route permissions and MCP allowlists |

Pass the installation's `providers.identity.Venue` for names and native metadata fields.
The immutable `*Ports` classes group callbacks for larger use cases. Bind them at the
provider boundary with the current authorized runtime. A provider with multiple markets
must scope reads before paging and dispatch. The Binance adapter keeps its family filter
for both Spot and USD-M. Only Alpaca supplies the optional legacy feed and OpenFIGI reads.

Keep the concrete updater classes in their original packages. The shared ingestion function
groups symbols by actual storage progress, splits groups by the venue request limit and
merges final bars. The adapter supplies the trading calendar and the frame timestamps.
No table migration or change to a Job path is required.

The adapter binds its physical models and mandatory market filter to
`services.configuration_queries.ConfigurationQuery`. The library applies that scope
to every page, count, scheduled selection and identifier lookup. `services.price_sources`
resolves storage for all profiles together. An unknown profile fails independently.
The shared order planner reconciles identities first. The provider reserves orders and
verifies the reservation before placing anything. A pending sell group precedes the buy
group. The provider alone makes broker calls, handles rejections and writes the ledger.

The shared test suite uses a synthetic venue to verify decisions independently of either
application. Run the conformance suite once per isolated environment with a single provider
wheel. Run the provider's own tests in its checkout to exercise runtime bindings, schema
identity, market-specific rules and the Agent. Never supply live order credentials to this
suite. To roll back a provider, restore its previous code and lockfile as a pair.


## Release tracking

The checkboxes distinguish
implementation work from independent release and environment checks. See
[the adoption notes](../migration.md) for pinned consumers, order reservations
and rollout limits. Protected Markets releases require the maintainers' review.

### First rollout on 2026-12-29

The [0.1.0 release](https://github.com/MainSequence-Markets/ms-markets-connectors/releases/tag/v0.1.0)
and [PyPI distribution](https://pypi.org/project/ms-markets-connectors/0.1.0/)
have identical wheel and source archive hashes. Both provider locks now use
PyPI. See [Releasing](../releasing.md) for the development and main workflows.

| Component | Revision | Verification |
| --- | --- | --- |
| Shared package | `bbb1753` | 21 tests with Markets 6.6.0 and 6.6.3, Command Center 0.1.0 and Python 3.13. The report-only provider reads an account and imports fills idempotently. |
| Alpaca backend | [62721fb](https://github.com/MainSequence-Markets/alpaca-backend/commit/62721fbe4439412a8ef8ba7ea94d1bd373722a1f) | 993 passed, 6 skipped. The installed provider wheel passed 57 focused tests. The API and Agent both reported 0.1.42. |
| Binance backend | [e697094](https://github.com/MainSequence-Markets/binance-backend/commit/e6970945980ff0d4144268b6fe03a05eff565793) | 877 passed. The installed provider wheel passed 56 focused tests. The API and Agent both reported 0.1.39. |
| Markets library | [bf54cc0](https://github.com/MainSequence-Markets/MainSequenceMarkets/commit/bf54cc0c7dfa6a79ea6990693345e181ad96e17a) | 2,049 passed, 53 skipped. Development includes #182, #183 and the HTTP package removal. Both providers passed against the 6.6.4 candidate wheel. |
| Markets backend | [6769f25](https://github.com/MainSequence-Markets/ms-markets-backend/commit/6769f256a1ae5cd3b1895da5811dc1549b8c8147) | 658 tests passed on both the 6.6.3 lock and the 6.6.4 candidate. The development API reports 1.1.4. |

All three migration Jobs succeeded. The two provider main branches target
Production. Each completed nine deployment runs. The Markets backend development
branch completed five. The Production Markets API stayed on 1.1.3. Both Markets
environments reported 6.6.3, matching the two provider locks. The protected
Markets main branches remain subject to review.

The installed connector client read eight capabilities and the account and asset
discovery responses from each deployed API. Each configuration identified its
own Agent. Each live MCP catalog matched the 13-tool fixture, and all four skill
digests matched the respective checkout. Both Agents completed a read-only
request with a successful tool event and an HTTP 200 on the same trace in
the corresponding API. Both replies agreed with their API's capability count.

The Alpaca site passed 44 browser tests, four launch tests and checks against
12 API projections and eight discovery contracts. The Binance site passed
29 browser tests with simulated responses. Site builds resolve the `alpaca`
and `binance` FastAPI resource keys. Both deployments published successfully.
The platform admitted both site delegations. Configuration reads returned HTTP
200 with the requesting site's exact CORS origin. The Binance site still references
eight paths absent from both pre-migration and migrated API specifications.
The browser suite alone cannot establish compatibility for currency assets,
universes, signal jobs or portfolio capability discovery.

The provider releases ran in parallel. Verification covered hosted reads,
local doubles for account writes and order placement, and local browser
fixtures. The isolated write, scheduled update, cross-worker persistence
and staged observation checks below remain open. No live trades were sent.
See [migration and rollback](../migration.md) before upgrading older consumers.

## Delivery sequence

Each numbered change is independently reviewable. The first release is intentionally
small. It gives consumers a destination before the old imports disappear.

```mermaid
flowchart TD
    A[0. Record baselines and protect retries] --> B[1. Create library and release contracts]
    A --> C[2. Migrate generic HTTP imports]
    B --> D[3. Adopt client and sync contract in both connectors]
    C --> D
    D --> E[4. Remove msm.api.http and roll out Markets]
    D --> F[5. Share account and asset workflows]
    F --> G[6. Share bars and portfolio workflows]
    F --> H[7. Share execution decisions]
    G --> I[8. Finish CLI, HTTP and Agent adoption]
    H --> I
    E --> J[9. Verify both releases and a third integration]
    I --> J
```

Steps 1 and 2 can proceed in parallel. Step 4 does not need to wait for the full
workflow extraction. Test each workflow change first against one provider, then
the other. Ship that capability only after both pass the same contract suite.
Do not tie a connector rollout to a Markets package upgrade unless its dependency
range actually requires one.

## Starting evidence and scope

| Repository or artifact | Baseline reviewed | Relevant facts |
| --- | --- | --- |
| `MainSequence-Markets/alpaca-backend` | `0b29bd4` | ms-markets 6.6.0, MetaTables 0.1.98, SDK 9.0.54. The API's configuration and OpenAPI versions differ. |
| `MainSequence-Markets/binance-backend` | `477b0b8` | ms-markets 6.6.3, MetaTables 0.1.96, SDK 9.0.54. Exercise Spot and USD-M separately. |
| `MainSequence-Markets/MainSequenceMarkets` | Released 6.6.3. Local changes `d1b9ec7a` and `653a4bda` reviewed separately. | The first fixes [#182](https://github.com/MainSequence-Markets/MainSequenceMarkets/issues/182). The second implements the thinner HTTP package from [#183](https://github.com/MainSequence-Markets/MainSequenceMarkets/issues/183). Treat these as source changes until published. |
| `MainSequence-Markets/ms-markets-backend` | Development `94ab731`, API 1.1.3 | Its lock selects ms-markets 6.6.3. It serves Markets transactions and the deployment's `ms_markets_version`. |
| `mainsequence-sdk/command-center-sdk` | `4fe2dde`, Python package 0.1.0 | Owns generic web contracts. The FastAPI integration is an extra. |

Record the actual release revisions again when implementation starts. The review
used local sources and synthetic operations. The initial comparison covered 63
paths, 80 operations, five CLI groups and 13 MCP tools per provider. These counts
are a regression baseline for the two current providers. A third provider may
offer fewer capabilities.

## Implementation steps

### 0. Freeze contracts and protect order replay

Alpaca and Binance maintainers own this step. Both sites supply consumer fixtures.

- [ ] Export dereferenced OpenAPI operations, route status codes, discovery JSON,
  CLI flags and MCP names, input schemas and execution modes per provider. Record
  real JSON shapes using in-memory service doubles and representative UUIDs.
  Remove private identities, credentials, recorded balances and provider messages.
- [x] Run `scripts/compare_contracts.py` from Binance with a trusted Alpaca checkout
  for both families. Keep the eight known differences explicit. They cover three
  credential endpoints, two asset registration responses, two portfolio bars
  defaults and one rebalance calendar default. Compare API version metadata
  within each backend. Alpaca currently emits `0.1.27` in configuration and
  `0.1.28` in OpenAPI. Choose a single API version source.
- [x] Add both Binance replay cases to Alpaca's `tests/test_execution.py` before
  extracting code. Submit and fill one synthetic unit, retain the ledger, clear
  only the fake broker's lookup, and retry. Expect one submission and the same
  filled order. In a separate run change quantity to two under the same ID.
  Expect `client_order_id_in_use`, unchanged ledger and no new submit.
- [x] Fix the Alpaca replay decision in its execution service as a focused change.
  Keep the ordinary retry and no-order preflight controls. Document Binance's
  actual 36-character client ID restriction, immediate market behavior and
  quantity filters. Retain the v1 request shape, and report effective restrictions
  in preflight and capability metadata.
- [ ] Record known fixtures for account ownership, stored operation replay, account
  and signal UIDs, physical table identifiers, calendar timestamps, execution
  balances and Job arguments. Include previous Alembic heads and updater class
  import paths. Use these as before-and-after checks throughout the rollout.

**Exit.** Both offline replay cases pass on both backends. Every remaining
difference has an owner, an example and a test. No broker order is submitted by
the test suite.

### 1. Release the connector library and its account sync contract

The MainSequence-Markets library maintainers own the repository and release.

- [x] Create `MainSequence-Markets/ms-markets-connectors` in the same organization
  as both backends. Include licensing, a publishing workflow, ADR 0036 and one
  implementation plan.
- [x] Apply the Markets merge and branch protection rules, immutable tags and
  branch-specific PyPI publishers.
- [x] Publish `ms-markets-connectors` with import name `ms_markets_connectors`.
  Use Python 3.13 for the initial compatibility matrix. Keep version ranges in
  package metadata, exact application environments in their lockfiles. Build
  the wheel and source distribution in CI. Install the wheel in a clean environment
  outside the checkout and exercise public imports without platform credentials.
- [x] Base dependencies are Pydantic, `mainsequence-command-center` and
  `ms-markets` for its public account types. Verify the proposed Markets floor
  against both installed versions before declaring it. Keep FastAPI helpers,
  portfolio dependencies, platform execution and test fixtures behind explicit
  extras or lazy imports. Declare each dependency directly where used. No Alpaca
  or Binance SDK, server process or command registration on a client import.
- [ ] Publish a prerelease, validate both dependency combinations, then release
  the first compatible wheel. Use the organization's trusted publisher. Check
  artifact hashes, release notes, import boundaries and the fixture version in CI.
  The package has no platform deployment workflow.

Proposed source layout, relative to the new repository.

```text
src/ms_markets_connectors/
    contracts/       # account_sync.py first, then capability-specific wire models
    client/          # ConnectorClient and HTTP transport protocol
    providers/       # capability protocols and normalized observations
    services/        # use cases with injected stores and policies
    operations/      # durable transitions, dispatch and run summaries
    fastapi/         # opt-in route factories and error mappings
    cli/             # reusable argument groups
    agent_tools/     # approved tool schema builders
    testing/         # published fixtures and conformance assertions
tests/               # independent unit, packaging and consumer tests
docs/                # provider authoring and migration guide
```

#### Exact move from Markets

| Source in the reviewed Markets tree | Destination or action |
| --- | --- |
| `src/msm/api/http/account_sync.py` | Move all eight exports listed in ADR 0036 into `src/ms_markets_connectors/contracts/account_sync.py`. Use the allocation-aware version, including its response validators. |
| `src/msm/api/http/__init__.py` | Replace consuming imports with the canonical new module. Delete the old package in step 4. |
| `tests/msm/api/test_account_sync.py` | Move the nine tests into `tests/test_account_sync.py`. Add samples from both provider APIs and the historical capture-only case. |
| `docs/knowledge/msm/accounts/account_sync.md` | Move the provider protocol and examples into the connector library. Leave a link in the Markets account guide and update its index and navigation. |
| `msm.api.accounts.AccountVirtualFundAllocationLine` | Keep in Markets. Reuse directly in `AccountSyncResult.lines`. Do the same for existing allocation and registration financial types. |
| `msm.client.MarketsClient` and `msm.api.remote` | Keep in Markets. The connector client targets a different server and has a different API. |

The old published artifact will remain available to deployed callers during this
transition. Stage the transfer from a fixed revision. Avoid independent edits to two
versions of the sync model. No application should need a checkout path, import
fallback or re-export to bridge releases.

**Exit.** The installed library parses old and new fixtures with both supported
Markets releases. No import from Markets points back at the connector library.
The new package can be released without a Markets deployment.

### 2. Move the generic HTTP imports before upgrading Markets

Both connector teams and the Markets API team update their own repositories.

This change can run on the old Markets locks. Against the reviewed thinner source
both connector applications currently stop at the missing `api_error` import.

- [x] Add `mainsequence-command-center[fastapi]` as a direct API dependency.
  In each provider, change the 26 generic symbols across 11 production files.
  Switch 23 model and builder names to `mainsequence_command_center`. Import
  `api_error`, `api_http_error` and `not_found` from
  `mainsequence_command_center.fastapi`. Update test imports and API guides too.
- [x] Start with `api/app/{errors,identity,schemas}.py`, the accounts, holdings and
  orders routers, `services/{account_sync,accounts,common}.py`, and the two
  operation stores under `operations/`. Preserve local sanitized error handling.
  Pass the SDK's `ConflictError` through `conflict_types` to preserve HTTP 409.
  Verify provider failures still redact arguments and transport details.
- [x] In `ms-markets-backend`, inventory the 24 affected production files.
  Replace the generic imports, use `metatables.MetaTableImpact` for impact data,
  and keep the API-specific `BulkDeletePreflightResponse` in that API. The new
  Command Center package has no `core.tabular_frame@v1` implementation. Preserve
  existing Markets frame responses and builders locally for current clients.
  Check portfolio values, weights, pricing and indices against real client fixtures.
- [x] Check the other consumers of removed generic imports, including the IBKR,
  Hunch, Valmer and Markets Analytics checkouts. Record which releases still
  consume legacy frames and test each before updating its own lock. These
  consumers need no connector dependency simply to return a frame or collection.
- [x] Refresh application locks and exported requirements together. Check clean
  imports of API, CLI and Job launchers against their existing Markets version and
  a candidate without generic HTTP exports. Validate actual collection, bulk,
  discovery, pagination and error JSON against the Command Center schemas.

**Exit.** Both providers and the Markets API start without generic imports from
`msm.api.http`. Moving a shared operation model does not switch a persistent store
to `InMemoryOperationStore`. The two sites can read the original endpoints.

### 3. Adopt the shared contract and prove the consumer client

The library team owns the client. The Alpaca and Binance teams adopt the contract.

- [x] Implement `ConnectorClient` over an injected authorized transport. First
  support capability discovery, sync and operation lookup. Reuse SDK release
  calls when hosted and the configured API endpoint when local. Resolve the
  chosen provider once. Do not select a different deployment after an error.
- [x] Keep the connector paths under `/v1`. The existing Markets client owns
  `/api/v1`. Both current providers return HTTP 200 with a terminal operation.
  Handle a failed operation even on HTTP 200. Test a queued HTTP 202 response
  with a fixture. Respect `poll_after_ms`, a deadline and cancellation when polling.
  A lost mutation response has an unknown outcome. Never replay a POST to repair
  a read or a failed parse.
- [x] In both provider packages replace the locally declared sync request, result,
  pending rebalance, deferral and operation response classes in `api/app/schemas.py`.
  Use shared operation steps and errors. Update the accounts and operations
  routes, `api/app/services/account_sync.py`, schema unions, stored operation
  decoding, tests and API references. Keep authentication, access checks,
  audit fields, cache controls and the existing owner lookup.
- [x] Replace placeholder test IDs such as `account-uid` with valid fixture UUIDs.
  Preserve strict request validation. Test aware UTC conversion, invalid or
  mismatched account IDs, missing successful result, new result fields and
  additional deferral reason codes. Check historical operation rows for actual
  shape differences before switching the reader.
- [x] Compare response JSON with the two sites. The reviewed type accepts five
  synthetic cases from each backend, but a default serialization adds
  `virtual_fund_unique_identifier: null` to an allocation line that previously
  omitted it. Preserve absence where required at the response boundary. Do not
  suppress required nulls such as `holdings_set_uid` or change every route's
  serialization globally.
- [x] Exercise one application against both provider test servers using the
  released client. Keep consumer-specific policies outside it. Update every
  known direct importer of the old sync types and examples. Package the fixtures
  so CI no longer requires both backend checkouts.

**Exit.** The sync operation can round-trip through connector, consumer, durable
store and owner-authorized polling. Both sites show the sync result with and without
an allocation. The independent client validates each provider against the same
published suite.

### 4. Retire the last HTTP contracts in ms-markets

The MainSequenceMarkets team owns the removal. The ms-markets-backend team verifies and deploys the resulting release.

- [x] Check the actual release branch for the two reviewed changes. If #183 is
  already published, remove the two remaining account sync files. If still pending,
  coordinate the removal with #183 after steps 1–3. Preserve the allocation fix in
  the new distribution even if its intermediate Markets release never ships.
- [x] Search implementation, tests, documentation, examples, public exports, type
  stubs and packaged skills for the old module and all eight names. Move the
  remaining account sync tests and remove duplicated definitions. Update Markets
  ADR 0041's status note, ADRs 0047, 0068 and 0069 where they point at the old
  imports, README, migration notes, changelog, navigation and account guide.
  Keep historical decisions readable. Mark the Python import removal as breaking.
  Publish an old-to-new import table before removal. Keep a compatible Markets
  release in each application's lock until it passes the relevant tests in
  step 2 for generic imports and step 3 for sync consumers.
- [x] Test the installed Markets wheel without the connector distribution.
  Assert that `msm.api.http` is absent, that no provider imports enter `msm`,
  that the financial types and remote backend remain available, and that
  `MarketsClient` still uses the Command Center models it needs. Keep the
  Markets client's direct Command Center dependency.
- [ ] Publish the Markets release using its normal review and release process.
  In the Markets API repository adopt it, update the lock and exported requirements,
  run API and image import checks, and deploy to an isolated environment first.
  Compare account registration, targets, allocation, ledger, series, deletion and
  error responses with the old release. The move itself requires no database DDL.
- [x] Confirm the Markets API reports the expected `ms_markets_version` on
  `GET /health` and verify the migration Jobs for the deployed commits.
- [ ] Exercise every hosted schema gate. A Job that returns success because it
  skipped work is insufficient evidence of an update.

**Exit.** A clean build of each provider works against the cleaned Markets wheel.
The Markets backend runs without the connector package. Only the new package
exports the connector sync protocol. A connector-only patch can now ship without
advancing the Markets release.

### 5. Share account registration, asset resolution and sync

The library and both provider teams extract one use case per change.
Paths below are relative to `src/alpaca_connectors/` and `src/binance_connectors/`.
For each change, add fixtures from both providers, implement the shared service,
then switch the call sites in each provider. Delete the superseded code once
the tests pass. Compare writes using isolated stores and recorded inputs.

| Starting point in each provider | Library code to extract | Binding left in the provider |
| --- | --- | --- |
| `api/app/identity.py`, `account/ownership.py`, `account/key_requests.py` | Owner value and policy checks, pending request transitions and expiry | SDK caller, verified requester, trusted gateway configuration, encrypted key entry and local rows |
| `markets_api.py`, `dependencies.py` | Batching, bounded reads, stable error translation and orchestration around public Markets methods | Environment-specific transport, startup budget, table classes and process initialization |
| `assets/`, `operations/asset_registration.py` | Registration plans, per-input decisions, durable transitions and batch publication | Native identifiers, symbol resolution, calendar links, enrichment and detail writes |
| `account/services.py`, `holdings/`, `api/app/services/account_sync.py` | Registration and sync sequence, skipped steps, partial outcomes, failure classification and timing | Broker snapshots, balances, valuation routes, precision and funding exposure |
| `account/deletion.py`, `portfolios/provided_weights.py` | Preflight, retirement ordering, per-item results and recovery | Local transactions, private table dependencies, retention and credential cleanup |

- [x] Introduce typed ports for account metadata, operation persistence, clock,
  catalog, snapshot reader, prices and Markets calls. Exercise the service with
  deterministic adapters first. Inject the relevant services into each HTTP request
  or Job. Avoid global selection based on a provider name.
- [x] Resolve authorization before provider I/O. Preserve direct users, verified
  requesters and externally vouched owners. Filter before pagination, include
  account references in nested requests and bulk options, and test that another
  external owner's account is indistinguishable from an absent account.
- [x] Verify account identity and complete holdings. Resolve assets by immutable
  identity in batches. Register missing instruments, canonical currencies, the
  account and initial holdings through the existing Markets registration transaction.
  Save provider details and sealed credentials locally. Inject a failure between
  the two stores and prove retry can complete without duplicating holdings or
  transferring ownership.
- [x] Start the durable operation, read the target alongside capture where safe,
  and preserve the steps `capture_holdings`, `size_targets`, `allocate_funds`.
  Use the observation's valuation time. Skip sizing and allocation when appropriate,
  represent first-rebalance deferral explicitly, and retain published holdings
  after a later failure. Exercise polling across workers and process restart.
- [x] Reuse typed `MarketsClient` methods for single and bulk portfolio deletion
  after comparing missing, conflict and partial results. A missing typed Markets
  method belongs in that client. Keep one bulk lookup per key type per page.
  At the current 500-key limit test 0, 1, 500, 501 and repeated keys. Instrument
  backend calls and isolate genuine single-order venue requests from registry reads.

**Exit.** The two APIs, their authorized CLI actions and their Agent tools share
the same workflow implementations. Each provider can still use its own feature
set. Compare stored outputs, request counts, operation codes and ownership on both.

### 6. Share configurations, Jobs, bars and portfolios

- [x] Extract the configuration selection and status logic in
  `operations/configuration_jobs.py` and `operations/bar_updates.py`. Inject
  workflow names, runner identities and entry points. Keep all schedules and
  launch paths in provider YAML. Resolve selected configurations through
  `--configuration-uid`, including multiple selections, and test skipped active
  runs, paused configurations, missing images and overlapping dispatch ticks.
- [x] Preserve the bars inputs `assets`, `account_holdings` and `portfolios`.
  Resolve the migrated profile from frequency, feed and adjustment. Preserve
  historical members needed for exits, exclude retired portfolios and retain
  paused portfolios where the existing price scope requires them. Maintain one
  price chain per account and profile. Calendar event times come from trading
  sessions independently of Job scheduling.
- [x] Extract observation validation and identity inputs from
  `portfolios/signal_definitions.py`, `signal_observations.py` and
  `provided_weights.py`. Preserve the existing provider namespace, account-scoped
  key, observation timestamps, explicit zero weights, source class and Markets
  signal UID. Reject cross-account definitions, duplicate times and historical
  corrections that the existing publication rules refuse. Replayed creation must
  neither republish weights nor submit another initial run.
- [x] Share run preparation, first-rebalance reporting, history and retirement
  around `msm_portfolios.recipes`. Supply price mapping, maximum staleness, session
  policy, valuation, execution terms and lifecycle models from the provider. Keep
  persisted interpolated prices, both rebalance strategies, commissions and
  private event ledgers. Reuse Markets for published weights and values.
- [x] Preserve the migration identities, updater configuration hashes and importable
  classes in `instances.py`, `market_data/` and `portfolios/`. Rebuild a node
  from serialized identifiers in another process. Run two increments including a
  membership change. A repeated run must append nothing and leave earlier events
  intact. Do not truncate tables or reset progress to make a test pass.
- [x] Keep retirement and deletion distinct. A current account target blocks
  retirement. Retire in Markets before removing the local configuration. Preserve
  shared rules, still-followed signals and historical series until their lifecycle
  allows cleanup. Test interruption and resumption at each persistent write.

**Exit.** Compare dated bars, calendar events, signal identities, price chains,
portfolio values, weights, exposure, ledger events, returns and history over the
same recorded inputs. Define numerical tolerances per instrument before testing.
Identifiers, event times, ownership and row counts must agree exactly.

### 7. Extract the order decisions without broadening execution access

Start with the existing `ExecutionLedger` and injected dependencies. Move order
intent validation, status aggregation, replay checks, reconciliation decisions and
ledger payload construction into pure functions. The provider execution service
keeps exclusive access to authorized broker placement and cancellation.

| Evidence available on retry | Required decision |
| --- | --- |
| Same intent, known broker order | Reconcile that order. Keep broker and Markets order identities. |
| Different instrument, side, normalized quantity or instructions under the same ID | Refuse before placement. Do not rewrite the stored intent. |
| Known fill or prior acknowledgement, broker lookup unavailable or missing | Preserve the evidence. Reconcile or mark unresolved. Never place another order based on the miss. |
| Timeout after submission, outcome unknown | Surface uncertainty and reconcile by the original identifiers. No automatic resend. |
| New intent with no prior record | Authorize and validate first. Establish one durable claim before placement, then record acknowledgement and fills. |

- [x] Test partial fills, rejection, cancellation, stale reads, duplicate IDs across
  batches, concurrent submissions and a crash between sending and writing the
  acknowledgement. Verify that a retry never increases the broker submit count
  for an already acknowledged intent.
- [ ] Prove the existing store can enforce the necessary atomic claim across
  workers before enabling concurrent submission through the shared workflow.
  If it cannot, isolate the persistence change in a separate reviewed migration.
  Keep execution on the hardened local path until that decision is resolved.
- [x] Retain provider-specific sequencing, clock, settlement, quantity increments
  and refusal mapping. Exercise post-fill capture and allocation. Keep all order
  actions off Agent tools. Use broker doubles for every submission test.

**Exit.** The replay matrix passes for both providers without shadow-writing any
external side effect. A duplicate order, inconsistent ledger or leaked broker
message blocks release.

### 8. Finish the HTTP, client, CLI and Agent migration

- [x] Publish common route factories only for compatible capabilities. Keep
  `create_app()` and its SDK setup local. Mount routers, install request identity
  once, then install MCP. Keep each provider's runtime Agent and Environment
  discovery and preserve its access policy, page limits, aliases and error codes.
- [x] Extend the client to assets, accounts, holdings, bars, portfolios, operation
  and Job status, then authorized execution. Use typed requests and responses.
  Preserve v1 provider-specific fields through explicit models at the boundary.
  Do not rename `alpaca_asset_id` or `binance_asset_id` on the wire. Add neutral
  identifiers and structured restrictions only through a compatible, versioned
  extension. Preserve the existing capability flags used by clients.
- [x] Share CLI parser groups with provider-specific command registration. Keep
  Alpaca historical maintenance commands local. No command takes raw key values.
- [x] Share MCP schema construction and sanitized result formatting. Explicitly
  compose approved tools, retain each prefix, keep reads parallel and mutations
  sequential, require exact `DELETE <uid>` and verify caller scope. Never derive
  tools automatically from HTTP routes. No trading, key values, SQL, shell,
  deployment or weight-authoring operations enter the Agent catalog.
- [x] Verify four business skills from each provider's single `.tau/skills/`
  directory. Preserve the requester-bound Agent, disabled generic tools and
  each API's workflow key. Check discovery, delegated site reads and one
  read-only Agent conversation with its tool and API trace.
- [ ] Exercise the managed key request, account sync and Job status through
  the hosted sites with isolated accounts.

**Exit.** Compare the complete supported surface against the baseline. Retire
the sibling-checkout comparison as a CI requirement once released fixtures cover
HTTP, CLI, tool schemas, authority and behavior. Keep the comparison available
as a diagnostic until both maintainers accept the replacement.

### 9. Verify both releases and prove a third integration

The library team owns the shared suite. Each provider team signs off on its own
release and keeps a record of the tested package versions, image digest, schema
head, API version, JobRun results and redacted MCP tool receipts.

#### Provider acceptance matrix

Run the same behavioral tests with separate fixtures. Use a single test period
spanning a US daylight saving change, a weekend and an early NYSE close to catch a
provider default leaking into the other adapter.

| Check | Alpaca | Binance |
| --- | --- | --- |
| Identity and access | Preserve `alpaca_connectors.migrations:migration`, catalog key `src`, namespace `alpaca-connectors` and `settings.BRANCH_ACCESS`. | Preserve catalog key `binance_connectors`, namespace `binance-connectors`, `binance_v2__` names and existing Team grants. |
| Credentials | Keep managed keys under `ALPACA_CONNECTORS_DATA_KEY`. Test the existing one-time Secret import separately. | Keep managed keys under `BINANCE_CONNECTORS_DATA_KEY`. Reject Secret-name input. Public market data needs no account keys. |
| Assets and account | Resolve `ALPACA::<uuid>` using durable details on catalog misses. Register non-tradable assets and those without FIGI. Ensure canonical USD for cash. | Keep market family and quote currency consistent. Include free and locked Spot balances. Value BTC through BTCUSDT in a USDT account and value the quote at one. |
| Daily data and returns | Preserve `1d/sip/all` and `1d/iex/raw`, NYSE `open_time` and session close in UTC, and 252-day annualization. | Preserve `1d/spot/raw` and `1d/usdm/raw`. Use final bars with the next UTC midnight as the exclusive close, `CRYPTO_24_7` and 365-day annualization. |
| Portfolio and execution | Preserve account-owned signals, adopted historical identities and equity order terms. Test paper execution decisions against a fake broker. | Test one-way USD-M positions, contract terms, mark prices, funding and variation margin. Preserve nonzero exposure even when settled value is zero. Reject live orders for reference-only instruments. |
| Launchers and tools | Preserve `alpaca-connectors-api.yaml`, `alpaca-bars-update.yaml`, paths under `src/jobs/` and the `alpaca_` tool prefix. | Preserve `binance-connectors-api.yaml`, paths under `src/jobs/` and the `binance_` tool prefix. Verify both market families. |

#### Release checks

- [x] In each backend's locked development environment, run the focused replay
  and account sync tests, then the full offline suite. Keep live account tests
  disabled. Run the library's published conformance suite against an installed
  wheel of each provider. Check the lowest and current supported versions
  of Markets and Command Center independently.
- [x] Automate the separate provider wheel checks in CI. The
  [matrix](https://github.com/MainSequence-Markets/ms-markets-connectors/blob/development/.github/workflows/checks.yml) checks out each reviewed public
  commit by SHA, builds both wheels and tests with the provider's lock. Advance
  these pins when accepting a new provider baseline.

```sh
.venv/bin/python -m pytest -q tests/test_execution.py tests/test_account_sync.py
.venv/bin/python -m pytest -q tests
```

- [ ] Build each API and Job image from its own lock. Verify old provider with
  upgraded Markets API, then upgraded provider with that API. Include an old site
  and an old client. Block rollout if an incompatible pair can start and silently
  return different results. A version gate must explain any unsupported pair.
- [ ] Use isolated development accounts. Verify ownership denial, a full sync and
  its persisted result after restart, a scheduled bars update, a portfolio update,
  the site screens and one authorized Agent read per provider. Check actual row
  changes, timestamps and published results against fixtures. No live trades.
- [ ] Release one provider first and observe a complete scheduled update before
  advancing the other. Compare failure rates, operation durations, backend
  requests per batch, skipped Jobs and unresolved orders to the recorded baseline.
  Stop immediately for a permission leak, duplicate write, changed identity,
  missing bar, incorrect valuation or new trading capability.
- [x] Prove the extension model with a synthetic report-only provider in the
  library tests. Implement catalog, account reading and fill history. Verify
  discovery, import replay and explicit absence of order entry, bars, portfolios
  and their tools. Require no provider-name branch in the library and no changes
  to an existing connector or the Markets API.

**Exit.** Both maintainers can install, deploy and roll back independently. A new
provider author can implement the report-only example using the published guide
and suite without reading either production connector.

## Rollback and completion

Keep the previous tested API and Job images and dependency locks for each release.
Stop dispatch of affected work before switching images. Let in-flight writes finish
or reconcile their stored operation IDs, order IDs and receipts. Restore each
affected provider's last compatible images and lock together. Recheck its schema
gate and resume from persisted state. Never dual-write, clear history, downgrade a
hosted schema or replay an uncertain submission as a rollback step.

If the Markets API must roll back, first restore any dependent provider that
requires the newer Markets version. Verify the restored API's reported version
and a real scheduled increment before resuming the rollout. Keep published
artifacts available to existing deployments throughout the transition.

Close the migration only after checking installed wheels and all active consumers
for stale imports, removing duplicate business implementations in both providers,
publishing the compatibility matrix and provider guide, and attaching both release
reports to the adoption records. Mark ADR 0036 accepted and update the status of
the earlier import decisions when their owners approve adoption.
