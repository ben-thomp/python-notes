"""Render a directory as a text file tree, ready to paste into a README."""

import argparse
import fnmatch
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_IGNORE = [
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    ".mypy_cache",
    ".pytest_cache",
    "*.egg-info",
    "dist",
    "build",
]

BRANCH = "├── "
LAST = "└── "
PIPE = "│   "
SPACE = "    "


def build_tree(root, ignore=DEFAULT_IGNORE, max_depth=None):
    """Return the tree for ``root`` as a string, one entry per line."""
    root = Path(root).resolve()
    lines = [f"{root.name}/"]

    def walk(directory, prefix, depth):
        if max_depth is not None and depth >= max_depth:
            return
        try:
            entries = [
                e
                for e in directory.iterdir()
                if not any(fnmatch.fnmatch(e.name, pat) for pat in ignore)
            ]
        except PermissionError:
            return
        # Directories first, then files, each alphabetical.
        entries.sort(key=lambda e: (not e.is_dir(), e.name.lower()))
        for i, entry in enumerate(entries):
            last = i == len(entries) - 1
            is_dir = entry.is_dir() and not entry.is_symlink()
            lines.append(f"{prefix}{LAST if last else BRANCH}{entry.name}{'/' if is_dir else ''}")
            if is_dir:
                walk(entry, prefix + (SPACE if last else PIPE), depth + 1)

    walk(root, "", 0)
    return "\n".join(lines)


def copy_to_clipboard(text):
    """Copy ``text`` to the system clipboard using the platform's own tool."""
    if sys.platform == "win32":
        # clip.exe mangles Unicode (or keeps a BOM), so go through PowerShell.
        cmd = [
            "powershell", "-NoProfile", "-Command",
            "[Console]::InputEncoding = [Text.Encoding]::UTF8;"
            " Set-Clipboard -Value ([Console]::In.ReadToEnd().TrimEnd())",
        ]
        data = text.encode("utf-8")
    elif sys.platform == "darwin":
        cmd, data = ["pbcopy"], text.encode("utf-8")
    else:
        for tool in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "-ib"]):
            if shutil.which(tool[0]):
                cmd = tool
                break
        else:
            raise RuntimeError("No clipboard tool found (install wl-clipboard, xclip or xsel).")
        data = text.encode("utf-8")
    subprocess.run(cmd, input=data, check=True)


def add_arguments(parser):
    """Register the filetree options on ``parser`` (shared by ``notes filetree``)."""
    parser.add_argument("path", nargs="?", default=".", help="directory to show (default: .)")
    parser.add_argument("-c", "--copy", action="store_true", help="copy the tree to the clipboard")
    parser.add_argument("-o", "--output", metavar="FILE", help="write the tree to FILE")
    parser.add_argument("-d", "--depth", type=int, metavar="N", help="maximum depth to descend")
    parser.add_argument(
        "-a", "--all", action="store_true", help="don't ignore .git, .venv, __pycache__, etc."
    )
    parser.add_argument(
        "-i", "--ignore", action="append", default=[], metavar="PATTERN",
        help="extra name pattern to ignore (repeatable, e.g. '*.pyc')",
    )


def run(args, parser):
    root = Path(args.path)
    if not root.is_dir():
        parser.error(f"not a directory: {root}")

    ignore = [] if args.all else DEFAULT_IGNORE
    tree = build_tree(root, ignore + args.ignore, args.depth)

    if args.output:
        Path(args.output).write_text(tree + "\n", encoding="utf-8")
        print(f"Wrote tree to {args.output}")
    if args.copy:
        copy_to_clipboard(tree)
        print("Copied tree to clipboard")
    if not (args.output or args.copy):
        sys.stdout.reconfigure(encoding="utf-8")
        print(tree)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="filetree", description="Print a directory's file tree, optionally copying it."
    )
    add_arguments(parser)
    run(parser.parse_args(argv), parser)


if __name__ == "__main__":
    main()
