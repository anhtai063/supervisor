"""PostgreSQL-backed workflow fixture for integration scenarios."""
from unittest.mock import Mock

import pytest

@pytest.fixture
def runtime(schema_dsn):
    from modules.workflow.testing.runtime import Runtime, SHA
    from modules.policy.api.verify_result import VerifyResult
    from modules.workflow.testing.storage import ManagedReportStorage
    from tests.support.project import register_workflow

    context = register_workflow(schema_dsn)
    verifier = Mock()
    verifier.verify.return_value = VerifyResult("pass", "test", 0, resolved_commit=SHA, tasks_md="- [ ] Next")
    verifier.managed_coverage_profile.return_value = "test-profile"
    return Runtime(ManagedReportStorage(schema_dsn), context, verifier)
