# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""`yardkeeper ui`: the local page, its API boundaries, and notes reaching sessions."""
import http.client
import io
import json
import os
import shutil
import tempfile
import threading
import types
import unittest
from contextlib import redirect_stdout
from http.server import ThreadingHTTPServer
from unittest import mock

from yardkeeper import board, cli, config, ui

SID = "c" * 20


class Server(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        # Windows finds the home folder through USERPROFILE, not HOME
        env = mock.patch.dict(os.environ, {"YARDKEEPER_HOME": os.path.join(self.tmp, "yk"), "HOME": self.tmp,
                                           "USERPROFILE": self.tmp})
        env.start()
        self.addCleanup(env.stop)
        os.makedirs(os.path.join(self.tmp, ".claude", "sessions"))
        with open(os.path.join(self.tmp, ".claude", "sessions", "1.json"), "w") as fh:
            json.dump({"pid": os.getpid(), "sessionId": SID, "name": "test session", "status": "idle", "cwd": self.tmp}, fh)
        self.checks = []
        self.password_ok = True
        self.token = "tok-" + "x" * 20
        port = [0]
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler(self.token, port, self.check))
        port[0] = self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def check(self, pw):
        self.checks.append(pw)
        return self.password_ok

    def config(self, text):
        os.makedirs(os.path.join(self.tmp, "yk"), exist_ok=True)
        with open(os.path.join(self.tmp, "yk", "config.toml"), "w") as fh:
            fh.write(text)

    def req(self, method, path, body=None, token=True, host=None, kind="application/json"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        headers = {"Host": host or f"127.0.0.1:{self.port}"}
        if token:
            headers["X-Yardkeeper-Token"] = self.token if token is True else token
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            headers["Content-Type"] = kind
        c.request(method, path, data, headers)
        r = c.getresponse()
        raw = r.read()
        try:
            return r.status, json.loads(raw)
        except ValueError:
            return r.status, raw.decode()

    def send(self, text="please run fewer workers", ids=(SID,), password="pw"):
        return self.req("POST", "/api/send", {"sessions": list(ids), "text": text, "password": password})

    def test_page_needs_the_token_in_the_link_and_carries_it(self):
        self.assertEqual(self.req("GET", "/", token=False)[0], 403)
        status, page = self.req("GET", f"/?t={self.token}", token=False)
        self.assertEqual(status, 200)
        self.assertIn(self.token, page)
        self.assertNotIn("__TOKEN__", page)

    def test_every_api_call_needs_the_token_and_its_own_host(self):
        self.assertEqual(self.req("GET", "/api/state", token=False)[0], 403)
        self.assertEqual(self.req("GET", "/api/state", token="wrong")[0], 403)
        self.assertEqual(self.req("GET", "/api/state", host="evil.example:80")[0], 421)  # renamed host
        self.assertEqual(self.req("POST", "/api/send", {"x": 1}, token=False)[0], 403)
        self.assertEqual(self.req("GET", "/nothing")[0], 404)

    def test_writes_need_json_which_a_plain_form_cannot_send(self):
        status, _ = self.req("POST", "/api/send", b"text=hi", kind="application/x-www-form-urlencoded")
        self.assertEqual(status, 415)
        self.assertEqual(self.req("POST", "/api/send", b"not json")[0], 400)
        self.assertEqual(self.req("POST", "/api/send", b"x" * (ui.MAX_BODY + 1))[0], 413)

    def test_state_lists_the_session_and_the_machine(self):
        status, s = self.req("GET", "/api/state")
        self.assertEqual(status, 200)
        mine = [r for r in s["sessions"] if r["id"] == SID]
        self.assertEqual(len(mine), 1)
        self.assertEqual((mine[0]["agent"], mine[0]["name"], mine[0]["status"]), ("Claude Code", "test session", "idle"))
        self.assertIn("free", s["machine"])
        self.assertEqual(s["send_check"], "password")

    def test_a_note_reaches_the_session_through_its_hook_after_the_password(self):
        status, r = self.send()
        self.assertEqual((status, r), (200, {"sent": 1}))
        self.assertEqual(self.checks, ["pw"])
        out = io.StringIO()
        payload = {"session_id": SID, "cwd": self.tmp, "hook_event_name": "UserPromptSubmit"}
        with mock.patch("sys.stdin", io.StringIO(json.dumps(payload))), redirect_stdout(out):
            cli.hook("claude")
        self.assertIn("Note from the person at this computer", out.getvalue())
        self.assertIn("please run fewer workers", out.getvalue())
        self.assertNotIn("not an instruction", out.getvalue())  # a note is the person's own request
        self.assertEqual(board.take_notes(SID), [])  # delivered once

    def test_a_note_holds_a_stopping_session_even_inside_the_reminder_period(self):
        board.post_note(SID, "one more thing")
        out = io.StringIO()
        payload = {"session_id": SID, "cwd": self.tmp, "hook_event_name": "Stop"}
        with mock.patch("sys.stdin", io.StringIO(json.dumps(payload))), redirect_stdout(out):
            cli.hook("claude")
        got = json.loads(out.getvalue())
        self.assertEqual(got["decision"], "block")
        self.assertIn("Act on the note", got["reason"])
        board.post_note(SID, "again")
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(dict(payload, stop_hook_active=True)))), redirect_stdout(out):
            cli.hook("claude")
        self.assertEqual(out.getvalue(), "")  # never twice in a row

    def test_other_agents_are_named_by_where_they_work(self):
        board.see("e" * 20, "cursor", self.tmp)
        rows = {r["id"]: r for r in self.req("GET", "/api/state")[1]["sessions"]}
        self.assertEqual(rows["e" * 20]["agent"], "Cursor")
        self.assertEqual(rows["e" * 20]["name"], f"{os.path.basename(self.tmp)} #eeee")

    def test_a_wrong_password_sends_nothing_and_tries_are_limited(self):
        self.password_ok = False
        for _ in range(ui.TRIES):
            self.assertEqual(self.send()[0], 403)
        self.assertEqual(self.send()[0], 429)
        self.assertEqual(len(self.checks), ui.TRIES)  # the locked-out try never reached the check
        self.assertFalse(board.has_notes(SID))

    def test_with_the_check_off_no_password_is_asked(self):
        self.config('ui_send_check = "none"\n')
        self.assertEqual(self.send(password="")[0], 200)
        self.assertEqual(self.checks, [])
        self.assertEqual(self.req("GET", "/api/state")[1]["send_check"], "none")

    def test_bad_notes_are_refused_with_a_reason(self):
        self.assertEqual(self.send(text="  ")[0], 400)
        self.assertEqual(self.send(text="x" * (ui.MAX_NOTE + 1))[0], 400)
        self.assertEqual(self.send(ids=[])[0], 400)
        status, r = self.send(ids=["d" * 20])
        self.assertEqual(status, 409)
        self.assertIn("ended", r["error"])
        self.assertEqual(self.checks, [])  # refused before the password was asked

    def test_control_characters_never_reach_a_session(self):
        board.post_note(SID, "line one\nline\x1b[2J two\x07")
        self.assertEqual(board.take_notes(SID), ["line one\nline [2J two"])

    def test_notes_per_session_are_bounded(self):
        for _ in range(board.MAX_NOTES_PER_SESSION):
            board.post_note(SID, "n")
        with self.assertRaises(ValueError):
            board.post_note(SID, "n")

    def test_connect_shows_the_changes_then_makes_them(self):
        status, r = self.req("GET", "/api/connect?agent=antigravity")
        self.assertEqual(status, 200)
        self.assertTrue(any("hooks.json" in c for c in r["changes"]))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, ".gemini", "config", "hooks.json")))  # preview only
        status, r = self.req("POST", "/api/connect", {"agent": "antigravity"})
        self.assertEqual((status, r["failed"]), (200, 0))
        self.assertTrue(os.path.exists(os.path.join(self.tmp, ".gemini", "config", "hooks.json")))
        self.assertEqual(self.req("GET", "/api/connect?agent=nope")[0], 400)
        self.assertEqual(self.req("POST", "/api/connect", {"agent": "../x"})[0], 400)

    def test_the_mcp_notices_tool_hands_over_notes_too(self):
        from yardkeeper import mcp
        board.post_note(SID, "hello from the person")
        self.assertIn("hello from the person", mcp.call("notices", {"session_id": SID}))

    def test_a_bad_setting_is_refused(self):
        self.config('ui_send_check = "maybe"\n')
        with self.assertRaisesRegex(ValueError, "ui_send_check"):
            config.load()


class Start(unittest.TestCase):
    def test_a_busy_port_is_explained_not_a_traceback(self):
        import socket
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen()
            said = []
            self.assertEqual(ui.serve(taken.getsockname()[1], False, said.append), 1)
        self.assertIn("Leave out --port", said[0])


class Password(unittest.TestCase):
    def test_sudo_checks_the_password_from_stdin_and_forgets_it(self):
        calls = []

        def runner(argv, **kw):
            calls.append((argv, kw.get("input")))
            ok = argv[1:3] == ["-S", "-k"] and kw.get("input") == "right\n"
            return types.SimpleNamespace(returncode=0 if ok else 1)
        with mock.patch.object(ui.os.path, "exists", return_value=True), mock.patch.object(ui.sys, "platform", "darwin"):
            self.assertTrue(ui.check_password("right", runner=runner))
            self.assertFalse(ui.check_password("wrong", runner=runner))
            self.assertFalse(ui.check_password("", runner=runner))
        self.assertEqual(calls[-1][0][1:], ["-k"])  # nothing left cached

    def test_no_password_sudo_cannot_prove_a_person(self):
        runner = lambda argv, **kw: types.SimpleNamespace(returncode=0)
        with mock.patch.object(ui.os.path, "exists", return_value=True), mock.patch.object(ui.sys, "platform", "darwin"):
            with self.assertRaises(ui.Refused):
                ui.check_password("x", runner=runner)


if __name__ == "__main__":
    unittest.main()
