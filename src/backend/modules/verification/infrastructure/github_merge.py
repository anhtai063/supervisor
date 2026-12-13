"""Separate installation identity. Only the merge worker loads its private key."""
from contextlib import contextmanager
from urllib.parse import quote

import httpx

from modules.verification.domain.merge import verified_commit
from modules.verification.infrastructure.github_review import GitHubReview, _API, _REMOTE


class MergeApp(GitHubReview):
    def __init__(self, config):
        super().__init__(config)
        self.ruleset_id = config["ref_ruleset_id"]
        self.app_id = config["app_id"]
        self.teams = frozenset(config.get("developer_team_ids", ()))
        if any(type(value) is not int or value <= 0 for value in self.teams):
            raise ValueError("invalid developer team policy")
        if any(type(x) is not int or x <= 0 for x in (self.ruleset_id, self.app_id)):
            raise ValueError("invalid ref restriction")

    def verify_identity(self, client, headers):
        if client.get("/app", headers=headers).raise_for_status().json()["id"] != self.app_id:
            raise ValueError("GitHub App identity mismatch")

    @staticmethod
    def token_permissions(write):
        return {"pull_requests": "read", "contents": "write", "administration": "read"}

    @contextmanager
    def repository(self, project, original):
        remote = _REMOTE.fullmatch(project.git_remote)
        if not remote or original["repository_id"] != self.repository_id:
            raise ValueError("wrong installation")
        with httpx.Client(base_url=_API, timeout=10, trust_env=False) as client:
            token = self._installation_token(client)
            client.headers["Authorization"] = "Bearer " + token
            path = "/repos/" + remote[1]
            if client.get(path).raise_for_status().json()["id"] != self.repository_id:
                raise ValueError("repository mismatch")
            yield Repository(client, path, original, self.ruleset_id, self.app_id, self.teams)


class Repository:
    def __init__(self, client, path, original, ruleset_id, app_id, teams=frozenset()):
        self.teams = teams
        self.ruleset_id, self.app_id = ruleset_id, app_id
        self.client, self.path, self.original = client, path, original
        self.pull = "/pulls/" + str(original["pull_number"])

    def get(self, suffix):
        return self.client.get(self.path + suffix).raise_for_status().json()

    def tip(self, branch):
        return GitHubReview._branch_tip(self.client, self.path, quote(branch, safe="/"))

    def allowed_exception(self, actor):
        if actor["actor_type"] == "Team":
            return actor["actor_id"] in self.teams
        return actor["actor_type"] == "Integration" and actor["actor_id"] != self.app_id

    def protection(self, branch, *, review):
        # Repository restriction covers every other ref even if a PR is retargeted
        # in the interval between our last read and GitHub processing the PUT.
        scope = self.get("/rulesets/" + str(self.ruleset_id))
        if (scope["target"] != "branch" or scope["enforcement"] != "active"
                or scope["conditions"] != {"ref_name": {"include": ["~ALL"], "exclude": ["refs/heads/" + branch]}}
                or not any(rule["type"] == "update" for rule in scope["rules"])
                or any(not self.allowed_exception(actor) for actor in scope["bypass_actors"])):
            raise ValueError("merge installation is not restricted to target")
        rules = self.get("/branches/" + quote(branch, safe="") + "/protection")
        if (not rules.get("enforce_admins", {}).get("enabled")
                or rules.get("allow_force_pushes", {}).get("enabled")
                or rules.get("allow_deletions", {}).get("enabled")):
            raise ValueError("branch protection required")
        if review:
            approvals = rules.get("required_pull_request_reviews") or {}
            checks = rules.get("required_status_checks") or {}
            if (not checks.get("strict") or not checks.get("contexts")
                    or not approvals.get("dismiss_stale_reviews")
                    or not approvals.get("required_approving_review_count")
                    or any((approvals.get("bypass_pull_request_allowances") or {}).values())):
                raise ValueError("strict checks and independent approval required")

    def prepare(self):
        o = self.original
        target, main = o["target_branch"], o["release"]["main"]
        self.protection(target, review=True)
        if self.tip(target) != o["base_sha"] or self.tip(main) != o["base_sha"]:
            raise ValueError("release base moved")
        head = self.get("/git/commits/" + o["head_sha"])
        # Single-parent, one-commit candidates make the tested tree the complete merge input.
        tree = head["tree"]["sha"]
        verified_commit(head, o["head_sha"], o["base_sha"], tree)
        return tree

    def merge(self):
        response = self.client.put(self.path + self.pull + "/merge", json={
            "sha": self.original["head_sha"], "merge_method": "squash",
        }).raise_for_status().json()
        if response.get("merged") is not True:
            raise ValueError("merge not confirmed")
        return response["sha"]

    def merged_commit(self, tree):
        pull = self.get(self.pull)
        o = self.original
        if not pull.get("merged"):
            return None
        if (pull["head"]["sha"] != o["head_sha"] or pull["base"]["ref"] != o["target_branch"]
                or pull["head"]["repo"]["id"] != o["repository_id"]
                or pull["base"]["repo"]["id"] != o["repository_id"]):
            raise ValueError("unexpected merged pull")
        sha = pull["merge_commit_sha"]
        if self.tip(o["target_branch"]) != sha:
            raise ValueError("target advanced")
        return verified_commit(self.get("/git/commits/" + sha), sha, o["base_sha"], tree)

    def promote(self, sha):
        branch = quote(self.original["release"]["main"], safe="/")
        self.client.patch(self.path + "/git/refs/heads/" + branch,
                          json={"sha": sha, "force": False}).raise_for_status()
