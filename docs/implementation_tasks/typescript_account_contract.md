# Account explorer contract

The [TypeScript companion](https://github.com/MainSequence-Markets/ms-markets-connectors-ts)
uses the public Pydantic models in `ms_markets_connectors.contracts.explorer`.
The Python package owns the versioned schema. Provider code owns credentials,
enrollment, ownership policy and data publication.

## Export and verify

Run this from a Python environment with the updated package installed.
Write to a temporary file before replacing the TypeScript snapshot.

```sh
python -IB -m ms_markets_connectors.contracts.explorer > /tmp/connector-v1.json
```

Review the diff against `schemas/connector-v1.json` in the companion checkout.
After adopting a compatible change there, run `npm run generate` and
`npm run contracts:python -- /path/to/python`. Verify affected providers
with the companion's OpenAPI checks and real discovery definitions. Treat
a changed required field, identifier semantics or action payload as a
compatibility decision.

## Add a reader

Use `ExplorerCatalog` with an API-surfaced accounts capability. Declare the
supported operations explicitly in `AccountCapabilities`. Pass
`registration=True` in Python to serialize the `register` switch by alias.
An omitted account switch group permits a site-specific legacy adapter.
An empty group turns every account action off.

Use `AccountResponse` for brokers that store credentials. Its existing
defaults are unchanged. Public-address readers use `AddressAccountResponse`
with `credential_source="none"` and the actual venue network. The public
record has no stored or removed credentials. Use the Markets `account_uid`
for holdings and sync. Always check caller access before resolving a binding.

`AccountPage` and `HoldingsPage` retain the Command Center collection envelope.
`RegistrationReview` is the public summary of a dry run. Validate the final
request and enforce any blockers on the server even after a successful review.
`AddressRegistration` validates an example EVM address input. It cannot confer
access or establish ownership.

Send one `asset_identifier` query parameter for each selected asset. A pending
registration key request has no account UID. Completion attaches the newly
registered account UID. A rotation carries its existing UID throughout.

A successful sync with zero rows and a holdings set UID is a published flat
snapshot. A null UID carries no evidence of publication. Both sync and
operation lookup use the existing `AccountSyncOperation` model.

## Managed accounts in contract 1.1

`contracts.account_management` defines the optional managed credential inputs,
partial account updates, key requests and removal and deletion responses. Use
`AccountCapabilities.managed(key_requests=True, bulk=True)` only if all of
those operations exist. Otherwise set individual switches. Disabled additions
are omitted so readers that validate the original switches strictly can
continue to use the same schema. Address readers should leave management off.

Use `ManagedRegistration` and `AccountPatch` only at the HTTP boundary.
Read both secret values explicitly in the credential service. Serializing a
secret masks it. Redact request input in validation errors, tracing and logs.
Derive the actor from request identity. Validate the pending request owner,
environment, account and expiry again at submission. An Agent may request
key entry but must never receive the keys. Removing keys keeps the account.
Deletion needs an allowed review followed by an exact `DELETE <account_uid>`
query confirmation and a fresh server-side check of dependencies.

For a multi-market connector, publish the release's `account_family` and
`paper_environment` in configuration. Validate both before mounting any form.
Test each release separately, including registration review, changed keys,
a failed deletion review, holdings history and session changes. Export each
release's OpenAPI document for the companion package's provider checks.
