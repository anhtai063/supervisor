"""Durable portal onboarding and a separately fenced, advisory activation probe."""
from __future__ import annotations

import os
from pathlib import Path

from modules.project.infrastructure import onboarding_queries
from modules.onboarding.application.portal_activation import PortalActivationService
from modules.onboarding.domain.activation import ActivationError, digest as digest, uuid_value
from modules.onboarding.domain.tool_versions import TOOLS, version_tuple
from modules.project.infrastructure.project_budget import ProjectBudget
from modules.onboarding.infrastructure.setup_state import cancel_queued, invalidate


def scoped_repo(root, project):
    root = Path(root).resolve(strict=True)
    path = root / str(project)
    if path.is_symlink() or not path.is_dir() or path.resolve().parent != root:
        raise ActivationError("project clone is unavailable")
    return path


def portal_tool_paths(cache, agent):
    paths = []
    for tool in agent["environment"]["tools"]:
        if tool["source"] == "host":
            continue
        name, version = tool["name"], tool["version"]
        version_tuple(version)
        if name not in TOOLS or not cache:
            raise ActivationError("environment tool is unavailable")
        cache_root = Path(cache).resolve(strict=True)
        directory = cache_root / name / version
        executable = directory / (name + (".exe" if os.name == "nt" else ""))
        if (directory.resolve(strict=True) != directory or executable.is_symlink()
                or not executable.is_file()):
            raise ActivationError("environment tool is unavailable")
        paths.append(str(directory))
    return paths


def completed_job(db, project, step):
    result = db.execute("""
        SELECT j.id,j.evidence FROM project_setup_steps s JOIN setup_jobs j
          ON (j.project_id,j.step,j.revision)=(s.project_id,s.step,s.revision)
        WHERE s.project_id=%s AND s.step=%s AND s.state='passed' AND j.state='passed'
        ORDER BY j.finished_at DESC LIMIT 1
    """, (project, step)).fetchone()
    if not result:
        raise ActivationError("step evidence is unavailable")
    return result


class PortalStorage:
    completed_job = staticmethod(completed_job)
    invalidate = staticmethod(invalidate)
    cancel_queued = staticmethod(cancel_queued)
    workflow_stop_state = staticmethod(onboarding_queries.workflow_stop_state)
    reserve_budget = staticmethod(ProjectBudget.reserve_in_transaction)

    def __init__(self, dsn):
        self.dsn = dsn

    @staticmethod
    def setup_root(root):
        path = Path(root).resolve(strict=True)
        if not path.is_dir():
            raise ValueError("invalid portal setup root")
        return path

    def connect(self):
        import psycopg

        return psycopg.connect(self.dsn)

    def fetch_environment(self, vault_keys, project):
        if vault_keys is None:
            return {}
        from modules.access.infrastructure.credential_vault import resolve, git_env
        with self.connect() as db:
            auth = resolve(db, vault_keys, project.id, project.git_remote)
            return git_env(auth) if auth else {}

    @staticmethod
    def lock_steps(db, project):
        return [state for state, in db.execute("""
            SELECT state FROM project_setup_steps WHERE project_id=%s ORDER BY step FOR UPDATE
        """, (project,)).fetchall()]

    @staticmethod
    def row(db, project):
        return db.execute("""
            SELECT workflow_id,agent,reviewer,proof,activated_at FROM portal_workflow_activation
            WHERE project_id=%s
        """, (project,)).fetchone()

    @staticmethod
    def check_credential(db, project, credential, role, principal=None):
        row = onboarding_queries.lock_credential_digest(db, project, uuid_value(credential), role)
        if not row or (principal is not None and bytes(row[0]) != principal.token_digest):
            raise ActivationError("configured credential is unavailable")

    @staticmethod
    def workflow(db, project, workflow_id):
        result = onboarding_queries.lock_activation_workflow(db, project, workflow_id)
        if not result:
            raise ActivationError("workflow is unavailable")
        return result

    @staticmethod
    def advance(db, project, step):
        db.execute("UPDATE project_setup_steps SET state='passed' WHERE project_id=%s AND step=%s",
                   (project, step))
        if step < 8:
            db.execute("UPDATE project_setup_steps SET state='pending' WHERE project_id=%s AND step=%s",
                       (project, step + 1))

    @staticmethod
    def store_agent(db, project, workflow, agent):
        from psycopg.types.json import Jsonb

        db.execute("""
            INSERT INTO portal_workflow_activation(project_id,workflow_id,agent) VALUES (%s,%s,%s)
            ON CONFLICT(project_id) DO UPDATE SET workflow_id=excluded.workflow_id,agent=excluded.agent,
                 reviewer=NULL,proof=NULL
        """, (project, workflow, Jsonb(agent)))

    @staticmethod
    def update_active_reviewer(db, project, config):
        from psycopg.types.json import Jsonb

        db.execute("UPDATE portal_workflow_activation SET reviewer=%s WHERE project_id=%s",
                   (Jsonb(config), project))

    @staticmethod
    def replace_reviewer(db, project, config):
        from psycopg.types.json import Jsonb

        db.execute("UPDATE portal_workflow_activation SET reviewer=%s,proof=NULL WHERE project_id=%s",
                   (Jsonb(config), project))

    @staticmethod
    def save_proof(db, project, proof):
        from psycopg.types.json import Jsonb

        db.execute("UPDATE portal_workflow_activation SET proof=%s WHERE project_id=%s", (Jsonb(proof), project))

    @staticmethod
    def mark_activated(db, project):
        db.execute("UPDATE portal_workflow_activation SET activated_at=now() WHERE project_id=%s", (project,))


class PortalActivation(PortalActivationService):
    """DSN-based entry point with injected verifier factory and status formatter."""

    lock_steps = staticmethod(PortalStorage.lock_steps)
    row = staticmethod(PortalStorage.row)
    check_credential = staticmethod(PortalStorage.check_credential)
    workflow = staticmethod(PortalStorage.workflow)
    advance = staticmethod(PortalStorage.advance)

    def __init__(self, dsn, root, cache, models, static_scopes=(), vault_keys=None, *, verifier_factory,
                 format_status, verifier_timeout_caps=None,
                 verifier_loopback_projects=()):
        self.dsn = dsn
        super().__init__(
            PortalStorage(dsn), root, cache, models, static_scopes, vault_keys,
            verifier_factory=verifier_factory, format_status=format_status, verifier_timeout_caps=verifier_timeout_caps,
            verifier_loopback_projects=verifier_loopback_projects,
        )
