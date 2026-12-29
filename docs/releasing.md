# Releasing ms-markets-connectors

Use the [Markets release process](https://github.com/MainSequence-Markets/MainSequenceMarkets/blob/main/docs/releasing.md).
The version in `pyproject.toml` is the next intended final version. GitHub Actions
publishes the distributions with PyPI trusted publishing.

| Source | Published version | Workflow | GitHub environment |
| --- | --- | --- | --- |
| Feature branch or pull request | Checks only | `checks.yml` | None |
| Push to `development` | `X.Y.Z.devN` | `publish-dev-to-pypi.yml` | `pypi-development` |
| Merge from `development` into `main` | `X.Y.Z` | `publish-to-pypi.yml` | `pypi` |
| Successful stable publication | Released documentation | `docs.yml` | `github-pages` |

The GitHub repository is `MainSequence-Markets/ms-markets-connectors`. Each PyPI
publisher names the exact workflow and environment in the table. The development
environment permits only `development`. The two stable environments permit only
`main`. Pushing a tag does not publish a version.

## Prepare a release

1. Land changes on `development`. Keep the intended final version in the project
   and lockfile. For a minor or major release, update the version deliberately
   and run `uv lock`.
2. Run the checks below. Each development push uses its workflow run number
   for `N` and edits only the build copy. Install the published candidate in
   a clean environment with `python -m pip install --pre ms-markets-connectors`.
3. Give the release its dated section in `CHANGELOG.md` and retain an empty
   Unreleased section. Open a pull request from `development` into `main`.
4. Wait for **Package and static checks**. This required check includes both
   provider wheel jobs. Merge with a merge commit to preserve shared history.
   Direct pushes to `main` are blocked, including for administrators.

```sh
uv sync --locked --all-extras
uv run --frozen --all-extras ruff check --no-fix src tests scripts
uv run --frozen --all-extras ruff format --check src tests scripts
uv run --frozen --all-extras python -m pytest -q
uv run --frozen --all-extras mkdocs build --strict
uv build --out-dir build/release
.venv/bin/python -m scripts.check_distribution_sources --dist-dir build/release
.venv/bin/python -m twine check --strict build/release/*
```

Use an empty output directory for each build. The distribution check compares
the version, license and shipped sources with the checkout. The provider
matrix installs both pinned provider wheels with a candidate connector wheel
and exercises their contract, account sync and order replay tests.

## After upload

The stable workflow creates the immutable `vX.Y.Z` tag and GitHub release,
deploys this documentation, and merges the release commit back into
`development`. It increments the patch version and refreshes the lock if the
branch still declares the just-released version. GitHub's workflow token
prevents this automatic push from triggering another publication.

Both providers use stable version ranges and lock a tested PyPI release.
Publishing this library does not deploy their applications or change their locks.

## Recovery

PyPI filenames cannot be reused. Verify the files on PyPI before retrying an
interrupted upload. If the upload succeeded, rerun only failed downstream jobs.
Never move an existing tag. Resolve a merge-back conflict on `development` and
preserve both histories. To generate another candidate, dispatch the development
workflow from `development` with a new run number once it is on the default branch.
