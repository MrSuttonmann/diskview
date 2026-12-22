from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from diskview import fmt


@pytest.fixture(autouse=True)
def _unicode_on() -> Iterator[None]:
    """Every test starts with Unicode output on, whatever the previous one did."""
    fmt.set_unicode(True)
    yield
    fmt.set_unicode(True)


@pytest.fixture
def sample(tmp_path: Path) -> Path:
    """A small tree: big/deep/blob (300 kB), small/a (20 kB), top.bin (50 kB), a link and an
    empty folder."""
    root = tmp_path / "root"
    (root / "big" / "deep").mkdir(parents=True)
    (root / "small").mkdir()
    (root / "empty").mkdir()
    (root / "big" / "deep" / "blob").write_bytes(os.urandom(300_000))
    (root / "small" / "a").write_bytes(os.urandom(20_000))
    (root / "top.bin").write_bytes(os.urandom(50_000))
    (root / "link").symlink_to("big")
    return root


@pytest.fixture
def wide(tmp_path: Path) -> Path:
    """A tree with enough folders to be split into many chunks (156 folders, 750 files)."""
    root = tmp_path / "wide"
    for a in range(5):
        for b in range(5):
            for c in range(5):
                folder = root / f"a{a}" / f"b{b}" / f"c{c}"
                folder.mkdir(parents=True)
                for f in range(6):
                    (folder / f"f{f}").write_bytes(b"x" * (f * 1500))
    return root


def reference_totals(root: Path) -> tuple[int, int, int]:
    """(disk, apparent, items) worked out the slow, obvious way, counting hard links once."""
    st = os.lstat(root)
    disk, app, items = st.st_blocks * 512, st.st_size, 0
    seen = set()
    for folder, dirs, files in os.walk(root):
        for name in dirs + files:
            st = os.lstat(os.path.join(folder, name))
            items += 1
            if st.st_nlink > 1 and name in files:
                if st.st_ino in seen:
                    continue
                seen.add(st.st_ino)
            disk += st.st_blocks * 512
            app += st.st_size
    return disk, app, items
