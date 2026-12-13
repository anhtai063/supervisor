"""Coordinate onboarding verification, activation proofs and workflow execution."""
from dataclasses import asdict
import time
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from modules.policy.domain.decision_context import DecisionContext
from modules.policy.domain.rules import DELEGATE_ACTIONS
from modules.onboarding.domain.activation import ActivationError, agent_commands, digest, reviewer_config, uuid_value
from modules.policy.domain.task_manifest import ManifestError, parse_manifest


def verify_onboarding(root, cache, project, remote, branch, agent, fetch, cancelled, *, verifier_factory):
    if not agent:
        raise ActivationError("agent configuration is unavailable")
    verifier = verifier_factory(root, cache, project, remote, branch, agent, fetch, cancelled)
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


class PortalActivationService:
    def __init__(self, storage, root, cache, models, static_scopes=(), vault_keys=None, *, verifier_factory,
                 format_status, verifier_timeout_caps=None,
                 verifier_loopback_projects=()):
        self.storage = storage
        self.verifier_factory = verifier_factory
        self.format_status = format_status
        self.root = storage.setup_root(root)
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

    def save_agent(self, db, project, data):
        if not isinstance(data, dict):
            raise ActivationError("invalid agent configuration")
        states = self.storage.lock_steps(db, project)
        current = self.storage.row(db, project)
        if len(states) != 8 or states[:4] != ["passed"] * 4 or (current and current[4]):
            raise ActivationError("complete environment setup before configuring the agent")
        if current and data.get("replace") is not True:
            raise ActivationError("confirm replacement of the existing agent configuration")
        workflow = uuid_value(data.get("workflow_id"))
        if (project, workflow) in self.static_scopes:
            raise ActivationError("workflow already has an operator profile")
        self.storage.workflow(db, project, workflow)
        credential = str(uuid_value(data.get("credential_id")))
        self.storage.check_credential(db, project, credential, "agent")
        commit, manifest, build, test, timeout = agent_commands(data, project, self.verifier_timeout_caps)
        env_job, environment = self.storage.completed_job(db, project, 4)
        agent = {"credential_id": credential, "commit": commit, "manifest": manifest, "build_cmd": build,
                 "test_cmd": test, "timeout": timeout, "environment_job": str(env_job), "environment": environment}
        if project in self.verifier_loopback_projects:
            agent["private_loopback"] = True
        self.storage.invalidate(db, project, 5)
        self.storage.cancel_queued(db, project, 5)
        self.storage.store_agent(db, project, workflow, agent)
        self.storage.advance(db, project, 5)

    def save_reviewer(self, db, project, data):
        states = self.storage.lock_steps(db, project)
        current = self.storage.row(db, project)
        if not isinstance(data, dict) or not current or states[:6] != ["passed"] * 6:
            raise ActivationError("complete verification before configuring the reviewer")
        credential = str(uuid_value(data.get("credential_id")))
        self.storage.check_credential(db, project, credential, "reviewer")
        config = reviewer_config(data, credential, self.models, current[2])
        if config == current[2]:
            return
        if current[4]:
            if (not current[2] or any(config[key] != current[2][key] for key in ("credential_id", "model"))):
                raise ActivationError("active reviewer binding cannot be changed")
            self.storage.update_active_reviewer(db, project, config)
            return
        self.storage.invalidate(db, project, 7)
        self.storage.replace_reviewer(db, project, config)
        self.storage.advance(db, project, 7)

    def status(self, db, project, origin):
        row = self.storage.row(db, project)
        if not row:
            return {"models": self.models}
        workflow, agent, reviewer, proof, activated = row
        result = self.format_status(
            project=project, workflow=workflow, models=self.models, agent=agent, reviewer=reviewer,
            activated=activated is not None, origin=origin, root=self.root,
        )
        stop, generation = self.storage.workflow_stop_state(db, project, workflow)
        if proof and (activated or (not stop and proof["generation"] == generation
                                   and proof["expires_ms"] > int(time.time() * 1000))):
            result["proof"] = {"decision_id": proof["decision_id"], "action": proof.get("action"),
                               "expires_ms": proof["expires_ms"]}
        return result

    def activation_rows(self, db, project):
        states = self.storage.lock_steps(db, project)
        row = self.storage.row(db, project)
        if not row or row[4] or states[:7] != ["passed"] * 7:
            raise ActivationError("activation prerequisites are incomplete")
        workflow, agent, reviewer, proof, _ = row
        if not reviewer:
            raise ActivationError("reviewer configuration is unavailable")
        stop, generation, key, _, _ = self.storage.workflow(db, project, workflow)
        if stop:
            raise ActivationError("workflow is stopped")
        self.storage.check_credential(db, project, agent["credential_id"], "agent")
        self.storage.check_credential(db, project, reviewer["credential_id"], "reviewer")
        _, verification = self.storage.completed_job(db, project, 6)
        if verification.get("agent_digest") != digest(agent):
            raise ActivationError("verification evidence is stale")
        return workflow, agent, reviewer, proof, generation, key, verification

    def prove(self, context, principal):
        project = context.project.id
        with self.storage.connect() as db:
            workflow, agent, reviewer, proof, generation, key, verified = self.activation_rows(db, project)
            if workflow != context.workflow_id:
                raise ActivationError("workflow is unavailable")
            self.storage.check_credential(db, project, agent["credential_id"], "agent", principal)
            now = int(time.time() * 1000)
            if proof and proof["generation"] == generation and proof["expires_ms"] > now:
                return {"decision_id": proof["decision_id"], "action": proof.get("action")}
            if not self.storage.reserve_budget(db, project, reviewer["budget"]):
                raise ActivationError("review budget is unavailable")
            facts = asdict(DecisionContext(key, verified["commit"], "next_task", "pass", "test", 0, False,
                                           None, verified["manifest_revision"], verified["manifest_digest"]))
            facts.update(project_id=str(project), workflow_id=str(workflow), activation_probe=True,
                         profile_digest=verified["profile_digest"])
            proof = {"decision_id": uuid4().hex, "context": facts, "context_digest": digest(facts),
                     "generation": generation, "expires_ms": now + 180_000}
            self.storage.save_proof(db, project, proof)
            return {"decision_id": proof["decision_id"], "action": None}

    def pending(self, context, principal):
        project = context.project.id
        with self.storage.connect() as db:
            row = self.storage.row(db, project)
            if not row or row[0] != context.workflow_id or not row[3] or row[4]:
                return []
            try:
                workflow, _, reviewer, proof, generation, _, _ = self.activation_rows(db, project)
                if workflow != context.workflow_id:
                    return []
                self.storage.check_credential(db, project, reviewer["credential_id"], "reviewer", principal)
            except ActivationError:
                return []
            if (not proof or proof.get("action") or proof["generation"] != generation
                    or proof["expires_ms"] <= int(time.time() * 1000)):
                return []
            return [{key: proof[key] for key in ("decision_id", "context", "context_digest", "expires_ms")}]

    def submit(self, context, principal, decision_id, submission_id, context_digest, action):
        project = context.project.id
        with self.storage.connect() as db:
            row = self.storage.row(db, project)
            if not row or row[0] != context.workflow_id or not row[3] or row[3]["decision_id"] != decision_id:
                return False
            if row[4]:
                self.storage.check_credential(db, project, row[2]["credential_id"], "reviewer", principal)
                proof = row[3]
                if (proof["context_digest"], proof.get("action"), proof.get("submission_id")) != (
                        context_digest, action, submission_id):
                    raise ActivationError("review was already recorded")
                return True
            workflow, _, reviewer, proof, generation, _, _ = self.activation_rows(db, project)
            self.storage.check_credential(db, project, reviewer["credential_id"], "reviewer", principal)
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
            self.storage.save_proof(db, project, proof)
            return True

    def activate(self, db, project):
        _, _, _, proof, generation, _, _ = self.activation_rows(db, project)
        if (not proof or proof.get("action") not in {"continue", "technical_review"}
                or proof["generation"] != generation or proof["expires_ms"] <= int(time.time() * 1000)):
            raise ActivationError("complete the MCP agent and reviewer check before activation")
        self.storage.mark_activated(db, project)
        self.storage.advance(db, project, 8)

    def execution(self, context):
        from modules.workflow.application.managed_workflow import WorkflowExecution

        project = context.project
        with self.storage.connect() as db:
            row = self.storage.row(db, project.id)
            if not row or row[0] != context.workflow_id or not row[4]:
                return None
            _, agent, reviewer, _, _ = row
            self.storage.check_credential(db, project.id, agent["credential_id"], "agent")
            self.storage.check_credential(db, project.id, reviewer["credential_id"], "reviewer")

        def fetch():
            return self.storage.fetch_environment(self.vault_keys, project)

        if urlsplit(project.git_remote).scheme != "https":
            raise ActivationError("portal Git remote must use HTTPS")
        verifier = self.verifier_factory(
            self.root, self.cache, project.id, project.git_remote, project.git_branch, agent, fetch,
        )
        return WorkflowExecution(verifier, parse_manifest(agent["manifest"]), reviewer["budget"],
                                 reviewer.get("review_timeout", 45))
