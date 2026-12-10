# Supervisor candidate update

Baseline: uploaded supervisor.zip, HEAD 1477188c68d0a31dac8aca29e4fadf591b8d1114, including uncommitted source. This package is a delta against the uploaded archive, not against Git HEAD.

## Implemented
- Optional managed runtime bootstrap using SUPERVISOR_POSTGRES_DSN and SUPERVISOR_MANAGED_PROFILES, sharing the existing listener and legacy engine.
- Operator-approved JSON profiles bound to registered project/workflow, remote and branch. Separate repository paths. This is transitional, not the web wizard.
- Managed startup reconciliation and shutdown drain; PostgreSQL advisory session lock guards against concurrent startup ownership. Loss of the lock connection during execution still needs explicit fault-injection and fencing validation.
- Verifier checks origin URL, approved branch ancestry and full SHA for managed profiles; legacy behavior retained. Known DSN and reviewer token variables removed from subprocess environments. This is not an OS sandbox and does not guarantee protection from malicious repository code.
- Existing two-project E2E test extended to use bootstrap and check manifest evidence, budget and final state.
- Safe preview-first Python artifact cleaner. No source files removed.

## Transitional configuration (test environment only)
Keep existing legacy settings. Set both new environment variables. The DSN must point to a disposable PostgreSQL database for testing. Profiles are an operator-owned JSON array outside Git; example item (replace every placeholder with actual registered values):

```json
[{"project_id":"<uuid>","workflow_id":"<uuid>","repo_path":"<absolute clone path>","build_cmd":"","test_cmd":"python -m pytest","test_timeout_sec":300,"budget_limit":1,"review_timeout":30,"manifest_path":"<approved manifest path>"}]
```

Each registered workflow must have its own clone. Existing reviewer bindings are still configured separately; automatic registration and provisioning are not implemented. The legacy verifier configuration remains required. No new listener per project.

## Verification
- `python tools/test_managed_verifier.py`: 1 test passed (real Git, branch/remote rejection and environment sentinel checks).
- `python -m compileall -q src tools`: passed.
- `python tools/clean_python.py`: preview passed.
- Full regression and PostgreSQL/MCP E2E NOT RUN: mcp and psycopg unavailable; dependency installation failed. No production changes, no commits or pushes.

Run in a provisioned development environment with a disposable PostgreSQL DSN:

```powershell
python -m pip install -r src/requirements-dev.txt
python tools/test_managed_verifier.py
python -m pytest -c src/pytest.ini src/tests -q
```

Set TEST_PROJECT_REGISTRY_POSTGRES_DSN before the last command; skipped integration tests do not count as acceptance.

## Remaining work
MP-12 and MP-13 remain open: run real E2E, validate STOP/recovery/manifest/budget across the lifecycle, runtime ownership loss, reviewer binding identity, round/repeat limits and OS-level execution isolation. MP-20 through MP-70 remain open and were not implemented by this update. Do not deploy this candidate or migrate SQLite production. No phase marked complete without evidence.

## Applying
Extract the delta over the same uploaded working tree. Review diffs before committing. `tools/remove_deleted_files.ps1` is a no-op because no source files were deleted. `python tools/clean_python.py` previews generated artifacts; `--apply` removes them, `--include-venv` opts into recognized virtual environments. Stop running development processes before cleaning.
