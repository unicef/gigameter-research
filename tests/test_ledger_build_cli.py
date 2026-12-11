"""Command-line tests for the ledger build. Environment is injected; `.env` is never loaded."""

import importlib
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from src.utils.ledger_build import main, read_git_state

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
    assert "--allow-dirty" in completed.stdout


def test_console_script_points_at_main_and_the_build_extra_declares_its_clients():
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())["project"]

    module_name, function_name = project["scripts"]["gigameter-build-ledger"].split(":")
    assert getattr(importlib.import_module(module_name), function_name) is main
    build_extra = {
        re.match(r"[A-Za-z0-9_.-]+", dep).group(0)
        for dep in project["optional-dependencies"]["build"]
    }
    assert {"trino", "delta-sharing", "requests"} <= build_extra
    assert not any(dep.startswith("trino") for dep in project["dependencies"])


def test_build_modules_import_without_the_trino_client(monkeypatch):
    monkeypatch.setitem(sys.modules, "trino", None)
    monkeypatch.setitem(sys.modules, "trino.dbapi", None)
    for name in ("src.utils.ledger_build", "src.utils.ledger_source"):
        monkeypatch.delitem(sys.modules, name, raising=False)

    module = importlib.import_module("src.utils.ledger_build")

    assert callable(module.main)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
         "-c", "commit.gpgsign=false", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A committed repository with `sql/`, `src/`, and `docs/` files and an ignored cache."""
    for folder, name in (("sql", "ledger.sql"), ("src", "build.py"), ("docs", "notes.md")):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / name).write_text(f"{folder} v1\n")
    (tmp_path / ".gitignore").write_text("__pycache__/\n")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "init")
    return tmp_path


def test_a_committed_tree_reads_as_clean(repo):
    git = read_git_state(repo)

    assert not git.dirty
    assert git.diff_sha256 is None
    assert len(git.commit) == 40 and git.commit.startswith(git.short_sha)


def _stage_src_edit(repo: Path) -> None:
    (repo / "src" / "build.py").write_text("src v2\n")
    _git(repo, "add", "src/build.py")


UNCOMMITTED_CHANGES = {
    "edited sql": lambda repo: (repo / "sql" / "ledger.sql").write_text("sql v2\n"),
    "staged src edit": _stage_src_edit,
    "untracked src file": lambda repo: (repo / "src" / "new.py").write_text("new\n"),
    "deleted src file": lambda repo: (repo / "src" / "build.py").unlink(),
}


@pytest.mark.parametrize("change", UNCOMMITTED_CHANGES.values(), ids=UNCOMMITTED_CHANGES.keys())
def test_uncommitted_changes_under_sql_or_src_make_the_tree_dirty(repo, change):
    change(repo)

    git = read_git_state(repo)

    assert git.dirty
    assert len(git.diff_sha256) == 64


def test_changes_outside_sql_and_src_and_ignored_files_keep_the_tree_clean(repo):
    (repo / "docs" / "notes.md").write_text("docs v2\n")
    (repo / "docs" / "draft.md").write_text("draft\n")
    (repo / "src" / "__pycache__").mkdir()
    (repo / "src" / "__pycache__" / "build.cpython-310.pyc").write_bytes(b"\x00")

    assert not read_git_state(repo).dirty


def test_the_diff_hash_follows_the_content_of_the_changes(repo):
    def hash_after(edit: str, untracked: str) -> str:
        (repo / "src" / "build.py").write_text(edit)
        (repo / "src" / "new.py").write_text(untracked)
        return read_git_state(repo).diff_sha256

    first = hash_after("src v2\n", "new\n")

    assert hash_after("src v3\n", "new\n") != first
    assert hash_after("src v2\n", "newer\n") != first
    assert hash_after("src v2\n", "new\n") == first
