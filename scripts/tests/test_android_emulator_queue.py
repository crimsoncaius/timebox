import concurrent.futures
import importlib.util
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("pool", Path(__file__).parents[1] / "android-emulator.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
real_running_avds = module.running_avds


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.pool = module.Pool(temp.name)
        self.addCleanup(self.pool.db.close)
        self.pool.stop = lambda row: None
        self.running = []
        self.space = 30
        for mock in (patch.object(module, "MAC", True),
                     patch.object(module, "running_avds", return_value=self.running),
                     patch.object(module, "free_space", side_effect=lambda path: self.space * 1024**3)):
            mock.start()
            self.addCleanup(mock.stop)

    def test_fifo_release_and_cancel(self):
        pool = self.pool
        hold = pool.claim("review", devices=["Pixel"])
        self.running.append("Pixel")
        first = pool.claim("first")

        def request(name):
            peer = module.Pool(pool.home)
            try:
                return peer.claim(name, extra=True)
            finally:
                peer.db.close()

        def wait_for(count):
            deadline = time.monotonic() + 5
            while len(pool.queue()) != count:
                if time.monotonic() > deadline:
                    self.fail(pool.queue())
                time.sleep(.01)

        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
            try:
                a = executor.submit(request, "a")
                wait_for(2)
                b = executor.submit(request, "b")
                wait_for(3)
                c = executor.submit(request, "c")
                wait_for(4)
                self.assertFalse(pool.cancel(hold["token"]))
                pool.cancel(pool.queue()[2]["token"])
                pool.release(first["token"])
                with self.assertRaisesRegex(RuntimeError, "cancelled"):
                    b.result(6)
                granted = a.result(6)
                self.assertFalse(c.done())
                pool.release(granted["token"])
                pool.release(c.result(6)["token"])
            finally:
                for row in pool.queue():
                    pool.cancel(row["token"])
        with self.assertRaisesRegex(RuntimeError, "still running"):
            pool.release_t3(hold["token"])
        self.running.clear()
        pool.release_t3(hold["token"])
        self.assertEqual([], pool.queue())

    def test_disk_wait_and_interrupt(self):
        self.space = 22
        with patch.object(module.time, "sleep", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.pool.claim("low")
        self.assertEqual([], self.pool.queue())
        self.assertEqual([], self.pool.rows())
        self.space = 25
        self.pool.claim("one")

        def restore(seconds):
            self.assertEqual(1, len(self.pool.rows()))
            self.space = 30

        with patch.object(module.time, "sleep", side_effect=restore) as sleep:
            self.pool.claim("two")
            sleep.assert_called_once()

    def test_busy_assignment_skipped_and_dead_waiter_reaped(self):
        self.running.append("Pixel")
        with self.pool.db:
            self.pool.db.executemany(
                "INSERT INTO admission(token,candidates,heartbeat) VALUES (?,?,?)",
                [("dead", "[]", 0), ("busy", '["Pixel"]', time.time())])
        self.pool.claim("eligible")
        self.assertEqual(["busy"], [r["token"] for r in self.pool.queue()])

    def test_stale_absent_hold_only(self):
        self.pool.claim("gone", devices=["Pixel"])
        self.pool.claim("live", devices=["Pixel", "Pixel2"])
        self.running.append("Pixel2")
        with self.pool.db:
            self.pool.db.execute("UPDATE admission SET heartbeat=0")
        self.pool.claim("next")
        self.assertEqual(["Pixel2"], [r["device"] for r in self.pool.queue()])

    def test_unregistered_devices_block_and_pending_cleanup_counts(self):
        row = self.pool.claim("pending")
        self.pool.touch(row["token"], "cleanup_pending")
        self.running.append("other")
        with patch.object(module.time, "sleep", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.pool.claim("extra", extra=True)
        self.assertEqual("cleanup_pending", self.pool.get(row["token"])["state"])

    def test_disk_drop_after_grant_blocks_gradle_but_allows_release(self):
        row = self.pool.claim("granted")
        self.space = 19
        with self.assertRaisesRegex(RuntimeError, "Low disk space"):
            self.pool.operation(row["token"], "gradle", ["connectedDebugAndroidTest"])
        self.pool.release(row["token"])

    def test_mac_process_names(self):
        listing = """qemu-system-aarc /sdk/qemu-system-aarch64-headless -avd Pixel_9_API_37 -port 5554
qemu-system-aarc /sdk/qemu-system-aarch64-headless -avd timebox-agent-01 -port 5580
zsh /bin/zsh -c /sdk/qemu-system-aarch64 -avd Fake
qemu-system-aarc /sdk/qemu-system-aarch64 -port 5556"""
        with patch.object(module.subprocess, "run") as ps:
            ps.return_value.stdout = listing
            self.assertEqual(["Pixel_9_API_37", "timebox-agent-01", None],
                             real_running_avds())
