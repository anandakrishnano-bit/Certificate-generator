"""Lightweight .env / .env.local loader (never overwrites existing OS environment variables)."""

from __future__ import annotations

import os
from pathlib import Path


def load_env_files(*paths: Path) -> None:
    """Load key=value pairs from existing env files into os.environ if not already set."""
    for p in paths:
        if not p.exists() or not p.is_file():
            continue
        for raw_line in p.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
