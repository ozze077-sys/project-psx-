"""Register the morning brief with Windows Task Scheduler (Mon-Fri, before market open).

    python main.py schedule      install / update the task
    schtasks /Delete /TN "PSX Morning Brief" /F      remove it
"""
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
TASK = "PSX Morning Brief"


def install():
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    at = (cfg.get("brief") or {}).get("run_at", "08:45")
    bat = ROOT / "run_morning_brief.bat"
    bat.write_text(
        "@echo off\r\n"
        f'cd /d "{ROOT}"\r\n'
        "set PYTHONIOENCODING=utf-8\r\n"
        'if not exist reports mkdir reports\r\n'
        f'"{sys.executable}" main.py brief >> reports\\brief.log 2>&1\r\n'
        f'"{sys.executable}" main.py ui >> reports\\ui.log 2>&1\r\n',
        encoding="utf-8",
    )
    cmd = ["schtasks", "/Create", "/F", "/TN", TASK, "/SC", "WEEKLY", "/D", "MON,TUE,WED,THU,FRI",
           "/ST", at, "/TR", f'"{bat}"']
    r = subprocess.run(cmd, capture_output=True, text=True)
    print(r.stdout or r.stderr)
    if r.returncode == 0:
        print(f"Morning brief scheduled Mon-Fri at {at}. It runs while you are logged in to Windows.")
