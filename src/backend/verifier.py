"""Compatibility import for the verification module used by the legacy engine."""

import sys

from modules.verification.application import verifier

# Preserve one module object for both import paths.
sys.modules[__name__] = verifier
