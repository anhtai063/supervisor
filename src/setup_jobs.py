"""Compatibility entry point for onboarding setup jobs."""

import sys


if __name__ == "__main__":
    from setup_worker import main

    raise SystemExit(main())
else:
    from supervisor_backend.onboarding.infrastructure import setup_jobs

    # Preserve one module object for both import paths.
    sys.modules[__name__] = setup_jobs
