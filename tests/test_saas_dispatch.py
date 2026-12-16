from datetime import datetime, timedelta, timezone
import unittest
from uuid import uuid4

from jsonschema import ValidationError

from testkit.saas_dispatch import MockDispatch


class DispatchProtocolTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.peer = MockDispatch(lambda: self.now)
        scope = {name: str(uuid4()) for name in ("owner_id", "project_id", "workflow_id", "run_id", "mediate_id")}
        envelope = dict(scope, schema_version=1, fence=1, stop_generation=0, policy_revision=1)
        self.command = dict(envelope, message_id=str(uuid4()), kind="onboard", payload={},
                            issued_at="2026-01-01T00:00:00Z", expires_at="2026-01-01T00:01:00Z")
        self.event = dict(envelope, message_id=str(uuid4()), kind="JobFinished",
                          occurred_at=self.command["issued_at"], payload={"result": "passed", "duration_ms": 10})
        self.device = scope["owner_id"], scope["mediate_id"]
        self.peer.queue(self.command)

    def test_lost_receipt_can_be_replayed_after_expiry(self):
        self.assertEqual(self.command, self.peer.poll(*self.device))
        self.assertTrue(self.peer.post(*self.device, self.event))
        self.now += timedelta(minutes=1)
        self.assertFalse(self.peer.post(*self.device, self.event))
        self.assertIsNone(self.peer.poll(*self.device))
        with self.assertRaises(ValueError):
            self.peer.post(*self.device, dict(self.event, payload={"result": "failed", "duration_ms": 10}))

    def test_rejects_foreign_scope_stale_and_unknown_fields(self):
        self.assertIsNone(self.peer.poll(str(uuid4()), self.device[1]))
        with self.assertRaises(PermissionError):
            self.peer.post(self.device[0], str(uuid4()), self.event)
        with self.assertRaises(ValueError):
            self.peer.post(*self.device, dict(self.event, fence=2))
        with self.assertRaises(ValidationError):
            self.peer.post(*self.device, dict(self.event, stdout="forbidden"))
        self.now += timedelta(minutes=1)
        with self.assertRaises(ValueError):
            self.peer.post(*self.device, self.event)
