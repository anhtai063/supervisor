"""Project release policies, authorization and stale approval protection."""
from uuid import UUID, uuid4

import pytest

from modules.project.api.management import validate_release_branches
from tests.support.management import ADMIN, VIEWER, login as _login, register as _register
from tests.support.migrations import migrate_postgres


MANUAL = {"review_branch": "review", "main_branch": "main"}
INTEGRATION = {**MANUAL, "mode": "integration", "auto_merge": True}
DIRECT = {**INTEGRATION, "mode": "direct", "review_branch": "main"}


@pytest.mark.parametrize("configuration", [MANUAL, DIRECT, INTEGRATION, {**DIRECT, "auto_merge": False}])
def test_approved_branch_modes(configuration):
    assert validate_release_branches(configuration) == (configuration["review_branch"], "main")


@pytest.mark.parametrize("changes", [
    {"mode": "direct"},
    {"mode": "integration", "review_branch": "main"},
    {"auto_merge": True},
    {"mode": "unrestricted"},
    {"mode": "integration", "auto_merge": "true"},
    {"mode": "integration", "auto_merge": 1},
    {"mode": "integration", "auto_merge": None},
    {"release_policy_revision": 3},
    {"mode": "direct", "main_branch": "../review", "review_branch": "../review"},
])
def test_invalid_policy_is_rejected(changes):
    with pytest.raises(ValueError):
        validate_release_branches({**MANUAL, **changes})


def test_release_policy_round_trip_fences_main_mode_opt_in_and_review(schema_dsn):
    import psycopg
    from modules.project.api.registration import ReleasePolicy
    from modules.project.testing.registry import ProjectRegistry

    migrate_postgres(schema_dsn)
    registry = ProjectRegistry(schema_dsn)
    admin = _login(schema_dsn, ADMIN)
    viewer = _login(schema_dsn, VIEWER, "203.0.113.2")
    registration = _register(admin, "direct")
    project = UUID(registration["id"])
    path = f"/api/admin/projects/{project}/release-branches"
    assert registry.get_release_policy(project) is None
    assert viewer.post(path, json=DIRECT).status_code == 403
    assert admin.post(path, json=DIRECT, headers={"Origin": "https://other.test"}).status_code == 403
    transitions = [
        MANUAL, {**MANUAL, "main_branch": "trunk"}, MANUAL,
        {**INTEGRATION, "auto_merge": False}, INTEGRATION,
        {**INTEGRATION, "review_branch": "staging"}, INTEGRATION, DIRECT, MANUAL,
    ]
    for revision, payload in enumerate(transitions, 1):
        assert admin.post(path, json=payload).json() == payload
        assert admin.post(path, json=payload).json() == payload
        assert viewer.get(path).json() == payload
        assert registry.get_release_policy(project) == ReleasePolicy(
            payload["review_branch"], payload["main_branch"], payload.get("mode", "manual"),
            payload.get("auto_merge", False), revision,
        )
    audit = [row for row in admin.get("/api/admin/audit").json() if row["action"] == "release_branches"]
    assert len(audit) == len(transitions)
    with pytest.raises(psycopg.errors.CheckViolation), psycopg.connect(schema_dsn) as db:
        db.execute("UPDATE project_release_branches SET auto_merge=true WHERE project_id=%s", (project,))


def test_workflow_stopped_fails_closed_for_missing_or_outside_workflow(schema_dsn):
    from modules.project.testing.registry import ProjectRegistry

    migrate_postgres(schema_dsn)
    admin = _login(schema_dsn, ADMIN)
    registration = _register(admin, "workflow")
    project, workflow = UUID(registration["id"]), UUID(registration["workflow_id"])
    registry = ProjectRegistry(schema_dsn)
    assert not registry.workflow_stopped(project, workflow)
    assert registry.workflow_stopped(uuid4(), workflow)
    assert registry.workflow_stopped(project, uuid4())
    path = f"/api/admin/projects/{project}/workflows/{workflow}/stop"
    assert admin.post(path, json={"active": True}).status_code == 200
    assert registry.workflow_stopped(project, workflow)


def test_final_merge_authority_fences_policy_stop_scope_and_token(schema_dsn):
    import psycopg
    from modules.access.api.identity import credential_digest
    from modules.project.testing.registry import ProjectRegistry
    from modules.project.testing.locks import lock_merge_authority

    migrate_postgres(schema_dsn)
    registry = ProjectRegistry(schema_dsn)
    admin = _login(schema_dsn, ADMIN)
    registration = _register(admin, "merge")
    project, workflow = UUID(registration["id"]), UUID(registration["workflow_id"])
    token = registry.issue_agent_token(project)
    digest = credential_digest(token)
    reviewer = credential_digest(registry.issue_reviewer_token(project))
    path = f"/api/admin/projects/{project}/release-branches"
    stop = f"/api/admin/projects/{project}/workflows/{workflow}/stop"
    assert admin.post(path, json=MANUAL).status_code == 200
    with psycopg.connect(schema_dsn) as db:
        assert not lock_merge_authority(db, project, workflow, digest, 0, 1)
    assert admin.post(path, json=DIRECT).status_code == 200
    with psycopg.connect(schema_dsn) as db, psycopg.connect(schema_dsn, autocommit=True) as other:
        assert not lock_merge_authority(db, project, workflow, digest, 0, 1)
        assert not lock_merge_authority(db, project, workflow, reviewer, 0, 2)
        assert not lock_merge_authority(db, uuid4(), workflow, digest, 0, 2)
        assert lock_merge_authority(db, project, workflow, digest, 0, 2)
        for query in (
            "SELECT 1 FROM project_workflows WHERE project_id=%s FOR UPDATE NOWAIT",
            "SELECT 1 FROM project_tokens WHERE project_id=%s FOR UPDATE NOWAIT",
            "SELECT 1 FROM project_release_branches WHERE project_id=%s FOR UPDATE NOWAIT",
        ):
            with pytest.raises(psycopg.errors.LockNotAvailable):
                other.execute(query, (project,))
    assert admin.post(stop, json={"active": True}).status_code == 200
    with psycopg.connect(schema_dsn) as db:
        assert not lock_merge_authority(db, project, workflow, digest, 1, 2)
    assert admin.post(stop, json={"active": False}).status_code == 200
    with psycopg.connect(schema_dsn) as db:
        assert not lock_merge_authority(db, project, workflow, digest, 0, 2)
        assert lock_merge_authority(db, project, workflow, digest, 1, 2)
        second = uuid4()
        db.execute("INSERT INTO project_workflows(project_id,id) VALUES (%s,%s)", (project, second))
        db.execute("UPDATE project_tokens SET connector_name='test', connector_workflow_id=%s, credential_id=%s "
                   "WHERE digest=%s", (second, uuid4(), digest))
        assert not lock_merge_authority(db, project, workflow, digest, 1, 2)
        assert lock_merge_authority(db, project, second, digest, 0, 2)
    assert registry.revoke_agent_token(project, token)
    with psycopg.connect(schema_dsn) as db:
        assert not lock_merge_authority(db, project, second, digest, 0, 2)
