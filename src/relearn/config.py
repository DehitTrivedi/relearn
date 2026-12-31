"""Settings from the environment and a local .env file."""

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_DB = Path("data/relearn.db")
# Always in the Relearn folder. If this followed the current folder, each folder
# would get a spending limit of its own.
DEFAULT_MODEL_DB = Path(__file__).resolve().parents[2] / "data" / "models.db"

# Relearn refuses any request that could take the month's cost over this.
MONTHLY_LIMIT_USD = 10


@dataclass(frozen=True)
class Price:
    """Dollars per million tokens."""

    prompt: float
    completion: float


@dataclass(frozen=True)
class Model:
    id: str
    price: Price
    long_price: Price | None = None
    """The price of the whole request once it has `long_from` input tokens."""
    long_from: int | None = None


# To add a model, copy its ID and prices from https://openrouter.ai/models.
# Prices checked 2026-12-30. OpenRouter is told not to charge more than these.
MODELS = {
    "haiku": Model(
        "anthropic/claude-haiku-5.5", Price(0.1, 0.5), long_price=Price(0.5, 2.5), long_from=100_000
    ),
    "sonnet": Model("anthropic/claude-sonnet-5.6", Price(2, 10)),
    "deepseek-pro": Model("deepseek/deepseek-v4-pro-0813", Price(1.32, 3.96)),
    "deepseek": Model("deepseek/deepseek-v4.1-flash-1214", Price(0.15, 0.6)),
}
DEFAULT_MODEL = "haiku"
MAX_OUTPUT_TOKENS = 4000  # Thinking counts towards this too.
REASONING_EFFORT = "low"

# Finds and compares concepts.
CONCEPT_MODEL = "deepseek"
CONCEPT_MODELS = ("deepseek", "sonnet")  # The ones that --model can choose.
CONCEPT_MAX_TOKENS = 16_000  # Some models think for a long time first.

# Writes transcripts of YouTube videos. It is called at Google directly, on the free tier,
# so it is not in MODELS and does not count towards the monthly limit.
TRANSCRIPT_MODEL = "gemini-helium"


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


def exa_key() -> str | None:
    return os.environ.get("EXA_API_KEY", "").strip() or None


def firecrawl_key() -> str | None:
    return os.environ.get("FIRECRAWL_API_KEY", "").strip() or None


def youtube_key() -> str | None:
    return os.environ.get("YOUTUBE_API_KEY", "").strip() or None


def gemini_key() -> str | None:
    return os.environ.get("GEMINI_API_KEY", "").strip() or None


def openrouter_key() -> str | None:
    return os.environ.get("OPENROUTER_API_KEY", "").strip() or None
