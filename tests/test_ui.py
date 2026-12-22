"""End-to-end tests: run the real program in a pseudo-terminal and read its screen."""

from __future__ import annotations

import fcntl
import os
import pty
import select
import struct
import subprocess
import sys
import termios
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

pyte = pytest.importorskip("pyte")

COLS, ROWS = 110, 30
DOWN, ENTER, BACKSPACE = "j", "\r", "\x7f"


SAMPLE_ROWS = ("big/", "top.bin", "small/", "empty/", "link → big")


class Terminal:
    """A diskview process attached to an emulated terminal."""

    def __init__(self, *args: str, env: dict[str, str] | None = None) -> None:
        self.screen = pyte.Screen(COLS, ROWS)
        self.stream = pyte.ByteStream(self.screen)
        self.fd, child = pty.openpty()
        # Set the size before curses starts, so there is no resize race.
        fcntl.ioctl(child, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
        full_env = {**os.environ, "TERM": "xterm-256color", "LC_ALL": "C.UTF-8", **(env or {})}
        for name in ("LINES", "COLUMNS"):
            full_env.pop(name, None)
        self.process = subprocess.Popen(
            [sys.executable, "-m", "diskview", *args],
            stdin=child,
            stdout=child,
            stderr=child,
            env=full_env,
            start_new_session=True,
        )
        os.close(child)

    def _read(self, timeout: float) -> bool:
        ready, _, _ = select.select([self.fd], [], [], timeout)
        if not ready:
            return True
        try:
            data = os.read(self.fd, 65536)
        except OSError:  # the program has exited
            return False
        self.stream.feed(data)
        return bool(data)

    @property
    def text(self) -> str:
        return "\n".join(self.screen.display)

    def row(self, name: str) -> str:
        return next((line for line in self.screen.display if name in line), "")

    def send(self, keys: str) -> None:
        os.write(self.fd, keys.encode())

    def expect(self, what: str | Callable[[], bool], timeout: float = 15) -> None:
        """Wait until some text (or a condition) shows up on screen."""
        check = (lambda: what in self.text) if isinstance(what, str) else what
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if check():
                return
            if not self._read(0.05):
                break
        assert check(), f"never saw {what!r}. Screen:\n{self.text}"

    def quit(self) -> int:
        """Press q, wait for the program to exit, and return its exit status."""
        self.send("q")
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and self._read(0.1):
            pass
        return self.process.wait(5)

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        os.close(self.fd)


def wait_for_sample(term: Terminal) -> None:
    """Rows arrive in stages (scan results, then files), so wait for the whole list."""
    term.expect("files scanned")
    term.expect(lambda: all(row in term.text for row in SAMPLE_ROWS))


Launch = Callable[..., Terminal]


@pytest.fixture
def launch() -> Iterator[Launch]:
    terminals = []

    def start(*args: str, env: dict[str, str] | None = None) -> Terminal:
        terminals.append(Terminal(*args, env=env))
        return terminals[-1]

    yield start
    for terminal in terminals:
        terminal.close()


@pytest.mark.parametrize("jobs", ["1", "2"])
def test_browse_and_quit(sample: Path, launch: Launch, jobs: str) -> None:
    term = launch("-j", jobs, str(sample))
    wait_for_sample(term)
    order = [term.text.index(name) for name in ("big/", "top.bin", "small/")]
    assert order == sorted(order), "not sorted by size"

    term.send(ENTER)
    term.expect("deep/")
    term.send(ENTER)
    term.expect("blob")
    term.send(BACKSPACE + BACKSPACE)
    wait_for_sample(term)
    assert term.quit() == 0


def test_largest_files_view(sample: Path, launch: Launch) -> None:
    term = launch("-j1", str(sample))
    term.expect("files scanned")
    term.send("t")
    term.expect("Largest files in")
    term.expect("big/deep/blob")
    term.send(ENTER)  # jump to the file's folder, with the file selected
    term.expect(lambda: "▌" in term.row("blob") and "Largest" not in term.text)
    assert term.quit() == 0


def test_delete_asks_first(sample: Path, launch: Launch) -> None:
    term = launch("-j1", str(sample))
    wait_for_sample(term)
    term.send("d")
    term.expect("Permanently delete this folder?")
    term.send("n")
    term.expect("nothing deleted")
    assert (sample / "big").exists()

    term.send("d")
    term.expect("Permanently delete this folder?")
    term.send("y")
    term.expect("Deleted big")
    assert not (sample / "big").exists()
    assert (sample / "top.bin").exists()
    assert term.quit() == 0


def test_deleting_one_hard_link_frees_nothing(tmp_path: Path, launch: Launch) -> None:
    (tmp_path / "one").write_bytes(b"x" * 100_000)
    os.link(tmp_path / "one", tmp_path / "two")
    term = launch("-j1", str(tmp_path))
    term.expect("files scanned")
    term.expect(lambda: "one" in term.text and "two" in term.text)
    term.send("dy")
    term.expect("freed 0 B")
    assert len(list(tmp_path.iterdir())) == 1
    assert term.quit() == 0


def test_filesystem_overview_and_help(launch: Launch) -> None:
    term = launch("--all")
    term.expect("Filesystems")
    term.expect("MOUNTED ON")
    term.send("?")
    term.expect("move the cursor")
    term.send(" ")
    term.expect(lambda: "move the cursor" not in term.text)
    assert term.quit() == 0


def test_plain_ascii_terminal(sample: Path, launch: Launch) -> None:
    # vt100 has no "repeat character" sequence, which pyte doesn't understand.
    term = launch("-j1", str(sample), env={"LC_ALL": "C", "TERM": "vt100"})
    term.expect("files scanned")
    term.expect("top.bin")
    assert "###" in term.text
    assert term.text.isascii()
    assert term.quit() == 0
