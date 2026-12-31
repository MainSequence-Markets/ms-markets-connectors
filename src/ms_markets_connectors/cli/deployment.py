"""Render one connector workflow for a new installation or a reviewed upgrade."""

import argparse
import re
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

import yaml


def origin(value: str) -> str:
    """Require the complete, exact public HTTPS site origin from the platform."""
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?/?", value):
        raise ValueError("Expected an exact HTTPS site origin")
    url = urlsplit(value)
    if (
        not url.hostname
        or any(
            not part or part.startswith("-") or part.endswith("-")
            for part in url.hostname.split(".")
        )
        or url.port == 0
    ):
        raise ValueError("Invalid host or port")
    return "https://" + url.netloc.lower()


def _resource(doc: dict, key: str):
    matches = [r for r in doc["resources"] if r["key"] == key]
    if doc["api_version"] != "3.0.0" or len(matches) != 1:
        raise ValueError("Expected one matching workflow resource and API 3.0.0")
    item = matches[0]
    if item["kind"] not in {"fastapi", "static_site"}:
        raise ValueError("Expected a FastAPI or static site resource")
    return item["kind"], item["spec"]


def render(
    doc: dict,
    key: str,
    *,
    previous=None,
    portable=False,
    origins=(),
    users=(),
    teams=(),
    organization_wide=False,
) -> dict:
    """Return a new document. Never mutate the workflow or contact a release."""
    result = deepcopy(doc)
    kind, spec = _resource(result, key)
    policy = "cors_allowed_origins" if kind == "fastapi" else "navigation_link"
    audience = bool(users or teams or organization_wide)
    if sum((previous is not None, portable, bool(origins), audience)) != 1:
        raise ValueError("Choose one deployment policy")
    if previous is not None:
        old_kind, old = _resource(previous, key)
        if (
            old_kind != kind
            or previous.get("scope") != doc.get("scope")
            or previous["name"] != doc["name"]
        ):
            raise ValueError("Workflow identity or scope changed")
        if policy in old:
            spec[policy] = deepcopy(old[policy])
        else:
            spec.pop(policy, None)
    elif portable:
        if kind == "fastapi":
            spec[policy] = []
        else:
            spec.pop(policy, None)
    elif origins and kind == "fastapi":
        values = sorted({origin(url) for url in origins})
        if len(values) > 32:
            raise ValueError("At most 32 site origins")
        spec[policy] = values
    elif audience and kind == "static_site":
        if organization_wide and (users or teams):
            raise ValueError("Choose specific users and teams or the whole organization")
        link = spec.setdefault(
            policy, {"label": spec["name"], "icon_key": "line-chart", "is_enabled": True}
        )
        link["audiences"] = {
            "organization_wide": organization_wide,
            "team_uids": sorted({str(UUID(value)) for value in teams}),
            "user_uids": sorted({str(UUID(value)) for value in users}),
        }
    else:
        raise ValueError("The policy does not match the resource kind")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workflow", type=Path)
    parser.add_argument("--key", required=True)
    parser.add_argument(
        "--portable",
        action="store_true",
        help="New installs only. Disable browser origins or omit navigation.",
    )
    parser.add_argument(
        "--preserve-from", type=Path, help="Previous workflow for this same installation"
    )
    parser.add_argument("--site-origin", action="append", default=[])
    parser.add_argument("--user", action="append", default=[])
    parser.add_argument("--team", action="append", default=[])
    parser.add_argument("--organization-wide", action="store_true")
    args = parser.parse_args(argv)
    try:
        previous = yaml.safe_load(args.preserve_from.read_text()) if args.preserve_from else None
        result = render(
            yaml.safe_load(args.workflow.read_text()),
            args.key,
            previous=previous,
            portable=args.portable,
            origins=args.site_origin,
            users=args.user,
            teams=args.team,
            organization_wide=args.organization_wide,
        )
    except (OSError, KeyError, TypeError, ValueError, yaml.YAMLError):
        parser.error("Invalid workflow or deployment policy. Check the resource key and inputs.")
    print(yaml.safe_dump(result, sort_keys=False), end="")


if __name__ == "__main__":
    main()
