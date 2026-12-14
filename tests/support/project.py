"""Project-side setup for integration tests that need a persisted workflow."""
def register_workflow(schema_dsn):
    from tests.support.migrations import migrate_postgres
    from modules.project.testing.registration import workflow_context
    from modules.project.testing.registry import ProjectRegistry

    registry = ProjectRegistry(schema_dsn)
    migrate_postgres(schema_dsn)
    context = workflow_context()
    registry.register(context.project, context.workflow_id)
    return context
