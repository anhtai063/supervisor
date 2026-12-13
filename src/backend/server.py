"""API entry point for direct execution and existing server imports."""

import sys

from modules.bootstrap.interface import server


if __name__ == "__main__":
    server.main()
else:
    # Keep one module object for both import paths.
    sys.modules[__name__] = server
