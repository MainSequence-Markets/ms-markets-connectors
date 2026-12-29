"""Check the installed command and run its examples from a separate consumer."""

import json
import re
import runpy
import subprocess
import sys
import sysconfig
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
import yaml
from fastapi.testclient import TestClient
from mainsequence_command_center.fastapi import not_found

from ms_markets_connectors.cli import skills
from ms_markets_connectors.client import ConnectorClient, ConnectorError
from ms_markets_connectors.services.ownership import AccountOwner

EXPECTED = {
    "ms-connectors-build-provider": "statement.py",
    "ms-connectors-account-sync": "capture.py",
    "ms-connectors-expose-provider": "api.py",
    "ms-connectors-market-data": "bars.py",
    "ms-connectors-portfolios": "portfolio.py",
    "ms-connectors-execution": "replay.py",
    "ms-connectors-markets-runtime": "runtime.py",
    "ms-connectors-register-assets": "registration.py",
    "ms-connectors-operate-provider": "readiness.py",
}


def command(cwd, *args, onboard=False):
    executable = Path(sysconfig.get_path("scripts")) / skills.DISTRIBUTION
    process = subprocess.run(
        [str(executable), *(["onboard"] if onboard else ["skills", "sync"]), "--json", *args],
        cwd=cwd,
        check=True,
        text=True,
        capture_output=True,
    )
    return json.loads(process.stdout)


def test_import_and_preview_do_not_install(tmp_path):
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import ms_markets_connectors, ms_markets_connectors.cli.skills",
        ],
        cwd=tmp_path,
        check=True,
    )
    preview = command(tmp_path, "--dry-run")
    assert preview["dry_run"] and preview["previous_version"] is None
    assert preview["pinned_version"] == version(skills.DISTRIBUTION)
    assert set(preview["skills"]) == set(EXPECTED)
    assert not (tmp_path / ".agents").exists()


def test_onboard_four_managed_namespaces_and_preserve_project(tmp_path):
    preview = command(tmp_path, "--dry-run", onboard=True)
    assert preview["dry_run"] and not (tmp_path / ".agents").exists()
    root = tmp_path / ".agents/skills"
    keep = [
        tmp_path / "AGENTS.md",
        tmp_path / ".tau/skills/private.md",
        root / "mainsequence_platform/keep.md",
        root / "provider/keep.md",
    ]
    for path in keep:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("unchanged")
    command(tmp_path)
    result = command(tmp_path, onboard=True)
    assert not result["dry_run"]
    expected_namespaces = {"mainsequence", "ms_markets", "metatables", "ms_markets_connectors"}
    assert {row["namespace"] for row in result["namespaces"]} == expected_namespaces
    for row in result["namespaces"]:
        actual = root / row["namespace"]
        assert row["skills"] and all(
            (actual / name / "SKILL.md").is_file() for name in row["skills"]
        )
        pin = (actual / "PINNED_FROM.txt").read_text().splitlines()
        assert f"pinned_version={version(row['library_name'])}" in pin
        assert "command=ms-markets-connectors onboard" in pin
        if row["namespace"] == skills.NAMESPACE:
            assert row["previous_version"] == version(skills.DISTRIBUTION)
            assert set(row["skills"]) == set(EXPECTED)
    assert all(p.read_text() == "unchanged" for p in keep)


@pytest.mark.parametrize("reason", ["missing", "symlink", "checkout", "parent"])
def test_onboard_preflights_every_bundle_before_modifying_any(
    tmp_path, monkeypatch, capsys, reason
):
    root = tmp_path / ".agents/skills"
    sentinel = root / "mainsequence/keep"
    sentinel.parent.mkdir(parents=True)
    sentinel.write_text("keep")
    if reason == "missing":
        monkeypatch.setattr(skills, "_bundle", lambda: tmp_path / "absent")
    elif reason == "symlink":
        (root / "metatables").symlink_to(tmp_path, target_is_directory=True)
    elif reason == "parent":
        root.rename(tmp_path / "actual")
        root.symlink_to(tmp_path / "actual", target_is_directory=True)
    else:
        (tmp_path / "pyproject.toml").write_text('[project]\nname="ms-markets"')
    assert skills.main(["onboard", "--json", "--path", str(tmp_path)]) == 2
    assert json.loads(capsys.readouterr().out)["error"]
    assert sentinel.read_text() == "keep"
    assert not (root / "ms_markets").exists()


def test_refresh_removes_retired_files_and_preserves_neighbors(tmp_path):
    host = tmp_path / "host"
    keep = ["AGENTS.md", ".tau/skills/keep.md", ".agents/skills/ms_markets/keep.md"]
    for name in keep:
        file = host / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("untouched")
    root = host / skills.SOURCE
    retired = root / "retired" / "SKILL.md"
    retired.parent.mkdir(parents=True)
    retired.write_text("old")
    pin = root / "PINNED_FROM.txt"
    pin.write_text("pinned_version=0.1.1\n")

    assert command(tmp_path, "--path", "host", "--dry-run")["previous_version"] == "0.1.1"
    assert retired.is_file() and pin.read_text() == "pinned_version=0.1.1\n"
    report = command(tmp_path, "--path", "host")
    assert report["previous_version"] == "0.1.1"
    assert not retired.exists()
    assert Path(report["destination_root"]) == root.resolve()
    assert Path(report["sentinel_path"]) == pin.resolve()
    assert f"pinned_version={version(skills.DISTRIBUTION)}" in pin.read_text().splitlines()
    assert all((host / name).read_text() == "untouched" for name in keep)


def test_development_version_survives_sync(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(skills, "version", lambda name: "0.1.2.dev41")
    assert skills.main(["skills", "sync", "--path", str(tmp_path)]) == 0
    assert "0.1.2.dev41" in capsys.readouterr().out
    pin = tmp_path / skills.SOURCE / "PINNED_FROM.txt"
    assert "pinned_version=0.1.2.dev41" in pin.read_text().splitlines()


@pytest.mark.parametrize(
    "reason", ["checkout", "descendant", "symlink", "empty", "broken", "version"]
)
def test_failed_install_keeps_previous_tree(tmp_path, monkeypatch, capsys, reason):
    host = tmp_path / "host"
    host.mkdir()
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    if reason in ("checkout", "descendant"):
        (host / "pyproject.toml").write_text('[project]\nname="ms-markets-connectors"\n')
        (host / "src" / skills.NAMESPACE).mkdir(parents=True)
        if reason == "descendant":
            host = host / "src"
    if reason in ("empty", "broken"):
        if reason == "broken":
            (bundle / "incomplete").mkdir()
        monkeypatch.setattr(skills, "_bundle", lambda: bundle)
    if reason == "version":
        monkeypatch.setattr(skills, "version", Mock(side_effect=PackageNotFoundError("missing")))
    root = host / skills.SOURCE
    root.parent.mkdir(parents=True)
    if reason == "symlink":
        root.symlink_to(bundle, target_is_directory=True)
    else:
        root.mkdir()
    original = root / "keep.md"
    original.write_text("untouched")
    assert skills.main(["skills", "sync", "--path", str(host), "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["error"]
    assert original.read_text() == "untouched"


@pytest.fixture
def copied(tmp_path):
    command(tmp_path)
    return tmp_path / skills.SOURCE


def test_refresh_adds_production_skills_even_with_unchanged_version(copied, tmp_path):
    optional = {
        "ms-connectors-register-assets",
        "ms-connectors-markets-runtime",
        "ms-connectors-operate-provider",
    }
    for name in optional:
        (copied / name).rename(tmp_path / name)
    preview = command(tmp_path, "--dry-run")
    assert preview["previous_version"] == preview["pinned_version"]
    assert set(preview["skills"]) == set(EXPECTED)
    assert {p.name for p in copied.iterdir() if p.is_dir()} == set(EXPECTED) - optional
    command(tmp_path)
    assert {p.name for p in copied.iterdir() if p.is_dir()} == set(EXPECTED)
    for name, example in EXPECTED.items():
        assert (copied / name / "references" / example).is_file()


@pytest.mark.parametrize(("name", "example"), EXPECTED.items())
def test_copied_skills_are_self_contained(copied, name, example):
    folder = copied / name
    _, header, body = (folder / "SKILL.md").read_text().split("---", 2)
    metadata = yaml.safe_load(header)
    assert metadata["name"] == name and metadata["description"].strip()
    for link in re.findall(r"\]\(([^)]+)\)", body):
        target = (folder / link).resolve()
        assert target.is_relative_to(copied.resolve()) and target.is_file()
    subprocess.run(
        [sys.executable, "-IB", str(folder / "references" / example)],
        cwd=copied.parent,
        check=True,
        timeout=30,
    )


def test_copied_capture_and_api_interoperate(copied, tmp_path, monkeypatch):
    capture = runpy.run_path(str(copied / "ms-connectors-account-sync/references/capture.py"))
    api = runpy.run_path(str(copied / "ms-connectors-expose-provider/references/api.py"))
    uid, user = str(uuid4()), str(uuid4())
    owner = AccountOwner.main_sequence_user(user)
    row = dict(account_uid=uid, source="fixture", **owner.column_values())
    database = tmp_path / "operations.db"
    reader = Mock(side_effect=capture["Reader"])

    class Service:
        def require_access(self, account_uid, caller):
            if (account_uid, caller) != (uid, owner):
                raise not_found("Account not found.")

        def registration(self, account_uid, caller):
            self.require_access(account_uid, caller)
            return row

        def sync(self, account_uid, *, owner, registration):
            return capture["sync"](
                account_uid, owner, registration, capture["Store"](database), reader
            )

        def get(self, op_uid, caller):
            return capture["Store"](database).get(op_uid, caller)

        audit = Mock()

    monkeypatch.setenv("MAINSEQUENCE_ENDPOINT", "https://identity.invalid")
    person = Mock(status_code=200)
    person.json.return_value = {"uid": user}
    with (
        patch("requests.get", return_value=person),
        TestClient(
            api["create_app"](Service()), headers={"Authorization": "Bearer synthetic"}
        ) as http,
    ):
        client = ConnectorClient(api["LocalTransport"](http))
        op = client.sync_account(uid)
        assert op.status == "succeeded" and op.result.account_uid == uid
        assert client.operation(op.operation_uid) == op
        from ms_markets_connectors.testing.reader import assert_reader_readback

        def caller(identity):
            def get(path):
                person.json.return_value = {"uid": identity}
                return http.get(path)

            return Mock(get=get)

        with TestClient(api["create_app"](Service())) as anonymous:
            assert_reader_readback(caller(user), caller(str(uuid4())), anonymous, op)
        person.json.return_value = {"uid": str(uuid4())}
        with pytest.raises(ConnectorError) as denied:
            client.sync_account(uid)
        assert denied.value.status == 404
        with pytest.raises(ConnectorError) as hidden:
            client.operation(op.operation_uid)
        assert hidden.value.status == 404
        reader.assert_called_once_with("fixture")
