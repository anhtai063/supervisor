"""Compatibility import for the project_budget module."""

import sys

from modules.project.infrastructure import project_budget

# Preserve one module object for both import paths.
sys.modules[__name__] = project_budget
