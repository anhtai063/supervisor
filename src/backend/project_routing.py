"""Compatibility import for the project_routing module."""

import sys

from modules.project.application import project_routing

# Preserve one module object for both import paths.
sys.modules[__name__] = project_routing
