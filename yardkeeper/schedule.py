# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""Hourly scheduling. Writes the job file; loading it is left to the person."""
import os
import plistlib
import shlex
import sys

from .config import home_dir

LABEL = "dev.yardkeeper.tick"


def windows_task(pkg_parent, home, exe):
    """Task Scheduler definition: hourly, low priority, only while the user is logged on."""
    from xml.sax.saxutils import escape
    for p in (pkg_parent, home, exe):
        if any(c in p for c in '"&%^|<>\r\n;!\''):
            raise ValueError(f"cannot write a job file: the path {p!r} has characters the scheduler treats specially")
    cmd = f'/c "set PYTHONPATH={pkg_parent}&& set YARDKEEPER_HOME={home}&& "{exe}" -m yardkeeper tick"'
    return ('<?xml version="1.0" encoding="UTF-16"?>\n'
            '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">'
            '<Triggers><TimeTrigger><Repetition><Interval>PT1H</Interval><StopAtDurationEnd>false</StopAtDurationEnd>'
            '</Repetition><StartBoundary>2026-01-01T00:00:00</StartBoundary><Enabled>true</Enabled></TimeTrigger></Triggers>'
            '<Principals><Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel>'
            '</Principal></Principals><Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>'
            '<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>'
            '<ExecutionTimeLimit>PT2H</ExecutionTimeLimit><Priority>7</Priority></Settings>'
            f'<Actions Context="Author"><Exec><Command>cmd.exe</Command><Arguments>{escape(cmd)}</Arguments></Exec></Actions></Task>')


def files(platform=None):
    platform = platform or sys.platform
    pkg_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for p in (pkg_parent, home_dir(), sys.executable) if platform != "win32" else ():
        if any(c in p for c in '"%\n\\$\r'):
            raise ValueError(f"cannot write a job file: the path {p!r} has characters the scheduler treats specially")
    argv = [sys.executable, "-m", "yardkeeper", "tick"]
    if platform == "win32":
        path = os.path.join(home_dir(), "yardkeeper-task.xml")
        return ({path: windows_task(pkg_parent, home_dir(), sys.executable)},
                f'schtasks /Create /TN Yardkeeper /XML "{path}" /F')
    if platform == "darwin":
        path = os.path.expanduser(f"~/Library/LaunchAgents/{LABEL}.plist")
        body = plistlib.dumps({
            "Label": LABEL, "ProgramArguments": argv, "StartInterval": 3600,
            "ProcessType": "Background", "LowPriorityIO": True, "Nice": 10,
            "EnvironmentVariables": {"PYTHONPATH": pkg_parent, "YARDKEEPER_HOME": home_dir(),
                                     "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"},
            "StandardOutPath": os.path.join(home_dir(), "tick.log"),
            "StandardErrorPath": os.path.join(home_dir(), "tick.log"),
        }).decode()
        return {path: body}, f"launchctl bootstrap gui/{os.getuid()} {shlex.quote(path)}"
    base = os.path.expanduser("~/.config/systemd/user/yardkeeper")
    service = (f"[Service]\nType=oneshot\nNice=10\nIOSchedulingClass=idle\n"
               f"Environment=\"PYTHONPATH={pkg_parent}\" \"YARDKEEPER_HOME={home_dir()}\"\n"
               f"ExecStart={' '.join(shlex.quote(a) for a in argv)}\n")
    timer = "[Timer]\nOnBootSec=5min\nOnUnitActiveSec=1h\n\n[Install]\nWantedBy=timers.target\n"
    return {base + ".service": service, base + ".timer": timer}, "systemctl --user enable --now yardkeeper.timer"
