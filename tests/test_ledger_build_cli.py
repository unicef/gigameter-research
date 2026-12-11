"""Command-line tests for the ledger build. Environment is injected; `.env` is never loaded."""

import importlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

from src.utils.ledger_build import main

REPO_ROOT = Path(__file__).resolve().parents[1]

try:
    import tomllib
except ModuleNotFoundError:
    tomllib = pytest.importorskip("tomli")


def test_main_names_every_missing_environment_variable(capsys):
    status = main([], environ={"TRINO_HOST": "localhost", "API_SHARE_NAME": ""})

    assert status != 0
    err = capsys.readouterr().err
    for name in (
        "TRINO_PORT",
        "TRINO_USER",
        "GIGAMETER_LEDGER_DIR",
        "API_PROFILE_FILE_PATH",
        "API_SHARE_NAME",
        "API_SCHEMA_NAME",
    ):
        assert name in err
    assert "TRINO_HOST" not in err


def test_python_m_runs_the_build_command(tmp_path):
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}

    completed = subprocess.run(
        [sys.executable, "-m", "src.utils.ledger_build", "--help"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert completed.returncode == 0, completed.stderr
    assert "--country" in completed.stdout


def test_console_script_points_at_main_and_trino_is_an_optional_extra():
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())["project"]

    module_name, function_name = project["scripts"]["gigameter-build-ledger"].split(":")
    assert getattr(importlib.import_module(module_name), function_name) is main
    assert any(dep.startswith("trino") for dep in project["optional-dependencies"]["build"])
    assert not any(dep.startswith("trino") for dep in project["dependencies"])


def test_build_modules_import_without_the_trino_client(monkeypatch):
    monkeypatch.setitem(sys.modules, "trino", None)
    monkeypatch.setitem(sys.modules, "trino.dbapi", None)
    for name in ("src.utils.ledger_build", "src.utils.ledger_source"):
        monkeypatch.delitem(sys.modules, name, raising=False)

    module = importlib.import_module("src.utils.ledger_build")

    assert callable(module.main)
