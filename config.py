"""Settings come from environment variables or a .env file next to this script."""
import json
import os
from pathlib import Path

BASE = Path(__file__).resolve().parent


def _load_env():
    f = BASE / ".env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env()


def get(key, default=""):
    return os.environ.get(key, default)


def flag(key, default=False):
    v = os.environ.get(key)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def num(key, default):
    try:
        return int(os.environ.get(key, default))
    except ValueError:
        return default


def profile():
    return json.loads((BASE / "profile.json").read_text(encoding="utf-8"))


def queries():
    return json.loads((BASE / "queries.json").read_text(encoding="utf-8"))


DB_PATH = get("DB_PATH", str(BASE / "portal.db"))
