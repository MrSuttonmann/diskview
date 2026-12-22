from __future__ import annotations

import re
from pathlib import Path

import pytest

import diskview
from diskview.cli import build_parser, main

REPO = Path(__file__).resolve().parent.parent


def test_defaults() -> None:
    args = build_parser().parse_args([])
    assert args.path is None
    assert args.jobs >= 2
    assert not (args.cross_fs or args.all or args.apparent or args.no_mouse)


@pytest.mark.parametrize("jobs", ["0", "-2", "many"])
def test_bad_jobs(jobs: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main([f"--jobs={jobs}"])
    assert exc.value.code == 2
    assert "whole number" in capsys.readouterr().err


def test_path_must_be_a_folder(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["/does/not/exist"])
    assert exc.value.code == 2
    assert "not a directory" in capsys.readouterr().err


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"diskview {diskview.__version__}"


def test_versions_agree() -> None:
    """The Debian changelog and the Python package must be bumped together."""
    changelog = REPO / "debian" / "changelog"
    if not changelog.exists():
        pytest.skip("not running from a source checkout")
    match = re.match(r"diskview \(([^)]+)\)", changelog.read_text(encoding="utf-8"))
    assert match is not None
    assert match.group(1) == diskview.__version__


def test_man_page_covers_every_option() -> None:
    page = REPO / "debian" / "diskview.1"
    if not page.exists():
        pytest.skip("not running from a source checkout")
    text = page.read_text(encoding="utf-8").replace("\\-", "-")
    for action in build_parser()._actions:
        for option in action.option_strings:
            assert option in text, f"{option} is missing from the man page"
