# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0
"""Connecting agents, the installer and the optional AI advice. No network, and every agent
folder is inside a temporary home."""
import io
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import types
import unittest
from contextlib import redirect_stdout
from unittest import mock

from yardkeeper import advise, agents, board, cli, config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class TempHome(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        env = {"HOME": self.home, "USERPROFILE": self.home, "APPDATA": os.path.join(self.home, "AppData"),
               "YARDKEEPER_HOME": os.path.join(self.home, ".yardkeeper")}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        for key in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "COPILOT_HOME"):
            os.environ.pop(key, None)
        which = mock.patch.object(agents.shutil, "which", return_value=None)
        which.start()
        self.addCleanup(which.stop)
        self.said = []

    def put(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def connect(self, agent, notices=True):
        return agents.connect(agent, notices, self.said.append)


class Connect(TempHome):
    FILE_AGENTS = ("cursor", "codex", "gemini", "copilot", "devin", "opencode")

    def test_detects_only_agents_that_are_there(self):
        self.assertEqual(agents.detect(), [])
        os.makedirs(os.path.join(self.home, ".cursor"))
        os.makedirs(os.path.join(self.home, ".codex"))
        self.assertEqual(agents.detect(), ["cursor", "codex"])

    def test_every_agent_connects_twice_and_disconnects_leaving_others_alone(self):
        for agent in self.FILE_AGENTS:
            with self.subTest(agent=agent):
                server = agents.steps(agent, False)[0]
                mine = ('model = "x"\n\n[mcp_servers.other]\ncommand = "o"\n' if agent == "codex" else
                        json.dumps({"theme": "dark", server.table: {"other": {"command": "o"}}}))
                self.put(server.path, mine)
                self.assertEqual(self.connect(agent), 0, self.said)
                once = load(server.path)
                self.assertEqual(self.connect(agent), 0, self.said)
                self.assertEqual(load(server.path), once)  # running it again changes nothing
                self.assertTrue(agents.connected(agent))
                self.assertEqual(load(server.path + ".yardkeeper-backup"), mine)
                self.assertEqual(agents.disconnect(agent, self.said.append), 0)
                after = load(server.path)
                self.assertNotIn("yardkeeper", after)
                self.assertIn("other", after)
                self.assertFalse(agents.connected(agent))

    def test_codex_file_stays_loadable_with_windows_paths(self):
        with mock.patch.object(agents, "command", return_value=["C:\\Py\\python.exe", "-P", "C:\\y k\\__main__.py"]):
            self.assertEqual(self.connect("codex", False), 0, self.said)
            path = os.path.join(self.home, ".codex", "config.toml")
            entry = tomllib.loads(load(path))["mcp_servers"]["yardkeeper"]
        self.assertEqual(entry["command"], "C:\\Py\\python.exe")
        self.assertEqual(entry["args"][-2:], ["C:\\y k\\__main__.py", "mcp"])

    def test_a_file_that_cannot_be_understood_or_is_a_link_is_left_alone(self):
        path = os.path.join(self.home, ".cursor", "mcp.json")
        self.put(path, '{ // my comment\n "mcpServers": {} }')
        before = load(path)
        self.assertEqual(self.connect("cursor", False), 1)
        self.assertEqual(load(path), before)
        target = os.path.join(self.home, "dotfiles", "gem.json")
        self.put(target, "{}")
        os.makedirs(os.path.join(self.home, ".gemini"))
        try:
            os.symlink(target, os.path.join(self.home, ".gemini", "settings.json"))
        except OSError:
            self.skipTest("no symbolic links here")
        self.assertEqual(self.connect("gemini", False), 1)
        self.assertEqual(load(target), "{}")

    @unittest.skipIf(sys.platform == "win32", "POSIX permissions")
    def test_private_settings_stay_private_and_secrets_are_never_printed(self):
        path = os.path.join(self.home, ".cursor", "mcp.json")
        self.put(path, json.dumps({"mcpServers": {"x": {"env": {"TOKEN": "s3cret-value"}}}}))
        os.chmod(path, 0o600)
        self.connect("cursor")
        for p in (path, path + ".yardkeeper-backup"):
            self.assertEqual(os.stat(p).st_mode & 0o777, 0o600, p)
        self.assertNotIn("s3cret", "\n".join(self.said))

    def test_reminder_hooks_only_when_asked_and_user_hooks_survive(self):
        path = os.path.join(self.home, ".claude", "settings.json")
        mine = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "echo mine"}]}]}}
        self.put(path, json.dumps(mine))
        done = types.SimpleNamespace(returncode=0, stdout="", stderr="")
        with mock.patch.object(agents.shutil, "which", return_value="/bin/claude"), \
                mock.patch.object(agents.subprocess, "run", return_value=done) as run:
            self.connect("claude", False)
            self.assertEqual(json.loads(load(path)), mine)
            self.connect("claude", True)
            self.connect("claude", True)
            rows = json.loads(load(path))["hooks"]["SessionStart"]
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[1]["hooks"][0]["args"][-1], "hook")
            agents.disconnect("claude", self.said.append)
        self.assertEqual(json.loads(load(path)), mine)
        added = [c.args[0] for c in run.call_args_list if "add" in c.args[0]]
        self.assertEqual(added[0][1:6], ["mcp", "add", "--scope", "user", "yardkeeper"])
        self.assertEqual({c.kwargs["cwd"] for c in run.call_args_list}, {agents.home()})
        self.assertTrue(any("removed: server registration" in line for line in self.said))

    def test_without_the_claude_command_it_says_what_to_run(self):
        self.assertEqual(self.connect("claude", False), 1)
        self.assertIn("claude mcp add --scope user yardkeeper", "\n".join(self.said))

    def test_setup_changes_nothing_without_a_yes(self):
        os.makedirs(os.path.join(self.home, ".cursor"))
        for kwargs in (dict(tty=False), dict(tty=True, ask=lambda q: "n")):
            self.assertEqual(agents.run_setup(None, False, None, False, False, say=self.said.append, **kwargs), 0)
        self.assertEqual(os.listdir(os.path.join(self.home, ".cursor")), [])
        agents.run_setup(None, False, None, False, False, say=self.said.append, tty=True,
                         ask=lambda q: "y" if "Make these" in q else "n")
        self.assertTrue(os.path.exists(os.path.join(self.home, ".cursor", "mcp.json")))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".cursor", "hooks.json")))

    def test_the_commands_written_start_from_any_folder(self):
        self.connect("cursor")
        server = json.loads(load(os.path.join(self.home, ".cursor", "mcp.json")))["mcpServers"]["yardkeeper"]
        hook = json.loads(load(os.path.join(self.home, ".cursor", "hooks.json")))["hooks"]["sessionStart"][0]
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        hello = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n"
        mcp = subprocess.run([server["command"], *server["args"]], input=hello, capture_output=True, text=True,
                             cwd=self.home, env=env, timeout=30)
        self.assertIn('"serverInfo"', mcp.stdout, mcp.stderr)
        # run it the way Cursor does: PowerShell on Windows, a POSIX shell elsewhere
        shell = ["powershell", "-NoProfile", "-Command"] if sys.platform == "win32" else ["/bin/sh", "-c"]
        ran = subprocess.run([*shell, hook["command"]], input="{}", capture_output=True, text=True,
                             cwd=self.home, env=env, timeout=90)
        self.assertEqual((ran.returncode, ran.stderr), (0, ""))
        self.assertIn("-P", hook["command"])

    def test_cursor_keeps_notices_until_it_can_show_them(self):
        board.post("c-1", "abcd1234", "held", 1)

        def run(event):
            out = io.StringIO()
            data = json.dumps({"conversation_id": "c-1", "hook_event_name": event})
            with mock.patch("sys.stdin", io.StringIO(data)), redirect_stdout(out):
                cli.hook("cursor")
            return json.loads(out.getvalue())

        self.assertEqual(run("beforeSubmitPrompt"), {"continue": True})
        self.assertIn("additional_context", run("sessionStart"))

    def test_the_repository_defines_no_project_server(self):
        self.assertFalse(os.path.exists(os.path.join(ROOT, ".mcp.json")))

    def test_skill_matches_the_plugin_and_uses_full_commands(self):
        self.assertEqual(load(os.path.join(ROOT, "yardkeeper", "skill.md")),
                         load(os.path.join(ROOT, "skills", "yardkeeper", "SKILL.md")))
        text = agents.Skill(self.home, "claude").text()
        self.assertNotIn("`yardkeeper ", text)
        self.assertIn("__main__.py", text)


class WindowsShell(TempHome):
    """Cursor and Codex hand the hook line to PowerShell, which cannot run a line that merely
    starts with a quoted path: it needs the call operator."""

    def test_hook_and_skill_commands_are_written_for_powershell(self):
        from yardkeeper import agents
        exe = r"C:\Users\Ann O'Hara\.yardkeeper\app\Scripts\python.exe"
        with mock.patch.object(agents.sys, "platform", "win32"), mock.patch.object(agents.sys, "executable", exe):
            quoted = "& 'C:\\Users\\Ann O''Hara\\".replace("\\\\", "\\")
            for name in ("cursor", "codex"):
                entry = [x for x in agents.steps(name, True) if isinstance(x, agents.Hooks)][0].entry
                entry = entry["hooks"][0] if name == "codex" else entry
                for key in ("command", "commandWindows") if name == "codex" else ("command",):
                    self.assertTrue(entry[key].startswith(quoted), entry[key])
                skill = [x for x in agents.steps(name, False) if isinstance(x, agents.Skill)][0]
                self.assertIn("`" + quoted, skill.text())
            claude = [x for x in agents.steps("claude", False) if isinstance(x, agents.Skill)][0]
            self.assertNotIn("`& ", claude.text())  # Claude Code's shell there is usually bash


class Installer(TempHome):
    def test_installs_a_command_and_removes_it_again(self):
        import install
        with mock.patch.dict(os.environ, {"YARDKEEPER_BIN": os.path.join(self.home, "bin")}):
            p = install.paths()

            def fake(argv):
                if "venv" in argv:
                    os.makedirs(os.path.dirname(p["exe"]), exist_ok=True)
                return 0

            with mock.patch.object(install.subprocess, "call", side_effect=fake), \
                    mock.patch("builtins.print"), mock.patch.object(install.shutil, "which", return_value="git"):
                self.assertEqual(install.main(["--no-connect"]), 0)
                self.assertIn(p["exe"], load(p["launcher"]))
                self.assertEqual(install.main(["--no-connect"]), 0)  # again is an upgrade
                install.main(["--uninstall"])
            self.assertFalse(os.path.exists(p["launcher"]))
            self.assertFalse(os.path.exists(p["app"]))
            self.assertTrue(os.path.isdir(install.data_dir()))

    def test_path_advice_changes_only_the_users_own_path(self):
        import install
        windows = install.path_advice(r"C:\Users\a b\.local\bin", "win32", "")
        # $env:Path is the machine and user PATH joined; writing it back duplicates the machine's
        self.assertNotIn("$env:Path", windows)
        self.assertIn('GetEnvironmentVariable("Path", "User")', windows)
        self.assertIn("~/.zshrc", install.path_advice("/h/bin", "darwin", "/bin/zsh"))
        self.assertIn("~/.bash_profile", install.path_advice("/h/bin", "darwin", "/bin/bash"))
        self.assertIn("~/.bashrc", install.path_advice("/h/bin", "linux", "/bin/bash"))

    def test_never_replaces_someone_elses_command_or_folder(self):
        import install
        with mock.patch.dict(os.environ, {"YARDKEEPER_BIN": os.path.join(self.home, "bin")}):
            p = install.paths()
            self.put(p["launcher"], "mine")
            with self.assertRaises(SystemExit), mock.patch("builtins.print"):
                install.install(ROOT, False)
            self.assertEqual(load(p["launcher"]), "mine")
            os.remove(p["launcher"])
            self.put(os.path.join(p["app"], "precious"), "x")
            with self.assertRaises(SystemExit), mock.patch("builtins.print"):
                install.install(ROOT, False)
            with mock.patch("builtins.print"):
                install.uninstall()
            self.assertTrue(os.path.exists(os.path.join(p["app"], "precious")))


class Advice(unittest.TestCase):
    def snap(self):
        home = os.path.expanduser("~")
        return {"free": 100 * 2**30, "items": [
            {"id": "aaaa1111", "kind": "worktree", "path": os.path.join(home, "code", "secret-client"),
             "bytes": 5 * 2**30, "tier": None, "owner": "sess-a", "merged": "no",
             "blockers": [f"uncommitted file {home}/code/secret-client/plan.txt"]},
            {"id": "bbbb2222", "kind": "orphan-build", "path": "/x/DerivedData/Runner", "bytes": 2**30,
             "tier": 1, "blockers": []}]}

    def sdk(self, answer, stop="end_turn"):
        errors = types.SimpleNamespace(**{n: type(n, (Exception,), {}) for n in (
            "AuthenticationError", "NotFoundError", "RateLimitError", "APIConnectionError", "APIStatusError")})
        self.sent = []

        def create(**kw):
            self.sent.append(kw)
            return types.SimpleNamespace(stop_reason=stop, usage=types.SimpleNamespace(input_tokens=1000, output_tokens=200),
                                         content=[types.SimpleNamespace(type="text", text=json.dumps(answer))])

        client = types.SimpleNamespace(beta=types.SimpleNamespace(messages=types.SimpleNamespace(create=create)))
        return errors, client

    def test_payload_has_no_home_path_and_names_can_be_left_out(self):
        full = json.dumps(advise.payload(self.snap()))
        self.assertNotIn(os.path.expanduser("~"), full)
        self.assertIn("secret-client", full)
        bare = json.dumps(advise.payload(self.snap(), names=False))
        for word in ("secret-client", "sess-a", "plan.txt"):
            self.assertNotIn(word, bare)

    def test_nothing_is_sent_without_a_yes(self):
        said = []
        sdk = self.sdk({})
        for kwargs in (dict(show=True), dict(tty=False), dict(tty=True, ask_user=lambda q: "")):
            advise.run(config.Config(), self.snap(), say=said.append, sdk=sdk, **kwargs)
        self.assertEqual(self.sent, [])
        self.assertFalse(config.Config().ai_enabled)

    def test_the_model_cannot_make_a_kept_item_removable_or_invent_one(self):
        answer = {"summary": "s\x1b[2J", "items": [
            {"id": "aaaa1111", "action": "review_then_approve", "reason": "looks old", "question": ""},
            {"id": "ffff9999", "action": "review_then_approve", "reason": "invented", "question": ""},
            {"id": "bbbb2222", "action": "review_then_approve", "reason": "orphan", "question": ""}]}
        said = []
        advise.run(config.Config(), self.snap(), yes=True, say=said.append, sdk=self.sdk(answer))
        out = said[-1]
        self.assertNotIn("\x1b", out)
        self.assertNotIn("ffff9999", out)
        self.assertNotIn("approve aaaa1111", out)
        self.assertIn("approve bbbb2222", out)
        self.assertIn("1000 input", out)
        sent = self.sent[0]
        self.assertEqual((sent["model"], sent["fallbacks"]), ("claude-opus-5-5", "default"))
        self.assertEqual(sent["output_config"]["format"]["type"], "json_schema")

    def test_a_refusal_is_reported_not_shown_as_advice(self):
        with self.assertRaisesRegex(advise.Unavailable, "declined"):
            advise.ask({"items": []}, "claude-opus-5-5", self.sdk({}, stop="refusal"))


class UiIsMentioned(unittest.TestCase):
    """A new install must say how to open the page that shows every session."""

    def test_bare_command_and_doctor_name_the_ui(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main([]), 0)
        self.assertIn("yardkeeper ui", out.getvalue())
        lines = []
        with mock.patch.object(agents, "detect", return_value=[]), \
                mock.patch.object(config, "load", return_value=config.Config()), \
                mock.patch.object(cli.subprocess, "run", return_value=types.SimpleNamespace(stdout="")):
            cli.doctor(say=lines.append)
        self.assertTrue(any("yardkeeper ui" in line for line in lines))

    def test_setup_ending_names_the_ui(self):
        lines = []
        with mock.patch.object(agents, "detect", return_value=["claude"]), \
                mock.patch.object(agents, "connect", return_value=0):
            agents.run_setup(None, True, False, False, False, say=lines.append, tty=False)
        self.assertTrue(any("yardkeeper ui" in line for line in lines))


if __name__ == "__main__":
    unittest.main()
