"""Compatibility import for the project_routing module."""

import sys

from supervisor_backend.project.application import project_routing

# Preserve one module object for both import paths.
sys.modules[__name__] = project_routing
