"""The in-memory folder tree built by the scanner.

Only folders are stored, with running totals. Individual files are not kept,
which keeps memory low even for millions of files; the UI lists a folder's
files from disk when it is opened.
"""

from __future__ import annotations

import os


class Node:
    """A folder in the scanned tree.

    ``own_*`` count the folder itself plus the files directly inside it.
    ``disk``, ``app`` and ``items`` are the totals for the whole subtree, valid
    once ``done`` is true. While a scan is running, use :meth:`totals` instead.

    Thread safety: the scanner thread appends children and updates numbers while
    the UI thread reads them. ``done`` is always set after the totals it
    guards, so a reader that sees ``done`` also sees the final totals.
    """

    __slots__ = (
        "app",
        "children",
        "disk",
        "done",
        "error",
        "items",
        "listed",
        "mount",
        "name",
        "own_app",
        "own_disk",
        "own_files",
        "parent",
        "pending",
    )

    def __init__(self, name: str, parent: Node | None) -> None:
        self.name = name
        self.parent = parent
        self.children: list[Node] = []
        self.own_disk = 0
        self.own_app = 0
        self.own_files = 0
        self.disk = 0
        self.app = 0
        self.items = 0
        self.done = False
        """All totals for this subtree are final."""
        self.error = False
        """Some of this folder's contents could not be read."""
        self.mount = False
        """A different filesystem that the scan did not enter."""
        self.pending = 0
        """Scanner bookkeeping: units of work still outstanding for this subtree."""
        self.listed = False
        """The folder's own entries have been read and applied."""

    def __repr__(self) -> str:
        return f"Node({self.path()!r}, done={self.done})"

    def path(self) -> str:
        """Absolute path of this folder (the root node's name is its full path)."""
        parts = []
        node: Node | None = self
        while node is not None:
            parts.append(node.name)
            node = node.parent
        return os.path.join(*reversed(parts))

    def totals(self) -> tuple[int, int, int]:
        """``(disk bytes, apparent bytes, item count)``, including partial results mid-scan."""
        if self.done:
            return self.disk, self.app, self.items
        disk, app, items = self.own_disk, self.own_app, self.own_files
        stack = list(self.children)
        while stack:
            child = stack.pop()
            if child.done:
                disk += child.disk
                app += child.app
                items += child.items + 1
            else:
                disk += child.own_disk
                app += child.own_app
                items += child.own_files + 1
                stack.extend(list(child.children))
        return disk, app, items

    def child(self, name: str) -> Node | None:
        """The direct subfolder called ``name``, if the scan has found it."""
        for c in list(self.children):
            if c.name == name:
                return c
        return None

    def ancestors(self) -> list[Node]:
        """This node followed by its parents up to the root."""
        chain = []
        node: Node | None = self
        while node is not None:
            chain.append(node)
            node = node.parent
        return chain
