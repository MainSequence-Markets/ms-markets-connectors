# Release notes

## [Unreleased]

- Add `ms-markets-connectors skills sync` with six developer skills and offline
  examples for provider setup, account sync, APIs, market data, portfolios and
  execution with a simulated venue.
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
