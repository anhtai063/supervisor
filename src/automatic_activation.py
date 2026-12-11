"""Server-managed onboarding credentials and durable activation requests."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from secrets import token_urlsafe
from uuid import UUID, uuid4

from credential_vault import Secret
from portal_activation import ActivationError
from setup_jobs import enqueue


def _aad(project, agent, reviewer):
    return f"automatic-activation|{project}|{agent}|{reviewer}".encode("ascii")


class AutomaticActivation:
    def __init__(self, portal, keyring, profiles=None):
        if keyring is None:
            raise ValueError("automatic activation requires a credential vault")
        self.portal = portal
        self.keyring = keyring
        self.profiles = profiles or {}

    @classmethod
    def from_file(cls, portal, keyring, path):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not data:
            raise ValueError("automatic activation requires project profiles")
        profile_fields = {"workflow_id", "commit", "manifest", "build_cmd", "test_cmd", "timeout"}
        if any(not isinstance(config, dict) or set(config) != profile_fields for config in data.values()):
            raise ValueError("invalid automatic activation profile")
        return cls(portal, keyring, {UUID(project): config for project, config in data.items()})

    @staticmethod
    def row(db, project, lock=False):
        return db.execute("""
            SELECT agent_credential,reviewer_credential,model,budget,key_id,ciphertext,state,error,review_timeout
            FROM portal_automatic_activation WHERE project_id=%s
        """ + (" FOR UPDATE" if lock else ""), (project,)).fetchone()

    def status(self, db, project, binding):
        row = self.row(db, project)
        def state_at(step):
            result = db.execute("SELECT state FROM project_setup_steps WHERE project_id=%s AND step=%s",
                                (project, step)).fetchone()
            return result[0] if result else "locked"
        if not row:
            if project not in self.profiles or (binding and binding[4]):
                return None
            ready = state_at(4) == "passed"
            return {"available": ready, "state": "ready", "error": None}
        _, _, _, _, _, _, state, error, _ = row
        if binding and binding[4]:
            state, error = "passed", None
        return {"available": True, "state": state, "error": error,
                "phase": "reviewer" if state_at(6) == "passed" else "verification"}

    def save_budget(self, db, project, budget):
        self.portal.lock_steps(db, project)
        row = self.row(db, project, lock=True)
        current = self.portal.row(db, project)
        if not row or not current or not current[2] or not current[4]:
            raise ActivationError("activate the project before changing its review limit")
        self.portal.save_reviewer(db, project, {**current[2], "budget": budget})

    @staticmethod
    def _update(db, project, state, error=None):
        db.execute("""
            UPDATE portal_automatic_activation SET state=%s,error=%s,updated_at=now()
            WHERE project_id=%s
        """, (state, error, project))

    def start(self, db, project):
        steps = self.portal.lock_steps(db, project)
        current = self.portal.row(db, project)
        if current and current[4]:
            return False
        row = self.row(db, project, lock=True)
        profile = self.profiles.get(project)
        if not profile or steps[:4] != ["passed"] * 4:
            raise ActivationError("complete Git, Discovery and Environment before verification")
        if row and row[6] == "running":
            return False
        if steps[5] == "running":
            raise ActivationError("wait for the current verification job")
        # A retry with an unchanged managed binding reuses the credentials and current evidence.
        if row:
            if not current or str(row[0]) != current[1]["credential_id"] or steps[4] != "passed":
                raise ActivationError("automatic activation configuration changed")
            self.portal.check_credential(db, project, str(row[0]), "agent")
            self.portal.check_credential(db, project, str(row[1]), "reviewer")
            self._update(db, project, "running")
        else:
            agent, reviewer = uuid4(), uuid4()
            credentials = {role: token_urlsafe(32) for role in ("agent", "reviewer")}
            for role, ident in (("agent", agent), ("reviewer", reviewer)):
                digest = hashlib.sha256(credentials[role].encode("ascii")).digest()
                db.execute("""
                    INSERT INTO project_tokens(digest,project_id,role,credential_id)
                    VALUES (%s,%s,%s,%s)
                """, (digest, project, role, ident))
            key, data = self.keyring.encrypt(_aad(project, agent, reviewer), json.dumps(credentials))
            reviewer_config = current[2] if current else None
            model = reviewer_config["model"] if reviewer_config else self.portal.models[0]
            budget = reviewer_config["budget"] if reviewer_config else 4
            if model not in self.portal.models:
                raise ActivationError("configured reviewer model is unavailable")
            db.execute("""
                INSERT INTO portal_automatic_activation(
                    project_id,agent_credential,reviewer_credential,model,budget,key_id,ciphertext,state,review_timeout
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,'running',%s)
            """, (project, agent, reviewer, model, budget, key, data,
                  reviewer_config.get("review_timeout") if reviewer_config else None))
            self.portal.save_agent(db, project, {
                **profile, "credential_id": str(agent), "replace": current is not None,
            })
            steps = self.portal.lock_steps(db, project)
        if steps[5] in ("pending", "failed"):
            enqueue(db, project, 6)
        return True

    def prepare_review(self, db, project):
        steps = self.portal.lock_steps(db, project)
        row = self.row(db, project, lock=True)
        current = self.portal.row(db, project)
        if not row or row[6] != "running":
            return None
        agent, reviewer, model, budget, key, cipher, _, _, review_timeout = row
        if not current or str(agent) != current[1]["credential_id"] or steps[:5] != ["passed"] * 5:
            self._update(db, project, "failed", "verification_profile_changed")
            return None
        if current[4]:
            self._update(db, project, "passed")
            return None
        if steps[5] == "failed":
            self._update(db, project, "failed", "verification_failed")
            return None
        if steps[5] == "pending":
            self._update(db, project, "failed", "verification_cancelled")
            return None
        if steps[5] != "passed":
            return None
        self.portal.check_credential(db, project, str(agent), "agent")
        self.portal.check_credential(db, project, str(reviewer), "reviewer")
        reviewer_config = {"credential_id": str(reviewer), "model": model, "budget": budget}
        if review_timeout is not None:
            reviewer_config["review_timeout"] = review_timeout
        if not current[2]:
            self.portal.save_reviewer(db, project, reviewer_config)
        elif current[2] != reviewer_config:
            self._update(db, project, "failed", "reviewer_configuration_changed")
            return None
        tokens = json.loads(self.keyring.decrypt(key, _aad(project, agent, reviewer), bytes(cipher)))
        return current[0], model, {role: Secret(tokens[role]) for role in ("agent", "reviewer")}

    def fail(self, db, project, error="reviewer_unavailable"):
        self.portal.lock_steps(db, project)
        row = self.row(db, project, lock=True)
        if row and row[6] == "running":
            self._update(db, project, "failed", error)

    def finish(self, db, project):
        self.portal.lock_steps(db, project)
        row = self.row(db, project, lock=True)
        current = self.portal.row(db, project)
        if (not row or row[6] != "running" or not current
                or current[1]["credential_id"] != str(row[0]) or not current[2]
                or current[2]["credential_id"] != str(row[1])):
            raise ActivationError("automatic activation configuration changed")
        if not current[4]:
            self.portal.activate(db, project)
        self._update(db, project, "passed")
