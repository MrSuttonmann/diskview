"""The curses user interface."""

from __future__ import annotations

import contextlib
import curses
import os
import shutil
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from . import __version__, fmt
from .fmt import bar_text, clean, glyph, human, plural, shorten_left, shorten_right
from .listing import Entry, SortKey, folder_entries, list_dir_files, next_sort, sort_entries
from .mounts import DiskUsage, Mount, list_mounts, mounts_below
from .scanner import DEFAULT_WORKERS, Scanner, TopFile, make_pool
from .tree import Node

View = Literal["mounts", "browse", "top"]
Hints = Sequence[tuple[str, str]]

C_GREEN, C_YELLOW, C_RED, C_ACCENT, C_DIR, C_LINK, C_TITLE, C_KEY = range(1, 9)
SEL_BASE = 16  # pairs 16..24 = the same colours on the selection background

HELP = [
    ("↑ ↓  j k", "move the cursor"),
    ("PgUp PgDn", "move a page"),
    ("Home End  g G", "jump to top / bottom"),
    ("Enter → l", "open folder / filesystem"),
    ("Backspace ← h", "go up a level"),
    ("s", "sort by size → name → item count"),
    ("a", "show disk usage / apparent file size"),
    ("t", "largest files under this folder"),
    ("d  Delete", "delete the selected item (asks first)"),
    ("r", "rescan from the top of this scan"),
    ("m", "back to the filesystem overview"),
    ("mouse", "click to select, double-click to open, wheel scrolls"),
    ("?", "toggle this help"),
    ("q", "quit"),
]


@dataclass(frozen=True)
class Options:
    """Command-line choices that affect the UI."""

    cross_fs: bool = False
    show_all: bool = False
    apparent: bool = False
    mouse: bool = True
    jobs: int = DEFAULT_WORKERS


class App:
    """The interactive application: state, drawing and key handling."""

    def __init__(self, scr: curses.window, options: Options) -> None:
        self.scr = scr
        self.options = options
        self.scanners: dict[str, Scanner] = {}
        self.pool = make_pool(options.jobs)
        self._scanner: Scanner | None = None
        self._cwd: Node | None = None
        self.view: View = "mounts"
        self.sel = 0
        self.top = 0
        self.sel_name: str | None = None
        self.browse_sel_name: str | None = None  # restored when leaving the largest-files view
        self.sort: SortKey = "size"
        self.apparent = options.apparent
        self.status = ""
        self.status_t = 0.0
        self.status_bad = False
        self.mounts: list[Mount] = []
        self.entries: list[Entry] = []
        self.top_files: list[TopFile] = []
        self.top_files_final = False
        self.entries_key: tuple[object, ...] | None = None
        self.entries_t = 0.0
        self.files_cache: tuple[Node, list[Entry], list[str]] | None = None
        self.loading = False
        self.fs_cache: dict[str, tuple[float, DiskUsage | None]] = {}
        self.help = False
        self.confirm: Entry | None = None  # awaiting delete confirmation
        self.list_y = 0
        self.list_h = 0
        self.frame = 0
        self._init_colors()

    # ---- setup

    def _init_colors(self) -> None:
        self.sel_bg = False
        self.A = dict.fromkeys(
            ("green", "yellow", "red", "accent", "dir", "link", "title", "key"), 0
        )
        if not curses.has_colors():
            self.A["title"] = curses.A_REVERSE
            return
        curses.start_color()
        try:
            curses.use_default_colors()
            bg = -1
        except curses.error:
            bg = curses.COLOR_BLACK
        curses.init_pair(C_GREEN, curses.COLOR_GREEN, bg)
        curses.init_pair(C_YELLOW, curses.COLOR_YELLOW, bg)
        curses.init_pair(C_RED, curses.COLOR_RED, bg)
        curses.init_pair(C_ACCENT, curses.COLOR_CYAN, bg)
        curses.init_pair(C_DIR, curses.COLOR_BLUE, bg)
        curses.init_pair(C_LINK, curses.COLOR_MAGENTA, bg)
        curses.init_pair(C_TITLE, curses.COLOR_BLACK, curses.COLOR_CYAN)
        curses.init_pair(C_KEY, curses.COLOR_CYAN, bg)
        self.A.update(
            green=curses.color_pair(C_GREEN),
            yellow=curses.color_pair(C_YELLOW),
            red=curses.color_pair(C_RED),
            accent=curses.color_pair(C_ACCENT),
            dir=curses.color_pair(C_DIR) | curses.A_BOLD,
            link=curses.color_pair(C_LINK),
            title=curses.color_pair(C_TITLE) | curses.A_BOLD,
            key=curses.color_pair(C_KEY) | curses.A_BOLD,
        )
        # Selection: a soft dark-grey row instead of reverse video, when the terminal can
        if curses.COLORS >= 256 and curses.COLOR_PAIRS > SEL_BASE + 9:
            grey = 237
            # brighter versions of each colour so text stays readable on the grey
            bright = {
                -1: 255,
                curses.COLOR_GREEN: 120,
                curses.COLOR_YELLOW: 228,
                curses.COLOR_RED: 210,
                curses.COLOR_CYAN: 87,
                curses.COLOR_BLUE: 117,
                curses.COLOR_MAGENTA: 213,
            }
            for i in range(0, 9):
                fg = -1 if i == 0 else curses.pair_content(i)[0]
                fg = bright.get(fg, fg)
                try:
                    curses.init_pair(SEL_BASE + i, fg, grey)
                except curses.error:
                    return
            self.sel_bg = True

    # ---- drawing primitives

    def put(self, y: int, x: int, text: str, attr: int = 0) -> int:
        h, w = self.scr.getmaxyx()
        if y < 0 or y >= h or x >= w or x < 0:
            return x
        room = w - x - (1 if y == h - 1 else 0)
        if attr & curses.A_REVERSE and curses.has_colors():
            if self.sel_bg:
                pn = curses.pair_number(attr & curses.A_COLOR)
                attr = (attr & ~curses.A_REVERSE & ~curses.A_COLOR) | curses.color_pair(
                    SEL_BASE + pn
                )
            else:  # 8-colour terminal: no grey available, so bold + the edge marker
                attr = (attr & ~curses.A_REVERSE) | curses.A_BOLD
        if not fmt.UNICODE:
            text = fmt.to_ascii(text)
        text = text[: max(0, room)]
        with contextlib.suppress(curses.error):
            self.scr.addstr(y, x, text, attr)
        return x + len(text)

    def heat(self, frac: float) -> int:
        if frac >= 0.5:
            return self.A["red"]
        if frac >= 0.2:
            return self.A["yellow"]
        return self.A["green"]

    def fs_heat(self, frac: float) -> int:
        if frac >= 0.9:
            return self.A["red"]
        if frac >= 0.75:
            return self.A["yellow"]
        return self.A["green"]

    def draw_bar(self, y: int, x: int, frac: float, width: int, attr: int, extra: int = 0) -> int:
        filled, rest = bar_text(frac, width)
        x = self.put(y, x, filled, attr | extra)
        track = glyph("·", ".") * rest
        return self.put(y, x, track, curses.A_DIM | extra)

    def set_status(self, msg: str, bad: bool = False) -> None:
        self.status, self.status_t, self.status_bad = msg, time.time(), bad

    def draw_title(self, text: str) -> None:
        _, w = self.scr.getmaxyx()
        self.put(0, 0, " " * w, self.A["title"])
        logo = glyph(" ◆ diskview ", " diskview ")
        x = self.put(0, 0, logo, self.A["title"])
        self.put(0, x, " " + shorten_left(text, w - x - 2), self.A["title"])

    def draw_footer(self, hints: Hints) -> None:
        h, w = self.scr.getmaxyx()
        y = h - 1
        self.put(y, 0, " " * (w - 1))
        if self.status and time.time() - self.status_t < 5:
            attr = (self.A["red"] if self.status_bad else self.A["accent"]) | curses.A_BOLD
            self.put(y, 1, self.status, attr)
            return
        x = 1
        for key, label in hints:
            if x + len(key) + len(label) + 3 > w:
                break
            x = self.put(y, x, key, self.A["key"])
            x = self.put(y, x, " " + label + "  ", curses.A_DIM)

    def draw_box(self, title: str, lines: list[str], attr: int = 0) -> None:
        h, w = self.scr.getmaxyx()
        bw = min(w - 2, max(len(title) + 6, max(len(line) for line in lines) + 4))
        bh = min(h - 2, len(lines) + 2)
        y0, x0 = max(0, (h - bh) // 2), max(0, (w - bw) // 2)
        tl, tr, bl, br, hz, vt = "┌┐└┘─│" if fmt.UNICODE else "++++-|"
        self.put(y0, x0, tl + hz * (bw - 2) + tr, attr)
        self.put(y0, x0 + 2, f" {title} ", attr | curses.A_BOLD)
        for i in range(bh - 2):
            line = lines[i] if i < len(lines) else ""
            self.put(y0 + 1 + i, x0, vt + " " + line.ljust(bw - 4)[: bw - 4] + " " + vt, attr)
        self.put(y0 + bh - 1, x0, bl + hz * (bw - 2) + br, attr)

    # ---- data

    def fs_usage(self, path: str) -> DiskUsage | None:
        hit = self.fs_cache.get(path)
        now = time.time()
        if hit and now - hit[0] < 3:
            return hit[1]
        try:
            du = shutil.disk_usage(path)
        except OSError:
            du = None
        self.fs_cache[path] = (now, du)
        return du

    def build_entries(self, force: bool = False) -> None:
        node = self.cwd
        cache = self.files_cache  # read once: a loader thread may replace it at any time
        key = (id(node), self.sort, self.apparent, self.scanner.finished, id(cache))
        now = time.time()
        stale = not self.scanner.finished and now - self.entries_t > 0.4
        if not force and key == self.entries_key and not stale:
            return
        if cache is not None and cache[0] is node:
            _, files, dirnames = cache
            self.loading = False
        else:
            files, dirnames = [], []  # still loading in the background
            self.loading = True

        entries = folder_entries(node, files, dirnames)
        sort_entries(entries, self.sort, self.apparent)
        self.entries = entries
        self.entries_key = key
        self.entries_t = now
        self._restore_sel()

    def build_top_files(self) -> None:
        self.top_files = self.scanner.top_files_under(self.cwd.path(), self.apparent)
        self._restore_sel()

    def _row_names(self) -> list[str]:
        """Stable identity of each row in the current view, used to keep the cursor in place."""
        if self.view == "mounts":
            return [m.path for m in self.mounts]
        if self.view == "top":
            return [path for _, _, path in self.top_files]
        return [e.name for e in self.entries]

    def _row_count(self) -> int:
        return len(self._row_names())

    def _restore_sel(self) -> None:
        """Keep the cursor on its item as rows re-sort. Until it is moved, it stays at the top."""
        names = self._row_names()
        if self.sel_name is not None and self.sel_name in names:
            self.sel = names.index(self.sel_name)
        self.sel = max(0, min(self.sel, len(names) - 1))

    def _remember_sel(self) -> None:
        names = self._row_names()
        if 0 <= self.sel < len(names):
            self.sel_name = names[self.sel]

    @property
    def scanner(self) -> Scanner:
        """The scan being browsed. Only valid outside the filesystem overview."""
        assert self._scanner is not None
        return self._scanner

    @property
    def cwd(self) -> Node:
        """The folder being browsed. Only valid outside the filesystem overview."""
        assert self._cwd is not None
        return self._cwd

    # ---- navigation

    def open_scan(self, path: str) -> None:
        path = os.path.realpath(path)
        sc = self.scanners.get(path)
        if sc is None:
            sc = Scanner(
                path, one_fs=not self.options.cross_fs, pool=self.pool, workers=self.options.jobs
            )
            sc.start()
            self.scanners[path] = sc
        self._scanner = sc
        self.enter(sc.root)

    def enter(self, node: Node, select: str | None = None) -> None:
        self._cwd = node
        self.view = "browse"
        self.sel, self.top = 0, 0
        self.sel_name = select
        self.files_cache = None
        self.entries_key = None
        self.load_dir(node)
        self.build_entries(force=True)

    def load_dir(self, node: Node) -> None:
        """List a folder's files off the UI thread, and if the scan hasn't reached it
        yet, scan it now so its subfolders can be opened straight away."""
        sc = self.scanner

        def work() -> None:
            files, dirnames = list_dir_files(node.path())
            if self._cwd is node:
                self.files_cache = (node, files, dirnames)
            sc.prioritize(node)

        threading.Thread(target=work, daemon=True).start()

    def go_up(self) -> None:
        if self.view == "top":
            self.view = "browse"
            self.sel, self.sel_name = 0, self.browse_sel_name
            self.entries_key = None
            self.build_entries(force=True)
            return
        if self.view != "browse":
            return
        if self.cwd.parent is None:
            self.show_mounts(select=self.scanner.root_path)
        else:
            self.enter(self.cwd.parent, select=self.cwd.name)

    def show_mounts(self, select: str | None = None) -> None:
        self.view = "mounts"
        self.mounts = list_mounts(self.options.show_all)
        self.sel, self.top = 0, 0
        if select:
            for i, m in enumerate(self.mounts):
                if m.path == select:
                    self.sel = i

    def activate(self) -> None:
        if self.view == "mounts":
            if self.mounts:
                self.open_scan(self.mounts[self.sel].path)
            return
        if not self._row_count():
            return
        if self.view == "top":
            path = self.top_files[self.sel][2]
            node = self.scanner.find(os.path.dirname(path))
            if node:
                self.enter(node, select=os.path.basename(path))
            return
        e = self.entries[self.sel]
        if e.kind == "dir" and e.node is not None:
            self.enter(e.node)
        elif e.kind == "mount":
            self.open_scan(os.path.join(self.cwd.path(), e.name))
        elif e.kind == "pending":
            node = self.cwd.child(e.name)
            if node:
                self.enter(node)
            else:
                self.set_status("Still reading this folder, one moment…")
        else:
            self.set_status("That's a file. Press d to delete it, or t for the largest files.")

    def rescan(self) -> None:
        if self.view == "mounts":
            self.show_mounts()
            self.set_status("Refreshed")
            return
        old = self.scanner
        old.cancel()
        del self.scanners[old.root_path]
        self.open_scan(old.root_path)
        self.set_status("Rescanning…")

    def toggle_top(self) -> None:
        if self.view == "browse":
            self.view = "top"
            self.browse_sel_name = self.sel_name
            self.sel, self.top, self.sel_name = 0, 0, None
            self.build_top_files()
        elif self.view == "top":
            self.go_up()

    def ask_delete(self) -> None:
        if self.view != "browse" or not self.entries:
            return
        e = self.entries[self.sel]
        if e.kind in ("mount", "pending"):
            self.set_status("Can't delete that from here.", bad=True)
            return
        if not self.scanner.finished:
            self.set_status("Wait for the scan to finish before deleting.", bad=True)
            return
        self.confirm = e

    def do_delete(self, e: Entry) -> None:
        path = os.path.join(self.cwd.path(), e.name)
        disk, app = e.disk, e.app
        try:
            if e.kind == "dir":
                # rmtree would happily carry on into another disk mounted inside the folder.
                mounts = mounts_below(path)
                if mounts:
                    self.set_status(f"Not deleted: {clean(mounts[0])} is mounted there.", bad=True)
                    return
                shutil.rmtree(path)
            else:
                if os.lstat(path).st_nlink > 1:
                    disk = app = 0  # the data stays on disk under its other hard links
                os.remove(path)
        except OSError as ex:
            reason = ex.strerror or ex
            self.set_status(f"Couldn't fully delete: {reason}. Press r to rescan.", bad=True)
            self.files_cache = (self.cwd, *list_dir_files(self.cwd.path()))
            self.build_entries(force=True)
            return
        freed = self.scanner.remove(self.cwd, e.name, disk, app)
        self.fs_cache.clear()
        self.files_cache = (self.cwd, *list_dir_files(self.cwd.path()))
        self.build_entries(force=True)
        self.set_status(f"Deleted {clean(e.name)} and freed {human(freed)}")

    # ---- views

    def draw_mounts(self) -> None:
        h, w = self.scr.getmaxyx()
        ms = self.mounts
        used = sum(m.used for m in ms)
        total = sum(m.used + m.free for m in ms)
        self.draw_title("Filesystems")
        self.put(
            2, 1, f"{len(ms)} filesystems · {human(used)} used of {human(total)}", curses.A_BOLD
        )
        self.put(3, 1, "Pick one and press Enter to see what's using the space.", curses.A_DIM)

        mw = max([10] + [len(m.path) for m in ms])
        mw = min(mw, max(12, w // 4))
        dw = min(max([6] + [len(m.device) for m in ms]), 20)
        tw = 7
        fixed = 1 + mw + 2 + dw + 2 + tw + 2 + 2 + 5 + 2 + 21 + 2 + 9
        bw = max(8, min(40, w - fixed))
        show_dev = w > fixed - dw + bw + 10

        y = 5
        x = 1
        x = self.put(y, x, "MOUNTED ON".ljust(mw + 2), curses.A_DIM)
        if show_dev:
            x = self.put(y, x, "DEVICE".ljust(dw + 2), curses.A_DIM)
        x = self.put(y, x, "TYPE".ljust(tw + 2), curses.A_DIM)
        x = self.put(y, x, "USAGE".ljust(bw + 2), curses.A_DIM)
        x = self.put(y, x, " USE%  ", curses.A_DIM)
        x = self.put(y, x, "USED / SIZE".rjust(21) + "  ", curses.A_DIM)
        self.put(y, x, "FREE".rjust(9), curses.A_DIM)

        self.list_y = y + 1
        self.list_h = max(1, h - self.list_y - 1)
        self._scroll(len(ms))
        for row, i in enumerate(range(self.top, min(len(ms), self.top + self.list_h))):
            m = ms[i]
            yy = self.list_y + row
            sel = curses.A_REVERSE if i == self.sel else 0
            if sel:
                self.put(yy, 0, " " * w, sel)
                self.put(yy, 0, "▌", self.A["accent"] | curses.A_BOLD | sel)
            x = 1
            x = self.put(yy, x, shorten_left(clean(m.path), mw).ljust(mw + 2), curses.A_BOLD | sel)
            if show_dev:
                x = self.put(
                    yy, x, shorten_left(clean(m.device), dw).ljust(dw + 2), curses.A_DIM | sel
                )
            x = self.put(yy, x, m.fstype[:tw].ljust(tw + 2), sel)
            attr = self.fs_heat(m.frac)
            x = self.draw_bar(yy, x, m.frac, bw, attr, sel)
            x = self.put(yy, x, "  ", sel)
            x = self.put(yy, x, f"{m.frac * 100:4.0f}%  ", attr | curses.A_BOLD | sel)
            x = self.put(yy, x, f"{human(m.used)} / {human(m.used + m.free)}".rjust(21) + "  ", sel)
            self.put(yy, x, human(m.free).rjust(9), self.A["green"] | sel)

        self.draw_footer(
            [("↑↓", "move"), ("Enter", "explore"), ("r", "refresh"), ("?", "help"), ("q", "quit")]
        )

    def draw_scan_line(self, y: int) -> int:
        _, w = self.scr.getmaxyx()
        sc = self.scanner
        node = self.cwd
        d, a, i = node.totals()
        total = a if self.apparent else d
        what = "apparent size" if self.apparent else "disk usage"
        sort = {"size": "size ↓", "name": "name", "items": "items ↓"}[self.sort]
        if not sc.finished:
            frames = glyph(fmt.SPINNER, "-\\|/")
            spin = frames[self.frame % len(frames)]
            el = time.time() - sc.started_at
            workers = plural(sc.workers, "worker")
            msg = f"{spin} Scanning with {workers} · {sc.files:,} files · {el:.0f}s "
            attr = self.A["accent"] | curses.A_BOLD
        else:
            tick = glyph("✓", "ok")
            msg = f"{tick} {sc.files:,} files scanned in {sc.elapsed:.1f}s "
            if sc.errors:
                msg = f"{sc.errors:,} unreadable · " + msg
            attr = self.A["yellow"] if sc.errors else self.A["green"]
        right = w - len(msg) - 1  # the scan status wins; the hints give way
        x = self.put(y, 1, "This folder ", curses.A_DIM)
        x = self.put(y, x, human(total), curses.A_BOLD)
        x = self.put(y, x, " in " + plural(i, "item"), curses.A_BOLD)
        hint = f"  ·  sorted by {sort}  ·  {what}"
        if x + len(hint) + 2 > right:
            hint = f"  ·  {sort}"
        if x + len(hint) + 2 <= right:
            x = self.put(y, x, hint, curses.A_DIM)
        if x + 2 <= right:
            self.put(y, right, msg, attr)
        return total

    def draw_fs_line(self, y: int) -> None:
        _, w = self.scr.getmaxyx()
        du = self.fs_usage(self.cwd.path())
        if not du:
            return
        denom = du.used + du.free
        frac = du.used / denom if denom else 0
        attr = self.fs_heat(frac)
        x = self.put(y, 1, "Disk        ", curses.A_DIM)
        bw = max(10, min(30, w // 4))
        x = self.draw_bar(y, x, frac, bw, attr)
        x = self.put(y, x, f"  {frac * 100:.0f}% full", attr | curses.A_BOLD)
        self.put(
            y,
            x,
            f"  ·  {human(du.used)} of {human(denom)} used  ·  {human(du.free)} free",
            curses.A_DIM,
        )

    def draw_browse(self) -> None:
        h, w = self.scr.getmaxyx()
        self.build_entries()
        self.draw_title(clean(self.cwd.path()))
        self.draw_fs_line(2)
        total = self.draw_scan_line(3)

        bw = max(8, min(30, w // 5))
        y = 5
        x = 1
        x = self.put(y, x, "      SIZE   SHARE  ", curses.A_DIM)
        x = self.put(y, x, " " * (bw + 1), curses.A_DIM)
        x = self.put(y, x, "   ITEMS  ", curses.A_DIM)
        self.put(y, x, "NAME", curses.A_DIM)

        self.list_y = y + 1
        self.list_h = max(1, h - self.list_y - 1)
        self._scroll(len(self.entries))
        if not self.entries:
            msg = "Loading…" if self.loading or not self.cwd.listed else "This folder is empty."
            self.put(self.list_y + 1, 4, msg, curses.A_DIM)

        for row, i in enumerate(range(self.top, min(len(self.entries), self.top + self.list_h))):
            e = self.entries[i]
            yy = self.list_y + row
            sel = curses.A_REVERSE if i == self.sel else 0
            if sel:
                self.put(yy, 0, " " * w, sel)
                self.put(yy, 0, "▌", self.A["accent"] | curses.A_BOLD | sel)
            size = e.size(self.apparent)
            frac = size / total if total else 0
            x = (
                1
                if sel
                else self.put(yy, 0, "!" if e.error else " ", self.A["red"] | curses.A_BOLD)
            )
            if e.kind == "pending":
                x = self.put(yy, x, glyph("…", "...").rjust(10), curses.A_DIM | sel)
                x = self.put(yy, x, " " * 8, sel)
                x = self.put(yy, x, " " * (bw + 1), sel)
            elif e.kind == "mount":
                x = self.put(yy, x, "-".rjust(10) + " " * 8, curses.A_DIM | sel)
                x = self.put(yy, x, " " * (bw + 1), sel)
            else:
                x = self.put(
                    yy, x, human(size).rjust(10), (curses.A_BOLD if e.kind == "dir" else 0) | sel
                )
                x = self.put(yy, x, f"{frac * 100:6.1f}% ", curses.A_DIM | sel)
                x = self.draw_bar(yy, x + 1, frac, bw, self.heat(frac), sel)
            x = self.put(
                yy,
                x,
                (f"{e.items:,}" if e.kind == "dir" else "").rjust(10) + "  ",
                curses.A_DIM | sel,
            )

            name = clean(e.name)
            room = w - x - 1
            if e.kind == "dir":
                x = self.put(yy, x, shorten_right(name + "/", room), self.A["dir"] | sel)
                if e.live:
                    self.put(yy, x, "  scanning" + glyph("…", "..."), self.A["accent"] | sel)
                elif e.error:
                    self.put(yy, x, "  (some contents unreadable)", self.A["red"] | sel)
            elif e.kind == "pending":
                x = self.put(
                    yy, x, shorten_right(name + "/", room), self.A["dir"] | curses.A_DIM | sel
                )
            elif e.kind == "mount":
                x = self.put(yy, x, shorten_right(name + "/", room), self.A["dir"] | sel)
                self.put(yy, x, "  ⇢ separate filesystem, Enter to scan", curses.A_DIM | sel)
            elif e.kind == "link":
                try:
                    target = clean(os.readlink(os.path.join(self.cwd.path(), e.name)))
                except OSError:
                    target = "?"
                arrow = " → "
                self.put(yy, x, shorten_right(name + arrow + target, room), self.A["link"] | sel)
            else:
                self.put(yy, x, shorten_right(name, room), sel)

        self.draw_footer(
            [
                ("↑↓", "move"),
                ("Enter", "open"),
                ("⌫", "up"),
                ("s", "sort"),
                ("a", "apparent" if not self.apparent else "disk use"),
                ("t", "largest files"),
                ("d", "delete"),
                ("r", "rescan"),
                ("m", "filesystems"),
                ("?", "help"),
                ("q", "quit"),
            ]
        )

    def draw_top(self) -> None:
        h, w = self.scr.getmaxyx()
        finished = self.scanner.finished
        stale = not finished and time.time() - self.entries_t > 0.5
        if stale or finished != self.top_files_final:
            self.top_files_final = finished
            self.entries_t = time.time()
            self.build_top_files()
        root = self.cwd.path()
        self.draw_title("Largest files in " + clean(root))
        self.draw_fs_line(2)
        total = self.draw_scan_line(3)

        bw = max(8, min(30, w // 5))
        y = 5
        self.put(y, 1, "      SIZE   SHARE  " + " " * (bw + 1) + "  PATH", curses.A_DIM)
        self.list_y = y + 1
        self.list_h = max(1, h - self.list_y - 1)
        self._scroll(len(self.top_files))
        if not self.top_files:
            self.put(
                self.list_y + 1,
                4,
                "No files found yet." if not self.scanner.finished else "No files here.",
                curses.A_DIM,
            )
        prefix_len = len(root.rstrip(os.sep)) + 1
        for row, i in enumerate(range(self.top, min(len(self.top_files), self.top + self.list_h))):
            t = self.top_files[i]
            yy = self.list_y + row
            sel = curses.A_REVERSE if i == self.sel else 0
            if sel:
                self.put(yy, 0, " " * w, sel)
                self.put(yy, 0, "▌", self.A["accent"] | curses.A_BOLD | sel)
            size = t[1] if self.apparent else t[0]
            frac = size / total if total else 0
            x = self.put(yy, 1, human(size).rjust(10), curses.A_BOLD | sel)
            x = self.put(yy, x, f"{frac * 100:6.1f}% ", curses.A_DIM | sel)
            x = self.draw_bar(yy, x + 1, frac, bw, self.heat(frac), sel)
            x = self.put(yy, x, "  ", sel)
            rel = clean(t[2][prefix_len:])
            d, b = os.path.split(rel)
            room = w - x - 1
            if d and len(rel) <= room:
                x = self.put(yy, x, d + os.sep, curses.A_DIM | sel)
                self.put(yy, x, b, sel)
            else:
                self.put(yy, x, shorten_left(rel, room), sel)

        self.draw_footer(
            [
                ("↑↓", "move"),
                ("Enter", "show in folder"),
                ("t/⌫", "back"),
                ("a", "apparent" if not self.apparent else "disk use"),
                ("?", "help"),
                ("q", "quit"),
            ]
        )

    def _scroll(self, n: int) -> None:
        self.sel = max(0, min(self.sel, n - 1))
        if self.sel < self.top:
            self.top = self.sel
        elif self.sel >= self.top + self.list_h:
            self.top = self.sel - self.list_h + 1
        self.top = max(0, min(self.top, max(0, n - self.list_h)))

    def draw(self) -> None:
        self.scr.erase()
        h, w = self.scr.getmaxyx()
        if h < 10 or w < 50:
            self.put(0, 0, "Make the terminal a bit bigger, please :)"[: w - 1])
            self.scr.refresh()
            return
        if self.view == "mounts":
            self.draw_mounts()
        elif self.view == "browse":
            self.draw_browse()
        else:
            self.draw_top()
        if self.help:
            lines = [f"{k:<16}{v}" for k, v in HELP]
            lines += [
                "",
                "Sizes are real disk usage by default (like du). Hard links",
                "are counted once. Other filesystems are skipped unless you",
                "open them, or start with --cross-fs.",
                "",
                "Press any key to close.",
            ]
            self.draw_box(f"diskview {__version__} · keys", lines, self.A["accent"])
        if self.confirm is not None:
            e = self.confirm
            what = "folder" if e.kind == "dir" else "file"
            path = clean(os.path.join(self.cwd.path(), e.name))
            lines = [
                f"Permanently delete this {what}?",
                "",
                shorten_left(path, max(20, w - 12)),
                f"{human(e.size(self.apparent))}"
                + (" · " + plural(e.items, "item") if e.kind == "dir" else ""),
                "",
                "This can't be undone.",
                "",
                "y = delete     any other key = cancel",
            ]
            self.draw_box("Delete", lines, self.A["red"] | curses.A_BOLD)
        self.scr.refresh()

    # ---- input

    def handle(self, ch: int) -> bool:
        if ch == curses.KEY_RESIZE:
            return True
        if ch == 12:  # Ctrl-L
            self.scr.clear()
            return True
        if self.confirm is not None:
            e, self.confirm = self.confirm, None
            if ch in (ord("y"), ord("Y")):
                self.do_delete(e)
            else:
                self.set_status("Cancelled, nothing deleted.")
            return True
        if self.help:
            self.help = False
            return True

        n = self._row_count()
        page = max(1, self.list_h - 1)
        moved = True
        if ch in (curses.KEY_UP, ord("k")):
            self.sel -= 1
        elif ch in (curses.KEY_DOWN, ord("j")):
            self.sel += 1
        elif ch == curses.KEY_PPAGE:
            self.sel -= page
        elif ch == curses.KEY_NPAGE:
            self.sel += page
        elif ch in (curses.KEY_HOME, ord("g")):
            self.sel = 0
        elif ch in (curses.KEY_END, ord("G")):
            self.sel = n - 1
        else:
            moved = False
        if moved:
            self.sel = max(0, min(self.sel, n - 1))
            if self.view != "mounts":
                self._remember_sel()
            return True

        if ch in (ord("q"), ord("Q")):
            return False
        if ch in (curses.KEY_ENTER, 10, 13, curses.KEY_RIGHT, ord("l")):
            self.activate()
        elif ch in (curses.KEY_LEFT, curses.KEY_BACKSPACE, 127, 8, ord("h"), 27):
            self.go_up()
        elif ch == ord("?"):
            self.help = True
        elif ch == ord("s") and self.view == "browse":
            self.sort = next_sort(self.sort)
            self.build_entries(force=True)
        elif ch == ord("a"):
            self.apparent = not self.apparent
            if self.view == "browse":
                self.build_entries(force=True)
            elif self.view == "top":
                self.build_top_files()
            self.set_status(
                "Showing apparent file sizes" if self.apparent else "Showing real disk usage"
            )
        elif ch == ord("t"):
            self.toggle_top()
        elif ch in (ord("d"), curses.KEY_DC):
            self.ask_delete()
        elif ch == ord("r"):
            self.rescan()
        elif ch == ord("m"):
            self.show_mounts(select=self._scanner.root_path if self._scanner else None)
        elif ch == curses.KEY_MOUSE:
            self.handle_mouse()
        return True

    def handle_mouse(self) -> None:
        try:
            _, _, my, _, bstate = curses.getmouse()
        except curses.error:
            return
        n = self._row_count()
        wheel_up = getattr(curses, "BUTTON4_PRESSED", 0)
        wheel_down = getattr(curses, "BUTTON5_PRESSED", 0)
        if wheel_up and bstate & wheel_up:
            self.sel = max(0, self.sel - 3)
        elif wheel_down and bstate & wheel_down:
            self.sel = min(n - 1, self.sel + 3)
        elif self.list_y <= my < self.list_y + self.list_h:
            idx = self.top + (my - self.list_y)
            if idx < n:
                self.sel = idx
                if bstate & curses.BUTTON1_DOUBLE_CLICKED:
                    self.activate()
                    return
        if self.view != "mounts":
            self._remember_sel()

    def run(self, start_path: str | None) -> None:
        with contextlib.suppress(curses.error):
            curses.curs_set(0)
        self.scr.timeout(120)
        self.scr.keypad(True)
        if self.options.mouse:
            with contextlib.suppress(curses.error):
                curses.mousemask(curses.ALL_MOUSE_EVENTS)
        if start_path:
            self.open_scan(start_path)
        else:
            self.show_mounts(select="/")
        while True:
            self.frame += 1
            self.draw()
            ch = self.scr.getch()
            if ch == -1:
                continue
            if not self.handle(ch):
                break
        for sc in self.scanners.values():
            sc.cancel()
        if self.pool:
            self.pool.shutdown(wait=False, cancel_futures=True)
