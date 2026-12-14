"""Run GitHub merge and reconciliation against an in-memory HTTP provider."""
from types import SimpleNamespace

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from modules.project.testing.registration import release_policy, review_branch
from modules.verification.application.merge import MergeWorker
from modules.verification.infrastructure.github_review import GitHubReview, PullRevision
from modules.verification.testing.github import BASE, HEAD, MERGED, PATH, TREE, GitHub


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
        get_workflow=lambda *_: project, get_review_branch=lambda *_: review_branch(github.target, 2),
        get_release_policy=lambda *_: release_policy(github.target, "main", mode, True, 8),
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
