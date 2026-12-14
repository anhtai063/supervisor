"""Wire the real Verification process adapter without starting the service."""
import os

from modules.verification.infrastructure.verifier_execution import ProcessExecution


def build_process_execution(aborted, cancelled):
    return ProcessExecution(aborted, cancelled, process_env=os.environ)
