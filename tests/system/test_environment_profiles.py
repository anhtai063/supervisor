"""Environment profile gating and trusted installation against real PostgreSQL when configured."""
from modules.bootstrap.infrastructure.portal_verifier import portal_verifier
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from modules.onboarding.infrastructure import environment_catalog as environment
from modules.onboarding.infrastructure import setup_jobs
from tests.test_management_api import VIEWER, _login, _register, schema_dsn  # noqa: F401
from tests.test_setup_jobs import HOSTS, _setup


def test_compatibility_uses_observed_release_lines():
    for output, expected in (
        (b"v22.14.0\n", "22.14.0"), (b"git version 2.49.1.windows.1", "2.49.1"),
        (b"psql (PostgreSQL) 16.4", "16.4"), (b"Python 3.12.0rc1", None),
    ):
        assert environment.observed_version("test", lambda argv: output) == expected
    assert environment.compatible("22.14.5", "22.14.1")
    assert not environment.compatible("22.15.0", "22.14.1")
    assert not environment.compatible("22.14.0", "22.14.1")


def test_inventory_probes_from_the_source_root(monkeypatch):
    source = Path(__file__).resolve().parents[1] / "src"
    calls = []

    def probe(argv, *, cwd, **kwargs):
        calls.append((argv, cwd))
        return subprocess.CompletedProcess(argv, 0, stdout=b"git version 2.49.1")

    monkeypatch.setattr(environment.subprocess, "run", probe)

    environment.inventory(environment.Catalog({}, {}), source=os.environ, probe_root=source,
                          which=lambda name: name if name == "git" else None)

    assert source.is_dir()
    assert calls == [(["git", "--version"], source)]


def test_catalog_rejects_unpinned_artifacts_and_unapproved_profile_input(tmp_path):
    catalog_file = tmp_path / "catalog.json"
    catalog_file.write_text(json.dumps({
        "version": 1, "tools": [{"name": "node", "version": "22.14.1", "artifact": "https://fixture.invalid/node"}],
    }), encoding="utf-8")
    with pytest.raises(ValueError):
        environment.Catalog.load(catalog_file)
    catalog = environment.Catalog({}, {})
    for spec in (
        {"tools": {"node": "22.14.1"}, "services": []},
        {"tools": {}, "services": ["unapproved"]},
        {"tools": {}, "services": [], "command": "arbitrary"},
    ):
        with pytest.raises(environment.EnvironmentError, match="invalid_profile"):
            catalog.validate(spec)


def test_checksum_rejects_binary_before_execution(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    artifact = tmp_path / "artifact"
    artifact.write_bytes(b"bad artifact")
    release = environment.Release("node", "22.14.5", artifact, "a" * 64)
    installer = environment.EnvironmentInstaller(
        environment.Catalog({("node", release.version): release}, {}), cache, which=lambda name: None,
    )

    def unexpected(argv):
        pytest.fail(f"unexpected executable probe: {argv}")

    with pytest.raises(environment.EnvironmentError, match="artifact_checksum_mismatch"):
        installer.apply({"tools": {"node": release.version}, "services": []}, unexpected, lambda: None, 2)
    assert not list(cache.rglob("node")) or not (cache / "node" / release.version / "node").exists()
    assert not list(cache.rglob(".install-*"))


@pytest.mark.skipif(os.name == "nt", reason="Portable executable fixture uses a POSIX interpreter")
def test_profiles_install_reuse_and_invalidate_through_setup_api(schema_dsn, tmp_path, monkeypatch):
    from psycopg.conninfo import conninfo_to_dict

    artifact = tmp_path / "node"
    artifact.write_text("#!/bin/sh\nprintf 'v22.14.5\\n'\n", encoding="utf-8")
    host_tool = tmp_path / "git"
    host_tool.write_text("#!/bin/sh\nprintf 'git version 2.39.9\\n'\n", encoding="utf-8")
    host_tool.chmod(0o700)
    monkeypatch.setattr(shutil, "which", lambda name: str(host_tool) if name == "git" else None)
    settings = conninfo_to_dict(schema_dsn)
    if settings["host"].startswith("/"):
        pytest.skip("This test needs a TCP PostgreSQL endpoint")
    catalog_path = tmp_path / "catalog.json"
    catalog_path.write_text(json.dumps({
        "version": 1,
        "tools": [
            {"name": "node", "version": "22.14.5", "artifact": str(artifact),
             "sha256": sha256(artifact.read_bytes()).hexdigest()},
            {"name": "node", "version": "22.14.1"},
            {"name": "git", "version": "2.39.3"},
        ],
        "services": [{"id": "db", "kind": "postgresql", "host": settings["host"],
                      "port": int(settings.get("port", 5432))}],
    }), encoding="utf-8")
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setenv("SUPERVISOR_ENVIRONMENT_CATALOG", str(catalog_path))
    monkeypatch.setenv("SUPERVISOR_TOOL_CACHE", str(cache))

    admin, first, db = _setup(schema_dsn)
    with db:
        second = _register(admin, "beta")["id"]
        first_path, second_path = (f"/api/admin/projects/{project}" for project in (first, second))
        profile = {"tools": {"node": "22.14.5", "git": "2.39.3"}, "services": ["db"]}
        assert admin.post(first_path + "/environment-profile", json=profile).status_code == 409
        assert admin.post(first_path + "/jobs", json={"step": 4}).status_code == 409
        for project in (first, second):
            db.execute("UPDATE project_setup_steps SET state='passed' WHERE project_id=%s AND step<=3", (project,))
            db.execute("UPDATE project_setup_steps SET state='pending' WHERE project_id=%s AND step=4", (project,))
        viewer = _login(schema_dsn, VIEWER, "203.0.113.2")
        assert viewer.post(first_path + "/environment-profile", json=profile).status_code == 403
        assert admin.post(first_path + "/environment-profile", json=profile).status_code == 200
        assert admin.get(first_path + "/environment-profile").json() == profile
        assert admin.get(second_path + "/environment-profile").json() is None
        releases = admin.get("/api/admin/environment-catalog").json()
        assert "sha256" not in json.dumps(releases) and str(artifact) not in json.dumps(releases)
        git = next(tool for tool in releases["inventory"] if tool["name"] == "git")
        assert git["version"] == "2.39.9" and git["compatible"] == ["2.39.3"]

        installer = environment.EnvironmentInstaller(environment.Catalog.load(catalog_path), cache, which=shutil.which)
        assert admin.post(first_path + "/jobs", json={"step": 4}).status_code == 202
        assert admin.post(first_path + "/jobs", json={"step": 4}).status_code == 409
        assert setup_jobs.process_next(db, tmp_path, HOSTS, installer=installer, verifier_factory=portal_verifier, process_env=os.environ)[1] == "passed"
        evidence = admin.get(first_path + "/jobs").json()[0]["evidence"]
        assert {tool["name"]: tool["source"] for tool in evidence["tools"]} == {"git": "host", "node": "installed"}
        assert evidence["services"] == [{"id": "db", "kind": "postgresql", "protocol_verified": True}]
        artifact.unlink()  # A compatible cache entry must suffice even when the staging artifact is gone.

        assert admin.post(second_path + "/environment-profile", json={
            "tools": {"node": "22.14.1"}, "services": [],
        }).status_code == 200
        assert admin.post(second_path + "/jobs", json={"step": 4}).status_code == 202
        assert setup_jobs.process_next(db, tmp_path, HOSTS, installer=installer, verifier_factory=portal_verifier, process_env=os.environ)[1] == "passed"
        assert admin.get(second_path + "/jobs").json()[0]["evidence"]["tools"] == [
            {"name": "node", "requested": "22.14.1", "version": "22.14.5", "source": "cache"},
        ]
        assert admin.get(first_path + "/environment-profile").json() == profile
        steps = admin.get(first_path + "/setup").json()
        assert [step["state"] for step in steps[3:5]] == ["passed", "pending"]
        assert admin.post(first_path + "/environment-profile", json=profile).status_code == 200
        assert admin.get(first_path + "/setup").json() == steps
        assert admin.post(first_path + "/environment-profile", json={"tools": {}, "services": []}).status_code == 200
        invalidated = admin.get(first_path + "/setup").json()
        assert invalidated[3]["revision"] == steps[3]["revision"] + 1
        assert [step["state"] for step in invalidated[3:5]] == ["pending", "locked"]
