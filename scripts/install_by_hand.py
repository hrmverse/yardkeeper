# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0
"""Install the way a person does: a real terminal, typed answers, then the PATH command it prints.

    python scripts/install_by_hand.py [--change-windows-path]

Everything goes into a throwaway home. On Windows the PATH command changes the real user PATH, so it
runs only with --change-windows-path (for a CI machine that is thrown away); needs `pip install pywinpty`."""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WINDOWS = sys.platform == "win32"
ANSI = re.compile(r"\x1b(\[[0-9;?]*[A-Za-z]|\][^\x07]*\x07|[=>])")


def converse(argv, env, cwd, answers, timeout=600):
    """Run argv in a terminal; type each answer when its question appears. Returns the transcript."""
    seen, pending, deadline = "", list(answers), time.time() + timeout
    if WINDOWS:
        import winpty  # pywinpty
        proc = winpty.PtyProcess.spawn(argv, cwd=cwd, env=env, dimensions=(50, 400))

        def read():
            try:
                return proc.read(4096)
            except EOFError:
                return None

        def type_line(text):
            proc.write(text + "\r\n")
    else:
        import pty
        import select
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(cwd)
            os.execve(argv[0], argv, env)

        def read():
            if not select.select([fd], [], [], 1.0)[0]:
                return ""
            try:
                data = os.read(fd, 4096)
            except OSError:
                return None
            return data.decode("utf-8", "replace") if data else None

        def type_line(text):
            os.write(fd, (text + "\n").encode())
    asked = 0
    while time.time() < deadline:
        chunk = read()
        if chunk is None:
            break
        seen += ANSI.sub("", chunk)
        if pending and pending[0][0] in seen[asked:]:
            question, answer = pending.pop(0)
            asked = len(seen)
            type_line(answer)
        if WINDOWS and not proc.isalive() and not chunk:
            break
    else:
        raise SystemExit("timed out; so far:\n" + seen)
    return seen, [q for q, _ in pending]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--change-windows-path", action="store_true")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    failures = []

    def check(name, good):
        print("%s  %s" % ("ok  " if good else "FAIL", name))
        if not good:
            failures.append(name)

    for say_yes in (False, True):
        base = tempfile.mkdtemp(prefix="yk hand ")
        os.mkdir(os.path.join(base, ".cursor"))
        bin_dir = os.path.join(base, ".local", "bin")  # the default place, reached the default way
        shell = shutil.which("zsh" if sys.platform == "darwin" else "bash") if not WINDOWS else ""
        env = dict(os.environ, HOME=base, USERPROFILE=base, SHELL=shell or "",
                   APPDATA=os.path.join(base, "AppData", "Roaming"), PYTHONUNBUFFERED="1")
        for name in ("YARDKEEPER_HOME", "YARDKEEPER_BIN", "CODEX_HOME", "CLAUDE_CONFIG_DIR", "ZDOTDIR"):
            env.pop(name, None)
        # only git and the system, so the machine's own agent programs are not detected
        env["PATH"] = os.pathsep.join([os.path.dirname(shutil.which("git"))]
                                      + ([os.environ["SystemRoot"] + r"\System32"] if WINDOWS else ["/usr/bin", "/bin"]))
        answer = "y" if say_yes else "n"
        out, unasked = converse([sys.executable, os.path.join(ROOT, "install.py")], env, base,
                                [("short reminders", answer), ("Make these changes?", answer)])
        print(out)
        print("======== answered %s" % answer)
        check("both questions were asked", not unasked)
        check("installer finished", "Done. Next:" in out)
        mcp = os.path.join(base, ".cursor", "mcp.json")
        hooks = os.path.join(base, ".cursor", "hooks.json")
        if not say_yes:
            check("answering no changes nothing", not os.path.exists(mcp) and not os.path.exists(hooks))
        else:
            check("answering yes connects Cursor with reminders", os.path.exists(mcp) and os.path.exists(hooks))
            check("says the folder is not on PATH", "is not on your PATH" in out)
            command = [line.strip() for line in out.splitlines()
                       if line.strip().startswith(("echo 'export PATH", "PowerShell:"))]
            check("prints one PATH command", len(command) == 1)
            if command:
                follow_path_advice(command[0], env, bin_dir, shell, args, check)
        shutil.rmtree(base, ignore_errors=True)
    print("\nRESULT " + json.dumps({"platform": sys.platform, "failures": failures}))
    return 1 if failures else 0


def follow_path_advice(command, env, bin_dir, shell, args, check):
    if WINDOWS:
        if not args.change_windows_path:
            print("skip  running the PATH command (pass --change-windows-path on a throwaway machine)")
            return
        # the runner's own PowerShell and real environment: this is the registry value a person changes
        def powershell(line):
            return subprocess.run(["powershell", "-NoProfile", "-Command", line], capture_output=True,
                                  text=True, timeout=120).stdout.strip()
        read = '[Environment]::GetEnvironmentVariable("Path", "User")'
        before = powershell(read)
        powershell(command.split("PowerShell:", 1)[1].strip())
        after = powershell(read)
        check("user PATH gains exactly the new folder", after == before + ";" + bin_dir)
        found = powershell('$env:Path = %s; (Get-Command yardkeeper -ErrorAction SilentlyContinue).Source' % read)
        check("a new terminal finds yardkeeper (%s)" % found, found.lower().endswith("yardkeeper.cmd"))
    else:
        subprocess.run([shell, "-c", command], env=env, check=True, timeout=60)
        # the shells a terminal window starts: interactive zsh, login bash on macOS, interactive bash on Linux
        flags = ["-i", "-c"] if sys.platform != "darwin" or "zsh" in shell else ["-l", "-c"]
        done = subprocess.run([shell, *flags, "command -v yardkeeper && yardkeeper --help"], env=env,
                              capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        check("a new terminal finds and runs yardkeeper", done.returncode == 0 and bin_dir in done.stdout)


if __name__ == "__main__":
    sys.exit(main())
