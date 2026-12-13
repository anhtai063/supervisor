"""Translate connector requests without accepting client-supplied project metadata."""
import re
from uuid import UUID

from modules.project.application import connectors


def parse_change(data):
    if isinstance(data, dict):
        action = data.get("action")
        if action == "pair" and set(data) == {"action", "name", "workflow_id"}:
            name = data["name"]
            if isinstance(name, str) and name.isprintable() and 1 <= len(name.strip()) <= 80:
                return action, name.strip(), UUID(data["workflow_id"]), None
        if action in ("rotate", "revoke") and set(data) == {"action", "id"}:
            return action, None, None, UUID(data["id"])
    raise ValueError("invalid device request")


def connector_actions(*, devices, project_sql, audit, respond, error, origin):
    def administer(db, request, data, project, role, account):
        if request.method == "GET":
            return respond([
                {"id": str(ident), "name": name, "workflow_id": str(workflow),
                 "issued_at": issued.isoformat(), "revoked": revoked is not None}
                for ident, name, workflow, issued, revoked in devices.devices(db, project)
            ])
        try:
            change = parse_change(data)
        except (ValueError, AttributeError, TypeError):
            return error("invalid connector request", 400)
        result = connectors.change_device(db, project, *change, role, account,
                                          devices=devices, project_sql=project_sql, audit=audit)
        if not result:
            return error("device or active workflow unavailable", 409)
        return respond(result, sensitive=True)

    def exchange(db, data):
        if not (isinstance(data, dict) and set(data) == {"code", "git_remote"}
                and isinstance(data["code"], str) and isinstance(data["git_remote"], str)
                and re.fullmatch(r"[a-zA-Z0-9_-]{43}", data["code"])):
            return error("invalid pairing request", 400)
        result = connectors.exchange(db, data["code"], data["git_remote"],
                                     devices=devices, project_sql=project_sql, audit=audit)
        if not result:
            return error("invalid or expired pairing code", 401)
        return respond({**result, "mcp_url": origin + "/mcp"}, sensitive=True)

    return administer, exchange
