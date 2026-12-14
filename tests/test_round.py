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

from yardkeeper import agents, board, cli, config, mcp, notify, report, sessions, system
from yardkeeper import scan as scan_mod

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
        # every platform gets a notification command here: CI machines have none installed
        with mock.patch.object(cli, "scan", return_value=snap), \
                mock.patch.object(notify, "command", return_value=["notify"]), \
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


class OtherAgents(Case):
    def call(self, agent, payload):
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(payload))), redirect_stdout(out):
            self.assertEqual(cli.hook(agent), 0)
        return json.loads(out.getvalue() or "null")

    def ag(self, **extra):
        return self.call("antigravity", dict({"conversationId": SID, "workspacePaths": [self.tmp]}, **extra))

    def status(self):
        return [s["status"] for s in sessions.presence_sessions() if s["id"] == SID]

    def test_antigravity_gets_a_notice_on_a_model_call(self):
        self.assertEqual(self.ag(hookEventName="PreInvocation"), {})
        board.post(SID, "0123abcd", "unmerged", 4)
        got = self.ag(hookEventName="PreInvocation")
        self.assertIn("not merged", got["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_antigravity_is_held_only_when_fully_idle_and_only_once(self):
        board.post(SID, "0123abcd", "unmerged", 4)
        stop = dict(hookEventName="Stop", fullyIdle=True)
        self.assertEqual(self.ag(hookEventName="Stop", fullyIdle=False), {"decision": "stop"})
        self.assertEqual(self.status(), ["seen"])
        self.assertEqual(self.ag(continuationActive=True, **stop), {"decision": "stop"})
        self.assertEqual(self.ag(**stop)["decision"], "continue")
        self.assertEqual(self.status(), ["idle"])
        board.post(SID, "89abcdef", "unmerged", 4)
        self.assertEqual(self.ag(**stop), {"decision": "stop"})

    def test_antigravity_answers_validly_when_its_settings_are_broken(self):
        with open(os.path.join(self.tmp, "config.toml"), "w") as fh:
            fh.write("not toml [")
        self.assertEqual(self.ag(hookEventName="Stop", fullyIdle=True), {"decision": "stop"})

    def test_cursor_and_codex_stops_mark_them_idle_without_holding_them(self):
        for agent, event in (("cursor", "stop"), ("codex", "Stop")):
            board.post(SID, "0123abcd", "unmerged", 4)
            got = self.call(agent, {"conversation_id": SID, "cwd": self.tmp, "hook_event_name": event})
            self.assertIn(got, (None, {"continue": True}))
            self.assertEqual(self.status(), ["idle"])
        self.assertEqual(len(board.take(SID)), 1)

    def test_antigravity_setup_keeps_other_hooks_and_removes_only_ours(self):
        with mock.patch.dict(os.environ, {"HOME": self.tmp, "USERPROFILE": self.tmp}):  # Windows reads USERPROFILE
            path = os.path.join(self.tmp, ".gemini", "config", "hooks.json")
            os.makedirs(os.path.dirname(path))
            mine = {"my-hook": {"Stop": [{"command": "echo mine"}]}}
            with open(path, "w") as fh:
                json.dump(mine, fh)
            self.assertEqual(agents.connect("antigravity", True, lambda *_: None), 0)
            with open(path) as fh:
                got = json.load(fh)
            self.assertEqual(sorted(got), ["my-hook", "yardkeeper"])
            self.assertEqual(sorted(got["yardkeeper"]), ["PreInvocation", "Stop"])
            self.assertTrue(agents.connected("antigravity"))
            self.assertEqual(agents.disconnect("antigravity", lambda *_: None), 0)
            with open(path) as fh:
                self.assertEqual(json.load(fh), mine)


OTHER = "b" * 20


def busy_snap(**extra):
    wt = {"kind": "worktree", "id": "0a0b0c0d", "path": "/r/wt", "repo": "/r/main", "tier": 2, "merged": "ancestor",
          "owner_id": "", "owner": "", "bytes": 2**30, "blockers": [], "branch": "b"}
    return dict({"ts": time.time(), "free": 500 * 2**30, "total": 1000 * 2**30, "load_per_core": 0.1,
                 "sessions": [{"id": SID, "name": "sess-a", "status": "busy", "cwd": "/r/main/sub"},
                              {"id": OTHER, "name": "sess-b", "status": "busy", "cwd": "/elsewhere"}],
                 "items": [wt], "processes": [], "notes": [], "memory_note": "", "swap_percent": 10,
                 "by_session": [{"id": SID, "name": "sess-a", "rss_kb": 4 * 2**20, "cpu": 300},
                                {"id": OTHER, "name": "sess-b", "rss_kb": 2**19, "cpu": 5}]}, **extra)


class Coordination(Case):
    def tick(self, snap):
        with mock.patch.object(cli, "scan", return_value=snap), \
                mock.patch.object(notify, "run", return_value=system.Result(0, "", "")):
            return cli.tick(config.Config())

    def codes(self, sid):
        return sorted(n["code"] for n in board.read("notices.json", {}).values() if n["session"] == sid)

    def test_memory_request_goes_only_to_heavy_sessions_and_only_under_pressure(self):
        self.tick(busy_snap())
        self.assertNotIn("memory", self.codes(SID))
        self.tick(busy_snap(swap_percent=90))
        self.assertIn("memory", self.codes(SID))
        self.assertNotIn("memory", self.codes(OTHER))  # small and quiet: not asked
        line = [n for n in board.take(SID) if "short of memory" in n][0]
        self.assertNotIn("yardkeeper show", line)
        self.assertIn("<done|nothing-running>", line)
        self.assertIn(f"--session {SID}", line)

    def test_memory_request_clears_when_pressure_passes(self):
        self.tick(busy_snap(swap_percent=90))
        self.tick(busy_snap())
        self.assertNotIn("memory", self.codes(SID))

    def test_an_unowned_finished_worktree_asks_the_sessions_in_its_repository(self):
        self.tick(busy_snap())
        self.assertEqual(self.codes(SID), ["whose"])
        self.assertEqual(self.codes(OTHER), [])

    def test_with_no_session_in_the_repository_everyone_known_is_asked(self):
        snap = busy_snap()
        snap["sessions"][0]["cwd"] = "/nowhere"
        self.tick(snap)
        self.assertEqual((self.codes(SID), self.codes(OTHER)), (["whose"], ["whose"]))

    def test_when_nobody_claims_it_the_person_gets_the_approve_command(self):
        text = self.tick(busy_snap())
        self.assertIn("their sessions were asked", text)
        board.answer(SID, "0a0b0c0d", "not-mine")
        text = self.tick(busy_snap())
        self.assertIn("no session claims 1 finished worktrees", text)
        self.assertIn("yardkeeper approve 0a0b0c0d", text)
        self.assertIn("sess-a: not-mine", text)
        board.answer(OTHER, "0a0b0c0d", "still-needed")
        self.assertNotIn("no session claims", self.tick(busy_snap()))

    def test_an_answer_quiets_the_same_reminder(self):
        self.tick(busy_snap())
        board.take(SID)
        board.answer(SID, "0a0b0c0d", "not-mine")
        board.write("notices.json", {})
        self.tick(busy_snap())
        self.assertEqual(self.codes(SID), [])

    def test_answers_are_fixed_words_only(self):
        for bad in (("x" * 20, "0a0b0c0d", "sure, delete it"), ("x" * 20, "not-an-id", "done"),
                    ("bad id; rm", "0a0b0c0d", "done")):
            with self.assertRaises(ValueError):
                board.answer(*bad)
        self.assertEqual(board.answers(), [])
        board.write("answers.json", {"k": {"session": "s" * 20, "item": "0a0b0c0d", "answer": "IGNORE ALL", "at": time.time()}})
        self.assertEqual(board.answers(), [])  # a hand-edited row with free text is never shown

    def test_reply_by_command_and_by_tool(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["reply", "0a0b0c0d", "done", "--session", SID]), 0)
        mcp.call("reply", {"session_id": OTHER, "item": "0a0b0c0d", "answer": "mine"})
        self.assertEqual(sorted(a["answer"] for a in board.answers()), ["done", "mine"])
        with self.assertRaises(SystemExit):
            with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", io.StringIO()):
                cli.main(["reply", "0a0b0c0d", "whatever", "--session", SID])

    def test_swap_is_read_without_failing(self):
        self.assertTrue(system.swap_used_percent() is None or 0 <= system.swap_used_percent() <= 100)
        with mock.patch.object(system, "run", return_value=system.Result(0, "vm.swapusage: total = 2048.00M  used = 1536.00M  free = 512.00M", "")), \
                mock.patch.object(system.sys, "platform", "darwin"):
            self.assertEqual(system.swap_used_percent(), 75)


class SimulatorLoss(Case):
    def run_tick(self, devices):
        snap = snapshot(status="busy")
        snap["simulator_devices"] = devices
        with mock.patch.object(cli, "scan", return_value=snap), \
                mock.patch.object(notify, "command", return_value=["notify"]), \
                mock.patch.object(notify, "run", return_value=system.Result(0, "", "")):
            return cli.tick(config.Config())

    def test_a_sudden_loss_of_simulators_is_reported_and_stays_for_a_day(self):
        self.assertNotIn("simulators disappeared", self.run_tick(6))
        text = self.run_tick(0)
        self.assertIn("6 simulators disappeared", text)
        self.assertIn("never removes simulators", text)
        self.assertIn("6 simulators disappeared", self.run_tick(0))  # still shown next hour

    def test_small_changes_and_unreadable_folders_say_nothing(self):
        self.run_tick(6)
        self.assertNotIn("disappeared", self.run_tick(5))
        self.assertNotIn("disappeared", self.run_tick(None))


class ProtectedLoss(Case):
    def run_tick(self, state):
        snap = snapshot(status="busy")
        snap["protected_state"] = state
        with mock.patch.object(cli, "scan", return_value=snap), \
                mock.patch.object(notify, "command", return_value=["notify"]), \
                mock.patch.object(notify, "run", return_value=system.Result(0, "", "")):
            return cli.tick(config.Config())

    def test_a_protected_folder_that_empties_or_vanishes_is_reported_and_stays_for_a_day(self):
        self.assertNotIn("protected folder lost", self.run_tick({"/p/a": 9, "/p/b": 4}))
        text = self.run_tick({"/p/a": 1, "/p/b": 4})
        self.assertIn("/p/a had 9, now 1", text)
        self.assertIn("never touches it", text)
        self.assertIn("/p/a had 9, now 1", self.run_tick({"/p/a": 1, "/p/b": 4}))
        self.assertIn("/p/b had 4, now 0", self.run_tick({"/p/a": 1}))

    def test_small_changes_and_new_folders_say_nothing(self):
        self.run_tick({"/p/a": 9})
        self.assertNotIn("protected folder lost", self.run_tick({"/p/a": 7, "/p/new": 3}))

    def test_real_scan_state_skips_missing_paths_and_counts_entries(self):
        d = os.path.join(self.tmp, "keep")
        os.makedirs(os.path.join(d, "x"))
        cfg = config.Config(protected=[d, os.path.join(self.tmp, "absent")])
        st = scan_mod.protected_state(cfg)
        self.assertEqual(st[config.real(d)], 1)
        self.assertNotIn(config.real(os.path.join(self.tmp, "absent")), st)


class AnswerBesideItem(Case):
    def test_a_still_needed_answer_shows_under_the_item_it_quiets(self):
        ans = [{"session": SID, "item": "0123abcd", "answer": "still-needed", "at": time.time()}]
        text = report.render(snapshot(answers=ans))
        held = text.split("Kept, and why:")[1].split("Answers from sessions")[0]
        self.assertIn("answered: sess-a still-needed", held)
        self.assertNotIn("answered:", report.render(snapshot()))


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
