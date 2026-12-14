from unittest.mock import Mock

import pytest

from modules.project.testing.registration import workflow_context
from modules.workflow.tests.fakes import MemoryReportStore


@pytest.fixture
def context():
    return workflow_context()


@pytest.fixture
def memory_store(context):
    return MemoryReportStore(context.project.id, context.workflow_id)


@pytest.fixture
def runtime(context, memory_store):
    from modules.workflow.testing.runtime import Runtime

    return Runtime(memory_store, context, Mock())


@pytest.fixture
def postgres_store(context, migrated_schema_dsn):
    from modules.project.testing.registry import register_context
    from modules.workflow.infrastructure.managed_report_storage import ManagedReportStorage

    register_context(migrated_schema_dsn, context)
    return ManagedReportStorage(migrated_schema_dsn)
