from __future__ import annotations

import os
from pathlib import Path

import pytest

from diskview.listing import (
    Entry,
    SortKey,
    folder_entries,
    list_dir_files,
    next_sort,
    sort_entries,
)
from diskview.tree import Node


def test_list_dir_files(sample: Path) -> None:
    os.mkfifo(sample / "pipe")
    files, dirs = list_dir_files(str(sample))
    assert {f.name: f.kind for f in files} == {"top.bin": "file", "link": "link", "pipe": "other"}
    assert sorted(dirs) == ["big", "empty", "small"]


def test_list_dir_files_of_missing_folder() -> None:
    assert list_dir_files("/does/not/exist") == ([], [])


def test_folder_entries_marks_state() -> None:
    root = Node("/r", None)
    done, live, mount = Node("done", root), Node("live", root), Node("mnt", root)
    done.done, done.disk = True, 100
    live.own_disk = 5
    mount.done = mount.mount = True
    root.children = [done, live, mount]

    rows = folder_entries(root, [Entry("f", "file")], ["done", "live", "mnt", "later"])
    by_name = {e.name: e for e in rows}
    assert len(rows) == 5
    assert by_name["later"].kind == "pending"
    assert by_name["mnt"].kind == "mount"
    assert (by_name["done"].disk, by_name["done"].live) == (100, False)
    assert (by_name["live"].disk, by_name["live"].live) == (5, True)


@pytest.mark.parametrize(
    ("key", "apparent", "expected"),
    [
        ("size", False, ["Zed", "b.txt", "alpha"]),
        ("size", True, ["b.txt", "Zed", "alpha"]),
        ("name", False, ["alpha", "Zed", "b.txt"]),
        ("items", False, ["alpha", "Zed", "b.txt"]),
    ],
)
def test_sort(key: SortKey, apparent: bool, expected: list[str]) -> None:
    rows = [
        Entry("b.txt", "file", disk=20, app=99),
        Entry("alpha", "dir", disk=10, app=10, items=9),
        Entry("Zed", "dir", disk=30, app=30, items=2),
    ]
    sort_entries(rows, key, apparent)
    assert [e.name for e in rows] == expected


def test_next_sort_cycles() -> None:
    assert next_sort("size") == "name"
    assert next_sort("name") == "items"
    assert next_sort("items") == "size"
