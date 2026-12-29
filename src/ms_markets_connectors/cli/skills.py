"""Install the developer skills shipped with this distribution."""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

DISTRIBUTION = "ms-markets-connectors"
NAMESPACE = "ms_markets_connectors"
COMMAND = f"{DISTRIBUTION} skills sync"
SOURCE = Path(".agents", "skills", NAMESPACE)


def _library_checkout(path: Path) -> bool:
    metadata = path / "pyproject.toml"
    if not metadata.is_file() or not (path / "src" / NAMESPACE).is_dir():
        return False
    project = tomllib.loads(metadata.read_text(encoding="utf-8")).get("project", {})
    return project.get("name") == DISTRIBUTION


def _guard(target: Path) -> str | None:
    if any(_library_checkout(p) for p in (target, *target.parents)):
        return "Cannot sync inside the ms-markets-connectors source checkout."
    return None


def _bundle() -> Path:
    package = Path(__file__).resolve().parents[1]
    checkout = package.parents[1]
    if package.parent.name == "src" and _library_checkout(checkout):
        return checkout / SOURCE
    return package / "_skills" / NAMESPACE


def _previous_version(sentinel: Path) -> str | None:
    if sentinel.is_symlink() or not sentinel.is_file():
        return None
    for line in sentinel.read_text(encoding="utf-8").splitlines():
        if line.startswith("pinned_version="):
            return line.removeprefix("pinned_version=")
    return None


def _sync(path: Path, dry_run: bool) -> dict:
    from mainsequence.scaffold_skills import copy_scaffold_skills

    if not path.is_dir():
        raise ValueError(f"Target directory does not exist: {path}")
    bundle = _bundle()
    skills = [p for p in bundle.iterdir() if p.is_dir() and not p.name.startswith((".", "__"))]
    if not skills or any(not (p / "SKILL.md").is_file() for p in skills):
        raise ValueError("Missing or incomplete connector skill bundle. Reinstall the package.")
    installed = version(DISTRIBUTION)

    def copy(*, preview: bool):
        return copy_scaffold_skills(
            code_repository_dir=path,
            library_name=DISTRIBUTION,
            namespace=NAMESPACE,
            skills_path=bundle,
            pinned_version=installed,
            command=COMMAND,
            dry_run=preview,
            code_repository_guard=_guard,
        )

    # Let the SDK validate the destination before reading the previous pin.
    result = copy(preview=True)
    previous = _previous_version(result.sentinel_path)
    if not dry_run:
        result = copy(preview=False)
    return {
        "dry_run": result.dry_run,
        "library_name": result.library_name,
        "namespace": result.namespace,
        "destination_root": str(result.destination_root),
        "sentinel_path": str(result.sentinel_path),
        "pinned_version": result.pinned_version,
        "previous_version": previous,
        "skills": [item.name for item in result.copied],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=DISTRIBUTION)
    skills = parser.add_subparsers(required=True).add_parser("skills", help="Developer guidance")
    description = f"Replace the entire {SOURCE} directory with the installed developer skills."
    sync = skills.add_subparsers(required=True).add_parser(
        "sync", help=description, description=description
    )
    sync.add_argument("--path", type=Path, default=Path("."), help="Consuming repository root")
    sync.add_argument("--dry-run", action="store_true", help="Preview without writing files")
    sync.add_argument("--json", action="store_true", help="Emit machine-readable output")
    args = parser.parse_args(argv)
    try:
        report = _sync(args.path.expanduser(), args.dry_run)
    except (OSError, ValueError, RuntimeError, PackageNotFoundError) as exc:
        if args.json:
            print(json.dumps({"error": str(exc), "dry_run": args.dry_run}))
        else:
            print(str(exc), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        action = "Would replace" if args.dry_run else "Replaced"
        previous = report["previous_version"] or "uninstalled"
        print(f"{action} {report['destination_root']} ({previous} -> {report['pinned_version']})")
        for name in report["skills"]:
            print(f"  {name}")
    return 0
