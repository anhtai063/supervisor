"""Repository-scoped read access for the trusted Git connection worker."""
from __future__ import annotations

import json
import re

import httpx

from credential_vault import GitAuth, Secret
from github_app import app_authorization, load_app_key

_REMOTE = re.compile(
    r"https://github\.com(?::443)?/([A-Za-z0-9][A-Za-z0-9-]*)/([A-Za-z0-9_.-]+)",
    re.IGNORECASE,
)


class GitHubGitError(ValueError):
    """A fixed failure code suitable for job evidence."""


class GitHubAppGit:
    def __init__(self, config: dict):
        self.client_id = config["client_id"]
        self.installation_id = config["installation_id"]
        if type(self.installation_id) is not int or self.installation_id <= 0:
            raise ValueError("invalid GitHub App installation ID")
        self._key = load_app_key(self.client_id, config["private_key_file"])

    def resolve(self, remote: str) -> GitAuth | None:
        match = _REMOTE.fullmatch(remote)
        if match is None:
            return None
        owner, name = match[1].lower(), match[2].lower().removesuffix(".git")
        if name in ("", ".", ".."):
            return None

        try:
            with httpx.Client(
                base_url="https://api.github.com",
                timeout=8,
                follow_redirects=False,
                trust_env=False,
                headers={
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                    "Authorization": app_authorization(self.client_id, self._key),
                },
            ) as client:
                installation = client.get(f"/repos/{owner}/{name}/installation")
                if installation.status_code == 404:
                    return None  # Public repositories can still be fetched anonymously.
                installation.raise_for_status()
                scope = installation.json()
                if scope["id"] != self.installation_id:
                    return None
                if scope["permissions"].get("contents") not in ("read", "write"):
                    raise GitHubGitError("github_app_contents_permission_required")
                result = client.post(
                    f"/app/installations/{self.installation_id}/access_tokens",
                    json={"repositories": [name], "permissions": {"contents": "read"}},
                )
                result.raise_for_status()
                grant = result.json()
                repositories = grant["repositories"]
                if (
                    grant["permissions"].get("contents") != "read"
                    or any(permission != "read" or resource not in ("metadata", "contents")
                           for resource, permission in grant["permissions"].items())
                    or len(repositories) != 1
                    or repositories[0]["full_name"].lower() != f"{owner}/{name}"
                    or not re.fullmatch(r"[!-~]{8,1024}", grant["token"])
                ):
                    raise GitHubGitError("github_app_unexpected_token_scope")
                return GitAuth("github.com", "x-access-token", Secret(grant["token"]))
        except (httpx.HTTPError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
            raise GitHubGitError("github_app_access_failed") from None
