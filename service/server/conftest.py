"""Keep local deployment configuration out of pytest module collection."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import dotenv
import pytest


def pytest_configure(config):
    # Application modules snapshot configuration at import time. Function
    # fixtures run too late; configure isolation before collecting test files.
    patch = pytest.MonkeyPatch()
    temp = TemporaryDirectory(prefix="ai-trader-pytest-")
    config.add_cleanup(temp.cleanup)
    config.add_cleanup(patch.undo)
    root = Path(__file__).resolve().parents[2]
    local_dotenv = {root / ".env", root / "service" / ".env"}

    def filter_dotenv(original, blocked):
        def read(dotenv_path=None, *args, **kwargs):
            if dotenv_path is None and kwargs.get("stream") is None:
                return blocked
            if dotenv_path is not None and Path(dotenv_path).resolve() in local_dotenv:
                return blocked
            return original(dotenv_path, *args, **kwargs)
        return read

    patch.setattr(dotenv, "load_dotenv", filter_dotenv(dotenv.load_dotenv, False))
    patch.setattr(dotenv, "dotenv_values", filter_dotenv(dotenv.dotenv_values, {}))

    # TEST_POSTGRES_URL is intentionally not matched: the PG suite opts in
    # explicitly and creates a fresh test schema in that database.
    isolated_prefixes = ("AI_TRADER_", "STOCK_SCANNER_", "TELEGRAM_", "NEWS_",
                         "OPENROUTER_", "OLLAMA_", "REDIS_")
    isolated_keys = {"DATABASE_URL", "DATABASE_URL_FILE", "AI_PROVIDER",
                     "ALPHA_VANTAGE_API_KEY", "ADANOS_API_KEY"}
    for key in tuple(os.environ):
        if key in isolated_keys or key.startswith(isolated_prefixes):
            patch.delenv(key)
    patch.setenv("DB_PATH", str(Path(temp.name) / "test.db"))
    patch.setenv("ALLOW_SQLITE", "true")
    patch.setenv("STOCK_SCANNER_ENABLED", "false")
    patch.setenv("TELEGRAM_NEWS_STREAM_ENABLED", "false")
