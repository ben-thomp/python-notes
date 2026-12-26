"""Tests for python_notes.schedule. systemd is replaced by a recorder."""

from pathlib import Path

import pytest

from python_notes import cli, schedule
from python_notes.schedule import ScheduleError, add, calendar, jobs, quote, remove

SYNC = ["sync", "/notes", "-m", "vault backup:"]


@pytest.fixture
def systemd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Point unit files at a temp folder and record every systemctl call."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    calls: list[tuple[str, ...]] = []

    def fake(*args: str) -> str:
        calls.append(args)
        return "Fri 2026-12-25 16:00:00 MST" if args[0] == "show" else ""

    monkeypatch.setattr(schedule, "_systemctl", fake)
    monkeypatch.setattr(schedule, "_require_systemd", lambda: None)
    monkeypatch.setattr(schedule, "_linger_enabled", lambda: True)
    return calls


@pytest.mark.parametrize(
    ("every", "expected"),
    [
        ("5m", "*:0/5"),
        ("30m", "*:0/30"),
        ("1h", "hourly"),
        ("6h", "*-*-* 0/6:00:00"),
        ("1d", "daily"),
    ],
)
def test_calendar(every: str, expected: str) -> None:
    assert calendar(every) == expected


@pytest.mark.parametrize("every", ["7m", "60m", "0m", "5h", "24h", "2d", "hourly", "1", ""])
def test_calendar_rejects_uneven_or_unknown_intervals(every: str) -> None:
    with pytest.raises(ScheduleError, match="cannot schedule"):
        calendar(every)


def test_quote_escapes_what_systemd_treats_specially() -> None:
    assert quote('a "b" %h $x\\') == '"a \\"b\\" %%h $$x\\\\"'


def test_add_writes_units_and_starts_the_timer(
    systemd: list[tuple[str, ...]], tmp_path: Path
) -> None:
    add("backup", "1h", SYNC, python="/py", directory=tmp_path)
    folder = schedule.unit_dir()
    service = (folder / "notes-backup.service").read_text()
    timer = (folder / "notes-backup.timer").read_text()
    assert 'ExecStart="/py" "-m" "python_notes" "sync" "/notes" "-m" "vault backup:"' in service
    assert f"WorkingDirectory={tmp_path}" in service
    assert "Type=oneshot" in service
    assert "OnCalendar=hourly" in timer and "Persistent=true" in timer
    assert systemd == [
        ("daemon-reload",),
        ("enable", "notes-backup.timer"),
        ("restart", "notes-backup.timer"),
    ]


def test_add_replaces_a_job_it_created(systemd: list[tuple[str, ...]]) -> None:
    add("backup", "1h", SYNC)
    add("backup", "6h", SYNC)
    assert [(j.name, j.every) for j in jobs()] == [("backup", "6h")]
    assert "0/6:00:00" in (schedule.unit_dir() / "notes-backup.timer").read_text()


def test_add_refuses_a_unit_it_did_not_create(systemd: list[tuple[str, ...]]) -> None:
    timer = schedule.unit_dir() / "notes-backup.timer"
    timer.parent.mkdir(parents=True)
    timer.write_text("[Timer]\nOnCalendar=daily\n")
    with pytest.raises(ScheduleError, match="not created by python-notes"):
        add("backup", "1h", SYNC)
    assert timer.read_text() == "[Timer]\nOnCalendar=daily\n"
    assert systemd == []


@pytest.mark.parametrize(
    ("name", "args", "message"),
    [
        ("Backup", SYNC, "name must be"),
        ("1backup", SYNC, "name must be"),
        ("backup", [], "give the notes command"),
        ("backup", ["schedule", "list"], "cannot change the schedule"),
        ("backup", ["sync", "--bogus"], "not a valid notes command"),
        ("backup", ["nonsense"], "not a valid notes command"),
        ("backup", ["sync", "a\nb"], "newlines"),
    ],
)
def test_add_rejects_bad_input_without_writing_anything(
    systemd: list[tuple[str, ...]], name: str, args: list[str], message: str
) -> None:
    with pytest.raises(ScheduleError, match=message):
        add(name, "1h", args)
    assert not schedule.unit_dir().exists()
    assert systemd == []


def test_add_warns_when_the_user_does_not_linger(
    systemd: list[tuple[str, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(schedule, "_linger_enabled", lambda: False)
    assert "enable-linger" in add("backup", "1h", SYNC)


def test_remove_deletes_the_job(systemd: list[tuple[str, ...]]) -> None:
    add("backup", "1h", SYNC)
    systemd.clear()
    remove("backup")
    assert list(schedule.unit_dir().iterdir()) == []
    assert systemd == [("disable", "--now", "notes-backup.timer"), ("daemon-reload",)]


def test_remove_only_touches_jobs_it_created(systemd: list[tuple[str, ...]]) -> None:
    with pytest.raises(ScheduleError, match="no job named"):
        remove("missing")
    other = schedule.unit_dir() / "notes-other.timer"
    other.parent.mkdir(parents=True)
    other.write_text("[Timer]\n")
    with pytest.raises(ScheduleError, match="no job named"):
        remove("other")
    assert other.exists() and systemd == []


def test_jobs_round_trip_arguments_with_spaces(systemd: list[tuple[str, ...]]) -> None:
    add("backup", "15m", ["sync", "/my notes", "-m", 'say "hi" %h:'])
    [job] = jobs()
    assert job == schedule.Job("backup", "15m", ["sync", "/my notes", "-m", 'say "hi" %h:'])


def test_cli_add_list_run_remove(
    systemd: list[tuple[str, ...]], capsys: pytest.CaptureFixture[str]
) -> None:
    cli.main(["schedule", "add", "backup", "--every", "1h", "--", *SYNC])
    assert "scheduled backup" in capsys.readouterr().out
    cli.main(["schedule", "list"])
    out = capsys.readouterr().out
    assert "backup" in out and "1h" in out and "Fri 2026-12-25 16:00:00 MST" in out
    assert "notes sync /notes -m 'vault backup:'" in out
    cli.main(["schedule", "run", "backup"])
    assert ("start", "notes-backup.service") in systemd
    cli.main(["schedule", "remove", "backup"])
    cli.main(["schedule", "list"])
    assert "no scheduled jobs" in capsys.readouterr().out.splitlines()[-1]


def test_cli_exits_with_the_error_message(systemd: list[tuple[str, ...]]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["schedule", "remove", "missing"])
    assert "schedule error: no job named 'missing'" in str(exc.value.code)


def test_requires_systemd_on_linux(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(schedule.shutil, "which", lambda name: None)
    with pytest.raises(ScheduleError, match="needs systemd"):
        schedule._require_systemd()
