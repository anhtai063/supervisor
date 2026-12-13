"""Management login throttling and authorization rules."""
import math
from enum import Enum
from hmac import compare_digest

from modules.access.domain.identity import credential_digest

LOGIN_FAILURE_LIMIT = 5
LOGIN_FAILURE_WINDOW = 900  # seconds


def login_retry_after(ages, limit=LOGIN_FAILURE_LIMIT, window=LOGIN_FAILURE_WINDOW):
    """Seconds a source must wait, given the age in seconds of its recorded failures (0 = allowed)."""
    recent = sorted(max(a, 0) for a in ages if a < window)  # youngest first; clock skew counts as 0
    if len(recent) < limit:
        return 0
    # Allowed again once fewer than `limit` failures remain inside the window.
    return max(1, math.ceil(window - recent[limit - 1]))


def login_role(supplied, admin, viewer):
    if not isinstance(supplied, str):
        return None
    digest = credential_digest(supplied)
    if compare_digest(digest, credential_digest(admin)):
        return 'admin'
    if viewer and compare_digest(digest, credential_digest(viewer)):
        return 'viewer'
    return None


class ManagementOperation(Enum):
    ADMINISTRATION = "administration"
    READ = "read"
    SELF_SERVICE = "self_service"


def role_allows(role, operation: ManagementOperation):
    return role == 'admin' or (
        role == 'viewer' and operation in (ManagementOperation.READ, ManagementOperation.SELF_SERVICE)
    )
