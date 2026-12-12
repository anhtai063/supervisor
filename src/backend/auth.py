"""Compatibility import for the access auth module."""

import sys

from modules.access.interface import auth

# Preserve one module object for both import paths.
sys.modules[__name__] = auth
