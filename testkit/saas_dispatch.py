"""In-process SaaS dispatch peer for Mediate protocol tests (one job per run)."""

from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
from threading import Lock

from jsonschema import Draft202012Validator, FormatChecker


class MockDispatch:
    """The test supplies the authenticated device identity separately from the body."""

    def __init__(self, now):
        directory = Path(__file__).resolve().parents[1] / "contracts" / "v1"
        self.validators = {
            name: Draft202012Validator(
                json.loads((directory / f"{name}.schema.json").read_text("utf-8")),
                format_checker=FormatChecker(),
            )
            for name in ("command", "event")
        }
        self.now = now
        self.lock = Lock()
        self.commands = {}
        self.events = {}
        self.finished = set()

    @staticmethod
    def _key(body):
        return tuple(body[name] for name in ("owner_id", "project_id", "workflow_id", "run_id"))

    def queue(self, command):
        command = deepcopy(command)
        self.validators["command"].validate(command)
        issued = datetime.fromisoformat(command["issued_at"])
        expires = datetime.fromisoformat(command["expires_at"])
        if issued >= expires:
            raise ValueError("invalid command lifetime")
        key = self._key(command)
        with self.lock:
            previous = self.commands.get(key)
            if previous is not None and previous != command:
                raise ValueError("conflicting run")
            self.commands[key] = command

    def _current(self, command):
        return datetime.fromisoformat(command["issued_at"]) <= self.now() < datetime.fromisoformat(command["expires_at"])

    def poll(self, owner_id, mediate_id):
        with self.lock:
            return next((
                deepcopy(command) for key, command in self.commands.items()
                if command["owner_id"] == owner_id and command["mediate_id"] == mediate_id
                and key not in self.finished and self._current(command)
            ), None)

    def post(self, owner_id, mediate_id, event):
        event = deepcopy(event)
        self.validators["event"].validate(event)
        if (event["owner_id"], event["mediate_id"]) != (owner_id, mediate_id):
            raise PermissionError("device scope mismatch")
        key = self._key(event)
        event_id = owner_id, mediate_id, event["message_id"]
        with self.lock:
            command = self.commands.get(key)
            if command is None or command["mediate_id"] != mediate_id:
                raise PermissionError("unknown device run")
            if event_id in self.events:
                if self.events[event_id] != event:
                    raise ValueError("conflicting event replay")
                return False
            if key in self.finished or not self._current(command):
                raise ValueError("inactive run")
            if any(event[name] != command[name] for name in ("fence", "stop_generation", "policy_revision")):
                raise ValueError("stale event")
            if event["kind"] not in ("JobAcknowledged", "JobFinished"):
                raise ValueError("mock dispatch accepts job lifecycle events only")
            self.events[event_id] = event
            if event["kind"] == "JobFinished":
                self.finished.add(key)
            return True
