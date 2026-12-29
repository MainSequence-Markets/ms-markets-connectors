---
name: ms-connectors-account-sync
description: Implement provider-side account registration, holdings capture and owner-scoped account sync operations with ms-markets-connectors. Use when connecting venue snapshots to Markets, recording sync results, sizing targets or diagnosing allocation failures.
---

# Connect an account reader to a durable operation

Start with an authorized [provider reader](../ms-connectors-build-provider/SKILL.md).
All short module paths below start at `ms_markets_connectors`.

## Registration and ownership

1. Keep the provider's registration separate from Markets' account. Record the
   verified `services.ownership.AccountOwner` pair using `column_values()`.
   Use `AccountOwner.main_sequence_user(uid)` for a direct user. Only a trusted
   provider policy can authorize a gateway acting for an external person.
2. Instantiate `OwnerPolicy(owned_by_another=..., without_owner=...)` with
   exception types the application can safely translate. Check for a missing
   registration yourself. `require_account_owner(row, owner)` allows a missing
   row to pass for the caller to handle. Reject missing or inaccessible accounts
   **before** resolving secrets, calling a venue or starting an operation.
3. For registration, `services.registration.register_snapshot` calls
   `check_owner(existing, owner)` before `resolve()` when owner is supplied.
   Pass `policy.require_owner_may_register`, a real in-use check for external
   claims and a conflict exception factory. Resolve to an object with `positions`.
   Empty positions use `upsert_empty(**account_values)`. Otherwise
   `register(account=..., holdings=..., holdings_date=...)` must return an
   object with `.account`. Convert these inputs to a Markets request in the
   provider callback. `MarketsTransactions.register_account` takes one mapping.
4. Bind `services.transactions.MarketsTransactions(get_authorized_client)` at
   the service boundary. Use `services.markets` for bounded row access. Keep
   encrypted keys, operations and concrete stores in the provider. A read-only
   local test can inject a fake publisher. Never fabricate a Markets UID for
   data that was only read locally.

## Implement sync

Use [capture.py](references/capture.py) as a runnable example of
`services.sync.synchronize`. It persists operations in temporary SQLite and
simulates a reader without a target. Adapt its callbacks to the provider.
Authorize **before** entering `synchronize`. It starts the operation and resolves
credentials concurrently. Capture and target lookup are another concurrent pair.
Open connections inside callbacks, never share a thread-bound database handle.

- `credentials_or_error()` and `target_or_error()` return the exception object on
  a lookup failure. Raising there bypasses the intended attribution of the failure
  to its step. Map public errors to stable codes and safe messages.
- `capture(client)` returns a mapping with `account_uid`, `holdings_set_uid`
  (required, nullable), aware `time_index`, `holdings_rows` and optional `equity`.
  Report a holdings set only after successful publication. Persist it independently
  of subsequent sizing and allocation.
- With a holdings set, the workflow calls `prices(credentials)` to get a callable
  even when the target is absent. Defer venue I/O until that callable is used.
  `size(uid, valuation_time=..., equity=..., price_reader=..., target=...)`
  returns sized targets or `None`. Allocate only when sized. Bind
  `account_target_positions` and `allocate_account_virtual_funds` to the configured
  Markets client. Provider pricing and quantity conventions belong in sizing.
- Only a pending first rebalance should raise the exception selected by
  `deferred_type`. Translate it in `format_result` to `allocation_deferred`
  with code `portfolio_rebalance_pending`, a safe message and affected portfolios.
  Return `contracts.account_sync.AccountSyncResult` in every success case.
- Save the operation at start, then persist its terminal state before returning.
  Persist the owner pair alongside the record and revalidate stored JSON with
  `AccountSyncOperation.model_validate_json`. Use `operations.steps.finished_steps`
  to record the measured steps. Pass the original times and skip reasons through.

## Prove the transitions

| Condition | Expected outcome |
| --- | --- |
| Access denied or registration missing | Refusal, no operation or broker call |
| Capture without publication or target | Success, sizing and allocation marked skipped |
| First rebalance pending | Success with deferred allocation and preserved snapshot |
| Sized target | Allocation once, preserve position set, lines and applied flag |
| Sizing or allocation fails | Failed operation at that step, earlier publication remains |
| Reopen store | Same owner can read the same operation, another owner cannot |

Expose these outcomes using the [provider API skill](../ms-connectors-expose-provider/SKILL.md).
