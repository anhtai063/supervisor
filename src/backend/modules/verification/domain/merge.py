"""Invariants shared by merge dispatch and read-only recovery."""
from modules.policy.domain.task_manifest import FULL_OID


def require_scope(original, live, policy, registration):
    if (not policy or not policy.auto_merge or policy.mode not in ("direct", "integration")
            or policy.main_branch != registration.git_branch
            or policy.review_branch != original["target_branch"]
            or (policy.mode == "direct") != (policy.review_branch == policy.main_branch)
            or original["release"] != {"revision": policy.revision, "main": policy.main_branch,
                                       "verification_branch": registration.git_branch,
                                       "mode": policy.mode, "automatic": True}):
        raise ValueError("release policy mismatch")
    for field in ("review_marker", "repository_id", "pull_number", "project_id", "workflow_id",
                  "branch", "head_sha", "base_sha", "target_branch", "request_id", "release"):
        if live[field] != original[field]:
            raise ValueError("stale review")
    if live["status"] in ("changes_requested", "self_reviewed"):
        raise ValueError("approval unavailable")
    return live["status"] == "approved" and any(
        item["state"] == "approved" for item in live["reviews"]
    )


def verified_commit(commit, sha, base, tree):
    if (not FULL_OID.fullmatch(sha) or commit["sha"] != sha
            or [parent["sha"] for parent in commit["parents"]] != [base]
            or commit["tree"]["sha"] != tree or not FULL_OID.fullmatch(tree)):
        raise ValueError("unverified release commit")
    return sha
