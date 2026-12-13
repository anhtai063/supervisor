"""Bind verifier subprocesses to the service process environment."""
import os

from modules.verification.infrastructure.verifier_execution import ProcessExecution


def build_process_execution(aborted, cancelled):
    return ProcessExecution(aborted, cancelled, process_env=os.environ)
