"""Run setup jobs through the real worker against a disposable HTTPS Git server and PostgreSQL."""
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.parse import urlsplit
from uuid import uuid4

import pytest

from tests.gitrepo import git
from tests.test_management_api import schema_dsn  # noqa: F401
from tests.test_management_git_credentials_api import client as vault_client


@contextmanager
def worker(dsn, workspace, host, log_path, key_entry):
    source = Path(__file__).resolve().parents[1] / "src"
    env = {
        **os.environ,
        "SUPERVISOR_POSTGRES_DSN": dsn,
        "SUPERVISOR_SETUP_ROOT": str(workspace),
        "SUPERVISOR_SETUP_GIT_HOSTS": host,
        "SUPERVISOR_SETUP_POLL_SEC": "0.5",
        "SUPERVISOR_SETUP_JOB_TIMEOUT_SEC": "10",
        "SUPERVISOR_VAULT_KEYS": key_entry,
    }
    with log_path.open("ab") as log, subprocess.Popen(
        [sys.executable, str(source / "backend" / "setup_worker.py")], cwd=source, env=env,
        stdout=subprocess.DEVNULL, stderr=log,
    ) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                assert process.wait(timeout=15) == 0, log_path.read_text()
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise


def wait_for_job(client, path, ident, process):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        assert process.poll() is None
        response = client.get(path)
        assert response.status_code == 200
        job = next(job for job in response.json() if job["id"] == ident)
        if job["state"] in ("passed", "failed"):
            return job
        time.sleep(0.05)
    pytest.fail(f"setup job {ident} did not finish")


@pytest.mark.skipif(os.name == "nt", reason="Real worker shutdown uses POSIX signals")
def test_https_wizard_persists_retries_refreshes_and_redacts(schema_dsn, tmp_path):
    public_root = os.getenv("TEST_SETUP_HTTPS_ROOT")
    https_origin = os.getenv("TEST_SETUP_HTTPS_ORIGIN")
    token = os.getenv("TEST_SETUP_HTTPS_TOKEN")
    if not public_root or not https_origin or not token:
        pytest.skip("A disposable private HTTPS Git fixture is required")
    from modules.access.infrastructure.credential_vault import Keyring, new_key_entry
    from modules.project.infrastructure.project_registry import ProjectRegistry

    ProjectRegistry(schema_dsn).migrate()
    key_entry = new_key_entry("test")
    keys = Keyring.from_env(key_entry)
    admin = vault_client(schema_dsn, keys)
    remote_name = f"wizard-{uuid4().hex}.git"
    remote = https_origin.rstrip("/") + "/" + remote_name
    response = admin.post("/api/admin/projects", json={
        "key": "wizard", "name": "Wizard", "git_remote": remote, "git_branch": "main",
    })
    assert response.status_code == 201
    project = "/api/admin/projects/" + response.json()["id"]
    jobs = project + "/jobs"
    setup = project + "/setup"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log = tmp_path / "worker.log"
    host = urlsplit(remote).hostname

    def states():
        return [step["state"] for step in admin.get(setup).json()]

    def enqueue(step):
        response = admin.post(jobs, json={"step": step})
        assert response.status_code == 202, response.text
        return response.json()["id"]

    bare = Path(public_root) / remote_name
    git(public_root, "init", "-q", "--bare", "-b", "main", str(bare))
    developer = tmp_path / "developer"
    developer.mkdir()
    git(developer, "init", "-q", "-b", "main")

    def publish(filename, contents):
        (developer / filename).write_text(contents, encoding="utf-8")
        git(developer, "add", "--", filename)
        git(developer, "commit", "-qm", filename)
        git(developer, "push", "-q", str(bare), "main")
        git(bare, "update-server-info")
        return git(developer, "rev-parse", "HEAD")

    first_commit = publish("requirements.txt", "# synthetic QA dependency list\n")
    assert states()[:4] == ["passed", "pending", "locked", "locked"]
    assert admin.post(jobs, json={"step": 3}).status_code == 409
    failed_id = enqueue(2)
    assert admin.post(jobs, json={"step": 2}).status_code == 409
    with worker(schema_dsn, workspace, host, log, key_entry) as process:
        failed = wait_for_job(admin, jobs, failed_id, process)
    assert (failed["state"], failed["evidence"]) == ("failed", {"error": "execution_failed"})
    assert failed["created_at"] and failed["finished_at"] and failed["revision"] == 1
    assert states()[:4] == ["passed", "failed", "locked", "locked"]
    assert list(workspace.iterdir()) == []

    assert admin.post(project + "/git-credentials", json={
        "action": "store", "username": "fixture", "token": token,
    }).status_code == 201
    retry_id = enqueue(2)
    assert next(job for job in admin.get(jobs).json() if job["id"] == retry_id)["state"] == "queued"
    admin = vault_client(schema_dsn, keys)  # another portal session can pick up the same state
    with worker(schema_dsn, workspace, host, log, key_entry) as process:
        cloned = wait_for_job(admin, jobs, retry_id, process)
        assert cloned["evidence"] == {"commit": first_commit}
        other = admin.post("/api/admin/projects", json={
            "key": "other", "name": "Other", "git_remote": remote, "git_branch": "main",
        }).json()["id"]
        other_jobs = f"/api/admin/projects/{other}/jobs"
        unauthorized = admin.post(other_jobs, json={"step": 2})
        assert unauthorized.status_code == 202
        rejected = wait_for_job(admin, other_jobs, unauthorized.json()["id"], process)
        assert rejected["evidence"] == {"error": "execution_failed"}
        discovery_id = enqueue(3)
        discovery = wait_for_job(admin, jobs, discovery_id, process)
        assert discovery["evidence"] == {
            "python": True, "node": False, "dotnet": False, "agents": False, "commands_verified": False,
        }
        assert states()[:5] == ["passed", "passed", "passed", "pending", "locked"]
        assert admin.post(jobs, json={"step": 4}).status_code == 409

        second_commit = publish("package.json", "{}\n")
        assert admin.post(project + "/invalidate", json={"step": 2}).status_code == 200
        assert states()[:4] == ["passed", "pending", "locked", "locked"]
        refreshed_id = enqueue(2)
        refreshed = wait_for_job(admin, jobs, refreshed_id, process)
        assert refreshed["revision"] == 2 and refreshed["evidence"] == {"commit": second_commit}
        rediscovered_id = enqueue(3)
        rediscovered = wait_for_job(admin, jobs, rediscovered_id, process)
        assert rediscovered["revision"] == 2 and rediscovered["evidence"]["node"] is True

    history = admin.get(jobs).json()
    assert len(history) == 5
    assert len({job["id"] for job in history}) == 5
    output = log.read_text(encoding="utf-8")
    assert all(job["id"] in output for job in history)
    assert remote not in output and schema_dsn not in output and token not in output
    assert token not in admin.get(jobs).text
