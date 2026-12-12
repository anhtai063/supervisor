"""Durable portal onboarding and a separately fenced, advisory activation probe."""
from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import time
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from modules.platform.command_args import split_command
from modules.policy.domain.decision_context import DecisionContext
from modules.onboarding.infrastructure.environment_catalog import TOOLS, version_tuple
from modules.verification.infrastructure.isolated_executor import ExecutionPolicy
from modules.project.infrastructure.project_budget import ProjectBudget
from modules.policy.domain.rules import DELEGATE_ACTIONS
from modules.onboarding.infrastructure.setup_state import cancel_queued, invalidate
from modules.policy.domain.task_manifest import FULL_OID, ManifestError, parse_manifest
from modules.verification.application.verifier import Verifier


class ActivationError(ValueError):
    pass


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def uuid_value(value):
    try:
        return UUID(value)
    except (ValueError, TypeError, AttributeError):
        raise ActivationError("invalid identifier") from None


def scoped_repo(root, project):
    root = Path(root).resolve(strict=True)
    path = root / str(project)
    if path.is_symlink() or not path.is_dir() or path.resolve().parent != root:
        raise ActivationError("project clone is unavailable")
    return path


def portal_verifier(root, cache, project, remote, branch, agent, fetch, cancelled=None):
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
    return Verifier(
        str(scoped_repo(root, project)), agent["build_cmd"], agent["test_cmd"], agent["timeout"],
        expected_remote=remote, expected_branch=branch,
        policy=ExecutionPolicy(scope_filesystem=True, require_namespaces=True, export_tree=True,
                               network="loopback" if agent.get("private_loopback") else "none",
                               readonly_paths=tuple(paths)),
        portal_fetch_env=fetch, tool_paths=tuple(paths), profile_key=digest(agent), cancelled=cancelled,
    )


def verify_onboarding(root, cache, project, remote, branch, agent, fetch, cancelled):
    if not agent:
        raise ActivationError("agent configuration is unavailable")
    verifier = portal_verifier(root, cache, project, remote, branch, agent, fetch, cancelled)
    commit = agent["commit"]
    manifest = parse_manifest(agent["manifest"])
    result = verifier.verify(commit)
    if (result.status, result.phase, result.exit_code, result.resolved_commit) != ("pass", "test", 0, commit):
        raise ActivationError(result.diagnostic().get("code") or "verification_failed")
    try:
        verifier.coverage_snapshot(manifest, commit)
    except ManifestError:
        raise ActivationError("manifest_mismatch") from None
    return {"commit": commit, "manifest_digest": manifest.digest, "manifest_revision": manifest.revision,
            "profile_digest": verifier.coverage_profile(), "agent_digest": digest(agent)}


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


class PortalActivation:
    def __init__(self, dsn, root, cache, models, static_scopes=(), vault_keys=None, *, verifier_timeout_caps=None,
                 verifier_loopback_projects=()):
        self.dsn = dsn
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("invalid portal setup root")
        self.cache = cache
        self.models = tuple(models)
        self.static_scopes = frozenset(static_scopes)
        self.vault_keys = vault_keys
        self.verifier_loopback_projects = frozenset(verifier_loopback_projects)
        if any(not isinstance(project, UUID) for project in self.verifier_loopback_projects):
            raise ValueError("invalid project loopback permission")
        self.verifier_timeout_caps = dict(verifier_timeout_caps or {})
        if any(not isinstance(project, UUID) or type(cap) is not int or not 120 <= cap <= 600
               for project, cap in self.verifier_timeout_caps.items()):
            raise ValueError("invalid project verifier timeout cap")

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
        row = db.execute("""
            SELECT digest FROM project_tokens
            WHERE project_id=%s AND credential_id=%s AND role=%s AND revoked_at IS NULL FOR SHARE
        """, (project, uuid_value(credential), role)).fetchone()
        if not row or (principal is not None and bytes(row[0]) != principal.token_digest):
            raise ActivationError("configured credential is unavailable")

    @staticmethod
    def workflow(db, project, workflow_id):
        result = db.execute("""
            SELECT w.stop_active,w.stop_generation,p.project_key,p.git_remote,p.git_branch
            FROM project_workflows w JOIN projects p ON p.id=w.project_id
            WHERE w.project_id=%s AND w.id=%s FOR UPDATE OF w
        """, (project, workflow_id)).fetchone()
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

    def save_agent(self, db, project, data):
        from psycopg.types.json import Jsonb

        if not isinstance(data, dict):
            raise ActivationError("invalid agent configuration")
        states = self.lock_steps(db, project)
        current = self.row(db, project)
        if len(states) != 8 or states[:4] != ["passed"] * 4 or (current and current[4]):
            raise ActivationError("complete environment setup before configuring the agent")
        if current and data.get("replace") is not True:
            raise ActivationError("confirm replacement of the existing agent configuration")
        workflow = uuid_value(data.get("workflow_id"))
        if (project, workflow) in self.static_scopes:
            raise ActivationError("workflow already has an operator profile")
        self.workflow(db, project, workflow)
        credential = str(uuid_value(data.get("credential_id")))
        self.check_credential(db, project, credential, "agent")
        commit, manifest = data.get("commit"), data.get("manifest")
        build, test, timeout = data.get("build_cmd", ""), data.get("test_cmd"), data.get("timeout")
        if (not isinstance(commit, str) or not FULL_OID.fullmatch(commit) or not isinstance(manifest, str)
                or not isinstance(build, str) or not isinstance(test, str) or not test.strip()
                or type(timeout) is not int or not 1 <= timeout <= self.verifier_timeout_caps.get(project, 120)):
            raise ActivationError("invalid commit, manifest, or verifier commands")
        parse_manifest(manifest)
        if (build.strip() and not split_command(build)) or not split_command(test):
            raise ActivationError("invalid verifier command")
        env_job, environment = completed_job(db, project, 4)
        agent = {"credential_id": credential, "commit": commit, "manifest": manifest, "build_cmd": build,
                 "test_cmd": test, "timeout": timeout, "environment_job": str(env_job), "environment": environment}
        if project in self.verifier_loopback_projects:
            agent["private_loopback"] = True
        invalidate(db, project, 5)
        cancel_queued(db, project, 5)
        db.execute("""
            INSERT INTO portal_workflow_activation(project_id,workflow_id,agent) VALUES (%s,%s,%s)
            ON CONFLICT(project_id) DO UPDATE SET workflow_id=excluded.workflow_id,agent=excluded.agent,
                 reviewer=NULL,proof=NULL
        """, (project, workflow, Jsonb(agent)))
        self.advance(db, project, 5)

    def save_reviewer(self, db, project, data):
        from psycopg.types.json import Jsonb

        states = self.lock_steps(db, project)
        current = self.row(db, project)
        if not isinstance(data, dict) or not current or states[:6] != ["passed"] * 6:
            raise ActivationError("complete verification before configuring the reviewer")
        credential = str(uuid_value(data.get("credential_id")))
        self.check_credential(db, project, credential, "reviewer")
        model, budget = data.get("model"), data.get("budget")
        if (model not in self.models or "budget" not in data
                or (budget is not None and (type(budget) is not int or not 1 <= budget <= 100))):
            raise ActivationError("invalid reviewer model or budget")
        config = {"credential_id": credential, "model": model, "budget": budget}
        if "review_timeout" in data:
            timeout = data["review_timeout"]
            if type(timeout) is not int or not 1 <= timeout <= 300:
                raise ActivationError("invalid reviewer timeout")
            config["review_timeout"] = timeout
        elif current[2] and "review_timeout" in current[2]:
            config["review_timeout"] = current[2]["review_timeout"]
        if config == current[2]:
            return
        if current[4]:
            if (not current[2] or any(config[key] != current[2][key] for key in ("credential_id", "model"))):
                raise ActivationError("active reviewer binding cannot be changed")
            db.execute("UPDATE portal_workflow_activation SET reviewer=%s WHERE project_id=%s",
                       (Jsonb(config), project))
            return
        invalidate(db, project, 7)
        db.execute("UPDATE portal_workflow_activation SET reviewer=%s,proof=NULL WHERE project_id=%s",
                   (Jsonb(config), project))
        self.advance(db, project, 7)

    def status(self, db, project, origin):
        row = self.row(db, project)
        if not row:
            return {"models": self.models}
        workflow, agent, reviewer, proof, activated = row
        result = {"workflow_id": str(workflow), "models": self.models, "agent": {
            key: agent[key] for key in ("credential_id", "commit", "manifest", "build_cmd", "test_cmd", "timeout")
        }, "reviewer": reviewer, "activated": activated is not None, "mcp_url": origin + "/v2/mcp"}
        result["agent_config"] = (
            '[mcp_servers.supervisor]\nurl = ' + json.dumps(result["mcp_url"])
            + '\nbearer_token_env_var = "SUPERVISOR_AGENT_TOKEN"\n'
        )
        if reviewer:
            directory = Path(__file__).resolve().parents[4] / "mcp_tool" / "reviewer"
            result["reviewer_binding"] = [{
                "project_id": str(project), "workflow_id": str(workflow),
                "token_env": "SUPERVISOR_REVIEWER_TOKEN_" + project.hex.upper(),
                "repo_path": str(self.root / str(project)), "model": reviewer["model"],
                "schema": str(directory / "reviewer_schema.json"),
                "instructions": str(directory / "REVIEWER_INSTRUCTIONS.md"),
            }]
        stop, generation = db.execute("SELECT stop_active,stop_generation FROM project_workflows "
                                      "WHERE project_id=%s AND id=%s", (project, workflow)).fetchone()
        if proof and (activated or (not stop and proof["generation"] == generation
                                   and proof["expires_ms"] > int(time.time() * 1000))):
            result["proof"] = {"decision_id": proof["decision_id"], "action": proof.get("action"),
                               "expires_ms": proof["expires_ms"]}
        return result

    def activation_rows(self, db, project):
        states = self.lock_steps(db, project)
        row = self.row(db, project)
        if not row or row[4] or states[:7] != ["passed"] * 7:
            raise ActivationError("activation prerequisites are incomplete")
        workflow, agent, reviewer, proof, _ = row
        if not reviewer:
            raise ActivationError("reviewer configuration is unavailable")
        stop, generation, key, _, _ = self.workflow(db, project, workflow)
        if stop:
            raise ActivationError("workflow is stopped")
        self.check_credential(db, project, agent["credential_id"], "agent")
        self.check_credential(db, project, reviewer["credential_id"], "reviewer")
        _, verification = completed_job(db, project, 6)
        if verification.get("agent_digest") != digest(agent):
            raise ActivationError("verification evidence is stale")
        return workflow, agent, reviewer, proof, generation, key, verification

    def prove(self, context, principal):
        import psycopg
        from psycopg.types.json import Jsonb

        project = context.project.id
        with psycopg.connect(self.dsn) as db:
            workflow, agent, reviewer, proof, generation, key, verified = self.activation_rows(db, project)
            if workflow != context.workflow_id:
                raise ActivationError("workflow is unavailable")
            self.check_credential(db, project, agent["credential_id"], "agent", principal)
            now = int(time.time() * 1000)
            if proof and proof["generation"] == generation and proof["expires_ms"] > now:
                return {"decision_id": proof["decision_id"], "action": proof.get("action")}
            if not ProjectBudget.reserve_in_transaction(db, project, reviewer["budget"]):
                raise ActivationError("review budget is unavailable")
            facts = asdict(DecisionContext(key, verified["commit"], "next_task", "pass", "test", 0, False,
                                           None, verified["manifest_revision"], verified["manifest_digest"]))
            facts.update(project_id=str(project), workflow_id=str(workflow), activation_probe=True,
                         profile_digest=verified["profile_digest"])
            proof = {"decision_id": uuid4().hex, "context": facts, "context_digest": digest(facts),
                     "generation": generation, "expires_ms": now + 180_000}
            db.execute("UPDATE portal_workflow_activation SET proof=%s WHERE project_id=%s", (Jsonb(proof), project))
            return {"decision_id": proof["decision_id"], "action": None}

    def pending(self, context, principal):
        import psycopg

        project = context.project.id
        with psycopg.connect(self.dsn) as db:
            row = self.row(db, project)
            if not row or row[0] != context.workflow_id or not row[3] or row[4]:
                return []
            try:
                workflow, _, reviewer, proof, generation, _, _ = self.activation_rows(db, project)
                if workflow != context.workflow_id:
                    return []
                self.check_credential(db, project, reviewer["credential_id"], "reviewer", principal)
            except ActivationError:
                return []
            if (not proof or proof.get("action") or proof["generation"] != generation
                    or proof["expires_ms"] <= int(time.time() * 1000)):
                return []
            return [{key: proof[key] for key in ("decision_id", "context", "context_digest", "expires_ms")}]

    def submit(self, context, principal, decision_id, submission_id, context_digest, action):
        from psycopg.types.json import Jsonb
        import psycopg

        project = context.project.id
        with psycopg.connect(self.dsn) as db:
            row = self.row(db, project)
            if not row or row[0] != context.workflow_id or not row[3] or row[3]["decision_id"] != decision_id:
                return False
            if row[4]:
                self.check_credential(db, project, row[2]["credential_id"], "reviewer", principal)
                proof = row[3]
                if (proof["context_digest"], proof.get("action"), proof.get("submission_id")) != (
                        context_digest, action, submission_id):
                    raise ActivationError("review was already recorded")
                return True
            workflow, _, reviewer, proof, generation, _, _ = self.activation_rows(db, project)
            self.check_credential(db, project, reviewer["credential_id"], "reviewer", principal)
            if (workflow != context.workflow_id or not proof or proof["decision_id"] != decision_id
                    or proof["context_digest"] != context_digest
                    or proof["generation"] != generation or proof["expires_ms"] <= int(time.time() * 1000)):
                raise ActivationError("review is unavailable")
            if action not in DELEGATE_ACTIONS or action == "request_fix":
                raise ActivationError("review action is unavailable")
            if proof.get("action"):
                if (proof["action"], proof["submission_id"]) != (action, submission_id):
                    raise ActivationError("review was already recorded")
                return True
            proof.update(action=action, submission_id=submission_id)
            db.execute("UPDATE portal_workflow_activation SET proof=%s WHERE project_id=%s", (Jsonb(proof), project))
            return True

    def activate(self, db, project):
        _, _, _, proof, generation, _, _ = self.activation_rows(db, project)
        if (not proof or proof.get("action") not in {"continue", "technical_review"}
                or proof["generation"] != generation or proof["expires_ms"] <= int(time.time() * 1000)):
            raise ActivationError("complete the MCP agent and reviewer check before activation")
        db.execute("UPDATE portal_workflow_activation SET activated_at=now() WHERE project_id=%s", (project,))
        self.advance(db, project, 8)

    def execution(self, context):
        import psycopg
        from modules.workflow.application.managed_workflow import WorkflowExecution

        project = context.project
        with psycopg.connect(self.dsn) as db:
            row = self.row(db, project.id)
            if not row or row[0] != context.workflow_id or not row[4]:
                return None
            _, agent, reviewer, _, _ = row
            self.check_credential(db, project.id, agent["credential_id"], "agent")
            self.check_credential(db, project.id, reviewer["credential_id"], "reviewer")

        def fetch():
            if self.vault_keys is None:
                return {}
            from modules.access.infrastructure.credential_vault import resolve, git_env
            with psycopg.connect(self.dsn) as db:
                auth = resolve(db, self.vault_keys, project.id, project.git_remote)
                return git_env(auth) if auth else {}

        if urlsplit(project.git_remote).scheme != "https":
            raise ActivationError("portal Git remote must use HTTPS")
        verifier = portal_verifier(self.root, self.cache, project.id, project.git_remote, project.git_branch, agent, fetch)
        return WorkflowExecution(verifier, parse_manifest(agent["manifest"]), reviewer["budget"],
                                 reviewer.get("review_timeout", 45))
