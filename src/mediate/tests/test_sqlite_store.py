from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from mediate.modules.runtime.domain.lease import LeaseConflict
from mediate.modules.runtime.infrastructure.sqlite_store import SqliteStore


class StoreTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "local.db"
        self.now = 100
        self.store = SqliteStore(self.path, lambda: self.now)

    def claim(self, owner="worker", generation=0, digest="hash"):
        return self.store.claim("project", "workflow", "job", owner, 5, generation, digest)

    def test_stop_resume_fences_every_prior_owner(self):
        old = self.claim()
        self.assertEqual(self.store.set_stopped("project", "workflow", True), 1)
        self.assertEqual(self.store.set_stopped("project", "workflow", True), 1)
        with self.assertRaises(LeaseConflict):
            self.claim(generation=1)
        self.assertEqual(self.store.set_stopped("project", "workflow", False), 2)
        new = self.claim(generation=2)
        self.assertGreater(new.fence, old.fence)
        with self.assertRaises(LeaseConflict):
            self.store.complete(old, "event", {})

    def test_expiry_conflicting_replay_and_outbox_restart(self):
        old = self.claim()
        self.now += 5
        with self.assertRaises(LeaseConflict):
            self.store.heartbeat(old, 10)
        with self.assertRaises(LeaseConflict):
            self.claim(digest="other")
        lease = self.claim("second")
        self.store.heartbeat(lease, 10)
        self.now += 6
        with self.assertRaises(LeaseConflict):
            self.store.complete(old, "first", {})
        self.store.complete(lease, "event", {"ok": True})
        self.store.complete(lease, "event", {"ok": True})
        with self.assertRaises(LeaseConflict):
            self.store.complete(lease, "event", {"ok": False})
        restarted = SqliteStore(self.path)
        self.assertEqual(restarted.pending(), [("event", {"ok": True})])
        self.assertTrue(restarted.acknowledge("event"))
        self.assertEqual(restarted.pending(), [])
        with self.assertRaises(LeaseConflict):
            self.claim()

    def test_only_one_concurrent_owner(self):
        def compete(owner):
            try:
                return self.claim(str(owner))
            except LeaseConflict:
                return None
        with ThreadPoolExecutor(8) as pool:
            self.assertEqual(sum(bool(result) for result in pool.map(compete, range(8))), 1)

    def test_other_workflow_same_job_is_independent(self):
        first = self.claim()
        second = self.store.claim("project", "other", first.job_id, "other-worker", 5, 0, "other-hash")
        self.store.set_stopped("project", "workflow", True)
        self.store.complete(second, "other-event", {})
        with self.assertRaises(LeaseConflict):
            self.store.complete(first, "event", {})

    def test_concurrent_initializers(self):
        path = self.path.parent / "new.db"
        with ThreadPoolExecutor(8) as pool:
            stores = list(pool.map(lambda _: SqliteStore(path), range(8)))
        self.assertTrue(all(store.pending() == [] for store in stores))
