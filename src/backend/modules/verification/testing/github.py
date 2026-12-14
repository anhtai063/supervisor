"""In-memory GitHub HTTP provider for merge and gateway scenarios."""
from contextlib import contextmanager
import json

import httpx

from modules.verification.infrastructure.github_merge import Repository


PATH = "/repos/example/project"
BASE, HEAD, TREE, MERGED = (c * 40 for c in "abcd")


def restriction(branch):
    return {
        "target": "branch", "enforcement": "active",
        "conditions": {"ref_name": {"include": ["~ALL"], "exclude": ["refs/heads/" + branch]}},
        "rules": [{"type": "update"}], "bypass_actors": [],
    }


class GitHub:
    def __init__(self, mode="integration"):
        self.target = "main" if mode == "direct" else "release/review"
        self.original = {
            "head_sha": HEAD, "base_sha": BASE, "repository_id": 100, "pull_number": 12,
            "target_branch": self.target, "branch": "feature/example", "review_branch_revision": 2,
            "project_id": "project", "workflow_id": "workflow", "request_id": "request",
            "task_id": "task", "manifest_revision": 3, "profile": "profile", "manifest_digest": "digest",
            "review_marker": "marker", "status": "pending", "reviews": [],
            "release": {"main": "main", "verification_branch": "main", "mode": mode,
                        "revision": 8, "automatic": True},
        }
        self.rules = {"/rulesets/1": restriction(self.target), "/rulesets/2": restriction("main")}
        self.protection = {
            "enforce_admins": {"enabled": True}, "allow_force_pushes": {"enabled": False},
            "allow_deletions": {"enabled": False},
            "required_status_checks": {"strict": True, "contexts": ["build"]},
            "required_pull_request_reviews": {"dismiss_stale_reviews": True, "required_approving_review_count": 1},
        }
        self.tips = {self.target: BASE, "main": BASE}
        self.commits = {sha: {"sha": sha, "parents": [{"sha": BASE}], "tree": {"sha": TREE}}
                        for sha in (HEAD, MERGED)}
        self.pull = {
            "merged": False, "merge_commit_sha": MERGED, "head": {"sha": HEAD, "repo": {"id": 100}},
            "base": {"ref": self.target, "repo": {"id": 100}},
        }
        self.writes = []
        self.lose_response = None

    def handle(self, request):
        assert request.url.path.startswith(PATH + "/")
        suffix = request.url.path[len(PATH):]
        if request.method == "GET":
            if suffix in self.rules:
                result = self.rules[suffix]
            elif suffix in {"/branches/" + b + "/protection" for b in self.tips}:
                result = self.protection
            elif suffix.startswith("/git/ref/heads/"):
                branch = suffix.removeprefix("/git/ref/heads/")
                result = {"ref": "refs/heads/" + branch, "object": {"type": "commit", "sha": self.tips[branch]}}
            elif suffix.startswith("/git/commits/"):
                result = self.commits[suffix.removeprefix("/git/commits/")]
            else:
                assert suffix == "/pulls/12"
                result = self.pull
        else:
            self.writes.append(request.method)
            if request.method == "PUT":
                assert suffix == "/pulls/12/merge"
                assert json.loads(request.content) == {"sha": HEAD, "merge_method": "squash"}
                self.pull["merged"] = True
                self.tips[self.target] = MERGED
                result = {"merged": True, "sha": MERGED}
            else:
                assert (request.method, suffix) == ("PATCH", "/git/refs/heads/main")
                assert json.loads(request.content) == {"sha": MERGED, "force": False}
                self.tips["main"] = MERGED
                result = {}
            if self.lose_response == request.method:
                raise httpx.ReadTimeout("response lost after write")
        return httpx.Response(200, json=result)

    @contextmanager
    def repository(self, identity=1):
        with httpx.Client(transport=httpx.MockTransport(self.handle), base_url="https://api.github.com") as client:
            yield Repository(client, PATH, self.original, identity, 10 + identity)
