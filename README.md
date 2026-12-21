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
