"""MP-50 authorization and revision-fencing regression on a disposable PostgreSQL schema."""
import json
from uuid import UUID, uuid4

from tests.test_management_api import ADMIN, ORIGIN, _register, schema_dsn  # noqa: F401


def test_activation_requires_current_project_credentials_and_stop_generation(schema_dsn, tmp_path):
    import psycopg
    from psycopg.types.json import Jsonb
    from starlette.testclient import TestClient

    from management import build_management
    from portal_activation import PortalActivation, digest
    from project_registry import ProjectRegistry
    from project_routing import ProjectWorkflow

    registry = ProjectRegistry(schema_dsn)
    registry.migrate()
    portal = PortalActivation(schema_dsn, tmp_path, None, ("fixture",))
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
        assert client.post(path, json=spec).status_code == 200
        assert client.post(path, json=spec).status_code == 409
        configured = client.post(path, json={**spec, "replace": True})
        assert configured.status_code == 200
        assert agent["token"] not in configured.text
        assert "/v2/mcp" in configured.json()["agent_config"]
        reviewer_input = {"action": "reviewer", "credential_id": reviewer["id"], "model": "fixture", "budget": 4}
        assert client.post(path, json=reviewer_input).status_code == 409
        db.execute("UPDATE project_setup_steps SET state='passed' WHERE project_id=%s AND step=6", (project,))
        approved = portal.row(db, project)[1]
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
        assert client.post(f"/api/admin/projects/{project}/invalidate", json={"step": 5}).status_code == 409
        states = client.get(f"/api/admin/projects/{project}/setup").json()
        assert all(step["state"] == "passed" for step in states)
        assert reviewer["token"] not in json.dumps(activated.json())
