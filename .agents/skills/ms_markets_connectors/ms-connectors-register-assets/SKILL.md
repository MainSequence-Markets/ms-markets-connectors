---
name: ms-connectors-register-assets
description: Plan, validate and register venue assets, typed derivatives and holdings with ms-markets-connectors. Use when mapping a native universe to Markets UIDs, resolving instrument terms and calendars, or publishing short and flat positions.
---

# Register instruments before account publication

Discover registered instruments from the destination's catalog. Check the
full stored terms and calendar link before use. Build new instruments from
a reviewed semantic plan. Include two active symbols and a delisted row in
the [clean installation test](../ms-connectors-operate-provider/references/clean-install.md)
so that filtering cannot change the native ordinal.

Begin with [the catalog](../ms-connectors-build-provider/SKILL.md) and
[the Markets runtime](../ms-connectors-markets-runtime/SKILL.md).
Read the installed `ms_markets/assets/asset_model_extension` and
`ms_markets/calendars/calendar_workflow` skills for model details.

## Separate planning from application

1. Authorize the operator and freeze a dated universe. Keep network, venue,
   market family, native ID, canonical identifier, pricing key, trading symbol
   and Markets UID distinct. For index-based IDs preserve the full native
   ordering, including excluded rows. Detect conflicting mappings across runs.
2. Batch-read existing rows by identifier using `services.markets` and the
   appropriate `msm.api` models. Resolve currency, underlying, calendar, quote
   and margin dependencies first. The plan reports new, unchanged, conflicting,
   unresolved and ineligible rows. Planning writes nothing. Reject incomplete
   holdings instead of publishing a subset.
3. Re-read before applying an approved plan. Resolve unchanged rows without a
   write. Guard concurrent creation and refuse an incompatible existing asset.
   Use authorized typed operations, for example `msm.api.derivatives.Future.upsert`
   with validated `FutureUpsert` data, only when supported on the configured
   backend. Read back the contract and UID. Never silently change settlement
   terms or fabricate IDs. Persist the verified mapping. Expose bounded progress
   via `services.registration.run_registration` for asynchronous operations.
4. For perpetuals explicitly resolve underlying index, registered trading calendar,
   contract size and unit, quote unit, settlement asset, margin asset, method,
   model and null expiry. Do not infer collateral from the display symbol or
   turn reported equity into a cash holding. Separate delisted and tradeable assets.
   Check the trading calendar by stored UID and source. Resolve collateral and
   the underlying index in the target Environment. A similarly named currency
   registered for another venue may represent a different instrument. Never
   reuse another Environment's UID pins.

## Discover on demand during account sync

Keep the venue's supported universe, the destination's registered inventory
and permission to trade independent. A seed list of registered assets is
never an implicit allowlist. Wallet enrollment and preflight must work before
any of its instruments exist. Do not send pending registrations as blocking
`unresolved_symbols` when registration writes no holdings.

- Freeze network and the full ordered catalog with the account observation.
  For an ordinal-based venue call `services.instrument_sync.perpetual_universe`
  with every (symbol, size decimals, delisted) tuple in the original order.
  Keep native case. Mainnet and testnet can differ in ordinal, listing status,
  lot precision and oracle identity. Scope identifiers to the venue and network.
- Validate the entire nonzero book with `held_perpetuals`. For supported
  instruments, call `ensure_catalog_rows` under the provider registration guard,
  first for any missing underlying references and then for typed contracts.
  The read callback returns verified identifier-to-UUID mappings. It must raise
  on a conflict and omit only absent rows. The create callback receives only
  missing identifiers. Use deterministic keys and bounded Markets API batches.
  Confirm the stored terms, calendar and UIDs before writing holdings.
- Reject ambiguous, unknown or delisted open positions and unverifiable terms.
  Never modify a conflicting row, publish a subset, or treat a failed capture as
  flat. Retrying a frozen observation must reuse any rows successfully registered.
  Check a second sync and a cold restart. Neither should rewrite verified assets.
  Flat accounts need no asset registration. Auto-registration grants no trading rights.

## Publish and verify

[Run the typed example](references/registration.py) with the installed Markets
package. Verify the authorized account binding before every publication.
Use the venue's UTC timestamp and compare instrument identity, direction
and decimal quantities after storage. Fail if precision changes.

- **Open positions.** Map each signed size to a positive quantity and a direction.
  Omit zero rows. Use `AccountRegistrationRequest` with `overwrite=False` and
  `MarketsTransactions.register_account`. Verify the receipt against the account,
  time, expected asset UIDs and the exact snapshot.
- **No open positions.** Only a complete, validated observation can close a
  position. Reject missing, truncated or unmapped positions. On Markets 6.6.3
  registration requires a nonempty list. Under an exclusive account claim,
  call `ms_markets_connectors.services.holdings.publish_flat(account_uid, at)`
  for a connector-owned account. It creates an `AccountHoldingsSet` without
  rows, reconciles by account and timestamp and returns the verified UID.
  Never invent cash, zero-quantity positions or a placeholder asset. If the
  release does not support this operation, report publication as unresolved.
- **Readback.** Use `read_snapshot(account_uid, at)` from the same module.
  It selects a set, then reads rows at that exact time with asset details.
  A missing set returns `None`. A flat set has a UID and `holdings == []`.
  Omit `at` for current state. On Markets 6.6.3, an undated
  `AccountHoldingsSnapshots.get` selects the latest position row and can
  return the previous short after a close. Check a set-aware consumer too.

Reconcile an uncertain response before retrying. Reject different holdings
at the same instant, including a flat/open mismatch. Finish with
[account sync](../ms-connectors-account-sync/SKILL.md).

## Reuse verified instruments safely

Own a bounded `services.instrument_resolver.InstrumentResolver` per provider
and Markets environment. Use network-qualified identifiers, with versions
covering current native terms, listing eligibility and configuration.
Pass a load_verified callback that resolves all misses in batches. The
resolver coordinates overlapping keys within a process. Retain uniqueness
and conflict checks across processes. Only cache immutable, verified public
identities. Set a short explicit TTL and use check_cached for mutable links
and economic terms. Refresh on recovery. Evict on disagreement and fail
closed. Re-read written instruments before caching them. Test parallel
overlapping books, changed terms, expiry, process restart and separate networks.
