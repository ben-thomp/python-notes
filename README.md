# python-notes

A small notes app written in Python.

## Usage

```bash
notes sync ~/notes                      # commit, rebase and push
notes sync ~/notes -m "vault backup:"   # set the commit message prefix
```

`notes sync` commits every change that is not ignored, rebases onto the upstream branch
and pushes. It never prompts or force-pushes, so it suits a cron job or a systemd timer.
If local and remote changes conflict, it aborts the rebase, keeps the local commits,
pushes nothing and exits with code 1.

### Schedule a command

```bash
notes schedule add backup --every 1h -- sync ~/notes -m "vault backup:"
notes schedule list      # every job, with its next run
notes schedule run backup      # run it once, now
notes schedule remove backup
```

`notes schedule` is a small task scheduler. It writes a systemd user timer that runs a
notes command at fixed times, such as every 15 minutes (`15m`), every 6 hours (`6h`) or
daily (`1d`). The interval must divide evenly into the hour or the day. A run missed
while the machine was off happens at the next boot.

- Linux with systemd only. Run `sudo loginctl enable-linger $USER` once so jobs also run
  while logged out.
- Relative paths are read from the folder where `schedule add` ran.
- Jobs use the Python that ran `schedule add`. Run it again after recreating that
  virtual environment.
- Read a job's output with `journalctl --user-unit notes-<name>`.
