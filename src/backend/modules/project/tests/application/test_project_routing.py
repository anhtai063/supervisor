import pytest

from modules.project.application.project_routing import ProjectScope, ProjectWorkflow


async def test_scope_rejects_wrong_role_and_workflow_without_disclosing_which(memory_directory):
    case = memory_directory
    scope = ProjectScope(case.directory)
    principal = scope.authenticate(case.token)
    assert principal is not None
    assert await scope.resolve(principal, case.workflow, "agent") == ProjectWorkflow(case.project, case.workflow)
    for workflow, role in ((case.workflow, "reviewer"), (case.sibling, "agent")):
        with pytest.raises(ValueError, match="^workflow is unavailable$"):
            await scope.resolve(principal, workflow, role)
