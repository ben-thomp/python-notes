"""Tests for python_notes.sync, using local repositories only."""

import subprocess
from pathlib import Path

import pytest

from python_notes import cli
from python_notes.sync import SyncError, sync


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ignore the machine's git configuration and any enclosing hook's repo."""
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "test@example.com")


@pytest.fixture
def clones(tmp_path: Path) -> tuple[Path, Path]:
    """Two clones of one bare remote, each holding note.md."""
    git(tmp_path, "init", "-q", "--bare", "-b", "main", "remote.git")
    git(tmp_path, "clone", "-q", "remote.git", "a")
    a, b = tmp_path / "a", tmp_path / "b"
    git(a, "checkout", "-q", "-B", "main")
    (a / "note.md").write_text("start\n")
    git(a, "add", ".")
    git(a, "commit", "-qm", "init")
    git(a, "push", "-qu", "origin", "main")
    git(tmp_path, "clone", "-q", "remote.git", "b")
    return a, b


def test_nothing_to_do(clones: tuple[Path, Path]) -> None:
    a, _ = clones
    head = git(a, "rev-parse", "HEAD")
    assert sync(a) == "already up to date"
    assert git(a, "rev-parse", "HEAD") == head


def test_pushes_adds_edits_and_deletes(clones: tuple[Path, Path]) -> None:
    a, b = clones
    (a / "note.md").unlink()
    (a / "new note.md").write_text("hi\n")
    assert sync(a, "vault backup:") == "pulled 0 commit(s), pushed 1 commit(s)"
    assert git(a, "log", "-1", "--format=%s").startswith("vault backup: 20")
    sync(b)
    assert [p.name for p in b.glob("*.md")] == ["new note.md"]


def test_ignored_files_are_not_committed(clones: tuple[Path, Path]) -> None:
    a, _ = clones
    (a / ".gitignore").write_text("secret\n")
    (a / "secret").write_text("x")
    sync(a)
    assert "secret" not in git(a, "ls-files").splitlines()


def test_combines_changes_from_both_sides(clones: tuple[Path, Path]) -> None:
    a, b = clones
    (a / "a.md").write_text("a\n")
    sync(a)
    (b / "b.md").write_text("b\n")
    assert sync(b) == "pulled 1 commit(s), pushed 1 commit(s)"
    sync(a)
    assert (a / "b.md").exists() and (b / "a.md").exists()


def test_conflict_keeps_local_work_and_does_not_push(
    clones: tuple[Path, Path],
) -> None:
    a, b = clones
    (a / "note.md").write_text("from a\n")
    sync(a)
    (b / "note.md").write_text("from b\n")
    with pytest.raises(SyncError, match="conflict"):
        sync(b)
    assert (b / "note.md").read_text() == "from b\n"
    assert git(b, "status", "--porcelain") == ""
    assert git(b, "rev-parse", "@{upstream}") == git(a, "rev-parse", "HEAD")
    git(a, "fetch")
    assert git(a, "rev-parse", "@{upstream}") == git(a, "rev-parse", "HEAD")


def test_unpushed_commit_is_retried(clones: tuple[Path, Path]) -> None:
    a, _ = clones
    (a / "x.md").write_text("x\n")
    git(a, "add", ".")
    git(a, "commit", "-qm", "offline")
    assert sync(a) == "pulled 0 commit(s), pushed 1 commit(s)"


def test_merge_in_progress_is_left_alone(clones: tuple[Path, Path]) -> None:
    a, _ = clones
    (a / ".git" / "MERGE_HEAD").write_text(git(a, "rev-parse", "HEAD") + "\n")
    (a / "x.md").write_text("x\n")
    with pytest.raises(SyncError, match="in progress"):
        sync(a)
    assert git(a, "status", "--porcelain") == "?? x.md"


def test_refuses_subdirectory_and_missing_path(clones: tuple[Path, Path]) -> None:
    a, _ = clones
    (a / "sub").mkdir()
    with pytest.raises(SyncError, match="not the root"):
        sync(a / "sub")
    with pytest.raises(SyncError, match="could not run git"):
        sync(a / "missing")


def test_refuses_branch_without_upstream(clones: tuple[Path, Path]) -> None:
    a, _ = clones
    git(a, "checkout", "-qb", "local")
    (a / "x.md").write_text("x\n")
    with pytest.raises(SyncError):
        sync(a)
    assert git(a, "status", "--porcelain") == "?? x.md"


def test_cli(clones: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    a, _ = clones
    cli.main(["sync", str(a)])
    assert "already up to date" in capsys.readouterr().out
    with pytest.raises(SystemExit) as exc:
        cli.main(["sync", str(a / "missing")])
    assert "sync error" in str(exc.value.code)
