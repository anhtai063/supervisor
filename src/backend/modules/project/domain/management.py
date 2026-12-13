"""Validation for project registration and release branches."""
import re

from modules.platform.git_branch import valid_branch
from modules.platform.git_remote import https_git_host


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
