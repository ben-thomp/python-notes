"""Run notes commands on a timer, like a task scheduler. Linux only, using systemd."""

from __future__ import annotations

import argparse
import contextlib
import getpass
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

MARKER = "# Managed by python-notes. Change it with `notes schedule`, not by hand."
PREFIX = "notes-"
NAME = re.compile(r"^[a-z][a-z0-9-]{0,40}$")
EVERY = re.compile(r"^(\d+)([mhd])$")


class ScheduleError(Exception):
    """Raised when a job cannot be scheduled, changed or removed."""


@dataclass(frozen=True)
class Job:
    """A scheduled job as read back from its unit files."""

    name: str
    every: str
    args: list[str]


def calendar(every: str) -> str:
    """Return the systemd ``OnCalendar`` value for an interval such as ``15m`` or ``6h``.

    Jobs run at fixed clock times, so the interval must divide evenly into the hour
    or the day.
    """
    match = EVERY.match(every)
    if match:
        count, unit = int(match[1]), match[2]
        if unit == "m" and 1 <= count < 60 and 60 % count == 0:
            return f"*:0/{count}"
        if unit == "h" and 1 <= count < 24 and 24 % count == 0:
            return "hourly" if count == 1 else f"*-*-* 0/{count}:00:00"
        if unit == "d" and count == 1:
            return "daily"
    raise ScheduleError(
        f"cannot schedule every {every!r}: use 1d, hours that divide 24 (1h, 2h, 3h, "
        "4h, 6h, 8h or 12h) or minutes that divide 60 (such as 5m, 10m, 15m or 30m)"
    )


def quote(arg: str) -> str:
    """Quote one ``ExecStart`` argument. systemd treats ``%`` and ``$`` specially."""
    escaped = arg.replace("\\", "\\\\").replace('"', '\\"')
    return '"' + escaped.replace("%", "%%").replace("$", "$$") + '"'


def service_text(name: str, args: list[str], python: str, directory: Path) -> str:
    """Return the service unit that runs ``notes <args>`` once."""
    command = " ".join(quote(part) for part in [python, "-m", "python_notes", *args])
    return (
        f"{MARKER}\n"
        "[Unit]\n"
        f"Description=python-notes job {name}\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"WorkingDirectory={str(directory).replace('%', '%%')}\n"
        f"ExecStart={command}\n"
        "TimeoutStartSec=300\n"
    )


def timer_text(name: str, every: str, args: list[str]) -> str:
    """Return the timer unit. ``Persistent`` makes a missed run happen at the next boot."""
    return (
        f"{MARKER}\n"
        f"# every: {every}\n"
        f"# job: {json.dumps(args)}\n"
        "[Unit]\n"
        f"Description=Run python-notes job {name} every {every}\n"
        "\n"
        "[Timer]\n"
        f"OnCalendar={calendar(every)}\n"
        "Persistent=true\n"
        "\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )


def unit_dir() -> Path:
    """Return the folder holding the user's systemd units."""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "systemd" / "user"


def _paths(name: str) -> tuple[Path, Path]:
    folder = unit_dir()
    return folder / f"{PREFIX}{name}.service", folder / f"{PREFIX}{name}.timer"


def _systemctl(*args: str) -> str:
    try:
        done = subprocess.run(
            ["systemctl", "--user", *args], capture_output=True, text=True, check=False
        )
    except OSError as exc:
        raise ScheduleError(f"could not run systemctl: {exc}") from exc
    if done.returncode != 0:
        detail = done.stderr.strip() or done.stdout.strip()
        raise ScheduleError(f"systemctl {args[0]} failed: {detail}")
    return done.stdout.strip()


def _require_systemd() -> None:
    if not sys.platform.startswith("linux") or shutil.which("systemctl") is None:
        raise ScheduleError("scheduling needs systemd on Linux; other systems are not supported")


def _linger_enabled() -> bool | None:
    """Return whether the user's timers run while logged out, or None if unknown."""
    try:
        done = subprocess.run(
            ["loginctl", "show-user", getpass.getuser(), "-p", "Linger", "--value"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    return {"yes": True, "no": False}.get(done.stdout.strip())


def _is_managed(path: Path) -> bool:
    return path.is_file() and MARKER in path.read_text()


def _check_job(args: list[str]) -> None:
    """Raise unless ``args`` is a valid notes command that is safe to schedule."""
    from . import cli

    if not args:
        raise ScheduleError("give the notes command to run after --, such as: -- sync ~/notes")
    if args[0] == "schedule":
        raise ScheduleError("a scheduled job cannot change the schedule")
    if any("\n" in arg or "\0" in arg for arg in args):
        raise ScheduleError("arguments cannot contain newlines")
    captured = io.StringIO()
    try:
        with contextlib.redirect_stderr(captured), contextlib.redirect_stdout(captured):
            cli.build_parser().parse_args(args)
    except SystemExit:
        detail = captured.getvalue().strip().splitlines()
        reason = detail[-1] if detail else "unknown error"
        raise ScheduleError(f"not a valid notes command ({shlex.join(args)}): {reason}") from None


def add(
    name: str,
    every: str,
    args: list[str],
    *,
    python: str = sys.executable,
    directory: Path | None = None,
) -> str:
    """Create or replace a job that runs ``notes <args>`` every ``every``.

    Relative paths in ``args`` are read from ``directory`` (default: the current folder).
    """
    _require_systemd()
    if not NAME.match(name):
        raise ScheduleError(
            "name must be lowercase letters, digits and dashes, starting with a letter"
        )
    _check_job(args)
    timer_body = timer_text(name, every, args)
    service_body = service_text(name, args, python, directory or Path.cwd())

    service, timer = _paths(name)
    for path in (service, timer):
        if path.exists() and not _is_managed(path):
            raise ScheduleError(f"{path} exists and was not created by python-notes")
    service.parent.mkdir(parents=True, exist_ok=True)
    service.write_text(service_body)
    timer.write_text(timer_body)
    _systemctl("daemon-reload")
    _systemctl("enable", timer.name)
    _systemctl("restart", timer.name)

    note = f"scheduled {name}: notes {shlex.join(args)} every {every}"
    if _linger_enabled() is False:
        note += (
            "\nwarning: this user is not set to linger, so the job only runs while "
            "logged in. Fix it with: sudo loginctl enable-linger $USER"
        )
    return note


def remove(name: str) -> str:
    """Stop and delete a job that ``add`` created."""
    _require_systemd()
    service, timer = _paths(name)
    if not _is_managed(timer):
        raise ScheduleError(f"no job named {name!r} was created by python-notes")
    _systemctl("disable", "--now", timer.name)
    for path in (timer, service):
        if _is_managed(path):
            path.unlink()
    _systemctl("daemon-reload")
    return f"removed {name}"


def jobs() -> list[Job]:
    """Return every job that ``add`` created, sorted by name."""
    found = []
    for timer in sorted(unit_dir().glob(f"{PREFIX}*.timer")):
        if not _is_managed(timer):
            continue
        every, args = "?", []
        for line in timer.read_text().splitlines():
            if line.startswith("# every:"):
                every = line.split(":", 1)[1].strip()
            elif line.startswith("# job:"):
                args = json.loads(line.split(":", 1)[1])
        found.append(Job(timer.stem[len(PREFIX) :], every, args))
    return found


def _next_run(name: str) -> str:
    try:
        return (
            _systemctl("show", f"{PREFIX}{name}.timer", "-p", "NextElapseUSecRealtime", "--value")
            or "-"
        )
    except ScheduleError:
        return "-"


def run_now(name: str) -> str:
    """Run a job once, now, and wait for it to finish."""
    _require_systemd()
    service, timer = _paths(name)
    if not _is_managed(timer):
        raise ScheduleError(f"no job named {name!r} was created by python-notes")
    try:
        _systemctl("start", service.name)
    except ScheduleError as exc:
        raise ScheduleError(
            f"{exc}\nsee the output with: journalctl --user-unit {service.name}"
        ) from None
    return f"ran {name}"


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Register the schedule actions on ``parser``."""
    actions = parser.add_subparsers(dest="action", metavar="<action>", required=True)

    add_parser = actions.add_parser(
        "add",
        help="create or replace a job",
        description="Run a notes command on a timer, for example: "
        'notes schedule add backup --every 1h -- sync ~/notes -m "vault backup:"',
    )
    add_parser.add_argument("name", help="job name, such as backup")
    add_parser.add_argument(
        "--every", required=True, metavar="INTERVAL", help="5m, 15m, 1h, 6h or 1d"
    )
    add_parser.add_argument(
        "job", nargs="+", metavar="command", help="the notes command and its arguments, after --"
    )
    add_parser.set_defaults(func=lambda a: _report(add, a.name, a.every, a.job))

    remove_parser = actions.add_parser("remove", help="stop and delete a job")
    remove_parser.add_argument("name")
    remove_parser.set_defaults(func=lambda a: _report(remove, a.name))

    run_parser = actions.add_parser("run", help="run a job once, now")
    run_parser.add_argument("name")
    run_parser.set_defaults(func=lambda a: _report(run_now, a.name))

    list_parser = actions.add_parser("list", help="show every job and its next run")
    list_parser.set_defaults(func=lambda a: _list())


def _report(action: Callable[..., str], *args: str | list[str]) -> None:
    """Run ``action``, print its message, and exit with code 1 on failure."""
    try:
        print(action(*args))
    except ScheduleError as exc:
        sys.exit(f"notes: schedule error: {exc}")


def _list() -> None:
    found = jobs()
    if not found:
        print("no scheduled jobs")
        return
    rows = [
        (job.name, job.every, _next_run(job.name), "notes " + shlex.join(job.args)) for job in found
    ]
    header = ("NAME", "EVERY", "NEXT RUN", "COMMAND")
    widths = [max(len(row[i]) for row in [header, *rows]) for i in range(3)]
    for row in [header, *rows]:
        print(
            "  ".join(cell.ljust(width) for cell, width in zip(row[:3], widths, strict=True)),
            row[3],
        )
