"""Coordinate a human GitHub decision against a published preflight snapshot."""
from __future__ import annotations

from modules.project.application.project_routing import ProjectWorkflow


class ChangeReview:
    def __init__(self, submissions, github, recent):
        self.submissions = submissions
        self.github = github
        self.recent = recent

    def integration(self, project, workflow):
        integration = self.submissions.integrations.get(workflow)
        if integration is None or self.submissions.registry.get_workflow(project, workflow) is None:
            raise ValueError("unknown review workflow")
        return integration

    def list_requests(self, project, workflow):
        self.integration(project, workflow)
        return self.recent(project, workflow)

    def context(self, key):
        project, workflow, request = key
        integration = self.integration(project, workflow)
        registry, preflight = self.submissions.registry, self.submissions.preflight
        result = preflight.queue.submission_status(key)
        published = result.get("review") or {}
        if result["status"] != "finished" or published.get("status") != "ready":
            raise ValueError("review not published")
        original = published["context"]

        def current():
            registration = registry.get_workflow(project, workflow)
            target = registry.get_review_branch(project)
            if registration is None or target is None:
                raise ValueError("review configuration missing")
            scope = ProjectWorkflow(registration, workflow)
            evidence = preflight.review_evidence(scope, request, original["task_id"], original["manifest_revision"])
            return scope, target, evidence

        scope, target, evidence = current()
        live = integration.read(scope, original["pull_number"], evidence, review_branch=target)
        if (live["review_marker"] != original["review_marker"]
                or current() != (scope, target, evidence)):
            raise ValueError("review has changed")
        return live

    def decide(self, key, marker, token, reviewer, event, comment, authorize):
        if event not in ("APPROVE", "REQUEST_CHANGES"):
            raise ValueError("invalid review event")
        if (not isinstance(comment, str) or len(comment) > 3000
                or "supervisor-review:" in comment.lower()
                or (event == "REQUEST_CHANGES" and not comment.strip())):
            raise ValueError("invalid review comment")
        integration = self.integration(*key[:2])
        if reviewer not in integration.reviewer_ids or self.github.identity(token)["id"] != reviewer:
            raise ValueError("invalid reviewer")
        context = self.context(key)
        if marker != context["review_marker"]:
            raise ValueError("stale review")
        self.github.check_pull(token, reviewer, context)
        # The user-side pull lookup may have taken time. Check the original
        # credential, STOP generation, target and exact reviewed revision again.
        if self.context(key)["review_marker"] != marker:
            raise ValueError("stale review")
        if not authorize() or reviewer not in self.integration(*key[:2]).reviewer_ids:
            raise PermissionError("authorization expired")
        body = (comment.strip() + "\n\n" + marker).lstrip()
        review_id = self.github.publish(token, context, event, body)
        observed = self.context(key)
        expected = "approved" if event == "APPROVE" else "changes_requested"
        if not any(item["review_id"] == review_id and item["reviewer_id"] == reviewer
                   and item["state"] == expected for item in observed["reviews"]):
            raise ValueError("review not confirmed")
        return observed
