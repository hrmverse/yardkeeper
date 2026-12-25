# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""The page cleans up after itself: one at a time, closes when unused, and can be closed on request."""
import http.client
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

from yardkeeper import board, ui


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = mock.patch.dict(os.environ, {"YARDKEEPER_HOME": os.path.join(self.tmp, "yk"), "HOME": self.tmp,
                                           "USERPROFILE": self.tmp})
        env.start()
        self.addCleanup(env.stop)
        self.said = []
        self.threads = []
        self.addCleanup(self.close_all)

    def start(self, **kw):
        t = threading.Thread(target=lambda: ui.serve(0, False, self.said.append, **kw), daemon=True)
        t.start()
        self.threads.append(t)
        for _ in range(100):
            if ui.running():
                return t
            time.sleep(0.05)
        self.fail("the page did not start")

    def close_all(self):
        found = ui.running()
        if found:
            ui.call(found[0], found[1], "POST", "/api/stop")
        for t in self.threads:
            t.join(5)


class Cleanup(Case):
    def test_a_second_page_reopens_the_first_instead_of_starting_another(self):
        t = self.start(idle_minutes=0)
        first = ui.running()
        self.said.clear()
        self.assertEqual(ui.serve(0, False, self.said.append, idle_minutes=0), 0)
        self.assertIn("already open", self.said[0])
        self.assertEqual(ui.running(), first)

    def test_new_starts_a_separate_page(self):
        self.start(idle_minutes=0)
        first = ui.running()
        t = threading.Thread(target=lambda: ui.serve(0, False, self.said.append, idle_minutes=0, reuse=False), daemon=True)
        t.start(); self.threads.append(t)
        time.sleep(0.5)
        links = [s for s in self.said if "open at" in s]
        self.assertEqual(len(links), 2)

    def test_stop_closes_the_page_and_removes_its_record(self):
        t = self.start(idle_minutes=0)
        out = []
        self.assertEqual(ui.stop_running(out.append), 0)
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertFalse(os.path.exists(os.path.join(board.home_dir(), ui.FILE)))
        self.assertIsNone(ui.running())
        self.assertIn("closing", out[0])

    def test_stop_with_nothing_open_says_so(self):
        out = []
        self.assertEqual(ui.stop_running(out.append), 0)
        self.assertEqual(out, ["No page is open."])

    def test_a_page_unused_for_the_idle_time_closes_itself(self):
        with mock.patch.object(ui, "WATCH_EVERY", 0.05):
            t = self.start(idle_minutes=0.01)  # 0.6 seconds
            t.join(8)
        self.assertFalse(t.is_alive())
        self.assertTrue(any("Closed: no request" in s for s in self.said))
        self.assertIsNone(ui.running())

    def test_use_keeps_the_page_open(self):
        with mock.patch.object(ui, "WATCH_EVERY", 0.05):
            t = self.start(idle_minutes=0.02)  # 1.2 seconds
            port, token = ui.running()
            end = time.monotonic() + 2.5
            while time.monotonic() < end:
                ui.call(port, token, "GET", "/api/state")
                time.sleep(0.2)
            self.assertTrue(t.is_alive())

    def test_a_record_left_by_a_dead_page_is_removed(self):
        board.write(ui.FILE, {"pid": 1, "port": 9, "token": "gone", "at": time.time()})
        self.assertIsNone(ui.running())
        self.assertFalse(os.path.exists(os.path.join(board.home_dir(), ui.FILE)))

    def test_stop_needs_the_token(self):
        self.start(idle_minutes=0)
        port, _ = ui.running()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        conn.request("POST", "/api/stop", body=b"{}", headers={"Content-Type": "application/json", "X-Yardkeeper-Token": "wrong"})
        self.assertEqual(conn.getresponse().status, 403)
        self.assertIsNotNone(ui.running())  # still open

    def test_the_record_is_private_and_holds_no_free_text(self):
        self.start(idle_minutes=0)
        path = os.path.join(board.home_dir(), ui.FILE)
        self.assertEqual(os.stat(path).st_mode & 0o077, 0)
        self.assertEqual(set(json.load(open(path))), {"pid", "port", "token", "at"})


if __name__ == "__main__":
    unittest.main()
