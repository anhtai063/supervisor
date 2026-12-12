# Temporary compatibility shims

Backend imports use `src/backend` as the Python import root. The reviewer is launched from `src/mcp_tool/reviewer`. Systemd still uses `src/` as its working directory and reads `src/.env`.

| Compatibility path | Canonical path | Removal condition |
| --- | --- | --- |
| `src/backend/setup_jobs.py` | `modules.onboarding.infrastructure.setup_jobs` for imports and `modules.onboarding.interface.setup_worker` for the CLI | Remove after operators retire the old setup-jobs CLI and import paths. |
| `src/backend/setup_worker.py` | `modules.onboarding.interface.setup_worker` | Remove after the systemd unit and operator commands use the qualified worker CLI and the flat import is retired. |
| `src/backend/server.py` | `modules.bootstrap.interface.server` | Retain until the API launch path is explicitly retired and all service units, scripts and flat imports have migrated. |
| `src/backend/storage_admin.py` | `modules.ops.interface.storage_admin` | Retain until operator scripts and storage runbooks retire the direct CLI and flat imports. |
