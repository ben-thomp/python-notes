"""Back up a folder of notes to git without supervision."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

DEFAULT_MESSAGE = "notes backup:"
IN_PROGRESS = (
    "MERGE_HEAD",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "rebase-merge",
    "rebase-apply",
)


class SyncError(Exception):
    """Raised when a repository cannot be synced safely."""


def _git(repo: Path, *args: str) -> str:
    """Run git in ``repo`` and return its output, never prompting for input."""
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=repo,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_EDITOR": "true"},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise SyncError(f"could not run git in {repo}: {exc}") from exc
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise SyncError(f"git {args[0]} failed: {detail}")
    return completed.stdout.strip()


def _check_ready(repo: Path) -> None:
    """Raise unless ``repo`` is a repository root on a branch with an upstream."""
    if Path(_git(repo, "rev-parse", "--show-toplevel")).resolve() != repo:
        raise SyncError(f"{repo} is not the root of a git repository")
    for name in IN_PROGRESS:
        if (repo / _git(repo, "rev-parse", "--git-path", name)).exists():
            raise SyncError("a merge, rebase, cherry-pick or revert is in progress")
    _git(repo, "symbolic-ref", "--short", "HEAD")
    _git(repo, "rev-parse", "--abbrev-ref", "@{upstream}")


def _count(repo: Path, revisions: str) -> int:
    return int(_git(repo, "rev-list", "--count", revisions))


def sync(path: Path, message: str = DEFAULT_MESSAGE) -> str:
    """Commit local changes, rebase onto the upstream and push.

    A conflicting rebase is aborted, which leaves the local commits intact and
    the upstream untouched. Nothing is ever force-pushed.

    Returns:
        A one-line summary of what happened.

    Raises:
        SyncError: If the repository is not ready, or any git command fails.
    """
    repo = path.expanduser().resolve()
    _check_ready(repo)

    _git(repo, "add", "--all")
    committed = bool(_git(repo, "diff", "--cached", "--name-only"))
    if committed:
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _git(repo, "commit", "-m", f"{message} {stamp}")

    _git(repo, "fetch")
    pulled = _count(repo, "HEAD..@{upstream}")
    if pulled:
        try:
            _git(repo, "rebase", "@{upstream}")
        except SyncError as exc:
            _git(repo, "rebase", "--abort")
            raise SyncError(
                "local and remote changes conflict; local commits are kept but "
                "not pushed. Resolve with: git pull --rebase"
            ) from exc

    pushed = _count(repo, "@{upstream}..HEAD")
    if pushed:
        remote, ref = _upstream(repo)
        _git(repo, "push", remote, f"HEAD:{ref}")
    if not pulled and not pushed:
        return "already up to date"
    return f"pulled {pulled} commit(s), pushed {pushed} commit(s)"


def _upstream(repo: Path) -> tuple[str, str]:
    """Return the remote and full ref that the current branch tracks."""
    branch = _git(repo, "symbolic-ref", "--short", "HEAD")
    return (
        _git(repo, "config", f"branch.{branch}.remote"),
        _git(repo, "config", f"branch.{branch}.merge"),
    )


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Register the sync options on ``parser``."""
    parser.add_argument(
        "path", type=Path, nargs="?", default=Path(), help="notes folder (default: .)"
    )
    parser.add_argument(
        "-m",
        "--message",
        default=DEFAULT_MESSAGE,
        help="commit message prefix, followed by a timestamp (default: %(default)s)",
    )


def run(args: argparse.Namespace) -> None:
    """Sync ``args.path`` and exit with code 1 if that fails."""
    try:
        print(f"notes: {sync(args.path, args.message)}")
    except SyncError as exc:
        sys.exit(f"notes: sync error: {exc}")
