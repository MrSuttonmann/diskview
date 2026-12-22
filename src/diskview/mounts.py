"""Discover mounted filesystems and how full they are."""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

PROC_MOUNTS = "/proc/self/mounts"

PSEUDO_FS = frozenset(
    {
        "proc",
        "sysfs",
        "devtmpfs",
        "devpts",
        "tmpfs",
        "securityfs",
        "cgroup",
        "cgroup2",
        "pstore",
        "bpf",
        "debugfs",
        "tracefs",
        "configfs",
        "fusectl",
        "hugetlbfs",
        "mqueue",
        "autofs",
        "binfmt_misc",
        "rpc_pipefs",
        "nsfs",
        "efivarfs",
        "ramfs",
        "squashfs",
        "overlay",
        "selinuxfs",
        "none",
        "fuse.gvfsd-fuse",
        "fuse.portal",
        "fuse.snapfuse",
        "fuse.lxcfs",
        "fuse.xdg-document-portal",
    }
)
"""Virtual or noisy filesystem types hidden from the overview unless ``--all`` is given."""


class DiskUsage(Protocol):
    """What :func:`shutil.disk_usage` returns."""

    @property
    def total(self) -> int: ...
    @property
    def used(self) -> int: ...
    @property
    def free(self) -> int: ...


@dataclass(frozen=True)
class Mount:
    """A mounted filesystem and its usage in bytes."""

    device: str
    path: str
    fstype: str
    total: int
    used: int
    free: int

    @property
    def frac(self) -> float:
        """Fraction in use, worked out the way ``df`` does (reserved blocks ignored)."""
        denom = self.used + self.free
        return self.used / denom if denom else 0.0


def unescape(field: str) -> str:
    """Undo the octal escapes the kernel uses in /proc/mounts (e.g. ``\\040`` for a space)."""
    return (
        field.replace("\\040", " ")
        .replace("\\011", "\t")
        .replace("\\012", "\n")
        .replace("\\134", "\\")
    )


def parse_mounts(text: str) -> list[tuple[str, str, str]]:
    """Parse /proc/mounts content into ``(device, mount point, fstype)`` tuples."""
    result = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 3:
            result.append((unescape(parts[0]), unescape(parts[1]), parts[2]))
    return result


def mounts_below(path: str, *, mounts_file: str = PROC_MOUNTS) -> list[str]:
    """Mount points at or below ``path``, including bind mounts and virtual filesystems.

    Raises OSError if the mount table can't be read, so callers that need to be
    sure (such as deleting a folder) don't mistake "unknown" for "none".
    """
    path = os.path.realpath(path)
    prefix = path if path.endswith(os.sep) else path + os.sep
    with open(mounts_file, encoding="utf-8", errors="surrogateescape") as f:
        points = [mount for _, mount, _ in parse_mounts(f.read())]
    return sorted({m for m in points if m == path or m.startswith(prefix)})


def list_mounts(
    show_all: bool = False,
    *,
    mounts_file: str = PROC_MOUNTS,
    disk_usage: Callable[[str], DiskUsage] = shutil.disk_usage,
    stat: Callable[[str], os.stat_result] = os.stat,
) -> list[Mount]:
    """List mounted filesystems, sorted by mount point.

    Virtual filesystems and empty ones are skipped unless ``show_all`` is set.
    Bind mounts of the same filesystem are collapsed to the shortest mount point.
    The keyword arguments exist so tests can supply fake data.
    """
    try:
        with open(mounts_file, encoding="utf-8", errors="surrogateescape") as f:
            entries = parse_mounts(f.read())
    except OSError:
        entries = []

    by_dev: dict[int, Mount] = {}
    for device, path, fstype in entries:
        if not show_all and fstype in PSEUDO_FS:
            continue
        try:
            usage = disk_usage(path)
            st_dev = stat(path).st_dev
        except OSError:
            continue
        if usage.total == 0 and not show_all:
            continue
        mount = Mount(device, path, fstype, usage.total, usage.used, usage.free)
        previous = by_dev.get(st_dev)
        if previous is None or len(path) < len(previous.path):
            by_dev[st_dev] = mount
    return sorted(by_dev.values(), key=lambda m: m.path)
