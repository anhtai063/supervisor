"""Management validation, login throttling and authorization rules."""
import math
import re
from hmac import compare_digest

from modules.access.domain.identity import credential_digest
from modules.onboarding.domain.git_remote import https_git_host
from modules.platform.git_branch import valid_branch

LOGIN_FAILURE_LIMIT = 5
LOGIN_FAILURE_WINDOW = 900  # seconds


def login_retry_after(ages, limit=LOGIN_FAILURE_LIMIT, window=LOGIN_FAILURE_WINDOW):
    """Seconds a source must wait, given the age in seconds of its recorded failures (0 = allowed)."""
    recent = sorted(max(a, 0) for a in ages if a < window)  # youngest first; clock skew counts as 0
    if len(recent) < limit:
        return 0
    # Allowed again once fewer than `limit` failures remain inside the window.
    return max(1, math.ceil(window - recent[limit - 1]))


def validate_project(data):
    if not isinstance(data, dict):
        raise ValueError('invalid project')
    key, name, remote, branch = (data.get(k) for k in ('key', 'name', 'git_remote', 'git_branch'))
    if not all(isinstance(v, str) for v in (key, name, remote, branch)):
        raise ValueError('invalid project fields')
    if not re.fullmatch(r'[a-z][a-z0-9-]{0,62}', key) or not name.strip() or len(name) > 200:
        raise ValueError('invalid project identity')
    if len(remote) > 2048 or any(c.isspace() for c in remote):
        raise ValueError('use an HTTPS Git URL without credentials')
    https_git_host(remote)
    if not valid_branch(branch, max_length=255):
        raise ValueError('invalid branch')
    return key, name.strip(), remote, branch


def validate_release_branches(data):
    if not isinstance(data, dict) or set(data) != {'review_branch', 'main_branch'}:
        raise ValueError('provide a review branch and a main branch')
    review, main = data['review_branch'], data['main_branch']
    if any(not isinstance(branch, str) or not valid_branch(branch)
           for branch in (review, main)):
        raise ValueError('enter valid Git branch names')
    if review == main:
        raise ValueError('the review branch and main branch must differ')
    return review, main


def login_role(supplied, admin, viewer):
    if not isinstance(supplied, str):
        return None
    digest = credential_digest(supplied)
    if compare_digest(digest, credential_digest(admin)):
        return 'admin'
    if viewer and compare_digest(digest, credential_digest(viewer)):
        return 'viewer'
    return None


ADMIN_ONLY = ('credentials', 'git-credentials', 'accounts', 'manage', 'activation')


def role_allows(role, method, path):
    return role == 'admin' or (role == 'viewer' and path not in ADMIN_ONLY and (method == 'GET' or path in ('logout', 'password')))
