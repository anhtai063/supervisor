# Temporary compatibility shims

Backend imports use `src/backend` as the Python import root. The reviewer is launched from `src/mcp_tool/reviewer`. Systemd still uses `src/` as its working directory and reads `src/.env`.

| Compatibility path | Canonical path | Removal condition |
| --- | --- | --- |
| `src/backend/setup_jobs.py` | `modules.onboarding.infrastructure.setup_jobs` for imports and `modules.onboarding.interface.setup_worker` for the CLI | Remove after operators retire the old setup-jobs CLI and import paths. |
| `src/backend/setup_worker.py` | `modules.onboarding.interface.setup_worker` | Remove after the systemd unit and operator commands use the qualified worker CLI and the flat import is retired. |
| `src/backend/command_args.py` | `modules.platform.command_args` | Remove after the legacy module move switches `config.py` to the qualified import, the compatibility test uses the qualified path, and the old import is retired for external callers. |
| `src/backend/git_branch.py` | `modules.platform.git_branch` | Remove after the compatibility test uses the qualified import and the old import is retired for external callers. |
| `src/backend/task_manifest.py` | `modules.policy.domain.task_manifest` | Remove after the legacy move updates `engine.py` and `storage.py`, tests migrate, and the flat import is retired for external callers. |
| `src/backend/decision_context.py` | `modules.policy.domain.decision_context` | Remove after the legacy move updates `engine.py`, `storage.py`, and `llm.py`, tests migrate, and the flat import is retired for external callers. |
| `src/backend/verify_result.py` | `modules.policy.domain.verify_result` | Remove after the legacy move updates `llm.py` and the flat import is retired for external callers. The `verifier.VerifyResult` re-export is independent. |
| `src/backend/accounts.py` | `modules.access.infrastructure.accounts` | Remove after the first-admin tool and account tests switch to the qualified import and the flat import is retired for external callers. |
| `src/backend/credential_vault.py` | `modules.access.infrastructure.credential_vault` | Remove after the credential_vault test callers switch to the qualified import and the flat import is retired for external callers. |
| `src/backend/auth.py` | `modules.access.interface.auth` | Remove after the auth test callers switch to the qualified import and the flat import is retired for external callers. |
| `src/backend/project_registry.py` | `modules.project.infrastructure.project_registry` | Remove after in-repo tests use the qualified import and the flat import is retired for external callers. |
| `src/backend/project_budget.py` | `modules.project.infrastructure.project_budget` | Remove after in-repo tests use the qualified import and the flat import is retired for external callers. |
| `src/backend/project_routing.py` | `modules.project.application.project_routing` | Remove after in-repo tests use the qualified import and the flat import is retired for external callers. |
| `src/backend/verifier.py` | `modules.verification.application.verifier` | Remove after the frozen legacy move switches `engine.py` to the qualified import and the flat import is retired for external callers. |
| `src/backend/server.py` | `modules.bootstrap.interface.server` | Retain until the API launch path is explicitly retired and all service units, scripts and flat imports have migrated. |
| `src/backend/storage_admin.py` | `modules.ops.interface.storage_admin` | Retain until operator scripts and storage runbooks retire the direct CLI and flat imports. |
