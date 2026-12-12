"""Compatibility import for the access accounts module."""

import sys

from supervisor_backend.access.infrastructure import accounts

# Preserve one module object for both import paths.
sys.modules[__name__] = accounts
