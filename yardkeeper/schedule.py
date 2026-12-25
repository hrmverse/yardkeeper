# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0

"""Hourly scheduling. Writes the job file; loading it is left to the person."""
import os
import plistlib
import shlex
import sys

from .config import home_dir
from .system import run as run_command

LABEL = "dev.yardkeeper.tick"


def windows_task(pkg_parent, home, exe, job="tick", every="PT1H"):
    """Task Scheduler definition: hourly, low priority, only while the user is logged on."""
    from xml.sax.saxutils import escape
    for p in (pkg_parent, home, exe):
        if any(c in p for c in '"&%^|<>\r\n;!\''):
            raise ValueError(f"cannot write a job file: the path {p!r} has characters the scheduler treats specially")
    cmd = f'/c "set PYTHONPATH={pkg_parent}&& set YARDKEEPER_HOME={home}&& "{exe}" -m yardkeeper {job}"'
    return ('<?xml version="1.0" encoding="UTF-16"?>\n'
            '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">'
            f'<Triggers><TimeTrigger><Repetition><Interval>{every}</Interval><StopAtDurationEnd>false</StopAtDurationEnd>'
            '</Repetition><StartBoundary>2026-01-01T00:00:00</StartBoundary><Enabled>true</Enabled></TimeTrigger></Triggers>'
            '<Principals><Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel>'
            '</Principal></Principals><Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>'
            '<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>'
            '<ExecutionTimeLimit>PT2H</ExecutionTimeLimit><Priority>7</Priority></Settings>'
            f'<Actions Context="Author"><Exec><Command>cmd.exe</Command><Arguments>{escape(cmd)}</Arguments></Exec></Actions></Task>')


WATCH_LABEL = "dev.yardkeeper.watch"
JOBS = (("tick", 3600, "PT1H", "hourly report"), ("watch", 300, "PT5M", "5-minute disk and load check"))


def files(platform=None):
    """The job files for both jobs: `tick` (the full report, hourly) and `watch` (a quick look at
    disk, load and swap every five minutes, because a full scan can take an hour on a busy machine)."""
    platform = platform or sys.platform
    pkg_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for p in (pkg_parent, home_dir(), sys.executable) if platform != "win32" else ():
        if any(c in p for c in '"%\n\\$\r'):
            raise ValueError(f"cannot write a job file: the path {p!r} has characters the scheduler treats specially")
    out, cmds = {}, []
    for job, seconds, iso, _ in JOBS:
        argv = [sys.executable, "-m", "yardkeeper", job]
        if platform == "win32":
            path = os.path.join(home_dir(), f"yardkeeper-{job}-task.xml")
            out[path] = windows_task(pkg_parent, home_dir(), sys.executable, job, iso)
            name = "Yardkeeper" if job == "tick" else "YardkeeperWatch"
            cmds.append(f'schtasks /Create /TN {name} /XML "{path}" /F')
        elif platform == "darwin":
            label = LABEL if job == "tick" else WATCH_LABEL
            path = os.path.expanduser(f"~/Library/LaunchAgents/{label}.plist")
            out[path] = plistlib.dumps({
                "Label": label, "ProgramArguments": argv, "StartInterval": seconds,
                "ProcessType": "Background", "LowPriorityIO": True, "Nice": 10,
                "EnvironmentVariables": {"PYTHONPATH": pkg_parent, "YARDKEEPER_HOME": home_dir(),
                                         "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"},
                "StandardOutPath": os.path.join(home_dir(), f"{job}.log"),
                "StandardErrorPath": os.path.join(home_dir(), f"{job}.log"),
            }).decode()
            cmds.append(f"launchctl bootstrap gui/{os.getuid()} {shlex.quote(path)}")
        else:
            base = os.path.expanduser("~/.config/systemd/user/yardkeeper" + ("" if job == "tick" else "-watch"))
            out[base + ".service"] = (f"[Service]\nType=oneshot\nNice=10\nIOSchedulingClass=idle\n"
                                      f"Environment=\"PYTHONPATH={pkg_parent}\" \"YARDKEEPER_HOME={home_dir()}\"\n"
                                      f"ExecStart={' '.join(shlex.quote(a) for a in argv)}\n")
            every = "1h" if job == "tick" else "5min"
            out[base + ".timer"] = f"[Timer]\nOnBootSec=5min\nOnUnitActiveSec={every}\n\n[Install]\nWantedBy=timers.target\n"
            cmds.append("systemctl --user enable --now " + os.path.basename(base) + ".timer")
    return out, "\n  ".join(cmds)


def remove(platform=None, run=run_command):
    """Stop both jobs and delete the job files Yardkeeper wrote. Only those exact names are touched,
    and a job that was never started is not an error. Returns lines saying what was done."""
    platform = platform or sys.platform
    done = []

    def stop(argv):
        r = run(argv, timeout=30)
        done.append(("stopped: " if r.rc == 0 else "not running: ") + " ".join(argv[-1:]))

    def delete(path):
        try:
            os.remove(path)
            done.append("removed " + path)
        except FileNotFoundError:
            pass
        except OSError as exc:
            done.append(f"could not remove {path}: {exc.strerror}")
    for job, _, _, _ in JOBS:
        if platform == "win32":
            stop(["schtasks", "/Delete", "/TN", "Yardkeeper" if job == "tick" else "YardkeeperWatch", "/F"])
            delete(os.path.join(home_dir(), f"yardkeeper-{job}-task.xml"))
        elif platform == "darwin":
            label = LABEL if job == "tick" else WATCH_LABEL
            stop(["launchctl", "bootout", f"gui/{os.getuid()}/{label}"])
            delete(os.path.expanduser(f"~/Library/LaunchAgents/{label}.plist"))
        else:
            name = "yardkeeper" + ("" if job == "tick" else "-watch")
            stop(["systemctl", "--user", "disable", "--now", name + ".timer"])
            for ext in (".timer", ".service"):
                delete(os.path.expanduser(f"~/.config/systemd/user/{name}{ext}"))
    return done
