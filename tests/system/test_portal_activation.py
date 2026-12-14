"""MP-50 authorization and revision-fencing regression on a disposable PostgreSQL schema."""
from modules.bootstrap.infrastructure.postgres_migrations import migrate_postgres
from modules.bootstrap.infrastructure.portal_verifier import portal_verifier
from modules.bootstrap.infrastructure.managed_runtime import format_activation_status
import json
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID, uuid4

from tests.test_management_api import ADMIN, ORIGIN, _register, schema_dsn  # noqa: F401


def test_activation_reviewer_binding_resolves_packaged_files(tmp_path, monkeypatch):
    from modules.onboarding.infrastructure.portal_activation import PortalActivation

    portal = PortalActivation("", tmp_path, None, ("fixture",), verifier_factory=portal_verifier,
                              format_status=format_activation_status)
    agent = dict.fromkeys(("credential_id", "commit", "manifest", "build_cmd", "test_cmd", "timeout"))
    monkeypatch.setattr(portal.storage, "row", lambda db, project: (uuid4(), agent, {"model": "fixture"}, None, None))
    db = Mock()
    db.execute.return_value.fetchone.return_value = (False, 0)

    binding, = portal.status(db, uuid4(), ORIGIN)["reviewer_binding"]
    assert Path(binding["schema"]).is_file()
    assert Path(binding["instructions"]).is_file()


def test_automatic_activation_queues_verification_and_hides_credentials(schema_dsn, tmp_path):
    import psycopg
    from psycopg.types.json import Jsonb
    from starlette.testclient import TestClient

    from modules.access.infrastructure.credential_vault import Keyring, new_key_entry
    from modules.bootstrap.interface.management import build_management
    from modules.onboarding.application.automatic_activation import AutomaticActivation
    from modules.onboarding.infrastructure.automatic_activation import AutomaticActivationStorage
    from modules.onboarding.infrastructure.portal_activation import PortalActivation
    from modules.onboarding.infrastructure.setup_jobs import enqueue
    from tests.test_management_api import VIEWER

    migrate_postgres(schema_dsn)
    vault = Keyring.from_env(new_key_entry("test"))
    portal = PortalActivation(schema_dsn, tmp_path, None, ("fixture",), vault_keys=vault,
                              verifier_factory=portal_verifier, format_status=format_activation_status)
    approved_profiles = {}
    portal.automatic = AutomaticActivation(
        portal, vault, approved_profiles, storage=AutomaticActivationStorage(), enqueue_job=enqueue,
    )
    app = build_management(schema_dsn, ADMIN, ORIGIN, viewer_secret=VIEWER, vault_keys=vault, portal=portal)
    admin = TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}, client=("203.0.113.1", 50000))
    viewer = TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}, client=("203.0.113.2", 50000))
    assert admin.post("/api/admin/login", json={"secret": ADMIN}).status_code == 200
    assert viewer.post("/api/admin/login", json={"secret": VIEWER}).status_code == 200
    item = _register(admin, "automatic")
    project = UUID(item["id"])
    path = f"/api/admin/projects/{project}/activation"
    commit = "f" * 40
    approved_profiles[project] = {
        "workflow_id": item["workflow_id"], "commit": commit, "build_cmd": "", "test_cmd": "python -V",
        "manifest": f"# Task Manifest\nRevision: 1\nBaseline: {commit}\nScope: empty\n", "timeout": 30,
    }
    assert viewer.post(path, json={"action": "verify_and_activate"}).status_code == 403
    assert admin.post(path, json={"action": "verify_and_activate"}).status_code == 409
    with psycopg.connect(schema_dsn, autocommit=True) as db:
        db.execute("UPDATE project_setup_steps SET state='passed' WHERE project_id=%s AND step<=4", (project,))
        db.execute("""INSERT INTO setup_jobs(id,project_id,step,revision,state,evidence,finished_at)
                      VALUES (%s,%s,4,1,'passed',%s,now())""", (uuid4(), project, Jsonb({"tools": [], "services": []})))
        assert admin.post(f"/api/admin/projects/{project}/credentials",
                          json={"action": "issue", "role": "agent"}).status_code == 409
        action = {"action": "verify_and_activate"}
        first = admin.post(path, json=action)
        assert first.status_code == 200, first.text
        repeated = admin.post(path, json=action)
        assert repeated.json()["automatic"] == {"available": True, "state": "running", "error": None,
                                                "phase": "verification"}
        assert "agent_config" not in repeated.json() and "reviewer_binding" not in repeated.json()
        assert db.execute("SELECT count(*) FROM project_tokens WHERE project_id=%s", (project,)).fetchone()[0] == 2
        assert db.execute("SELECT state FROM setup_jobs WHERE project_id=%s AND step=6", (project,)).fetchall() == [("queued",)]


def test_activation_requires_current_project_credentials_and_stop_generation(schema_dsn, tmp_path):
    import psycopg
    from psycopg.types.json import Jsonb
    from starlette.testclient import TestClient

    from modules.bootstrap.interface.management import build_management
    from modules.onboarding.application.portal_activation import PortalActivationService
    from modules.onboarding.infrastructure.portal_activation import PortalStorage
    from modules.onboarding.domain.activation import digest
    from modules.project.infrastructure.project_registry import ProjectRegistry
    from modules.project.application.project_routing import ProjectWorkflow

    registry = ProjectRegistry(schema_dsn)
    migrate_postgres(schema_dsn)
    portal = PortalActivationService(PortalStorage(schema_dsn), tmp_path, None, ("fixture",),
                                     verifier_factory=portal_verifier, format_status=format_activation_status)
    client = TestClient(build_management(schema_dsn, ADMIN, ORIGIN, portal=portal), base_url=ORIGIN,
                        headers={"Origin": ORIGIN})
    assert client.post("/api/admin/login", json={"secret": ADMIN}).status_code == 200
    item = _register(client, "activation")
    other = _register(client, "foreign")
    project, workflow = UUID(item["id"]), UUID(item["workflow_id"])
    path = f"/api/admin/projects/{project}/activation"

    def credential(project_id, role):
        answer = client.post(f"/api/admin/projects/{project_id}/credentials", json={"action": "issue", "role": role})
        assert answer.status_code == 200
        return answer.json()

    agent, reviewer = credential(project, "agent"), credential(project, "reviewer")
    outsider = credential(other["id"], "agent")
    commit = "f" * 40
    spec = {
        "action": "agent", "workflow_id": str(workflow), "credential_id": agent["id"],
        "commit": commit, "manifest": f"# Task Manifest\nRevision: 1\nBaseline: {commit}\nScope: empty\n",
        "test_cmd": "python -V", "timeout": 30,
    }
    assert client.post(path, json=spec).status_code == 409

    with psycopg.connect(schema_dsn, autocommit=True) as db:
        db.execute("UPDATE project_setup_steps SET state='passed' WHERE project_id=%s AND step<=4", (project,))
        db.execute("""INSERT INTO setup_jobs(id,project_id,step,revision,state,evidence,finished_at)
                      VALUES (%s,%s,4,1,'passed',%s,now())""",
                   (uuid4(), project, Jsonb({"tools": [], "services": []})))
        assert client.post(path, json={**spec, "credential_id": outsider["id"]}).status_code == 409
        assert client.post(path, json={**spec, "timeout": 300}).status_code == 409
        operator_portal = PortalActivationService(
            PortalStorage(schema_dsn), tmp_path, None, ("fixture",),
            verifier_timeout_caps={project: 300}, verifier_loopback_projects={project},
            verifier_factory=portal_verifier, format_status=format_activation_status,
        )
        assert operator_portal.verifier_timeout_caps.get(UUID(other["id"]), 120) == 120
        with db.transaction():
            operator_portal.save_agent(db, project, {**spec, "timeout": 300})
        assert portal.storage.row(db, project)[1]["timeout"] == 300
        assert portal.storage.row(db, project)[1]["private_loopback"] is True
        assert client.post(path, json=spec).status_code == 409
        configured = client.post(path, json={**spec, "replace": True, "private_loopback": True})
        assert configured.status_code == 200
        assert "private_loopback" not in portal.storage.row(db, project)[1]
        assert agent["token"] not in configured.text
        assert "/mcp" in configured.json()["agent_config"]
        assert "/v2/mcp" not in configured.json()["agent_config"]
        reviewer_input = {"action": "reviewer", "credential_id": reviewer["id"], "model": "fixture", "budget": 4}
        assert client.post(path, json=reviewer_input).status_code == 409
        db.execute("UPDATE project_setup_steps SET state='passed' WHERE project_id=%s AND step=6", (project,))
        approved = portal.storage.row(db, project)[1]
        db.execute("""
            INSERT INTO setup_jobs(id,project_id,step,revision,state,evidence,finished_at)
            SELECT %s,%s,6,revision,'passed',%s,now()
            FROM project_setup_steps WHERE project_id=%s AND step=6
        """, (uuid4(), project, Jsonb({"agent_digest": digest(approved), "commit": commit,
                  "manifest_revision": 1, "manifest_digest": "b" * 64, "profile_digest": "c" * 64}), project))
        assert client.post(path, json=reviewer_input).status_code == 200
        assert client.post(path, json={"action": "activate"}).status_code == 409
        context = ProjectWorkflow(registry.get_workflow(project, workflow), workflow)
        principal = registry.authenticate(agent["token"].encode())
        review_principal = registry.authenticate(reviewer["token"].encode())
        proof = portal.prove(context, principal)
        assert portal.prove(context, principal) == proof
        pending, = portal.pending(context, review_principal)
        assert pending["context"]["commit_sha"] == commit
        assert portal.submit(context, review_principal, proof["decision_id"], "s1",
                             pending["context_digest"], "continue")
        stop = f"/api/admin/projects/{project}/workflows/{workflow}/stop"
        assert client.post(stop, json={"active": True}).status_code == 200
        assert client.post(stop, json={"active": False}).status_code == 200
        assert client.post(path, json={"action": "activate"}).status_code == 409
        fresh = portal.prove(context, principal)
        assert fresh["decision_id"] != proof["decision_id"]
        pending, = portal.pending(context, review_principal)
        assert portal.submit(context, review_principal, fresh["decision_id"], "s2",
                             pending["context_digest"], "technical_review")
        activated = client.post(path, json={"action": "activate"})
        assert activated.status_code == 200 and activated.json()["activated"]
        unchanged_proof = portal.storage.row(db, project)[3]
        policy = client.post(path, json={**reviewer_input, "budget": None})
        assert policy.status_code == 200 and policy.json()["reviewer"]["budget"] is None
        assert policy.json()["activated"] and portal.storage.row(db, project)[3] == unchanged_proof
        timeout = client.post(path, json={**reviewer_input, "budget": None, "review_timeout": 120})
        assert timeout.status_code == 200 and timeout.json()["reviewer"]["review_timeout"] == 120
        assert timeout.json()["activated"] and portal.storage.row(db, project)[3] == unchanged_proof
        assert client.post(path, json={**reviewer_input, "review_timeout": 301}).status_code == 409
        assert client.post(path, json=reviewer_input).json()["reviewer"]["review_timeout"] == 120
        replacement = credential(project, "reviewer")
        assert client.post(path, json={**reviewer_input, "credential_id": replacement["id"], "budget": None}).status_code == 409
        assert client.post(f"/api/admin/projects/{project}/invalidate", json={"step": 5}).status_code == 409
        states = client.get(f"/api/admin/projects/{project}/setup").json()
        assert all(step["state"] == "passed" for step in states)
        assert reviewer["token"] not in json.dumps(activated.json())
