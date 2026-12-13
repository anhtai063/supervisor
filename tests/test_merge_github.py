"""Run GitHub merge and reconciliation against an in-memory HTTP provider."""
from contextlib import contextmanager
import json
from types import SimpleNamespace

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from modules.project.domain.registration import ReleasePolicy, ReviewBranch
from modules.verification.application.merge import MergeWorker
from modules.verification.infrastructure.github_merge import Repository
from modules.verification.infrastructure.github_review import GitHubReview, PullRevision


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


@pytest.mark.parametrize("override", [
    {"enforcement": "evaluate"}, {"target": "tag"}, {"rules": [{"type": "creation"}]},
    {"conditions": {"ref_name": {"include": ["~ALL"], "exclude": ["refs/heads/main"]}}},
    {"bypass_actors": [{"actor_type": "Integration", "actor_id": 11}]},
    {"bypass_actors": [{"actor_type": "Team", "actor_id": 17}]},
])
def test_server_restriction_fails_closed(override):
    github = GitHub()
    github.rules["/rulesets/1"].update(override)
    with github.repository() as repo, pytest.raises(ValueError, match="restricted"):
        repo.prepare()
    assert github.writes == []


@pytest.mark.parametrize("key,override", [
    ("enforce_admins", {"enabled": False}),
    ("allow_force_pushes", {"enabled": True}),
    ("allow_deletions", {"enabled": True}),
    ("required_status_checks", {"strict": False}),
    ("required_status_checks", {"contexts": []}),
    ("required_pull_request_reviews", {"dismiss_stale_reviews": False}),
    ("required_pull_request_reviews", {"required_approving_review_count": 0}),
    ("required_pull_request_reviews", {"bypass_pull_request_allowances": {"apps": [{"id": 11}]}}),
])
def test_missing_strict_protection_prevents_dispatch(key, override):
    github = GitHub()
    github.protection[key].update(override)
    with github.repository() as repo, pytest.raises(ValueError, match="required"):
        repo.prepare()
    assert github.writes == []


@pytest.mark.parametrize("tip", ["main", "release/review"])
def test_either_base_moving_blocks_dispatch(tip):
    github = GitHub()
    github.tips[tip] = MERGED
    with github.repository() as repo, pytest.raises(ValueError, match="base moved"):
        repo.prepare()
    assert github.writes == []


@pytest.mark.parametrize("change", [
    {"sha": BASE}, {"parents": [{"sha": HEAD}]}, {"parents": [{"sha": BASE}, {"sha": HEAD}]},
    {"tree": {"sha": "short"}},
])
def test_candidate_must_be_exact_single_commit(change):
    github = GitHub()
    github.commits[HEAD].update(change)
    with github.repository() as repo, pytest.raises(ValueError, match="unverified"):
        repo.prepare()
    assert github.writes == []


@pytest.mark.parametrize("tamper", ["target", "head", "source_repo", "target_repo", "tree", "parent", "tip"])
def test_recovery_rejects_substituted_commit_or_pull(tamper):
    github = GitHub()
    with github.repository() as repo:
        tree = repo.prepare()
        assert repo.merged_commit(tree) is None
        assert repo.merge() == MERGED
        if tamper == "target":
            github.pull["base"]["ref"] = "main"
        elif tamper == "head":
            github.pull["head"]["sha"] = BASE
        elif tamper in ("source_repo", "target_repo"):
            github.pull["head" if tamper == "source_repo" else "base"]["repo"]["id"] = 101
        elif tamper == "tree":
            github.commits[MERGED]["tree"]["sha"] = BASE
        elif tamper == "parent":
            github.commits[MERGED]["parents"][0]["sha"] = HEAD
        else:
            github.tips[github.target] = HEAD
        with pytest.raises(ValueError):
            repo.merged_commit(tree)
    assert github.writes == ["PUT"]


@pytest.mark.parametrize("mode,lost", [
    ("direct", None), ("direct", "PUT"), ("integration", None), ("integration", "PUT"), ("integration", "PATCH"),
])
def test_worker_reconciles_lost_responses_without_repeating_writes(mode, lost):
    github = GitHub(mode)
    github.lose_response = lost
    original = github.original
    project = SimpleNamespace(git_branch="main")
    registry = SimpleNamespace(
        get_workflow=lambda *_: project, get_review_branch=lambda *_: ReviewBranch(github.target, 2),
        get_release_policy=lambda *_: ReleasePolicy(github.target, "main", mode, True, 8),
    )
    review = SimpleNamespace(
        read=lambda *a, **kw: {**original, "status": "approved", "reviews": [{"state": "approved"}]},
        confirm_merged_reviews=lambda *a: True,
    )
    evidence = {**original, "commit": HEAD}
    submissions = SimpleNamespace(registry=registry, integrations={"workflow": review},
                                  preflight=SimpleNamespace(validate_evidence=lambda *_: evidence))
    app = SimpleNamespace(repository=lambda *_: github.repository(1))
    promoter = SimpleNamespace(repository=lambda *_: github.repository(2))
    worker = MergeWorker(submissions, None, {"workflow": (app, "main", github.target, promoter)})
    state = {"state": "waiting"}

    def save(next_state, *, dispatch=False):
        assert dispatch == (next_state["state"] in ("dispatching", "promoting"))
        state.clear()
        state.update(next_state)

    args = (("project", "workflow", "request"), original, state, save)
    if lost:
        with pytest.raises(httpx.ReadTimeout):
            worker.advance(*args)
        assert state["state"] == ("dispatching" if lost == "PUT" else "promoting")
    worker.advance(*args)
    assert (state["state"], state["sha"], state["tree"]) == ("completed", MERGED, TREE)
    assert github.writes == (["PUT"] if mode == "direct" else ["PUT", "PATCH"])
    assert github.tips["main"] == MERGED


def test_same_head_changes_requested_veto_survives_a_new_request(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = tmp_path / "key.pem"
    pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption()))
    reviewer = GitHubReview({"client_id": "example", "repository_id": 100, "installation_id": 1,
                             "private_key_file": str(pem), "reviewer_ids": [1, 2]})
    revision = PullRevision("feature/example", HEAD, "main", BASE, 3)
    old, new = "<!-- supervisor-review: old -->", "<!-- supervisor-review: new -->"
    reviews = [
        {"id": 1, "user": {"id": 1}, "state": "CHANGES_REQUESTED", "body": old, "commit_id": HEAD},
        {"id": 2, "user": {"id": 2}, "state": "APPROVED", "body": new, "commit_id": HEAD},
    ]
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=reviews))
    with httpx.Client(transport=transport, base_url="https://api.github.com") as client:
        def states():
            return {d["state"] for d in reviewer._reviews(client, PATH + "/pulls/12", revision, new, veto_all=True)}

        assert states() == {"changes_requested", "approved"}
        reviews[0]["body"] = ""
        assert states() == {"changes_requested", "approved"}
        manual = reviewer._reviews(client, PATH + "/pulls/12", revision, new)
        assert [item["state"] for item in manual] == ["approved"]
        reviews[0]["commit_id"] = BASE
        assert states() == {"approved"}
        reviews[0]["commit_id"] = HEAD
        reviews.append({**reviews[0], "id": 3, "state": "DISMISSED"})
        assert states() == {"approved"}

def test_only_named_developer_teams_may_update_task_refs():
    github = GitHub()
    github.rules["/rulesets/1"]["bypass_actors"] = [{"actor_type": "Team", "actor_id": 17}]
    with github.repository() as repo:
        repo.teams = frozenset({17})
        assert repo.prepare() == TREE
        github.rules["/rulesets/1"]["bypass_actors"].append({"actor_type": "Integration", "actor_id": 11})
        with pytest.raises(ValueError, match="restricted"):
            repo.prepare()
    assert not github.writes
