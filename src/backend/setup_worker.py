"""Compatibility entry point for onboarding setup_worker."""

import sys


if __name__ == "__main__":
    from modules.onboarding.interface.setup_worker import main

    raise SystemExit(main())
else:
    from modules.onboarding.interface import setup_worker

    # Preserve one module object for both import paths.
    sys.modules[__name__] = setup_worker
