"""Register the daily tasks with Windows Task Scheduler (Mon-Fri).

    python main.py schedule      install / update both tasks
      - "PSX Morning Brief"   08:45  news + plan for the day, opens dashboard
      - "PSX Evening Review"  18:30  grade today's picks, learn, pick for tomorrow
    schtasks /Delete /TN "PSX Morning Brief" /F       remove a task
"""
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _bat(path, lines):
    path.write_text("".join(line + "\r\n" for line in lines), encoding="utf-8")


def _task(name, at, bat):
    r = subprocess.run(["schtasks", "/Create", "/F", "/TN", name, "/SC", "WEEKLY",
                        "/D", "MON,TUE,WED,THU,FRI", "/ST", at, "/TR", f'"{bat}"'],
                       capture_output=True, text=True)
    print(r.stdout or r.stderr)
    if r.returncode == 0:
        print(f"{name} scheduled Mon-Fri at {at}. It runs while you are logged in to Windows.")


def install():
    from .config import load_cfg
    cfg = load_cfg()
    b = cfg.get("brief") or {}
    py = f'"{sys.executable}"'
    head = ["@echo off", f'cd /d "{ROOT}"', "set PYTHONIOENCODING=utf-8", "if not exist reports mkdir reports"]

    morning = ROOT / "run_morning_brief.bat"
    _bat(morning, head + [f"{py} main.py brief >> reports\\brief.log 2>&1",
                          f"{py} main.py ui >> reports\\ui.log 2>&1"])
    _task("PSX Morning Brief", b.get("run_at", "08:45"), morning)

    evening = ROOT / "run_evening.bat"
    _bat(evening, head + [f"{py} main.py evening --wait >> reports\\evening.log 2>&1"])
    _task("PSX Evening Review", b.get("evening_at", "18:30"), evening)
