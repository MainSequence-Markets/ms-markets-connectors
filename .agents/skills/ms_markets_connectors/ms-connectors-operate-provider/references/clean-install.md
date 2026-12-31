# Clean installation and compatible upgrades

Run these checks before publishing a connector or promoting a release. Keep a
CI job in each consumer repository. Local doubles prove portability. Verify
hosted grants and workload identity separately after authorized deployment.

## Before packing

1. Keep ID lookup and secrets out of the source tree. Use an authenticated
   CodeRepository context, a scoped workflow, and the active Markets backend.
   Resolve dependencies by semantic identifier and validate exact economic
   terms. Never commit an Environment's calendar, asset, account, owner, branch,
   release, site origin or navigation audience to portable defaults.
2. Run `python -m ms_markets_connectors.testing.portability` with the paths
   of portable application sources and workflow templates. It reports locations
   of UUIDs, wallet addresses and platform site hosts. Include every runtime
   settings file. Keep reviewed deployment overlays and fixtures separate.
   Review the result for semantic configuration the literal check cannot catch.
3. Build the wheel and install it with the pinned runtime dependencies in an
   empty virtual environment. From a different directory verify all imports
   resolve inside that installation. Run
   `python -I -m pytest -q -o pythonpath= /path/to/connector/tests`.
   Use no editable libraries, sibling checkout, developer environment file,
   previous bindings, cached account, or live write permission.
4. Create two isolated fixtures with different organization, Environment,
   branch, user, release, site, calendar, index and asset identities. Start
   with empty provider storage. Run the migrations, read-only instrument
   plan, reviewed registration and exact readback. Repeat after a restart.
   Require a failed plan for an unavailable dependency and zero publication
   for an unmapped open position. Test a new instrument outside the initial
   example. Preserve native ordinals across delistings.
5. For public wallet readers test the same address for two users and both
   networks. Prove separate Markets IDs, idempotent retry, correct venue
   routing, paper flags, owner isolation, open and flat publication and
   survival of legacy identities. Confirm that registration and sync never
   require a delegated trading credential.
6. Pack the TypeScript companion, install the tarball from a clean site and
   run browser tests with a different release UID. Check the trusted host,
   foreign origin denial, direct-link denial, sign-out and owner change.

## Prepare a workflow

Use `python -m ms_markets_connectors.cli.deployment WORKFLOW --key KEY` with
one policy below. The command renders API 3.0.0 YAML to stdout. Write to a
separate file, inspect the diff and validate it with the target platform.
Never redirect onto the input. The command cannot deploy or change permissions.

- For redistribution use `--portable` on each target. This explicitly denies
  browser access on a **new** API and omits the site's navigation link.
- For a new installation set `--site-origin https://site.example` on the API
  using the exact returned public site origin. Repeat for trusted sites. Do
  not guess a hostname or use a platform-wide wildcard. For site placement
  use repeated `--user UUID` and `--team UUID`, or an explicitly authorized
  `--organization-wide`. Placement never grants API access.
- For an upgrade use `--preserve-from PREVIOUS_WORKFLOW` with the same
  installation's trusted previous document. Check the target resource key,
  Environment scope and impact on the existing audience and origin set.
  **Never push the portable template over a live deployment.** On workflow
  reconciliation omission of CORS preserves stored policy while an empty
  list clears it. Omission of a workflow-owned navigation link deletes it.
  Keep paths, keys, private grants and secret identities stable.

Compare the candidate against the previous installed release with existing
accounts, pending operations, sealed credentials and a nonempty snapshot.
Verify that discovery performs no writes. Preserve rollback to the compatible
image without downgrading the hosted schema. Review published archives for
installation data and remember that a Git history can contain removed values.
