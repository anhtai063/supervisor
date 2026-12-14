"""Read-only evidence for a pinned GitHub-hosted merge workflow."""
import base64
from contextlib import contextmanager
import hashlib
import re

import httpx

from modules.verification.infrastructure.github_merge import Repository
from modules.verification.infrastructure.github_review import PatReview, _API, _REMOTE


class ActionsRepository(Repository):
    def allowed_exception(self, actor):
        # No integration (including GitHub Actions) can bypass the ref fence.
        return actor["actor_type"] == "Team" and actor["actor_id"] in self.teams

    def merge(self):
        raise ValueError("only the trusted workflow may merge")

    def promote(self, sha):
        raise ValueError("promotion unavailable")


class ActionsReader:
    def __init__(self, review, config):
        self.review = review
        self.digest = config["workflow_sha256"]
        self.ruleset = config["ref_ruleset_id"]
        self.teams = frozenset(config.get("developer_team_ids", ()))
        if (not isinstance(review, PatReview) or not review.allow_pr_submission
                or not re.fullmatch("[0-9a-f]{64}", self.digest)
                or any(type(item) is not int or item <= 0 for item in (*self.teams, self.ruleset))):
            raise ValueError("invalid Actions configuration")

    @contextmanager
    def repository(self, project, original):
        remote = _REMOTE.fullmatch(project.git_remote)
        if not remote or original["repository_id"] != self.review.repository_id:
            raise ValueError("repository mismatch")
        path = "/repos/" + remote[1]
        with httpx.Client(base_url=_API, timeout=10, trust_env=False) as client:
            self.review._authorize(client, path)
            repo = ActionsRepository(client, path, original, self.ruleset, None, self.teams)
            if repo.get("")["default_branch"] != original["target_branch"]:
                raise ValueError("not the default branch")
            for sha in (original["base_sha"], original["head_sha"]):
                if not re.fullmatch("[0-9a-f]{40}", sha):
                    raise ValueError("invalid commit")
                blob = repo.get("/contents/.github/workflows/supervisor-merge.yml?ref=" + sha)
                if (blob["type"] != "file" or blob["encoding"] != "base64"
                        or hashlib.sha256(base64.b64decode(blob["content"])).hexdigest() != self.digest):
                    raise ValueError("untrusted workflow")
            yield repo
