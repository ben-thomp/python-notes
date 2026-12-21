"""Command-line entry point: ``notes <command> ...``."""

import argparse

from . import __version__, filetree, sync


def main(argv=None):
    parser = argparse.ArgumentParser(prog="notes", description="A small notes app written in Python.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="<command>", required=True)

    tree = commands.add_parser(
        "filetree", help="print or copy a directory's file tree",
        description="Print a directory's file tree, optionally copying it.",
    )
    filetree.add_arguments(tree)
    tree.set_defaults(func=lambda args: filetree.run(args, tree))

    sync_parser = commands.add_parser(
        "sync", help="commit, rebase and push a notes folder",
        description="Commit every change, rebase onto the upstream branch and push. "
        "Stops without pushing if local and remote changes conflict.",
    )
    sync.add_arguments(sync_parser)
    sync_parser.set_defaults(func=sync.run)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
