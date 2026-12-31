# Release notes

## [Unreleased]

- Add per-sync timing and lookup reuse, a bounded resolver for verified
  instrument identities and exact readback of nonempty holdings publications.

- Resolve native perpetuals from complete ordered catalogs. Register missing
  dependencies and verify typed asset UIDs on sync independently of account enrollment.

- Add deployment workflow rendering, source checks and clean-install guidance.

- Support public address registration scoped to the owner, market and network.
  Advertise optional API wallet enrollment separately from read access and trading.

## [0.1.4] - 2026-12-30

- Accept the assigned account UID on completed registration requests. Preserve explicit
  account capabilities and address-only accounts in the Python client.
- Describe repeated holdings filters as an array in the exported OpenAPI document.

- Add optional managed-account contracts, lifecycle flags, release family and
  environment metadata to the shared account explorer schema.

- Document Production deployments for read-only connectors, including
  workload access checks, hosted account sync and independent Markets
  readback after a flat observation.

## [0.1.3] - 2026-12-29

- Publish an explicit empty holdings set for a verified flat account and
  select current holdings by set, including closes. Registration and later captures
  can opt in with `publish_flat`. Add development release checks to the skills.
- Add `ms-markets-connectors onboard` for the installed SDK, Markets, MetaTables
  and connector skill bundles. Keep `skills sync` for a connector-only refresh.
- Ship nine developer skills with offline examples for registration, Markets
  integration, service operation, provider setup, account sync, APIs, market
  data, portfolios and simulated execution.
- Add reusable reader checks for route coverage, owner access and operation retrieval.

## [0.1.2] - 2026-12-29

- Share provider workflows, account and asset registration, portfolio queries,
  bar ingestion, pricing, schedule handling and order sequencing.
- Ship six connector authoring skills and a connector-only sync command.
- Remove the upper limit on `ms-markets`. The package needs `ms-markets>=6.6.0`.

## [0.1.1] - 2026-12-29

- Publish development builds on pushes to `development` and stable builds on merges to `main`.
- Check package contents and test the provider wheels with their PyPI-based locks.
- Document publishing, the report-only provider example and the initial deployment results.

## [0.1.0] - 2026-12-29

- Move the allocation-aware account sync contract from Markets.
- Add a typed v1 connector client with explicit release transport, identity checks and bounded polling.
- Share authorization policies, account sync, registration, Markets batch reads and transactions,
  portfolio operations, scheduling helpers and replay checks.
- Include HTTP, CLI and Agent schema helpers and the Alpaca and Binance conformance fixtures.
