from __future__ import annotations

import os
import random
import shutil
import threading
from collections.abc import Iterator
from concurrent.futures import Executor
from pathlib import Path

import pytest

from diskview import scanner as scanner_module
from diskview.scanner import Scanner, join, make_pool, scan_chunk
from diskview.tree import Node

from .conftest import reference_totals


@pytest.fixture(scope="module")
def pool() -> Iterator[Executor]:
    executor = make_pool(2)
    assert executor is not None
    yield executor
    executor.shutdown(cancel_futures=True)


def scan(root: Path, **kwargs: object) -> Scanner:
    sc = Scanner(str(root), **kwargs)  # type: ignore[arg-type]
    sc.start()
    assert sc.wait(30), "scan did not finish"
    return sc


def walk(node: Node) -> Iterator[Node]:
    yield node
    for child in list(node.children):
        yield from walk(child)


def test_totals_match_reference(sample: Path) -> None:
    sc = scan(sample)
    assert sc.root.totals() == reference_totals(sample)
    assert sc.files == 4  # three files and a symlink
    assert all(node.done and node.listed for node in walk(sc.root))


@pytest.mark.parametrize("chunk_entries", [1, 7, 100, 20_000])
def test_chunk_size_does_not_change_the_result(wide: Path, chunk_entries: int) -> None:
    sc = scan(wide, chunk_entries=chunk_entries)
    assert sc.root.totals() == reference_totals(wide)
    assert sc.files == 750


def test_worker_processes_match_reference(wide: Path, pool: Executor) -> None:
    sc = scan(wide, pool=pool, workers=2, chunk_entries=50)
    assert sc.pool is pool, "fell back to in-process scanning"
    assert sc.root.totals() == reference_totals(wide)
    assert sc.files == 750


def test_on_demand_scans_do_not_double_count(wide: Path, pool: Executor) -> None:
    sc = Scanner(str(wide), pool=pool, workers=2, chunk_entries=20)
    rng = random.Random(1)

    def poke() -> None:
        while not sc.finished:
            waiting = [n for n in walk(sc.root) if not n.listed]
            if waiting:
                sc.prioritize(rng.choice(waiting))

    sc.start()
    threads = [threading.Thread(target=poke) for _ in range(3)]
    for t in threads:
        t.start()
    assert sc.wait(30)
    for t in threads:
        t.join(10)
    assert sc.root.done
    assert sc.root.totals() == reference_totals(wide)
    assert sc.files == 750
    paths = [path for _, _, path in sc.top]
    assert len(paths) == len(set(paths))


def test_overlapping_scan_of_same_folder_is_ignored(wide: Path) -> None:
    """The deterministic version of the race above."""
    sc = Scanner(str(wide), chunk_entries=1)
    sc._apply([(sc.root, str(wide))], scan_chunk([str(wide)], True, sc.dev, 1, 0))
    node = sc.root.children[0]
    late = scan_chunk([node.path()], True, sc.dev, 10**6, 0)
    sc.prioritize(node)
    before = node.totals(), sc.files
    sc._apply([(node, node.path())], late)
    assert (node.totals(), sc.files) == before


def test_broken_pool_falls_back_to_this_process(wide: Path) -> None:
    dead = make_pool(2)
    assert dead is not None
    dead.shutdown()
    sc = scan(wide, pool=dead, workers=2)
    assert sc.pool is None
    assert sc.root.totals() == reference_totals(wide)


def test_hard_links_count_once(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "one").write_bytes(b"x" * 100_000)
    os.link(tmp_path / "a" / "one", tmp_path / "b" / "two")
    sc = scan(tmp_path, chunk_entries=1)
    assert sc.root.totals() == reference_totals(tmp_path)
    assert sc.files == 2


def test_symlinks_are_not_followed(sample: Path) -> None:
    (sample / "loop").symlink_to(sample)
    sc = scan(sample)
    assert sc.root.child("loop") is None
    assert sc.root.totals() == reference_totals(sample)


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
def test_unreadable_folder_is_flagged(sample: Path) -> None:
    locked = sample / "small"
    locked.chmod(0)
    try:
        sc = scan(sample)
    finally:
        locked.chmod(0o755)
    node = sc.root.child("small")
    assert node is not None
    assert node.error
    assert node.done
    assert sc.errors == 1


def test_missing_root_finishes_with_an_error(tmp_path: Path) -> None:
    sc = scan(tmp_path / "gone")
    assert sc.root.error
    assert sc.errors == 1


def test_other_filesystems_are_listed_but_not_entered(sample: Path) -> None:
    records, *_ = scan_chunk([str(sample)], True, -1, 10**6, 0)
    assert len(records) == 1
    subfolders = {name: is_mount for name, _, _, is_mount in records[0][7]}
    assert subfolders == {"big": True, "small": True, "empty": True}

    records, *_ = scan_chunk([str(sample)], False, -1, 10**6, 0)
    assert len(records) == 5


def test_chunk_hands_back_unvisited_folders(wide: Path) -> None:
    dev = wide.stat().st_dev
    records, frontier, *_ = scan_chunk([str(wide)], True, dev, 1, 0)
    assert [r[1] for r in records] == [""]
    assert {rel for _, rel in frontier} == {f"a{i}" for i in range(5)}


def test_scanning_root_does_not_double_the_slash() -> None:
    assert join("/", "usr") == "/usr"
    assert join("/home", "ted") == "/home/ted"
    assert join("/", "") == "/"
    # Paths under "/" used to come out as "//usr/...", which hid them from the largest-files view.
    _, _, top, _, _ = scan_chunk(["/"], True, os.lstat("/").st_dev, 5000, 0)
    assert top
    assert not any(path.startswith("//") for _, _, path in top)


def test_largest_files(sample: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sc = scan(sample)
    names = [os.path.basename(p) for _, _, p in sc.top_files_under(str(sample))]
    assert names == ["blob", "top.bin", "a"]
    assert [p for _, _, p in sc.top_files_under(str(sample / "big"))] == [
        str(sample / "big" / "deep" / "blob")
    ]
    monkeypatch.setattr(scanner_module, "TOP_FILES_KEEP", 2)
    sc = scan(sample, chunk_entries=1)
    names = [os.path.basename(p) for _, _, p in sc.top_files_under(str(sample))]
    assert names == ["blob", "top.bin"]


def test_find(sample: Path) -> None:
    sc = scan(sample)
    assert sc.find(str(sample)) is sc.root
    deep = sc.find(str(sample / "big" / "deep"))
    assert deep is not None
    assert deep.path() == str(sample / "big" / "deep")
    assert sc.find(str(sample / "nope" / "deeper")) is None


def test_remove_folder_updates_totals(sample: Path) -> None:
    sc = scan(sample)
    big = sc.root.child("big")
    assert big is not None
    size = big.disk
    shutil.rmtree(sample / "big" / "deep")
    freed = sc.remove(big, "deep")
    assert 300_000 <= freed <= size
    disk, _, items = sc.root.totals()
    assert (disk, items) == (reference_totals(sample)[0], reference_totals(sample)[2])
    assert not any("blob" in path for _, _, path in sc.top)


def test_remove_file_updates_totals(sample: Path) -> None:
    sc = scan(sample)
    st = os.lstat(sample / "top.bin")
    os.remove(sample / "top.bin")
    assert sc.remove(sc.root, "top.bin", st.st_blocks * 512, st.st_size) == st.st_blocks * 512
    assert sc.root.totals()[2] == reference_totals(sample)[2]
    assert not any("top.bin" in path for _, _, path in sc.top)


def test_cancel(wide: Path) -> None:
    sc = Scanner(str(wide))
    sc.cancel()
    sc.start()
    assert sc.wait(10)
    assert not sc.root.children


def test_partial_totals_include_unfinished_folders() -> None:
    root = Node("/r", None)
    root.own_disk = 10
    child = Node("c", root)
    child.own_disk, child.own_files = 5, 2
    root.children.append(child)
    assert root.totals() == (15, 0, 3)


def test_totals_survive_very_deep_trees() -> None:
    root = node = Node("/r", None)
    for _ in range(5000):
        child = Node("d", node)
        node.children.append(child)
        node = child
    assert root.totals() == (0, 0, 5000)


def test_one_worker_needs_no_pool() -> None:
    assert make_pool(1) is None
