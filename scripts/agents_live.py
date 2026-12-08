# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0
"""Install into a throwaway home, connect every agent, then ask each real agent program what it sees.

    python scripts/agents_live.py [--require claude,codex,...]

Needs no login or API key. Only the child processes get the throwaway home; yours is not touched.
The home has a space in its name on purpose: many Windows user folders do."""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENTS = ("claude", "cursor", "codex", "gemini", "copilot", "devin", "opencode")
# program: (arguments that list servers, does listing also start the server and report it connected?)
CHECKS = {"claude": (["mcp", "list"], True), "codex": (["mcp", "list"], False),
          "gemini": (["mcp", "list"], True), "copilot": (["mcp", "list"], False),
          "opencode": (["mcp", "list"], True)}
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def run(argv, env, cwd, timeout=180):
    try:
        done = subprocess.run(argv, env=env, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    return done.returncode, ANSI.sub("", done.stdout + done.stderr)


def seen(output, must_connect):
    """The lines that name our server; with must_connect, one of them must say it connected."""
    lines = [line for line in output.splitlines() if "yardkeeper" in line.lower()]
    if not must_connect:
        return bool(lines)
    text = " ".join(lines).lower()
    return "connected" in text and not re.search(r"fail|disconnected|not connected", text)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--require", default="", help="agent programs that must be installed and must see the server")
    required = [a for a in ap.parse_args().require.split(",") if a]
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    base = tempfile.mkdtemp(prefix="yk live ")
    env = dict(os.environ, HOME=base, USERPROFILE=base, YARDKEEPER_HOME=os.path.join(base, ".yardkeeper"),
               YARDKEEPER_BIN=os.path.join(base, "bin"), APPDATA=os.path.join(base, "AppData", "Roaming"),
               LOCALAPPDATA=os.path.join(base, "AppData", "Local"))
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "COPILOT_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
        env.pop(name, None)
    exe = os.path.join(base, "bin", "yardkeeper.cmd" if sys.platform == "win32" else "yardkeeper")
    results, failures = {}, []

    code, out = run([sys.executable, os.path.join(ROOT, "install.py"), "--no-connect"], env, base, 600)
    print(out)
    if code:
        raise SystemExit("install failed")
    for agent in AGENTS:
        code, out = run([exe, "setup", agent, "--yes", "--notices"], env, base)
        print(out)
        if code or "not done" in out:
            failures.append("setup " + agent)
    code, out = run([exe, "doctor"], env, base)
    print(out)
    if code or "agent server starts: yes" not in out:
        failures.append("doctor")

    def ask_programs(stage):
        for agent, (args, must_connect) in CHECKS.items():
            program = shutil.which(agent)
            if not program:
                print("---- %s: not installed here" % agent)
                if agent in required and stage == "connected":
                    failures.append(agent + " not installed")
                continue
            version = run([program, "--version"], env, base)[1].strip().splitlines()[:1]
            child = env
            if agent == "codex" and sys.platform == "win32":
                # Codex asks Windows for the user folder and ignores HOME and USERPROFILE
                child = dict(env, CODEX_HOME=os.path.join(base, ".codex"))
            code, out = run([program, *args], child, base)
            print("---- %s %s, %s: %s (exit %s)\n%s" % (agent, version, stage, " ".join(args), code, out.strip()[:1500]))
            if stage == "connected":
                results[agent] = "sees it" if seen(out, must_connect) else "DOES NOT see it"
                if agent in required and not seen(out, must_connect):
                    failures.append(agent + " does not see the server")
            elif results.get(agent) == "sees it" and seen(out, False):
                failures.append(agent + " still lists the server after uninstall")

    # Gemini starts no server from an untrusted folder; trust the throwaway one so it really connects
    with open(os.path.join(base, ".gemini", "trustedFolders.json"), "w", encoding="utf-8") as fh:
        json.dump({base: "TRUST_FOLDER", os.path.realpath(base): "TRUST_FOLDER"}, fh)
    ask_programs("connected")
    code, out = run([sys.executable, os.path.join(ROOT, "install.py"), "--uninstall"], env, base, 600)
    print(out)
    if code or os.path.exists(exe):
        failures.append("uninstall")
    ask_programs("uninstalled")

    shutil.rmtree(base, ignore_errors=True)
    print("\nRESULT " + json.dumps({"platform": sys.platform, "agents": results, "failures": failures}))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
