"""Public conformance helpers for offline adapter CI."""

from __future__ import annotations

import json
from argparse import _SubParsersAction
from importlib.resources import files


def surface(app, parser, tools):
    def catalog(p, path=""):
        result = {path: sorted(flag for a in p._actions for flag in a.option_strings)}
        for action in p._actions:
            if isinstance(action, _SubParsersAction):
                for name, child in action.choices.items():
                    result.update(catalog(child, (path + " " + name).strip()))
        return result

    operations = sorted(
        method.upper() + " " + path
        for path, methods in app.openapi()["paths"].items()
        for method in methods
    )
    return {"operations": operations, "tools": sorted(tools), "cli": catalog(parser)}


def assert_surface(name, app, parser, tools):
    if name not in ("alpaca", "binance"):
        raise ValueError("Supply a provider-specific surface for new integrations.")
    baseline = json.loads(files(__package__).joinpath(name + ".json").read_text())
    actual = surface(app, parser, tools)
    for section in baseline:
        if actual[section] != baseline[section]:
            raise AssertionError(
                f"Unexpected {name} {section} surface. Compare the installed fixture before changing it."
            )
