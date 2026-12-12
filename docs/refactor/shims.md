# Temporary compatibility shims

| Compatibility path | Canonical path | Removal condition |
| --- | --- | --- |
| `src/setup_jobs.py` | `supervisor_backend.onboarding.infrastructure.setup_jobs` for imports and `src/setup_worker.py` for the worker CLI | Remove once in-repo tests and tools use the qualified import and the legacy script and import paths are retired for operators. |
| `src/command_args.py` | `supervisor_backend.platform.command_args` | Remove after the legacy module move switches `config.py` to the qualified import, the compatibility test uses the qualified path, and the old import is retired for external callers. |
| `src/git_branch.py` | `supervisor_backend.platform.git_branch` | Remove after the compatibility test uses the qualified import and the old import is retired for external callers. |
