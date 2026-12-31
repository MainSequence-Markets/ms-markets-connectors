from uuid import uuid4

import pytest
import yaml

from ms_markets_connectors.cli.deployment import main, render
from ms_markets_connectors.testing.portability import assert_portable_sources


def test_gate_rejects_embedded_deployment_values(tmp_path):
    source = tmp_path / "settings.json"
    with pytest.raises(AssertionError, match="No portable"):
        assert_portable_sources([])
    for value in (str(uuid4()), uuid4().hex, "0x" + "ab" * 20, "https://a.site.main-sequence.app"):
        source.write_text(value)
        with pytest.raises(AssertionError, match="settings.json:1") as error:
            assert_portable_sources([source])
        assert value not in str(error.value)
    source.write_text("https://api.hyperliquid.xyz/info")
    assert_portable_sources([source])


def workflow(kind):
    return {
        "api_version": "3.0.0",
        "name": "example",
        "scope": {"environments": ["production"]},
        "resources": [
            {
                "key": "example",
                "kind": kind,
                "spec": {"name": "Connector", "revision_retention_count": 3},
            }
        ],
    }


def test_clean_target_and_private_upgrade(tmp_path, capsys):
    for _ in range(2):
        host = f"https://{uuid4()}.site.example"
        user, team = str(uuid4()), str(uuid4())
        for kind, params, policy in (
            ("fastapi", {"origins": [host]}, "cors_allowed_origins"),
            ("static_site", {"users": [user], "teams": [team]}, "navigation_link"),
        ):
            doc = workflow(kind)
            private = render(doc, "example", **params)
            spec = private["resources"][0]["spec"]
            if kind == "fastapi":
                assert spec[policy] == [host]
            else:
                assert spec[policy]["audiences"] == {
                    "organization_wide": False,
                    "team_uids": [team],
                    "user_uids": [user],
                }
            assert policy not in doc["resources"][0]["spec"]
            clean = render(private, "example", portable=True)
            assert not clean["resources"][0]["spec"].get(policy)
            assert render(clean, "example", previous=private) == private
            path = tmp_path / "workflow.yaml"
            path.write_text(yaml.safe_dump(private))
            main([str(path), "--key", "example", "--portable"])
            assert yaml.safe_load(capsys.readouterr().out) == clean
            assert yaml.safe_load(path.read_text()) == private


def test_reject_unsafe_policy():
    api, site = workflow("fastapi"), workflow("static_site")
    for value in (
        "*",
        "https://*.test",
        "https://host.test:0",
        "https://a@b",
        "https://a.test/p",
        "http://host.example",
        "https://.example",
    ):
        with pytest.raises(ValueError):
            render(api, "example", origins=[value])
    for kwargs in (
        {},
        {"previous": api},
        {"portable": True, "users": [str(uuid4())]},
        {"users": ["invalid"]},
        {"users": [str(uuid4())], "organization_wide": True},
    ):
        with pytest.raises(ValueError):
            render(site, "example", **kwargs)
