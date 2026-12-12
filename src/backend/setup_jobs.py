"""Compatibility entry point for onboarding setup_jobs."""

import sys


if __name__ == "__main__":
    from modules.onboarding.interface.setup_worker import main

    raise SystemExit(main())
else:
    from modules.onboarding.infrastructure import setup_jobs

    # Preserve one module object for both import paths.
    sys.modules[__name__] = setup_jobs
