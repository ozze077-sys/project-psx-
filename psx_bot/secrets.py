"""Load AKD_USERNAME / AKD_PASSWORD (and other secrets) from a local .env file into os.environ.

Looks in: .env/.env  then  .env  (project folder). Values are never printed.
Existing environment variables win over the file.
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env():
    for p in (ROOT / ".env" / ".env", ROOT / ".env"):
        if p.is_file():
            for line in p.read_text(encoding="utf-8-sig").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
            return p
    return None


def have_akd_login() -> bool:
    load_env()
    return bool(os.getenv("AKD_USERNAME") and os.getenv("AKD_PASSWORD"))
