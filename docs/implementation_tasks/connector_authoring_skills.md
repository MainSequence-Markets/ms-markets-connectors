# Plan for teaching developers to build connectors

**Implemented in the development tree.** The [provider guide](../migration.md#developer-skills)
describes onboarding and all nine skills. The
[production readiness review](production_connector_skills.md) compares their
offline examples with a deployed connector and proposes the next acceptance tests.
The first three skills cover two use cases.

1. **Import a broker statement.** Resolve instruments, read a snapshot and import
   fills twice. The second import adds zero rows. The example runs without a broker
   SDK, web server, trading access or a checkout of another provider.
2. **Serve account sync.** Follow Alpaca's division of work to turn an authorized
   account read into a durable operation that an application can retrieve through
   `ConnectorClient`. Use a fake venue and a local test client.

Keep the [ownership boundaries of ADR 0036](../adrs/0036_ms_markets_connectors.md).
An application that only calls an existing connector can use the
[client example](../index.md) and skip the authoring workflow.

## How a consuming repository gets the skills

The [Main Sequence SDK helper](https://github.com/mainsequence-sdk/mainsequence-sdk/blob/v9.0.55/mainsequence/scaffold_skills.py)
already handles extension libraries. The SDK's `update-agent-skills` command
refreshes its own namespace. [Markets](https://github.com/MainSequence-Markets/MainSequenceMarkets/blob/v6.6.3/src/msm_cli/main.py)
ships a separate command, `msm copy-msm-skills`, that calls the same helper.
Alpaca has the resulting `.agents/skills/ms_markets/` alongside its SDK,
platform, MetaTables and TAU developer skills.

After installing or upgrading the base package, preview and apply the update
in the consuming repository's environment.

```sh
uv run ms-markets-connectors skills sync --path . --dry-run --json
uv run ms-markets-connectors skills sync --path .
```

Installing or importing the library leaves the checkout untouched. The SDK
stages and replaces **all of `.agents/skills/ms_markets_connectors/`**, removes
retired skills and records the installed version in `PINNED_FROM.txt`. Put local
guidance in sibling directories. Preserve `AGENTS.md`, other libraries' namespaces
and the provider's runtime `.tau/skills/`. No platform login, MCP publication or
SDK CLI change is needed.

## First release

Use the following names as both folder names and YAML frontmatter names. Give
each skill a description keyed to the user's task and a small example with a
test. Keep longer examples in that skill's `references/` directory so they travel
with the wheel. Examples should work with public imports and no sibling checkouts.

### `ms-connectors-build-provider`

> Build a connector that imports holdings and fills from broker statements.

Start from `tests/test_workflows.py::test_report_only_provider`. Show how to
compose a `Provider` with `InstrumentCatalog`, `AccountReader` and `ExecutionHistory`.
Distinguish the held asset, native ID, price and trading identifiers, units,
currency and calendar. Use `import_history` with a store enforcing uniqueness
by account and native fill ID.

**Test** that importing the same fill twice returns counts `1, 0`, a second
account can import the same ID, and a row for the wrong account is rejected.
Assert that `Provider.capabilities()` returns exactly `("catalog", "accounts", "history")`.

### `ms-connectors-account-sync`

> Register accounts and sync their positions into Markets.

Bind provider ownership and credential policies to `services.ownership`,
`services.registration.register_snapshot`, `services.sync.synchronize` and
`services.transactions.MarketsTransactions`. Teach capture alone first, then
target sizing and allocation when supported. Use the worked example below.

**Test** that access denial precedes credential access. Cover capture alone,
deferred first rebalance, successful allocation and failure after capture.
The published snapshot must survive a later failure.

### `ms-connectors-expose-provider`

> Expose the supported capabilities and verify the API from a client.

The Python capability tuple describes supplied interfaces. The provider chooses
HTTP routes, permissions and discovery flags. Alpaca binds the shared services
directly and maintains its own
[capability list](https://github.com/MainSequence-Markets/alpaca-backend/blob/13c91d9a9d94f63385c0d031dba1c9bd94bf5f6d/src/alpaca_connectors/api/app/capabilities.py).
Use `[fastapi,testing]` for the HTTP example. Mount v1 routers, install request
identity once, then add MCP if requested. For optional CLI and Agent interfaces,
use `cli.parsers` and an explicit `ProjectAgentTool` allowlist. Keep raw keys out
of CLI and tools, and all order actions out of tools.

**Test** that an authenticated `ConnectorClient` reads discovery and the saved
operation. Check status codes and owner isolation. Compare routes, CLI options
and tool names to a reviewed baseline for the interfaces the provider exposes.

## Worked example for the account skills

Use the [Alpaca implementation](https://github.com/MainSequence-Markets/alpaca-backend/tree/13c91d9a9d94f63385c0d031dba1c9bd94bf5f6d/src/alpaca_connectors)
to write a self-contained example. The paths below are relative to that package.

| Step | Shared code to import from `ms_markets_connectors` | What Alpaca supplies and the new provider must decide |
| --- | --- | --- |
| Authorize the bodyless sync POST | `fastapi.sync.sync_request` | `api/app/routers/accounts.py` supplies the verified acting owner, access check, registration lookup, audit and error mapping. |
| Run one sync | `services.sync.synchronize` | `api/app/services/account_sync.py` binds the credential reader, venue client, capture, target, prices, sizing, allocation, clock and result callbacks. `markets_api.py` supplies the configured Markets client. |
| Save the result | `contracts.account_sync.AccountSyncOperation` | `operations/account_sync.py` owns the table and start, success and failure writes. Persist the operation UID and sanitized outcome. |
| Read it back | `client.ConnectorClient` | `api/app/routers/operations.py` scopes reads to the owner. Save the UID before `wait()`. If polling times out, resume with `operation(uid)` without submitting a second capture. |

Exercise the [sync contract](../account_sync.md) with one POST and a GET after
reopening the store. A refused request returns an HTTP error. A started sync
that fails returns a failed operation. Unknown and inaccessible operation IDs
both return 404. Treat Alpaca's identifiers, equity calendar, feeds, key names,
table names and workflow keys as examples of decisions each provider owns.

## Optional skills by capability

Each skill extends a provider independently. Run the offline examples from the
[provider guide](../migration.md#developer-skills) before adapting them to a venue.

| Skill | Shared code and provider decisions | Acceptance example |
| --- | --- | --- |
| `ms-connectors-market-data` | `PriceSource`, `services.bars.validate_configuration_scope` and `operations.jobs.dispatch_bars`. Choose feed, session boundaries and finality. Keep concrete updaters and workflow schedules in the provider. | Rebuild a node from identifiers in a fresh process, change membership, then replay the same window without duplicate bars. |
| `ms-connectors-portfolios` | `PortfolioPolicy`, `services.weights.normalize_observations`, `services.series` and `operations.jobs.dispatch_portfolios`. Bind account ownership, pricing and annualization. Publish through Markets and keep private ledgers local. | Reject cross-account weights, preserve zero weights, skip an active run and retire the portfolio before removing its configuration. |
| `ms-connectors-execution` | Only for a provider implementing order entry. Use `ExecutionVenue` and `services.execution` for intent checks, reservations and reconciliation. The authorized provider execution service alone places orders. | With a fake venue, reject changed terms and recover a lost acknowledgement with no second submission. A missing lookup leaves uncertain delivery unresolved. |

## Implementation and release checks

1. **Package all nine skills.** Keep one source under
   `.agents/skills/ms_markets_connectors/<skill>/SKILL.md`. Follow the
   [Markets Hatch configuration](https://github.com/MainSequence-Markets/MainSequenceMarkets/blob/v6.6.3/pyproject.toml)
   to include that tree in the sdist and force-include it as
   `ms_markets_connectors/_skills/ms_markets_connectors` in the wheel.
   The existing `scripts/check_distribution_sources.py` checks both mappings.
2. **Add the command.** Register `ms-markets-connectors` in `[project.scripts]`.
   Declare `mainsequence>=9.0.49,<10` directly when using the helper.
   Import `mainsequence.scaffold_skills.copy_scaffold_skills`
   inside the command. Pass `code_repository_dir`, `skills_path` for the resolved bundle,
   `library_name="ms-markets-connectors"`, `namespace="ms_markets_connectors"`,
   `pinned_version=importlib.metadata.version("ms-markets-connectors")`, the command
   and dry-run flag. Use the SDK guards to protect the library checkout. Refuse
   an empty or missing bundle before replacing an existing copy.
3. **Test installation.** Exercise both editable installs and a wheel installed
   outside the source checkout. Verify import and dry run write nothing, copy
   preserves sibling files, a refresh removes retired content, and self-copy
   fails safely. Check the SDK's `PINNED_FROM.txt` against the installed connector
   version, including a development build. Validate names, descriptions, local
   references and runnable examples from the copied tree.
4. **Test from a new provider's perspective.** Give a clean project only the
   wheel, copied skills and synthetic inputs. Run all nine examples and test a
   provider extension with other checkouts and network access blocked.
   For a new provider with HTTP, CLI and tools, use `testing.surface` and
   a provider-owned baseline. `testing.assert_surface` ships fixtures only for
   Alpaca and Binance. Keep the existing provider wheel checks in CI.
5. **Document adoption.** Keep the README and [provider guide](../migration.md)
   aligned with the command. Verify that only the new developer namespace changes
   in an independent provider checkout. Compare the previous and installed
   versions after dependency upgrades.
