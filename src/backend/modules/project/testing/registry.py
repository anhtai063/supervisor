"""Integration test bindings for project registry."""

from modules.project.infrastructure.project_registry import ProjectRegistry

from .registration import example_project

__all__ = ["ProjectRegistry", "register_context", "registry_with_projects"]


def register_context(dsn, context):
    ProjectRegistry(dsn).register(context.project, context.workflow_id)


def registry_with_projects(dsn, migrate, projects):
    registry = ProjectRegistry(dsn)
    migrate(dsn)
    for project, workflow in projects:
        registry.register(example_project(project), workflow)
    return registry
