# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0
"""One installer for macOS, Linux and Windows.

    python3 install.py          (Windows:  py install.py)
    python3 install.py --ai     also install what `yardkeeper advise` needs
    python3 install.py --uninstall

It makes a private Python environment, puts a `yardkeeper` command in ~/.local/bin, then offers to
connect the coding agents it finds. Kept to old syntax on purpose, so an old Python can still
say what is wrong."""
import argparse
import os
import shutil
import subprocess
import sys

MARK = "installed-by-yardkeeper"
WINDOWS = sys.platform == "win32"


def data_dir():
    return os.path.realpath(os.path.expanduser(os.environ.get("YARDKEEPER_HOME", "~/.yardkeeper")))


def paths():
    app = os.path.join(data_dir(), "app")
    scripts = os.path.join(app, "Scripts" if WINDOWS else "bin")
    bin_dir = os.path.expanduser(os.environ.get("YARDKEEPER_BIN", os.path.join("~", ".local", "bin")))
    return {"app": app, "python": os.path.join(scripts, "python.exe" if WINDOWS else "python"),
            "exe": os.path.join(scripts, "yardkeeper.exe" if WINDOWS else "yardkeeper"),
            "bin": bin_dir, "launcher": os.path.join(bin_dir, "yardkeeper.cmd" if WINDOWS else "yardkeeper")}


def our_launcher(p):
    path = p["launcher"]
    if os.path.islink(path):
        return os.readlink(path) == p["exe"]
    try:
        with open(path) as fh:
            return MARK in fh.read(500)
    except (OSError, UnicodeDecodeError):
        return False


def launcher_text(p):
    if WINDOWS:
        return '@echo off\r\nrem %s\r\n"%s" %%*\r\n' % (MARK, p["exe"])
    return '#!/bin/sh\n# %s\nexec "%s" "$@"\n' % (MARK, p["exe"])


def say(text):
    print(text, flush=True)


def install(source, ai):
    p = paths()
    marker = os.path.join(p["app"], MARK)
    if os.path.exists(p["app"]) and not os.path.exists(marker):
        raise SystemExit("%s exists and was not made by this installer; move it away first" % p["app"])
    if os.path.lexists(p["launcher"]) and not our_launcher(p):
        raise SystemExit("%s already exists and is not Yardkeeper's; move it away first" % p["launcher"])
    os.makedirs(data_dir(), mode=0o700, exist_ok=True)
    say("1/3  Making a private Python environment in %s" % p["app"])
    if subprocess.call([sys.executable, "-m", "venv", p["app"]]):
        raise SystemExit("Could not make the environment. On Debian or Ubuntu run:  sudo apt install python3-venv")
    with open(marker, "w") as fh:
        fh.write("safe to delete with: python3 install.py --uninstall\n")
    say("2/3  Installing Yardkeeper%s (downloads from the Python package index)" % (" with AI advice" if ai else ""))
    target = source + "[ai]" if ai else source
    if subprocess.call([p["python"], "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                        "--upgrade", target]):
        raise SystemExit("pip could not install it; the message above says why (network or proxy?)")
    os.makedirs(p["bin"], exist_ok=True)
    if os.path.lexists(p["launcher"]):
        os.remove(p["launcher"])
    with open(p["launcher"], "w", newline="") as fh:
        fh.write(launcher_text(p))
    os.chmod(p["launcher"], 0o755)
    say("3/3  Command installed: %s" % p["launcher"])
    return p


def on_path(folder):
    want = os.path.normcase(os.path.abspath(folder))
    return any(os.path.normcase(os.path.abspath(x)) == want for x in os.environ.get("PATH", "").split(os.pathsep) if x)


def path_advice(folder, platform, shell):
    """The one command that adds the folder to the person's own PATH."""
    if platform == "win32":
        # only the user's PATH is read and written; the running PATH also holds the machine's entries
        return ('  PowerShell:  [Environment]::SetEnvironmentVariable("Path", '
                '[Environment]::GetEnvironmentVariable("Path", "User") + ";%s", "User")' % folder)
    if "zsh" in shell:
        startup = ".zshrc"
    else:  # macOS terminals start bash as a login shell, which skips .bashrc
        startup = ".bash_profile" if platform == "darwin" else ".bashrc"
    return "  echo 'export PATH=\"%s:$PATH\"' >> ~/%s" % (folder, startup)


def uninstall():
    p = paths()
    if os.path.exists(p["exe"]):
        subprocess.call([p["exe"], "setup", "--remove", "--yes"])
        subprocess.call([p["exe"], "schedule", "--remove"])  # the hourly and 5-minute jobs, if they were set up
    if os.path.lexists(p["launcher"]) and our_launcher(p):
        os.remove(p["launcher"])
        say("removed %s" % p["launcher"])
    if os.path.exists(os.path.join(p["app"], MARK)):
        shutil.rmtree(p["app"])
        say("removed %s" % p["app"])
    say("Your settings and reports in %s were kept; delete that folder too if you want everything gone." % data_dir())
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Install Yardkeeper.")
    ap.add_argument("--ai", action="store_true", help="also install what `yardkeeper advise` needs")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--no-connect", action="store_true", help="do not offer to connect coding agents")
    ap.add_argument("--yes", action="store_true", help="connect found agents without asking (no reminder hooks)")
    args = ap.parse_args(argv)
    if sys.version_info < (3, 11):
        raise SystemExit("Yardkeeper needs Python 3.11 or newer; this is %d.%d.\n"
                         "macOS: brew install python   Windows: winget install Python.Python.3.12\n"
                         "Linux: install python3.11 or newer, then run it with that version." % sys.version_info[:2])
    if args.uninstall:
        return uninstall()
    if not shutil.which("git"):
        raise SystemExit("Yardkeeper needs git. Install git, then run this again.")
    source = os.path.dirname(os.path.abspath(__file__))
    p = install(source, args.ai)
    if not args.no_connect:
        say("\nConnecting coding agents:")
        subprocess.call([p["exe"], "setup"] + (["--yes"] if args.yes else []))
    run = "yardkeeper"
    if not on_path(p["bin"]):
        run = p["launcher"]
        say("\n%s is not on your PATH. Add it:" % p["bin"])
        say(path_advice(p["bin"], sys.platform, os.environ.get("SHELL", "")))
        say("then open a new terminal.")
    say("\nDone. Next:")
    say("  %s start               reads only; shows what it sees" % run)
    say("  %s schedule --write --start   hourly report and a 5-minute disk and load check (delete nothing)" % run)
    say("  %s ui                  open the page that shows every session" % run)
    say("  %s doctor              check that everything is connected" % run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
