"""Environment profile gating and trusted installation against real PostgreSQL when configured."""
from tests.bootstrap.portal import portal_verifier
from hashlib import sha256
import json
import os
import shutil

import pytest

from modules.onboarding.testing import environment
from modules.onboarding.testing import queue as setup_jobs
from tests.support.management import VIEWER, login as _login, register as _register
from tests.support.setup_jobs import HOSTS, setup as _setup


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
