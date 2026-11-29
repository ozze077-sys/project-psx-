"""Load settings: config.yaml (hand-edited, with comments) + settings.yaml (changes made in the dashboard).

settings.yaml always wins, so the dashboard never has to rewrite config.yaml (and lose its comments).
"""
import shutil
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config.yaml"
OVERRIDES = ROOT / "settings.yaml"


REPLACE = {"positions"}  # replaced as a whole, so holdings removed in the dashboard really disappear


def _merge(base, over):
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(base.get(k), dict) and k not in REPLACE:
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def load_cfg():
    if not CONFIG.exists():  # first run from a fresh clone
        shutil.copy(ROOT / "config.example.yaml", CONFIG)
    cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}
    if OVERRIDES.exists():
        _merge(cfg, yaml.safe_load(OVERRIDES.read_text(encoding="utf-8")) or {})
    return cfg


def save_overrides(changes: dict):
    """Merge `changes` into settings.yaml (only the keys the dashboard edits)."""
    cur = yaml.safe_load(OVERRIDES.read_text(encoding="utf-8")) if OVERRIDES.exists() else {}
    OVERRIDES.write_text(yaml.safe_dump(_merge(cur or {}, changes), sort_keys=False, allow_unicode=True),
                         encoding="utf-8")
