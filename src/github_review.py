"""Read GitHub pull request reviews for one managed workflow."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from git_branch import valid_branch
from task_manifest import FULL_OID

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


class GitHubReview:
    def __init__(self, config: dict):
        self.repository_id = config["repository_id"]
        self.installation_id = config["installation_id"]
        self.client_id = config["client_id"]
        reviewers = config["reviewer_ids"]
        self.allow_author_self_review = config.get("allow_author_self_review", False)
        if (any(type(value) is not int or value <= 0
                for value in (self.repository_id, self.installation_id))
                or not isinstance(self.client_id, str)
                or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", self.client_id)
                or type(self.allow_author_self_review) is not bool
                or not isinstance(reviewers, list) or not reviewers
                or any(type(user_id) is not int or user_id <= 0 for user_id in reviewers)):
            raise ValueError("invalid GitHub review configuration")
        self.target_branch = config.get("target_branch")
        if "target_branch" in config and (
            not isinstance(self.target_branch, str)
            or not valid_branch(self.target_branch)
            or self.target_branch == "HEAD"
        ):
            raise ValueError("invalid GitHub review target_branch")
        key_path = Path(config["private_key_file"])
        if not key_path.is_absolute():
            raise ValueError("GitHub App key path must be absolute")
        self._key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
        if not isinstance(self._key, rsa.RSAPrivateKey) or self._key.key_size < 2048:
            raise ValueError("GitHub App requires an RSA private key of at least 2048 bits")
        self.reviewer_ids = frozenset(reviewers)
        self._lock = threading.Lock()
        self._token = ""
        self._refresh_after = 0.0

    def _installation_token(self, client: httpx.Client) -> str:
        with self._lock:
            if time.monotonic() >= self._refresh_after:
                now = int(time.time())
                claims = json.dumps({"iat": now - 60, "exp": now + 480, "iss": self.client_id}).encode()
                unsigned = _encode(b'{"alg":"RS256","typ":"JWT"}') + "." + _encode(claims)
                signature = self._key.sign(unsigned.encode(), padding.PKCS1v15(), hashes.SHA256())
                response = client.post(
                    f"/app/installations/{self.installation_id}/access_tokens",
                    headers={"Authorization": f"Bearer {unsigned}.{_encode(signature)}"},
                    json={"repository_ids": [self.repository_id],
                          "permissions": {"pull_requests": "read"}},
                )
                response.raise_for_status()
                self._token = response.json()["token"]
                self._refresh_after = time.monotonic() + 300
            return self._token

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

    def read(self, context, number: int, evidence: dict) -> dict:
        match = _REMOTE.fullmatch(context.project.git_remote)
        if match is None or number < 1:
            raise ValueError("GitHub review requires a configured HTTPS repository and PR number")
        repo = match[1]
        path = f"/repos/{repo}/pulls/{number}"
        target = self.target_branch if self.target_branch is not None else context.project.git_branch
        try:
            with httpx.Client(base_url=_API, timeout=8, trust_env=False, headers={
                "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
            }) as client:
                client.headers["Authorization"] = f"Bearer {self._installation_token(client)}"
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
                digest = hashlib.sha256(json.dumps(subject, sort_keys=True).encode()).hexdigest()
                marker = f"<!-- supervisor-review: {digest} -->"
                decisions = self._reviews(client, path, revision, marker)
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

    def _reviews(self, client, path, revision, marker):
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
            and marker in (review.get("body") or "").splitlines()
        ]
        if author_review is not None:
            decisions.append(author_review)
        return decisions


def load_github_reviews(path: str) -> dict[UUID, GitHubReview]:
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(config, dict) or not config:
        raise ValueError("GitHub review config must map workflow IDs")
    reviews = {}
    for workflow_id, settings in config.items():
        workflow = UUID(workflow_id)
        if workflow in reviews:
            raise ValueError("duplicate GitHub review workflow")
        reviews[workflow] = GitHubReview(settings)
    return reviews
