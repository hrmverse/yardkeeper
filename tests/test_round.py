# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""The round: reminders as a session stops, reminders about unmerged work, and what the person is told."""
import io
import json
import os
import shutil
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

from yardkeeper import analyze, board, cli, config, notify, report, system

SID = "a" * 20


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = mock.patch.dict(os.environ, {"YARDKEEPER_HOME": self.tmp})
        env.start()
        self.addCleanup(env.stop)


class StopHook(Case):
    def stop(self, agent="claude", **extra):
        payload = dict({"session_id": SID, "cwd": self.tmp, "hook_event_name": "Stop"}, **extra)
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(payload))), redirect_stdout(out):
            self.assertEqual(cli.hook(agent), 0)
        return out.getvalue()

    def pending(self, item="0123abcd"):
        board.post(SID, item, "unmerged", 4)

    def test_a_pending_notice_is_delivered_before_the_session_goes_idle(self):
        self.pending()
        got = json.loads(self.stop())
        self.assertEqual(got["decision"], "block")
        self.assertIn("not merged", got["reason"])
        self.assertIn("not approval to delete", got["reason"])

    def test_it_holds_a_session_back_once_per_period_and_never_twice_in_a_row(self):
        self.pending()
        self.assertEqual(self.stop(stop_hook_active=True), "")
        self.assertTrue(self.stop())
        self.pending("89abcdef")
        self.assertEqual(self.stop(), "")
        self.assertEqual(len(board.take(SID)), 1)  # kept for the next prompt, not lost

    def test_nothing_pending_says_nothing_and_uses_no_turn(self):
        self.assertEqual(self.stop(), "")
        self.pending()
        self.assertTrue(self.stop())

    def test_switched_off_it_is_silent_and_keeps_the_notice(self):
        with open(os.path.join(self.tmp, "config.toml"), "w") as fh:
            fh.write("remind_on_stop = false\n")
        self.pending()
        self.assertEqual(self.stop(), "")
        self.assertEqual(len(board.take(SID)), 1)

    def test_other_agents_are_left_alone(self):
        self.pending()
        self.assertEqual(self.stop("codex"), "")
        self.assertEqual(len(board.take(SID)), 1)


def snapshot(status="idle", merged="no", owner=SID, **extra):
    item = {"kind": "worktree", "id": "0123abcd", "path": "/x/wt", "tier": 0, "merged": merged,
            "owner_id": owner, "owner": "sess-a" if owner else "", "bytes": 1, "blockers": ["work not merged"],
            "branch": "b"}
    return dict({"ts": time.time(), "free": 500 * 2**30, "total": 1000 * 2**30, "load_per_core": 0.1,
                 "sessions": [{"id": SID, "name": "sess-a", "status": status}], "items": [item],
                 "processes": [], "notes": [], "memory_note": ""}, **extra)


class Tick(Case):
    def tick(self, snap, **cfg):
        with mock.patch.object(cli, "scan", return_value=snap), \
                mock.patch.object(notify, "run", return_value=system.Result(0, "", "")) as sent:
            return cli.tick(config.Config(**cfg)), sent

    def test_unmerged_work_reminds_only_a_session_that_is_idle(self):
        self.tick(snapshot(status="busy"))
        self.assertEqual(board.take(SID), [])
        self.tick(snapshot())
        self.assertIn("not merged", board.take(SID)[0])

    def test_a_busy_spell_does_not_reset_the_rate_limit(self):
        self.tick(snapshot())
        board.take(SID)
        self.tick(snapshot(status="busy"))
        self.tick(snapshot())
        self.assertEqual(board.take(SID), [])

    def test_the_person_is_told_what_no_session_will_hear(self):
        text, sent = self.tick(snapshot())
        self.assertIn("Needs you:", text)
        self.assertIn("sess-a is idle and holds 0 removable and 1 unmerged", text)
        self.assertEqual(sent.call_count, 1)

    def test_merged_work_with_files_left_in_it_is_not_called_removable(self):
        text, _ = self.tick(snapshot(merged="ancestor"))  # tier 0: something in it would be lost
        self.assertNotIn("removable and", text)

    def test_notification_off_keeps_the_report_line(self):
        text, sent = self.tick(snapshot(), notify_owner=False)
        self.assertIn("Needs you:", text)
        sent.assert_not_called()

    def test_a_quiet_machine_needs_nobody(self):
        text, sent = self.tick(snapshot(status="busy"))
        self.assertNotIn("Needs you", text)
        sent.assert_not_called()


class Notice(Case):
    def test_the_same_kind_of_news_is_not_repeated_but_new_news_is(self):
        with mock.patch.object(notify, "run", return_value=system.Result(0, "", "")), \
                mock.patch.object(notify, "command", return_value=["x"]):
            self.assertTrue(notify.tell(["only 40.0 GB of disk is free"], 4))
            self.assertFalse(notify.tell(["only 39.1 GB of disk is free"], 4))
            self.assertTrue(notify.tell(["only 39.1 GB of disk is free", "memory is short"], 4))

    def test_the_text_is_an_argument_never_part_of_the_script(self):
        argv = notify.command('"; do shell script "x', "darwin")
        self.assertEqual(argv[-1], '"; do shell script "x')
        self.assertNotIn("do shell", " ".join(argv[:-1]))


if __name__ == "__main__":
    unittest.main()
