"""Validate the HTTPS Git remote format shared by Project and Onboarding."""
from urllib.parse import urlsplit


def https_git_host(remote: str) -> str:
    """Check the static HTTPS clone requirements and return the host for the worker allowlist."""
    url = urlsplit(remote)
    host = url.hostname
    if (url.scheme != "https" or not host or url.username or url.password
            or url.query or url.fragment or url.port not in (None, 443)):
        raise ValueError('remote not allowed')
    return host
