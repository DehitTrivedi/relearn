"""Settings from the environment and a local .env file."""

import os
from pathlib import Path

DEFAULT_DB = Path("data/relearn.db")
DEFAULT_MODEL_DB = Path("data/models.db")

# Relearn refuses any request that could take the month's cost over this.
MONTHLY_LIMIT_USD = 10


def load_env(path: Path = Path(".env")) -> None:
    """Read KEY=VALUE lines from a file. Values already set in the environment win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.removeprefix("export ").strip()
        value = value.strip().strip("\"'")
        if value and not os.environ.get(key):
            os.environ[key] = value


def github_token() -> str | None:
    return os.environ.get("GITHUB_TOKEN", "").strip() or None


def semantic_scholar_key() -> str | None:
    return os.environ.get("SEMANTIC_SCHOLAR_API_KEY", "").strip() or None


def openalex_key() -> str | None:
    return os.environ.get("OPENALEX_API_KEY", "").strip() or None
