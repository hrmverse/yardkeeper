# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""Hourly scheduling. Writes the job file; loading it is left to the person."""
import os
import plistlib
import shlex
import sys

from .config import home_dir

LABEL = "dev.groundskeeper.tick"


def files(platform=None):
    platform = platform or sys.platform
    pkg_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for p in (pkg_parent, home_dir(), sys.executable):
        if any(c in p for c in '"%\n\\$\r'):
            raise ValueError(f"cannot write a job file: the path {p!r} has characters the scheduler treats specially")
    argv = [sys.executable, "-m", "groundskeeper", "tick"]
    if platform == "darwin":
        path = os.path.expanduser(f"~/Library/LaunchAgents/{LABEL}.plist")
        body = plistlib.dumps({
            "Label": LABEL, "ProgramArguments": argv, "StartInterval": 3600,
            "ProcessType": "Background", "LowPriorityIO": True, "Nice": 10,
            "EnvironmentVariables": {"PYTHONPATH": pkg_parent, "GROUNDSKEEPER_HOME": home_dir(),
                                     "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"},
            "StandardOutPath": os.path.join(home_dir(), "tick.log"),
            "StandardErrorPath": os.path.join(home_dir(), "tick.log"),
        }).decode()
        return {path: body}, f"launchctl bootstrap gui/{os.getuid()} {shlex.quote(path)}"
    base = os.path.expanduser("~/.config/systemd/user/groundskeeper")
    service = (f"[Service]\nType=oneshot\nNice=10\nIOSchedulingClass=idle\n"
               f"Environment=\"PYTHONPATH={pkg_parent}\" \"GROUNDSKEEPER_HOME={home_dir()}\"\n"
               f"ExecStart={' '.join(shlex.quote(a) for a in argv)}\n")
    timer = "[Timer]\nOnBootSec=5min\nOnUnitActiveSec=1h\n\n[Install]\nWantedBy=timers.target\n"
    return {base + ".service": service, base + ".timer": timer}, "systemctl --user enable --now groundskeeper.timer"
