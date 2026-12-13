"""Grant a workflow-specific agent credential in one transaction."""
from secrets import token_urlsafe
from urllib.parse import urlsplit
from uuid import uuid4

from modules.access.domain.identity import credential_digest
from modules.platform.git_remote import https_git_host


def repository(remote):
    if len(remote) > 2048 or not remote.isprintable() or any(c.isspace() for c in remote):
        raise ValueError("invalid remote")
    host = https_git_host(remote)
    url = urlsplit(remote)
    path = url.path.rstrip("/").removesuffix(".git")
    if not path.strip("/") or "@" in url.netloc or "\\" in remote:
        raise ValueError("invalid repository")
    return host.lower(), path


def change_device(db, project, action, name, workflow, ident, role, account, *,
                  devices, project_sql, audit):
    if ident is not None:
        device = devices.live_device(db, project, ident)
        if not device:
            return None
        if action == "revoke":
            if not project_sql.revoke_token(db, project, ident):
                return None
            audit(db, "connector_revoke", role, account, project)
            return {"revoked": True}
        name, workflow = device
    remote = devices.active_workflow(db, project, workflow)
    if not remote:
        return None
    try:
        repository(remote[0])
    except ValueError:
        return None
    code = token_urlsafe(32)
    expiry = devices.store_code(db, credential_digest(code), project, workflow, name, ident, remote[1])
    audit(db, "connector_" + action, role, account, project)
    return {"code": code, "expires_at": expiry.isoformat()}


def exchange(db, code, git_remote, *, devices, project_sql, audit):
    digest = credential_digest(code)
    grant = devices.lock_code(db, digest)
    if not grant:
        return None
    project, workflow, name, replaces, generation = grant
    remote = devices.active_workflow(db, project, workflow)
    if not remote or remote[1] != generation:
        return None
    try:
        if repository(remote[0]) != repository(git_remote):
            return None
    except ValueError:
        return None
    if not devices.consume_code(db, digest):
        return None
    # Concurrent revocation or another successful rotation invalidates this grant.
    if replaces and not project_sql.revoke_token(db, project, replaces):
        return None
    token, ident = token_urlsafe(32), uuid4()
    project_sql.issue_token(db, credential_digest(token), project, "agent", ident,
                            connector_name=name, connector_workflow_id=workflow)
    audit(db, "connector_rotated" if replaces else "connector_linked", None, None, project)
    return {"project_id": str(project), "workflow_id": str(workflow), "git_remote": remote[0],
            "id": str(ident), "name": name, "token": token}
