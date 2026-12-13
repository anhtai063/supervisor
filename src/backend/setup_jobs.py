"""Compatibility entry point for onboarding setup_jobs."""

if __name__ == "__main__":
    from modules.bootstrap.interface.setup_worker import main

    raise SystemExit(main())
else:
    from modules.bootstrap.interface.setup_worker import run_one as run_one
    from modules.onboarding.infrastructure import setup_jobs as _setup_jobs

    def __getattr__(name):
        return getattr(_setup_jobs, name)

    __all__ = [name for name in vars(_setup_jobs) if not name.startswith("_")]
