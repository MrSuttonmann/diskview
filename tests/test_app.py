"""Tests for UI behaviour that is awkward to trigger through a real terminal."""

from __future__ import annotations

import curses
from pathlib import Path
from typing import Any

import pytest

from diskview import ui
from diskview.listing import Entry
from diskview.ui import App, Options


class FakeWindow:
    """Just enough of a curses window for App to be created without a terminal."""

    def getmaxyx(self) -> tuple[int, int]:
        return 30, 110


@pytest.fixture
def app(sample: Path, monkeypatch: pytest.MonkeyPatch) -> App:
    monkeypatch.setattr(curses, "has_colors", lambda: False)
    window: Any = FakeWindow()
    app = App(window, Options(jobs=1))
    monkeypatch.setattr(app, "load_dir", lambda node: None)  # tests load folders explicitly
    app.open_scan(str(sample))
    assert app.scanner.wait(10)
    load(app)
    return app


def load(app: App) -> None:
    app.files_cache = (app.cwd, *ui.list_dir_files(app.cwd.path()))
    app.build_entries()


def select(app: App, name: str) -> None:
    app.sel = [e.name for e in app.entries].index(name)


def test_files_appear_when_the_background_load_finishes(app: App) -> None:
    """The list must refresh even if the scan has already finished ("Loading…" got stuck)."""
    app.enter(app.scanner.root)
    assert app.loading
    load(app)
    assert not app.loading
    assert "top.bin" in [e.name for e in app.entries]


def test_cursor_stays_at_the_top_until_moved(app: App) -> None:
    """Rows arrive in stages; the cursor must not stick to whichever came first."""
    app.enter(app.scanner.root)
    app.entries, app.entries_key = [Entry("top.bin", "file")], None
    load(app)
    assert app.sel == 0
    assert app.entries[0].name == "big"


def test_cursor_follows_its_item_once_moved(app: App) -> None:
    while app.entries[app.sel].name != "small":
        app.handle(ord("j"))
    assert app.sel > 0
    small = app.scanner.root.child("small")
    assert small is not None
    small.disk = 10**9
    app.build_entries(force=True)
    assert app.sel == 0
    assert app.entries[app.sel].name == "small"


def test_folder_containing_a_mount_is_not_deleted(
    app: App, sample: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ui, "mounts_below", lambda path: [path + "/deep"])
    select(app, "big")
    app.do_delete(app.entries[app.sel])
    assert (sample / "big" / "deep" / "blob").exists()
    assert "is mounted there" in app.status


def test_folder_is_not_deleted_if_mounts_are_unknown(
    app: App, sample: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreadable(path: str) -> list[str]:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(ui, "mounts_below", unreadable)
    select(app, "big")
    app.do_delete(app.entries[app.sel])
    assert (sample / "big" / "deep" / "blob").exists()


def test_deleting_a_symlink_leaves_its_target(app: App, sample: Path) -> None:
    select(app, "link")
    app.do_delete(app.entries[app.sel])
    assert not (sample / "link").is_symlink()
    assert (sample / "big" / "deep" / "blob").exists()


def test_cannot_delete_while_scanning(app: App) -> None:
    app.scanner.finished = False
    select(app, "big")
    app.ask_delete()
    assert app.confirm is None
