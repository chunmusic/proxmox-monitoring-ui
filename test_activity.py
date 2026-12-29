import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pulse


class GuestActivityTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.vm = dict(key="qemu/101", type="VM", id=101, status="running", uptime=200)
        self.ct = dict(key="lxc/102", type="LXC", id=102, status="running", cpu=10, mem=31)
        self.state = dict(ts=4000000, machines=[self.vm, self.ct])
        stub = patch.multiple(pulse, DB=Path(folder.name)/"activity.db", snapshot=self.state)
        stub.start()
        self.addCleanup(stub.stop)
        pulse.init()

    def record(self, *rows, elapsed=30):
        self.state["ts"] += elapsed
        with pulse.database() as db:
            pulse.record_activity(db, self.state["ts"], self.state["machines"], rows)

    def events(self, guest, hours=24):
        return pulse.guest_activity(guest["key"], hours)["events"]

    def test_update_and_isolation(self):
        row = dict(upid="private-identifier", type="qmstart", id="101", starttime=4000000)
        self.record(row)
        self.record(dict(row, endtime=4000032, status="failed"), dict(row, id=102))
        self.record(dict(row, endtime=4000032, status="failed"))
        tasks = [e for e in self.events(self.vm) if e["kind"] == "task"]
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["level"], "error")
        self.assertEqual(tasks[0]["end"] - tasks[0]["start"], 32)
        self.assertNotIn(row["upid"], str(tasks))
        self.assertEqual(len(self.events(self.ct)), 1)
        self.assertIsNone(pulse.guest_activity("lxc/101", 24))

    def test_changes_and_gap(self):
        self.record()
        self.ct["status"] = "stopped"
        self.vm["uptime"] = 10
        self.record()
        self.record()
        self.assertEqual(self.events(self.vm)[0]["title"], "Uptime reset")
        self.assertEqual(self.events(self.ct)[0]["title"], "Running → stopped")
        self.assertEqual(self.events(self.ct)[0]["mem"], 31)
        self.assertEqual(len(self.events(self.ct)), 2)
        self.ct["status"] = "running"
        self.record(elapsed=200)
        self.assertEqual(self.events(self.ct)[0]["title"], "Monitoring resumed")

    def test_window_and_expiry(self):
        self.record(dict(type="vncproxy", id=102, starttime=4000000 - 25000, status="OK"))
        self.assertEqual(len(self.events(self.ct, 6)), 1)
        self.assertEqual(self.events(self.ct)[1]["kind"], "console")
        self.record(elapsed=32 * 86400)
        with pulse.database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM guest_events").fetchone()[0], 2)
