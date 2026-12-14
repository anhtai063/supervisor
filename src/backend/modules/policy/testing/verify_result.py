"""Deterministic successful verification result for test doubles."""
from modules.policy.domain.verify_result import VerifyResult


def passing_result() -> VerifyResult:
    return VerifyResult(status="pass")
