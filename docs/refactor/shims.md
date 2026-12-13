# Temporary compatibility shims

Backend imports use `src/backend` as the Python import root. The reviewer is launched from `src/mcp_tool/reviewer`. Systemd still uses `src/` as its working directory and reads `src/.env`.

| Compatibility path | Canonical path | Removal condition |
| --- | --- | --- |
| `modules.onboarding.infrastructure.portal_activation.PortalActivation` (DSN and storage aliases only, callers must supply `verifier_factory` and `format_status`) | `modules.onboarding.application.portal_activation.PortalActivationService` with `PortalStorage` and the configured `format_activation_status` supplied by bootstrap | Remove after an AST reference audit and portal activation tests confirm callers no longer need the facade's storage aliases or `dsn` attribute. |
| `src/backend/setup_jobs.py` | `modules.onboarding.infrastructure.setup_jobs` for job operations and `modules.bootstrap.interface.setup_worker` for the CLI. The flat `run_one(dsn, root, allowed_hosts)` call supplies the worker dependencies. | Remove after operators retire the old setup-jobs CLI and import paths. |
| `src/backend/setup_worker.py` | `modules.bootstrap.interface.setup_worker` | Remove after the systemd unit and operator commands use the qualified worker CLI and the flat import is retired. |
| `src/backend/server.py` | `modules.bootstrap.interface.server` | Retain until the API launch path is explicitly retired and all service units, scripts and flat imports have migrated. |

The flat setup-jobs module forwards imports. Code that patches job operations should use the canonical Onboarding module because the flat launcher has its own module object.
