# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""The quick look: free disk, load and swap every few minutes, and the fixed requests it queues."""
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from yardkeeper import board, config, schedule, watch

GB = 2**30
SESSIONS = [{"id": "s" * 20, "name": "one", "agent": "claude"}, {"id": "t" * 20, "name": "two", "agent": "claude"}]


def reading(free_gb=80, load=0.5, swap=40, ts=None):
    return {"ts": ts or time.time(), "free": int(free_gb * GB), "total": 900 * GB, "load_per_core": load, "swap_percent": swap}


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = mock.patch.dict(os.environ, {"YARDKEEPER_HOME": self.tmp})
        env.start()
        self.addCleanup(env.stop)
        self.cfg = config.Config(roots=[self.tmp], watch_ask=True)

    def run_with(self, v, cfg=None, send=True, sessions=SESSIONS):
        with mock.patch.object(watch, "vitals", return_value=v), \
                mock.patch.object(watch, "targets", return_value=sessions), \
                mock.patch.object(watch.notify, "tell", return_value=True) as tell:
            result = watch.run(cfg or self.cfg, send=send)
        return result, tell


class Decide(Case):
    def test_healthy_machine_asks_for_nothing(self):
        d = watch.decide(self.cfg, reading(80, 0.5), [])
        self.assertFalse(d["disk"] or d["load"] or d["alarm"])

    def test_low_disk_high_load_and_the_alarm_are_separate(self):
        d = watch.decide(self.cfg, reading(25, 0.5), [])
        self.assertTrue(d["disk"]); self.assertFalse(d["load"]); self.assertFalse(d["alarm"])
        now = time.time()
        d = watch.decide(self.cfg, reading(80, 9.0, ts=now), [reading(80, 9.0, ts=now - 300)])
        self.assertTrue(d["load"]); self.assertFalse(d["disk"])
        self.assertTrue(watch.decide(self.cfg, reading(12, 0.5), [])["alarm"])

    def test_one_high_load_reading_is_a_spike_not_overload(self):
        now = time.time()
        self.assertFalse(watch.decide(self.cfg, reading(80, 9.0, ts=now), [])["load"])  # nothing before it
        self.assertFalse(watch.decide(self.cfg, reading(80, 9.0, ts=now), [reading(80, 0.5, ts=now - 300)])["load"])
        self.assertFalse(watch.decide(self.cfg, reading(80, 9.0, ts=now), [reading(80, 9.0, ts=now - 3600)])["load"])  # too old
        self.assertTrue(watch.decide(self.cfg, reading(80, 9.0, ts=now), [reading(80, 9.0, ts=now - 300)])["load"])

    def test_a_fast_fall_asks_before_the_threshold_but_only_when_space_is_already_short(self):
        now = time.time()
        past = [reading(70, ts=now - 30 * 60)]
        d = watch.decide(self.cfg, reading(50, ts=now), past)  # fell 20 GB, under twice 30
        self.assertTrue(d["disk"]); self.assertEqual(d["fell_gb"], 20.0)
        self.assertFalse(watch.decide(self.cfg, reading(75, ts=now), [reading(95, ts=now - 30 * 60)])["disk"])

    def test_not_enough_history_means_no_fall_is_claimed(self):
        now = time.time()
        self.assertEqual(watch.drop_gb(reading(50, ts=now), [reading(90, ts=now - 5 * 60)]), 0.0)

    def test_a_damaged_history_line_is_skipped(self):
        board.append_line(watch.HISTORY, "{not json")
        board.append_line(watch.HISTORY, '{"ts": %f, "free": 1}' % time.time())
        self.assertEqual(len(watch.recent(time.time())), 1)


class Run(Case):
    def test_it_is_off_by_default_so_nothing_is_sent_without_the_gate(self):
        off = config.Config(roots=[self.tmp])
        self.assertFalse(off.watch_ask)
        result, _ = self.run_with(reading(10, 0.5), cfg=off)
        self.assertEqual(result["asked"], {})
        self.assertEqual(board.read("notices.json", {}), {})

    def test_low_disk_queues_one_fixed_notice_per_session_and_not_again_inside_the_period(self):
        result, tell = self.run_with(reading(20, 0.5))
        self.assertEqual(result["asked"], {"disk": 2})
        again, _ = self.run_with(reading(20, 0.5))
        self.assertEqual(again["asked"], {"disk": 0})
        tell.assert_not_called()  # 20 GB is above the 15 GB alarm

    def test_each_session_reads_the_request_with_its_fixed_phrase_and_reply_command(self):
        board.append_line(watch.HISTORY, json.dumps(dict(reading(10, 9.0, ts=time.time() - 300), ts=time.time() - 300)))
        self.run_with(reading(10, 9.0))
        out = board.take("s" * 20)
        self.assertEqual(len(out), 2)
        self.assertTrue(any("short of disk space" in t and "<done|still-needed>" in t for t in out))
        self.assertTrue(any("overloaded" in t and "<done|nothing-running>" in t for t in out))
        for t in out:
            self.assertNotIn(self.tmp, t)  # no path or free text ever travels in a notice
        self.assertEqual(board.take("s" * 20), [])

    def test_the_hourly_scan_does_not_forget_the_requests(self):
        self.run_with(reading(20, 0.5))
        board.drop_resolved(set())
        self.assertEqual(len(board.take("t" * 20)), 1)

    def test_an_answer_quiets_the_request_for_that_session(self):
        self.run_with(reading(20, 0.5))
        item = watch.item_id("disk", "s" * 20)
        board.answer("s" * 20, item, "still-needed")
        notices = board.read("notices.json", {})
        notices.clear(); board.write("notices.json", notices)
        again, _ = self.run_with(reading(20, 0.5), sessions=SESSIONS)
        self.assertEqual(again["asked"], {"disk": 1})  # only the session that did not answer

    def test_the_alarm_notifies_the_owner_under_its_own_state_file(self):
        result, tell = self.run_with(reading(9, 0.5), cfg=config.Config(roots=[self.tmp]))
        self.assertTrue(result["notified"])
        self.assertEqual(tell.call_args.kwargs["name"], "notified-watch.json")
        self.assertIn("9 GB free", tell.call_args.args[0][0])
        quiet = config.Config(roots=[self.tmp], notify_owner=False)
        _, tell2 = self.run_with(reading(9, 0.5), cfg=quiet)
        tell2.assert_not_called()

    def test_show_records_and_sends_nothing(self):
        result, tell = self.run_with(reading(5, 9.0), send=False)
        self.assertTrue(result["disk"]); self.assertFalse(result["load"])  # load needs two readings
        self.assertEqual(result["asked"], {})
        tell.assert_not_called()
        self.assertFalse(os.path.exists(os.path.join(self.tmp, watch.HISTORY)))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, watch.STATE)))

    def test_two_quick_looks_never_pile_up(self):
        with board.locked("watch"):
            result, _ = self.run_with(reading(80))
        self.assertIsNone(result)

    def test_state_and_history_are_written_for_the_doctor_and_the_fall_rule(self):
        self.run_with(reading(80))
        state = board.read(watch.STATE, {})
        self.assertIn("at", state)
        self.assertEqual(len(watch.recent(time.time())), 1)

    def test_the_line_for_a_person_says_when_the_gate_is_off(self):
        off = config.Config(roots=[self.tmp])
        result, _ = self.run_with(reading(10, 0.5), cfg=off)
        self.assertIn("watch_ask is off", watch.line(result, off))


class Setup(Case):
    def test_both_jobs_are_written_on_every_system(self):
        for platform, hourly, quick in (("darwin", "dev.yardkeeper.tick", "dev.yardkeeper.watch"),
                                        ("linux", "yardkeeper.timer", "yardkeeper-watch.timer")):
            out, how = schedule.files(platform)
            names = " ".join(out)
            self.assertIn(hourly, names); self.assertIn(quick, names)
            self.assertEqual(how.count("\n") + 1, 2)
        with mock.patch.object(schedule, "home_dir", return_value="C:\\h"):
            out, how = schedule.files("win32")
        self.assertEqual(how.count("schtasks /Create"), 2)
        bodies = list(out.values())
        self.assertTrue(any("PT5M" in b and "watch" in b for b in bodies))
        self.assertTrue(any("PT1H" in b and "tick" in b for b in bodies))

    def test_the_quick_job_runs_every_five_minutes(self):
        import plistlib
        out, _ = schedule.files("darwin")
        rows = {k: plistlib.loads(v.encode()) for k, v in out.items()}
        by_label = {r["Label"]: r for r in rows.values()}
        self.assertEqual(by_label["dev.yardkeeper.watch"]["StartInterval"], 300)
        self.assertEqual(by_label["dev.yardkeeper.tick"]["StartInterval"], 3600)
        self.assertEqual(by_label["dev.yardkeeper.watch"]["ProgramArguments"][-1], "watch")

    def test_remove_stops_both_jobs_and_deletes_only_the_files_it_wrote(self):
        calls = []
        fake = lambda argv, timeout=30: calls.append(argv) or mock.Mock(rc=0)
        with mock.patch.dict(os.environ, {"HOME": self.tmp}):
            out, _ = schedule.files("darwin")
            for path, body in out.items():
                os.makedirs(os.path.dirname(path), exist_ok=True)
                open(path, "w").write(body)
            stranger = os.path.join(self.tmp, "Library", "LaunchAgents", "com.other.job.plist")
            open(stranger, "w").write("x")
            lines = schedule.remove("darwin", run=fake)
            self.assertEqual([c[:2] for c in calls], [["launchctl", "bootout"]] * 2)
            self.assertTrue(all(not os.path.exists(p) for p in out))
            self.assertTrue(os.path.exists(stranger))  # never touches anything it did not write
            self.assertEqual(sum(l.startswith("removed") for l in lines), 2)
            again = schedule.remove("darwin", run=lambda argv, timeout=30: mock.Mock(rc=3))
            self.assertTrue(all(l.startswith("not running") for l in again))  # nothing left is not an error

    def test_remove_names_the_right_commands_on_linux_and_windows(self):
        calls = []
        fake = lambda argv, timeout=30: calls.append(argv) or mock.Mock(rc=0)
        with mock.patch.dict(os.environ, {"HOME": self.tmp}):
            schedule.remove("linux", run=fake)
        self.assertEqual([c[-1] for c in calls], ["yardkeeper.timer", "yardkeeper-watch.timer"])
        calls.clear()
        with mock.patch.object(schedule, "home_dir", return_value=self.tmp):
            schedule.remove("win32", run=fake)
        self.assertEqual([c[3] for c in calls], ["Yardkeeper", "YardkeeperWatch"])

    def test_config_accepts_and_checks_the_new_keys(self):
        path = os.path.join(self.tmp, "c.toml")
        with open(path, "w") as fh:
            fh.write('watch_ask = true\nask_below_gb = 40\nalarm_below_gb = 10\n')
        cfg = config.load(path)
        self.assertTrue(cfg.watch_ask); self.assertEqual(cfg.ask_below_gb, 40)
        with open(path, "w") as fh:
            fh.write('watch_ask = "yes"\n')
        with self.assertRaises(ValueError):
            config.load(path)


if __name__ == "__main__":
    unittest.main()
