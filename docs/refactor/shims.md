# Temporary compatibility shims

| Compatibility path | Canonical path | Removal condition |
| --- | --- | --- |
| `src/setup_jobs.py` | `supervisor_backend.onboarding.infrastructure.setup_jobs` for imports and `src/setup_worker.py` for the worker CLI | Remove once in-repo tests and tools use the qualified import and the legacy script and import paths are retired for operators. |
| `src/command_args.py` | `supervisor_backend.platform.command_args` | Remove after the legacy module move switches `config.py` to the qualified import, the compatibility test uses the qualified path, and the old import is retired for external callers. |
| `src/git_branch.py` | `supervisor_backend.platform.git_branch` | Remove after the compatibility test uses the qualified import and the old import is retired for external callers. |
| `src/task_manifest.py` | `supervisor_backend.policy.domain.task_manifest` | Remove after the legacy move updates `engine.py` and `storage.py`, tests migrate, and the flat import is retired for external callers. |
| `src/decision_context.py` | `supervisor_backend.policy.domain.decision_context` | Remove after the legacy move updates `engine.py`, `storage.py`, and `llm.py`, tests migrate, and the flat import is retired for external callers. |
| `src/verify_result.py` | `supervisor_backend.policy.domain.verify_result` | Remove after the legacy move updates `llm.py` and the flat import is retired for external callers. The `verifier.VerifyResult` re-export is independent. |
| `src/accounts.py` | `supervisor_backend.access.infrastructure.accounts` | Remove after the first-admin tool and account tests switch to the qualified import and the flat import is retired for external callers. |
| `src/credential_vault.py` | `supervisor_backend.access.infrastructure.credential_vault` | Remove after the credential_vault test callers switch to the qualified import and the flat import is retired for external callers. |
| `src/auth.py` | `supervisor_backend.access.interface.auth` | Remove after the auth test callers switch to the qualified import and the flat import is retired for external callers. |
| `src/project_registry.py` | `supervisor_backend.project.infrastructure.project_registry` | Remove after in-repo tests use the qualified import and the flat import is retired for external callers. |
| `src/project_budget.py` | `supervisor_backend.project.infrastructure.project_budget` | Remove after in-repo tests use the qualified import and the flat import is retired for external callers. |
| `src/project_routing.py` | `supervisor_backend.project.application.project_routing` | Remove after in-repo tests use the qualified import and the flat import is retired for external callers. |
