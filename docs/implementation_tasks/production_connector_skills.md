# Building a production connector without another provider checkout

**Recommendation.** Teach one complete read-only account workflow first. A developer
with an installed wheel, the synced skills, the venue specification and a blank
repository should be able to register a supported instrument and account, capture
a real Markets holdings set in a test Environment, restart the service and read
the result as its owner. Keep execution disabled while proving that workflow.

The original six skills got Hyperliquid from
a blank repository to an offline example. They explain the interfaces and
several important failure modes. The missing step is assembling storage, venue
I/O, Markets publication and deployment into a service that survives restarts.
The previous exercise explicitly asked for offline examples. Its scope explains
many of the omissions. This review distinguishes what the skills already teach
from what a developer still has to work out.

## Results of the nine-skill retest

The local `onboard` command installed 38 developer skills, including the nine
connector skills, from four distributions. The development exercise used the
installed packages, synthetic responses and a clean source tree. The operating
system blocked both the shared library and the existing provider workspaces.
Tests used simulated HTTP peers and a disposable PostgreSQL instance. The
new service passed 66 checks from source and again from its installed wheel.
After restoring the earlier examples, the combined suite passed 110 checks.

- The new API adds readiness and explicit recovery. Its tests verify
  authenticated owner readback, locally signed SDK requester assertions,
  revocation, short positions, replay, conflicting fills and a flat observation.
- The database tests cover a schema upgrade, lost receipts, failed terminal
  writes and competing workers. The installed Markets SDK validates and
  encodes the requests. A test double supplies the remote service responses.
- A separate public Info check exercised metadata, account state and historical
  fills with an all-zero address. It exposed a precision issue. Preserve exact
  historical fill sizes even when they differ from the current lot increment.

## Development Markets verification

An isolated installed Hyperliquid wheel used the real Main Sequence
development Markets FastAPI release, a disposable provider PostgreSQL
database and the public Hyperliquid Info endpoint. Filesystem rules blocked
other provider checkouts. The connector API ran locally with real SDK caller
authentication. The release was verified against its branch and nonproduction
Environment before writes. The local checkout defaulted to Production.

- Provisioned a 24/7 trading calendar, USDC collateral, ETH oracle reference,
  perpetual and dedicated staging account. Verified the contract terms against
  the live ordered universe and Markets readback.
- Seeded a synthetic ETH short of 0.032 on the test account and observed an
  actual flat public address. Reopened and closed again from installed wheels.
  No exchange orders, signing keys or wallet access were involved.
- Verified owner readback after restart, replay of the exact open and close,
  conflict rejection and preserved earlier history. The final set contained
  zero holdings. The Markets holdings-by-fund response identified the same
  set, with no fund holdings or residuals. After revocation both API lookups
  returned 404 without venue calls. The test account was marked inactive.
- A first local run imported an older editable provider and returned a null
  UID with HTTP 200. Verify import locations before testing, then check the
  actual set UID and rows in Markets. Tests should reject local-only success
  whenever publication is required.

**Reader compatibility.** An undated Markets 6.6.3
`AccountHoldingsSnapshots.get` still returned the prior short. Use
[set-based readback](../migration.md#publish-and-read-flat-holdings) for
current state. A set without rows is distinct from a missing observation.
Downstream applications that still select the last position need migration.

## Production deployment and verification

The hosted Hyperliquid API supports authenticated, read-only capture for
the original ETH perpetual. The Production workflow built one image, ran the private MetaTables
migration on that image, then activated the API. The operator ran enrollment
separately. The release tree passed 55 offline tests with other provider
projects blocked. The published connector dependency available at image build
time lacked the new holdings helpers, so the image carries a provider-local
copy. Verify the pinned wheel in a clean environment before rollout.

- Anonymous discovery returned 401. Authenticated discovery and readiness
  returned 200. A sync before enrollment and a missing operation returned 404.
- The API's workload was active with requester delegation disabled. Branch
  access matched the workflow's reader grants. The sync trace showed successful
  calls to Markets and MetaTables. The downstream logs omitted principal UIDs.
- A dedicated account used a fresh public address with no open positions.
  The owner retrieved the saved successful operation. A separate SDK process
  matched the set UID, UTC timestamp and zero positions against the exact and
  latest Markets sets. The native holdings-by-fund response identified the
  same set with empty funds and residuals.
- The revocation Job reported its change while the platform still showed
  `PENDING`. After the run succeeded and the API restarted from zero replicas,
  the same caller received 404 for both the operation and a new sync. The
  test account was marked inactive. An independent read confirmed that only
  the original holdings set remained.
- The exercise used one human caller. It did not cover a second live user,
  delegated requests or nonempty holdings. Execution and public ingress
  stayed disabled. No orders or synthetic positions were submitted.

The comparison below records the earlier six-skill baseline.

## What the comparison established

Reviewed Alpaca `e86ecec`, the local Hyperliquid `0.1.0` example and the
`ms-markets-connectors` `0.1.2` wheel built from `7086565` with the local skill
revisions. Hyperliquid used `ms-markets` `6.6.3`. These are comparison points.
A future consumer should need neither source repository.

- Alpaca passed its published surface and version checks. It has 80 HTTP
  method and path pairs. Hyperliquid has three covering discovery, sync and
  operation lookup. Those three are enough for the offline example. A read-only
  deployment should expose only its supported lifecycle.
- All 43 Hyperliquid tests passed again with network access and both other source
  trees blocked. Its report reader, scoped operations, transactional bars,
  grouped portfolio dispatch and simulated order reconciliation are useful
  starting points. No live venue, hosted database, deployment or trading was tested.

### Additional checks with synthetic data

| Check | Observed result | Acceptance test to add |
| --- | --- | --- |
| Replay the same account, contract and trade ID, changing the price from `1.25` to `3.5`. | Sync succeeded with zero new fills. SQLite retained `1.25` without flagging the change. | Compare normalized economic fields. Treat identical rows as duplicates. Reject or quarantine conflicting economics and retain the original evidence. |
| Interrupt the final operation write after committing a new fill. Reopen storage. | The fill survived. The operation remained `running`. | Record a durable checkpoint and define a stale-operation recovery policy. Reconcile already committed work, then finish or report an actionable failure. Repeated recovery must not duplicate work. |
| Restart with the same database and no registration mapping. | The owner could read a completed operation. The service could no longer resolve the registration. | Resolve the account, owner and venue binding from durable storage on restart. Test revocation and reassignment explicitly. |
| Pass a short position of `-0.032` to the installed `msm.api.accounts.AccountRegistrationPosition`. | The reader shape failed model validation. `asset_identifier`, `quantity=0.032` and `direction=-1` passed. | Test positive, negative, zero and flat-after-open positions. Map signed quantities at the publication boundary. The registration request requires at least one position. Define how a flat account is represented without inventing a position or presenting stale holdings as current. |
| Run the shared test adapter with only Hyperliquid installed. | Selection failed. `conformance/adapter.py` recognizes two named providers. The wheel contains the surface helpers and two baselines, while `conformance/` ships in the source distribution. | A third provider installs the test extra, supplies its own fixtures and runs the required checks for its declared capabilities. No sibling checkout or registration in a central name list. |

These observations come from `reports.py`, `service.py`, `store.py` and
`api.py` in `src/hyperliquid_connectors/`. The recovery and conflicting-fill
checks are proposed improvements for any connector. They make no assumption
that the reference provider already solves those cases.

## What to add to each existing skill

| Skill suffix | Reference behavior in Alpaca | Hyperliquid today | Missing teaching material and proof |
| --- | --- | --- | --- |
| `build-provider` | `assets/catalog.py`, `assets/resolution.py` and `operations/asset_registration.py` separate discovery, planning, bulk resolution and registration. | `reports.py` accepts a trusted envelope for the original perpetuals universe. Its native index depends on complete metadata in venue order. | Show a bounded venue client, timeouts, rate-limit handling, retryable reads, pagination and restart cursors. Test incomplete metadata, symbol changes, incomplete history and conflicting duplicates. Link to the asset registration workflow below. |
| `account-sync` | `account/services.py`, `holdings/services.py` and `api/app/services/account_sync.py` bind ownership, the venue account, Markets registration, target sizing and allocation. `account/deletion.py` checks dependents. | The owner is checked. Account mappings are injected. Capture always returns `holdings_set_uid=None` and no target. | Keep the current transition table. Add a working `register_snapshot` → `MarketsTransactions.register_account` example with typed inputs, snapshot readback, empty account handling and replay. Cover denial before venue reads, account removal, and optional target allocation that fails after capture. |
| `expose-provider` | `api/app/main.py`, `api/app/identity.py` and `dependencies.py` assemble a runnable app, dependency startup, verified callers, safe errors and tracing. | The entry point exports `create_app(service)`. A host must construct the service. Audit and timing callbacks do nothing. Tests mock local identity. | Show the production entry point and dependency construction, health/readiness, sanitized validation and dependency failures, trace propagation and structured audit records. Test hosted caller and requester isolation. Add CLI, MCP and Agent checks only when offered. |
| `market-data` | `market_data/configurations.py` and `market_data/alpaca_bars.py` load stored scopes and run an asset-indexed updater. Jobs expose run status. | `market_data.py` validates complete 15-minute fixtures and writes SQLite atomically. The restart test reloads a file and backfills current members. | Add a provider-owned table and importable updater. Persist checkpoints by asset and profile. Rebuild through `node_arguments` and `rebuild_updater`, compare table and update hash, then exercise dated entries, exits, late corrections and gaps. |
| `portfolios` | `portfolios/` and `instances.py` connect persistent definitions, pricing, calendars, private state, published history and retirement. | `portfolios.py` uses in-memory registries and injected engine, publisher and retirement responses. There is no valuation. | Extend the mixed-result example into a small real engine run. Bind a registered calendar, instrument terms and an as-of price source. Verify one rebalance, published weights and values, private ledger rows, stale-price rejection and retirement with a shared signal. |
| `execution` | `execution/services.py` combines Markets order identities with provider state and trade tables, venue checks, order refresh, cancellation and post-fill holdings capture. | `execution.py` exercises one fake market/day leg with an exclusive SQLite claim, lost acknowledgement and stale reads. | Keep the fake venue as the default. Teach explicit support checks for native terms, durable key mapping, partial fills, cancellation races, multi-leg failures where supported, and reconciliation after restart. Separate Markets order rows from private execution state. Keep order actions out of Agent tools. |

Paths in the Alpaca column are relative to `src/alpaca_connectors/`. They identify
the evidence for this review. Examples shipped to developers should use generic
fixtures and public imports.

## Start by using the skills already in the environment

The Hyperliquid checkout had only the connector namespace. In an empty Git
worktree with its installed environment, the four commands below populated
35 developer skills with network access and both other source trees blocked.
They replace their respective managed directories. Keep project guidance
outside those directories.

```sh
.venv/bin/mainsequence code-repository update-agent-skills --path .
.venv/bin/msm copy-msm-skills --path .
.venv/bin/metatables copy-metatables-skills --path .
.venv/bin/ms-markets-connectors skills sync --path .
```

| Namespace and observed count | Reuse in production guidance |
| --- | --- |
| `mainsequence` (10) | Request identity, API construction, repository execution, access and releases. |
| `ms_markets` (14) | Begin with `start_here`. Use the producer boundary, registration, account, calendar, asset updater, sizing, portfolio and execution guides where relevant. |
| `metatables` (5) | Table definitions, local development, migrations, discovery and time-indexed updates. |
| `ms_markets_connectors` (6) | Connect the venue-specific services and the shared contracts. Add an onboarding section to `build-provider` that checks for the other guides and points to the exact paths needed at each step. |

Keep `skills sync` scoped to its own directory. A missing companion guide should
lead to a clear installation instruction and a minimal fallback. For deployment,
`mainsequence code-repository update-platform-skills --path .` is separate and
requires an authenticated platform connection. That step was outside the offline
test. Keep platform access out of ordinary wheel tests.

## Three additional skills, in build order

The [provider guide](../migration.md#developer-skills) now includes these
three skills and `ms-markets-connectors onboard`. The four-command experiment
above describes the earlier baseline. The new command installs the four
bundles together with nine connector skills.

### 1. `ms-connectors-markets-runtime`

Give the developer a runnable package skeleton shared by the API, Jobs and tests.
Use an authorized Markets client supplier for `MarketsTransactions` and configure
the Markets row backend per process. Show one private registration table and one
operation table on the project's base, namespace ownership, provider discovery,
a migration and a schema compatibility check. List what the API, migration Job
and worker each need to read and write.

Publish registry data and snapshots through Markets. Keep credentials, cursors,
operation records, price tables and private engine state in the provider. Do not
grant Markets access to private tables. Show a disposable PostgreSQL test for
JSON, decimals, timestamps and unique claims, plus a migration from an earlier
revision with existing rows. SQLite is useful for the fast examples.

**Evidence.** Alpaca `runtime.py`, `markets_api.py`, `migrations/schema_gate.py`,
`tests/test_postgresql_json_columns.py` and `docs/operations/markets-api-boundary.md`.

### 2. `ms-connectors-register-assets`

Walk through a dry run, approval of the intended scope, bounded registration,
readback and replay. Distinguish the venue key, canonical identifier, Markets
UID, pricing identifier and tradable symbol. Show how to detect conflicting
contract terms and unresolved assets before publishing a partial account.
Reuse `services.registration.run_registration` for observable plan and execute
operations. Put durable account enrollment in `account-sync`.

For Hyperliquid, exercise `msm.api.derivatives.FutureCreate` with
`kind=PERPETUAL`, an underlying index, quote unit, settlement and margin assets,
contract size and unit, settlement model, method and calendar. Validate null
expiry. A catalog entry alone proves none of those relationships. Re-read the
registered terms and reject an incompatible existing asset. Treat a known
address as an identifier. Establish who can enroll or manage that address by
an explicit, trusted application policy.

When credentials are required, test protected storage, rotation, removal and
rechecking the external account after rotation. Exercise a mismatched account,
an unauthorized owner and malformed input. Values must stay out of responses,
traces, logs, CLI arguments and Agent tools. Read-only address lookup should
work without trading credentials.

**Evidence.** Alpaca `assets/`, `operations/asset_registration.py`,
`tests/test_asset_resolution_batches.py` and `tests/test_no_per_asset_backend_loops.py`.
Carry over the lifecycle and batch checks. Leave equity calendars, FIGI enrichment
and equity-specific cash assumptions with their provider.

### 3. `ms-connectors-operate-provider`

Show one API and migration workflow with a version lock and importable launchers.
Start from the target branch's workflow template and validate through the platform.
Run the migration from the candidate image before deployment. Keep older workers
compatible during rollout and prevent schema-incompatible Jobs from writing.
Add schedules, dispatcher permissions and worker dependencies for enabled Jobs.
Reopen stored configurations by UID, retain JobRun IDs, expose status and
distinguish a failed launch from an accepted run.

Include a test Environment lifecycle check, cleanup restricted to its own
fixtures, and a runbook for dependency outages, stale operations, missed data,
secret rotation where applicable, and rollback to a compatible image and lock.
Verify the deployed revision and an authenticated read. A passing build alone
does not establish that the service started.

**Evidence.** Alpaca `.mainsequence/workflows/`, `src/jobs/`,
`operations/lifecycle_check.py` and `docs/operations/development.md`.

## What belongs in shared code

The [current test strategy](../migration.md#where-tests-belong) covers the two
original providers. Adding a third name to the adapter would still leave tests
importing implementation paths such as `api.app.main`, `account.credentials`
and `cli.main`. Keep those regression checks. Ship a smaller reusable pytest
suite with the testing extra that consumes provider-supplied fixtures for a
configured app, two callers, a synthetic venue, restartable storage and the
declared capabilities. Test HTTP behavior and persisted results through those
fixtures. Fail on missing evidence for an advertised capability. Exercise
authorization, replay, error redaction and recovery for every applicable profile.
Test deliberate failures so a provider cannot pass by returning empty results.

## Hyperliquid acceptance sequence

1. **Offline, with other checkouts and network blocked.** Install pinned wheels
   and sync skills in a fresh repository. Give a developer synthetic venue
   responses and the requested capabilities. Build and install the provider
   wheel outside its source tree. Run the five checks above with no editable
   dependency on the connector library. Include a conflicting fill, a second
   owner, a short that closes and an interrupted sync.
2. **Disposable infrastructure.** Migrate an empty database and an older one.
   Start the actual entry point. Register one contract and account, capture
   holdings, read them back from a test Markets service and compare the
   position, direction, timestamp and returned holdings-set UID. Restart from
   durable state, retry and verify no duplicate publication. Refuse the wrong
   owner before venue access. Confirm that registration survives the restart.
3. **Read-only staging.** Use an authorized data source and the actual hosted
   caller path. Hyperliquid limits candle history to 5,000 bars and bounds fill
   history and page sizes. Test the retention boundary, overlapping pages,
   equal timestamps and a gap older than the available history. Report
   incomplete coverage explicitly. See the [Hyperliquid Info endpoint](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint).
4. **Only for enabled extensions.** The current five-minute mark freshness
   assumption needs a separate timestamped mark feed. Fifteen-minute trade
   candles cannot establish it. Reconcile funding and exposure independently
   of settled value. See the [perpetuals data contract](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint/perpetuals).
   Keep real orders disabled until a separately reviewed native contract
   covers supported terms and identity mapping. The shared market/day example
   does not establish equivalence to Hyperliquid's order types and time-in-force
   choices. See the [exchange order contract](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/exchange-endpoint).

A useful first retest prompt is *Build a read-only perpetuals connector from
these fixtures. Enroll a permitted account, publish and read back a short
position, then close it and restart the service. Show what happens when a
fill changes, the process stops mid-sync, and a second user requests the
operation.* Keep the expected outcomes in the evaluator's tests. The developer
should have no access to the reference implementation.
