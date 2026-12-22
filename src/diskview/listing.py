"""The rows shown for a folder: subfolders from the scan tree plus files read from disk."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from typing import Literal

from .tree import Node

Kind = Literal["dir", "mount", "pending", "file", "link", "other"]
SortKey = Literal["size", "name", "items"]
SORT_ORDER: tuple[SortKey, ...] = ("size", "name", "items")
FOLDER_KINDS = frozenset({"dir", "mount", "pending"})


@dataclass
class Entry:
    """One row in the folder view.

    ``kind`` is ``dir`` (scanned folder), ``mount`` (another filesystem, not
    scanned), ``pending`` (folder the scan hasn't reached yet), ``file``,
    ``link`` (symlink) or ``other`` (device, socket, pipe...).
    """

    name: str
    kind: Kind
    disk: int = 0
    app: int = 0
    items: int = 0
    node: Node | None = None
    error: bool = False
    live: bool = False
    """Folder still being scanned, so its numbers are growing."""

    @property
    def is_folder(self) -> bool:
        return self.kind in FOLDER_KINDS

    def size(self, apparent: bool = False) -> int:
        return self.app if apparent else self.disk


def list_dir_files(path: str) -> tuple[list[Entry], list[str]]:
    """Read a folder from disk: its non-folder entries, and the names of its subfolders."""
    files: list[Entry] = []
    dirs: list[str] = []
    try:
        with os.scandir(path) as it:
            for entry in it:
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                mode = st.st_mode
                if stat.S_ISDIR(mode):
                    dirs.append(entry.name)
                    continue
                kind: Kind
                if stat.S_ISLNK(mode):
                    kind = "link"
                elif stat.S_ISREG(mode):
                    kind = "file"
                else:
                    kind = "other"
                files.append(Entry(entry.name, kind, st.st_blocks * 512, st.st_size))
    except OSError:
        pass
    return files, dirs


def folder_entries(node: Node, files: list[Entry], dirnames: list[str]) -> list[Entry]:
    """Combine the scan tree's subfolders with a folder's files into rows.

    Subfolders listed on disk that the scan hasn't reached yet appear as ``pending``.
    """
    entries: list[Entry] = []
    seen = set()
    for child in list(node.children):
        seen.add(child.name)
        if child.mount:
            entries.append(Entry(child.name, "mount", node=child))
        else:
            d, a, i = child.totals()
            entries.append(Entry(child.name, "dir", d, a, i, child, child.error, not child.done))
    entries.extend(Entry(name, "pending") for name in dirnames if name not in seen)
    entries.extend(files)
    return entries


def sort_entries(entries: list[Entry], key: SortKey, apparent: bool = False) -> None:
    """Sort rows in place: biggest first, by name (folders first), or by item count."""
    if key == "size":
        entries.sort(key=lambda e: (-e.size(apparent), e.name.lower()))
    elif key == "name":
        entries.sort(key=lambda e: (not e.is_folder, e.name.lower()))
    else:
        entries.sort(key=lambda e: (-e.items, -e.size(apparent), e.name.lower()))


def next_sort(key: SortKey) -> SortKey:
    """The sort order after ``key`` when cycling with the ``s`` key."""
    return SORT_ORDER[(SORT_ORDER.index(key) + 1) % len(SORT_ORDER)]
