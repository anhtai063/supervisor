# Temporary compatibility shims

| Compatibility path | Canonical path | Removal condition |
| --- | --- | --- |
| `src/setup_jobs.py` | `supervisor_backend.onboarding.infrastructure.setup_jobs` for imports and `src/setup_worker.py` for the worker CLI | Remove once in-repo tests and tools use the qualified import and the legacy script and import paths are retired for operators. |
