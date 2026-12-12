"""Compatibility import for the project_budget module."""

import sys

from supervisor_backend.project.infrastructure import project_budget

# Preserve one module object for both import paths.
sys.modules[__name__] = project_budget
