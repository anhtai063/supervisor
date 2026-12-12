"""Compatibility import for the access credential_vault module."""

import sys

from supervisor_backend.access.infrastructure import credential_vault

# Preserve one module object for both import paths.
sys.modules[__name__] = credential_vault
