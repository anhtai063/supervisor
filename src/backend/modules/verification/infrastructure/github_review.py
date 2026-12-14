"""Read GitHub reviews and optionally submit pull requests for one managed workflow."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from modules.project.domain.registration import ReviewBranch
from modules.policy.domain.task_manifest import FULL_OID

_REMOTE = re.compile(r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9][A-Za-z0-9_.-]*)\.git")
_API = "https://api.github.com"
_ACTIONS = {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}


def _encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


@dataclass(frozen=True, slots=True)
class PullRevision:
    branch: str
    head: str
    target: str
    base: str
    author: int


class _PullRequests(ABC):
    def __init__(self, config):
        self.repository_id = config["repository_id"]
        reviewers = config["reviewer_ids"]
        self.allow_author_self_review = config.get("allow_author_self_review", False)
        self.allow_pr_submission = config.get("allow_pr_submission", False)
        if (type(self.repository_id) is not int or self.repository_id <= 0
                or type(self.allow_author_self_review) is not bool
                or type(self.allow_pr_submission) is not bool
                or not isinstance(reviewers, list) or not reviewers
                or any(type(user_id) is not int or user_id <= 0 for user_id in reviewers)):
            raise ValueError("invalid GitHub review configuration")
        self.reviewer_ids = frozenset(reviewers)

    @abstractmethod
    def _authorize(self, client, path, *, write=False):
        """Bind this short-lived client to the configured review credential."""

    @staticmethod
    def _branch_tip(client, path, branch):
        response = client.get(f"{path}/git/ref/heads/{branch}")
        response.raise_for_status()
        ref = response.json()
        if ref["ref"] != f"refs/heads/{branch}" or ref["object"]["type"] != "commit":
            raise ValueError("GitHub branch ref is outside the configured review scope")
        return ref["object"]["sha"]

    def _open_pull(self, client, path, repo, branch, target):
        response = client.get(f"{path}/pulls", params={
            "state": "open", "head": f"{repo.split('/')[0]}:{branch}", "base": target, "per_page": 2,
        })
        response.raise_for_status()
        pulls = response.json()
        if len(pulls) > 1:
            raise ValueError("multiple open GitHub pull requests match the configured branches")
        return pulls[0]["number"] if pulls else None

    def submit(self, context, evidence, review_branch, recheck):
        match = _REMOTE.fullmatch(context.project.git_remote)
        if not self.allow_pr_submission or match is None or evidence["branch"] == review_branch.name:
            raise ValueError("GitHub pull request submission is unavailable for this workflow")
        repo, branch, target = match[1], evidence["branch"], review_branch.name
        path = f"/repos/{repo}"
        try:
            with httpx.Client(base_url=_API, timeout=8, trust_env=False, headers={
                "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
            }) as client:
                self._authorize(client, path, write=True)
                repository = client.get(path)
                repository.raise_for_status()
                if repository.json()["id"] != self.repository_id:
                    raise ValueError("GitHub repository does not match the installed repository")
                if self._branch_tip(client, path, branch) != evidence["commit"]:
                    raise ValueError("the source branch tip requires new preflight")
                number = self._open_pull(client, path, repo, branch, target)
                base = self._branch_tip(client, path, target)
                if number is None:
                    recheck()
                    try:
                        response = client.post(f"{path}/pulls", json={
                            "head": branch, "base": target, "title": f"Review {evidence['task_id']}",
                            "body": f"Supervisor MCP v2 preflight request: `{evidence['request_id']}`.",
                            "draft": False,
                        })
                        response.raise_for_status()
                        number = response.json()["number"]
                    except httpx.HTTPError:
                        # The provider may have accepted the POST before the response was lost.
                        number = self._open_pull(client, path, repo, branch, target)
                        if number is None:
                            raise
                pull_path = f"{path}/pulls/{number}"
                revision = self._revision(client, pull_path, repo, number, target)
                if (revision.branch, revision.head) != (branch, evidence["commit"]):
                    raise ValueError("the current GitHub branch and SHA require matching preflight")
                if revision.base != base:
                    recheck()
                    response = client.patch(pull_path, json={"base": target})
                    response.raise_for_status()
                result = self.read(context, number, evidence, review_branch=review_branch)
                if (self._branch_tip(client, path, branch) != evidence["commit"]
                        or self._branch_tip(client, path, target) != result["base_sha"]):
                    raise ValueError("GitHub branch tip changed during pull request submission")
                recheck()
                return result
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (401, 403, 422):
                raise ValueError("GitHub rejected PR submission; check permissions and branch state") from None
            raise ValueError("GitHub pull request submission API is unavailable") from None
        except (httpx.HTTPError, KeyError, TypeError, json.JSONDecodeError):
            raise ValueError("GitHub pull request submission API is unavailable") from None

    def _revision(self, client, path, repo, number, target) -> PullRevision:
        response = client.get(path)
        response.raise_for_status()
        pull = response.json()
        head, base = pull["head"], pull["base"]
        if (pull["number"] != number or pull["state"] != "open" or pull["draft"]
                or base["ref"] != target or any(
                    (ref.get("repo") or {}).get("id") != self.repository_id
                    or (ref.get("repo") or {}).get("full_name", "").lower() != repo.lower()
                    or not FULL_OID.fullmatch(ref["sha"])
                    for ref in (head, base)
                )):
            raise ValueError("GitHub pull request is outside the configured review scope")
        return PullRevision(head["ref"], head["sha"], base["ref"], base["sha"], pull["user"]["id"])

    def read(self, context, number: int, evidence: dict, *, review_branch: ReviewBranch | None = None) -> dict:
        match = _REMOTE.fullmatch(context.project.git_remote)
        if match is None or number < 1:
            raise ValueError("GitHub review requires a configured HTTPS repository and PR number")
        repo = match[1]
        path = f"/repos/{repo}/pulls/{number}"
        target = review_branch.name if review_branch is not None else context.project.git_branch
        try:
            with httpx.Client(base_url=_API, timeout=8, trust_env=False, headers={
                "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
            }) as client:
                self._authorize(client, f"/repos/{repo}")
                revision = self._revision(client, path, repo, number, target)
                if (revision.branch, revision.head) != (evidence["branch"], evidence["commit"]):
                    raise ValueError("the current GitHub branch and SHA require matching preflight")
                subject = {
                    "repository_id": self.repository_id, "pull_number": number,
                    "project_id": str(context.project.id), "workflow_id": str(context.workflow_id),
                    "branch": revision.branch, "head_sha": revision.head,
                    "target_branch": revision.target, "base_sha": revision.base,
                    **{key: evidence[key] for key in (
                        "request_id", "profile", "task_id", "task_revision", "manifest_revision", "manifest_digest",
                    )},
                }
                if "release" in evidence:
                    subject["release"] = evidence["release"]
                if review_branch is not None:
                    subject["review_branch_revision"] = review_branch.revision
                digest = hashlib.sha256(json.dumps(subject, sort_keys=True).encode()).hexdigest()
                marker = f"<!-- supervisor-review: {digest} -->"
                decisions = self._reviews(client, path, revision, marker, veto_all=bool(evidence.get("release", {}).get("automatic")))
                if revision != self._revision(client, path, repo, number, target):
                    raise ValueError("GitHub revision changed during review lookup")
        except (httpx.HTTPError, KeyError, TypeError, json.JSONDecodeError):
            raise ValueError("GitHub review API is unavailable") from None
        states = {decision["state"] for decision in decisions}
        status = ("changes_requested" if "changes_requested" in states
                  else "approved" if "approved" in states
                  else "self_reviewed" if "self_reviewed" in states else "pending")
        return {
            **subject, "criteria": evidence["criteria"], "status": status, "review_marker": marker,
            "pull_url": f"https://github.com/{repo}/pull/{number}",
            "diff_url": f"https://github.com/{repo}/compare/{revision.base}...{revision.head}",
            "reviews": decisions,
        }

    def confirm_merged_reviews(self, context, original, expected):
        """Re-check the same human reviews before promoting a closed PR."""
        match = _REMOTE.fullmatch(context.project.git_remote)
        if match is None or original["repository_id"] != self.repository_id:
            return False
        path = f"/repos/{match[1]}/pulls/{original['pull_number']}"
        with httpx.Client(base_url=_API, timeout=8, trust_env=False) as client:
            self._authorize(client, f"/repos/{match[1]}")
            pull = client.get(path).raise_for_status().json()
            if not pull["merged"] or pull["head"]["sha"] != original["head_sha"]:
                return False
            revision = PullRevision(original["branch"], original["head_sha"], original["target_branch"],
                                    original["base_sha"], pull["user"]["id"])
            decisions = self._reviews(client, path, revision, original["review_marker"], veto_all=True)
            return (decisions == expected and any(item["state"] == "approved" for item in decisions)
                    and all(item["state"] != "changes_requested" for item in decisions))

    def _reviews(self, client, path, revision, marker, *, veto_all=False):
        latest = {}
        author_review = None
        # GitHub returns reviews chronologically. Unbound and dismissed decisions cannot revive
        # an older approval from the same reviewer.
        for page in range(1, 6):
            response = client.get(f"{path}/reviews", params={"per_page": 100, "page": page})
            response.raise_for_status()
            for review in response.json():
                user = (review.get("user") or {}).get("id")
                if user not in self.reviewer_ids:
                    continue
                if user == revision.author:
                    if (self.allow_author_self_review and review["state"] == "COMMENTED"
                            and review["commit_id"] == revision.head
                            and marker in (review.get("body") or "").splitlines()):
                        author_review = {"review_id": review["id"], "reviewer_id": user, "state": "self_reviewed"}
                elif review["state"] in _ACTIONS:
                    latest[user] = review
            if "next" not in response.links:
                break
        else:
            raise ValueError("too many GitHub reviews to establish a current decision")
        decisions = [
            {"review_id": review["id"], "reviewer_id": user, "state": review["state"].lower()}
            for user, review in latest.items()
            if review["state"] != "DISMISSED" and review["commit_id"] == revision.head
            and (marker in (review.get("body") or "").splitlines()
                 or (veto_all and review["state"] == "CHANGES_REQUESTED"))
        ]
        if author_review is not None:
            decisions.append(author_review)
        return decisions


class GitHubReview(_PullRequests):
    def __init__(self, config: dict):
        super().__init__(config)
        if config.get("auth", "app") != "app" or "token_file" in config:
            raise ValueError("expected GitHub App credentials")
        self.installation_id = config["installation_id"]
        self.client_id = config["client_id"]
        if (type(self.installation_id) is not int or self.installation_id <= 0
                or not isinstance(self.client_id, str)
                or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", self.client_id)):
            raise ValueError("invalid GitHub review configuration")
        key_path = Path(config["private_key_file"])
        if not key_path.is_absolute():
            raise ValueError("GitHub App key path must be absolute")
        self._key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
        if not isinstance(self._key, rsa.RSAPrivateKey) or self._key.key_size < 2048:
            raise ValueError("GitHub App requires an RSA private key of at least 2048 bits")
        self._lock = threading.Lock()
        self._tokens = {}

    def verify_identity(self, client, headers):
        # Normal review tokens are scoped to the configured installation and repo.
        return None

    @staticmethod
    def token_permissions(write):
        return {"pull_requests": "write", "contents": "read"} if write else {"pull_requests": "read"}

    def _installation_token(self, client: httpx.Client, *, write: bool = False) -> str:
        if write and not self.allow_pr_submission:
            raise ValueError("GitHub pull request submission is disabled")
        permissions = self.token_permissions(write)
        with self._lock:
            token, refresh_after = self._tokens.get(write, ("", 0.0))
            if time.monotonic() >= refresh_after:
                now = int(time.time())
                claims = json.dumps({"iat": now - 60, "exp": now + 480, "iss": self.client_id}).encode()
                unsigned = _encode(b'{"alg":"RS256","typ":"JWT"}') + "." + _encode(claims)
                signature = self._key.sign(unsigned.encode(), padding.PKCS1v15(), hashes.SHA256())
                jwt = {"Authorization": f"Bearer {unsigned}.{_encode(signature)}"}
                self.verify_identity(client, jwt)
                response = client.post(
                    f"/app/installations/{self.installation_id}/access_tokens",
                    headers=jwt,
                    json={"repository_ids": [self.repository_id],
                          "permissions": permissions},
                )
                response.raise_for_status()
                token = response.json()["token"]
                self._tokens[write] = (token, time.monotonic() + 300)
            return token

    def _authorize(self, client, path, *, write=False):
        client.headers["Authorization"] = f"Bearer {self._installation_token(client, write=write)}"


class PatReview(_PullRequests):
    """Use a dedicated GitHub account for PR submission, never for human decisions."""

    installation_id = client_id = None

    def __init__(self, config):
        super().__init__(config)
        self.owner_id = config.get("owner_id")
        allowed = {"auth", "repository_id", "reviewer_ids", "allow_pr_submission", "owner_id", "token_file"}
        if (config.get("auth") != "pat" or config.keys() - allowed
                or type(self.owner_id) is not int or self.owner_id <= 0 or self.owner_id in self.reviewer_ids
                or not isinstance(config.get("token_file"), str) or not Path(config["token_file"]).is_absolute()):
            raise ValueError("invalid GitHub PAT configuration")
        self._token_file = Path(config["token_file"])
        self._token()

    def _token(self):
        # Re-read on every connection so revocation and rotation need no service restart.
        try:
            token = self._token_file.read_text(encoding="ascii").strip()
        except (OSError, UnicodeError):
            raise ValueError("GitHub PAT unavailable") from None
        if not re.fullmatch(r"github_pat_[A-Za-z0-9_]{16,255}", token):
            raise ValueError("expected a fine-grained GitHub PAT")
        return token

    def _authorize(self, client, path, *, write=False):
        if write and not self.allow_pr_submission:
            raise ValueError("GitHub pull request submission is disabled")
        client.headers["Authorization"] = f"Bearer {self._token()}"
        if client.get("/user").raise_for_status().json()["id"] != self.owner_id:
            raise ValueError("GitHub PAT account mismatch")
        # The submit path checks the repository itself before the first branch lookup.
        if not write and client.get(path).raise_for_status().json()["id"] != self.repository_id:
            raise ValueError("GitHub PAT repository mismatch")


def load_github_reviews(path: str) -> dict[UUID, GitHubReview | PatReview]:
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(config, dict) or not config:
        raise ValueError("GitHub review config must map workflow IDs")
    reviews = {}
    for workflow_id, settings in config.items():
        workflow = UUID(workflow_id)
        if workflow in reviews:
            raise ValueError("duplicate GitHub review workflow")
        reviews[workflow] = PatReview(settings) if settings.get("auth") == "pat" else GitHubReview(settings)
    for integration in reviews.values():
        if isinstance(integration, PatReview) and any(
                integration.repository_id == other.repository_id and integration.owner_id in other.reviewer_ids
                for other in reviews.values()):
            raise ValueError("GitHub PAT owner cannot be a reviewer for that repository")
    return reviews
