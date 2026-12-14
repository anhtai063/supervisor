from uuid import uuid4

import psycopg
import pytest

from modules.access.domain.identity import credential_digest
from modules.bootstrap.infrastructure.postgres_migrations import migrate_postgres
from modules.project.domain.registration import ProjectRegistration
from modules.project.infrastructure.project_registry import ProjectRegistry
from modules.verification.infrastructure.preflight_queue import PreflightQueue
from tests.test_management_api import schema_dsn  # noqa: F401


def test_review_submission_preserves_replay_binding_and_terminal_result(schema_dsn, monkeypatch):
    migrate_postgres(schema_dsn)
    registry = ProjectRegistry(schema_dsn)
    project, workflow = uuid4(), uuid4()
    registry.register(ProjectRegistration(
        project, "submission", "Submission", "", "https://github.com/example/supervisor.git", "main",
    ), workflow)
    agent = credential_digest(registry.issue_agent_token(project))
    other_agent = credential_digest(registry.issue_agent_token(project))
    queue = PreflightQueue(schema_dsn)
    # Keep the fixture's private search_path when opening queue connections.
    monkeypatch.setattr(queue, "connect", lambda: psycopg.connect(schema_dsn))
    key = project, workflow, "submission-1"
    plain_key = project, workflow, "preflight-1"
    branch, commit, profile = "feature/TASK-1", "a" * 40, "profile"
    binding = {"task_id": "TASK-1", "task_revision": 1, "manifest_revision": 2,
               "manifest_digest": "digest", "criteria": "Verify change", "target": "review", "target_revision": 3}

    queue.register(key, agent, branch, commit, profile, review_request=binding)
    queue.register(key, agent, branch, commit, profile, review_request=binding)
    assert queue.submission_status(key) == {
        "request_id": key[2], "status": "queued", "preflight": None, "review": None,
    }
    with pytest.raises(ValueError, match="another review submission"):
        queue.register(key, other_agent, branch, commit, profile, review_request=binding)
    with pytest.raises(ValueError, match="another review submission"):
        queue.register(key, agent, branch, commit, profile, review_request={**binding, "target_revision": 4})

    queue.register(plain_key, agent, branch, commit, profile)
    assert queue.submission_status(plain_key)["status"] == "unknown_request"
    with pytest.raises(ValueError, match="another review submission"):
        queue.register(plain_key, agent, branch, commit, profile, review_request=binding)
    claim = queue.claim()
    assert claim.key == key
    preflight = {"status": "pass", "resolved_commit": commit}
    assert queue.finish(claim, preflight)
    assert queue.submission_status(key)["status"] == "publishing"
    assert queue.pending_submission() == (*key, binding, preflight)

    result = {"status": "ready", "context": {"pull_number": 1}}
    queue.finish_submission(key, result)
    queue.finish_submission(key, {"status": "blocked"})
    assert queue.pending_submission() is None
    assert queue.submission_status(key) == {
        "request_id": key[2], "status": "finished", "preflight": preflight, "review": result,
    }
