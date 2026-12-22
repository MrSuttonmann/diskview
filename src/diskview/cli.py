"""Command-line entry point."""

from __future__ import annotations

import argparse
import contextlib
import curses
import locale
import os
from collections.abc import Sequence

from . import __version__, fmt
from .scanner import DEFAULT_WORKERS
from .ui import App, Options


def positive_int(text: str) -> int:
    """argparse type for whole numbers of 1 or more."""
    try:
        value = int(text)
    except ValueError:
        value = 0
    if value < 1:
        raise argparse.ArgumentTypeError(f"expected a whole number of 1 or more, got {text!r}")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="diskview",
        description="A friendly terminal UI for seeing disk space and usage by folder.",
        epilog="Press ? inside the app for the list of keys.",
    )
    parser.add_argument("path", nargs="?", help="folder to scan (default: show filesystems)")
    parser.add_argument(
        "-x",
        "--cross-fs",
        action="store_true",
        help="follow into other mounted filesystems while scanning",
    )
    parser.add_argument(
        "-A",
        "--all",
        action="store_true",
        help="show virtual filesystems (tmpfs, overlay, squashfs...) in the overview",
    )
    parser.add_argument(
        "-a",
        "--apparent",
        action="store_true",
        help="start by showing apparent file sizes instead of disk usage",
    )
    parser.add_argument(
        "-j",
        "--jobs",
        type=positive_int,
        default=DEFAULT_WORKERS,
        metavar="N",
        help="parallel scan workers (default: %(default)s; 1 = no worker processes)",
    )
    parser.add_argument(
        "--no-mouse",
        action="store_true",
        help="don't capture the mouse (keeps normal terminal text selection)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run diskview. Returns the process exit status."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.path is not None and not os.path.isdir(args.path):
        parser.error(f"{args.path}: not a directory")

    with contextlib.suppress(locale.Error):
        locale.setlocale(locale.LC_ALL, "")
    fmt.set_unicode(fmt.detect_unicode())
    os.environ.setdefault("ESCDELAY", "25")  # make the Esc key respond quickly

    options = Options(
        cross_fs=args.cross_fs,
        show_all=args.all,
        apparent=args.apparent,
        mouse=not args.no_mouse,
        jobs=args.jobs,
    )
    with contextlib.suppress(KeyboardInterrupt):
        curses.wrapper(lambda scr: App(scr, options).run(args.path))
    return 0
