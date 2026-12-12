"""Compatibility import for the project_registry module."""

import sys

from modules.project.infrastructure import project_registry

# Preserve one module object for both import paths.
sys.modules[__name__] = project_registry
