from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from diskview.mounts import Mount, list_mounts, mounts_below, parse_mounts

TABLE = r"""/dev/sda1 / ext4 rw 0 0
proc /proc proc rw 0 0
/dev/sda1 /srv/very/long/bind ext4 rw 0 0
/dev/sdb1 /media/My\040Disk ext4 rw 0 0
/dev/sdc1 /empty ext4 rw 0 0
/dev/sdd1 /broken ext4 rw 0 0
short line
"""
DEVICES = {"/": 1, "/srv/very/long/bind": 1, "/media/My Disk": 2, "/empty": 3, "/proc": 4}


def fake_usage(path: str) -> Any:
    if path == "/broken":
        raise PermissionError(path)
    if path in ("/empty", "/proc"):
        return SimpleNamespace(total=0, used=0, free=0)
    return SimpleNamespace(total=100, used=30, free=60)


def fake_stat(path: str) -> Any:
    return SimpleNamespace(st_dev=DEVICES[path])


@pytest.fixture
def table(tmp_path: Path) -> str:
    path = tmp_path / "mounts"
    path.write_text(TABLE)
    return str(path)


def test_parse_mounts_unescapes_spaces_and_skips_junk() -> None:
    parsed = parse_mounts(TABLE + "short\n")
    assert ("/dev/sdb1", "/media/My Disk", "ext4") in parsed
    assert all(len(row) == 3 for row in parsed)


def test_list_mounts_hides_noise_and_collapses_bind_mounts(table: str) -> None:
    mounts = list_mounts(mounts_file=table, disk_usage=fake_usage, stat=fake_stat)
    assert [m.path for m in mounts] == ["/", "/media/My Disk"]


def test_list_mounts_show_all(table: str) -> None:
    mounts = list_mounts(True, mounts_file=table, disk_usage=fake_usage, stat=fake_stat)
    assert [m.path for m in mounts] == ["/", "/empty", "/media/My Disk", "/proc"]


def test_list_mounts_without_mount_table() -> None:
    assert list_mounts(mounts_file="/does/not/exist") == []


def test_usage_fraction_matches_df() -> None:
    assert Mount("d", "/", "ext4", total=100, used=30, free=60).frac == pytest.approx(1 / 3)
    assert Mount("d", "/", "ext4", total=0, used=0, free=0).frac == 0


def test_mounts_below(tmp_path: Path) -> None:
    base = os.path.realpath(tmp_path)
    table = tmp_path / "mounts"
    table.write_text(f"d {base}/data/disk ext4 rw\nd {base}/data2 ext4 rw\nd / ext4 rw\n")
    assert mounts_below(f"{base}/data", mounts_file=str(table)) == [f"{base}/data/disk"]
    assert mounts_below(f"{base}/other", mounts_file=str(table)) == []


def test_mounts_below_refuses_to_guess() -> None:
    with pytest.raises(OSError):
        mounts_below("/tmp", mounts_file="/does/not/exist")
