"""Exercise the real pytest bootstrap in a disposable synthetic checkout."""

import os
from pathlib import Path
import shutil
import subprocess
import sys


def test_collection_ignores_deployment_env_but_keeps_explicit_test_configuration(tmp_path):
    server = Path(__file__).resolve().parents[1]
    fake = tmp_path / "checkout"
    target = fake / "service" / "server"
    target.mkdir(parents=True)
    for name in ("conftest.py", "config.py", "database.py"):
        shutil.copyfile(server / name, target / name)
    (fake / ".env").write_text(
        "DATABASE_URL=postgresql://dotenv.invalid/unsafe\n"
        "TELEGRAM_BOT_TOKEN=dotenv-canary\n",
        encoding="utf-8",
    )
    (fake / ".env.example").write_text("EXAMPLE=readable\n", encoding="utf-8")
    (target / "test_probe.py").write_text('''
import os
from pathlib import Path

import config
import database
from dotenv import dotenv_values

assert config.DATABASE_URL == database.DATABASE_URL == ""
assert "TELEGRAM_BOT_TOKEN" not in os.environ
assert "DATABASE_URL_FILE" not in os.environ
assert os.environ["TEST_POSTGRES_URL"] == "postgresql://explicit-test.invalid/db"
assert Path(database._SQLITE_DB_PATH) != Path(os.environ["UNSAFE_DB_PATH"])
assert Path(database._SQLITE_DB_PATH).name == "test.db"
assert dotenv_values(Path(__file__).resolve().parents[2] / ".env.example")["EXAMPLE"] == "readable"

def test_import_guard():
    assert not database.using_postgres()
''', encoding="utf-8")
    unsafe_db = tmp_path / "must-not-open.db"
    env = os.environ | {
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "PYTHONPATH": str(target),
        "DATABASE_URL": "postgresql://inherited.invalid/unsafe",
        "DATABASE_URL_FILE": str(tmp_path / "must-not-read"),
        "DB_PATH": str(unsafe_db),
        "UNSAFE_DB_PATH": str(unsafe_db),
        "TELEGRAM_BOT_TOKEN": "inherited-canary",
        "TEST_POSTGRES_URL": "postgresql://explicit-test.invalid/db",
    }
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(target / "test_probe.py")],
        env=env, cwd=fake, capture_output=True, text=True, timeout=45,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert not unsafe_db.exists()
