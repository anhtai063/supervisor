"""Test data shared by project and verification scenarios."""
from uuid import uuid4

from modules.project.domain.registration import ProjectRegistration, ReleasePolicy, ReviewBranch


def review_branch(name: str, revision: int) -> ReviewBranch:
    return ReviewBranch(name, revision)


def release_policy(review_branch, main_branch, mode, auto_merge, revision) -> ReleasePolicy:
    return ReleasePolicy(review_branch, main_branch, mode, auto_merge, revision)


def example_project(project_id) -> ProjectRegistration:
    return ProjectRegistration(
        project_id, f"project-{project_id}", "Project", "", f"https://example.test/{project_id}", "main",
    )


def workflow_context():
    from modules.project.application.project_routing import ProjectWorkflow

    project = ProjectRegistration(uuid4(), "runtime", "Runtime", "", "https://example.org/repo.git", "main")
    return ProjectWorkflow(project, uuid4())
