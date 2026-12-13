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
            if isinstance(data, dict) and data.get("action") == "approve":
                if set(data) != {"action", "code", "workflow_id"} or not valid_code(data["code"]):
                    raise ValueError("invalid approval")
                approved = connectors.approve_request(db, data["code"], project, UUID(data["workflow_id"]),
                                                       role, account, devices, audit)
                return respond(approved) if approved else error("device or workflow unavailable", 409)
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

    def device_request(db, action, data, source):
        fields = {"code", "device_secret"}
        if action == "start":
            fields.update(("git_remote", "name"))
        if (not isinstance(data, dict) or set(data) != fields
                or not all(isinstance(value, str) for value in data.values())
                or not valid_code(data["code"]) or not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", data["device_secret"])):
            return error("invalid device request", 400)
        if action == "start":
            name = data["name"].strip()
            if not (1 <= len(name) <= 80 and name.isprintable()):
                return error("invalid device name", 400)
            try:
                state = connectors.start_request(db, data["code"], data["device_secret"], source,
                                                 data["git_remote"], name, devices)
            except ValueError:
                return error("invalid git remote", 400)
            if state == "limited":
                return error("too many pending requests", 429, retry_after=60)
            if state == "collision":
                return error("code unavailable", 409)
            return respond({"status": "pending", "expires_in": 300}, status_code=201)
        result = connectors.poll_request(db, data["code"], data["device_secret"], devices, project_sql, audit)
        if result is None:
            return error("request expired or unavailable", 401)
        if result.get("status") == "pending":
            return respond(result, status_code=202)
        return respond({**result, "mcp_url": origin + "/mcp"}, sensitive=True)

    return administer, exchange, device_request


def valid_code(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Z0-9]{6}", value) is not None
