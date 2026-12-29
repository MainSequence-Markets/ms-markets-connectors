"""Install the developer skills shipped with this distribution."""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from importlib.metadata import PackageNotFoundError, distribution, version
from pathlib import Path

DISTRIBUTION = "ms-markets-connectors"
NAMESPACE = "ms_markets_connectors"
COMMAND = f"{DISTRIBUTION} skills sync"
SOURCE = Path(".agents", "skills", NAMESPACE)


COMPANIONS = (
    ("mainsequence", "mainsequence", "agent_scaffold/skills"),
    ("ms-markets", "ms_markets", "msm_cli/_skills/ms_markets"),
    ("mainsequence-metatable", "metatables", "metatables/_client_skills"),
)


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


def _sync(
    path: Path,
    dry_run: bool,
    *,
    library=DISTRIBUTION,
    namespace=NAMESPACE,
    resource=None,
    command=COMMAND,
) -> dict:
    from mainsequence.scaffold_skills import copy_scaffold_skills

    if not path.is_dir():
        raise ValueError(f"Target directory does not exist: {path}")
    if any((path / p).is_symlink() for p in (".agents", ".agents/skills")):
        raise ValueError("Managed skill parent directories must not be symlinks.")
    bundle = _bundle() if resource is None else Path(distribution(library).locate_file(resource))
    skills = []
    for root in sorted(bundle.iterdir()):
        if not root.is_dir() or root.name.startswith((".", "__")):
            continue
        # The SDK and Markets group several skills under one directory.
        files = [p for p in root.rglob("SKILL.md") if p.is_file()]
        if not files or (resource is None and not (root / "SKILL.md").is_file()):
            raise ValueError(f"Incomplete skill bundle. Reinstall {library}.")
        skills.extend(p.parent.relative_to(bundle).as_posix() for p in files)
    if not skills:
        raise ValueError(f"Empty skill bundle. Reinstall {library}.")
    installed = version(library)

    def copy(*, preview: bool):
        return copy_scaffold_skills(
            code_repository_dir=path,
            library_name=library,
            namespace=namespace,
            skills_path=bundle,
            pinned_version=installed,
            command=command,
            dry_run=preview,
            code_repository_guard=_guard,
        )

    # Let the SDK validate the destination before reading the previous pin.
    result = copy(preview=True)
    if result.destination_root.exists() and not result.destination_root.is_dir():
        raise ValueError(f"Expected a directory at {result.destination_root}.")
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
        "skills": sorted(skills),
    }


def _onboard(path: Path, dry_run: bool) -> dict:
    """Preflight every namespace before replacing any of them."""
    packages = (*COMPANIONS, (DISTRIBUTION, NAMESPACE, None))
    for parent in (path.resolve(), *path.resolve().parents):
        project = parent / "pyproject.toml"
        if project.is_file():
            name = tomllib.loads(project.read_text(encoding="utf-8")).get("project", {}).get("name")
            if name in {p[0] for p in packages}:
                raise ValueError(f"Cannot onboard inside the {name} source checkout.")

    def install(preview):
        reports = []
        for library, namespace, resource in packages:
            try:
                reports.append(
                    _sync(
                        path,
                        preview,
                        library=library,
                        namespace=namespace,
                        resource=resource,
                        command=f"{DISTRIBUTION} onboard",
                    )
                )
            except (OSError, ValueError, RuntimeError, PackageNotFoundError) as exc:
                completed = ", ".join(r["namespace"] for r in reports) if not preview else ""
                raise ValueError(
                    f"{library}: {exc} Updated namespaces: {completed or 'none'}"
                ) from exc
        return reports

    reports = install(True)
    return {"dry_run": dry_run, "namespaces": reports if dry_run else install(False)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=DISTRIBUTION)
    commands = parser.add_subparsers(required=True, dest="command")
    skills = commands.add_parser("skills", help="Developer guidance")
    description = f"Replace the entire {SOURCE} directory with the installed developer skills."
    sync = skills.add_subparsers(required=True).add_parser(
        "sync", help=description, description=description
    )
    about = "Replace the installed SDK, Markets, MetaTables and connector skill namespaces."
    onboard = commands.add_parser("onboard", help=about, description=about)
    for cmd in (sync, onboard):
        cmd.add_argument("--path", type=Path, default=Path("."), help="Consuming repository root")
        cmd.add_argument("--dry-run", action="store_true", help="Preview without writing files")
        cmd.add_argument("--json", action="store_true", help="Emit machine-readable output")
    args = parser.parse_args(argv)
    try:
        run = _onboard if args.command == "onboard" else _sync
        report = run(args.path.expanduser(), args.dry_run)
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
        for item in report.get("namespaces", [report]):
            previous = item["previous_version"] or "uninstalled"
            print(f"{action} {item['destination_root']} ({previous} -> {item['pinned_version']})")
            for name in item["skills"]:
                print(f"  {name}")
    return 0
