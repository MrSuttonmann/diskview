from __future__ import annotations

import pytest

from diskview import fmt


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        (0, "0 B"),
        (1023, "1023 B"),
        (1024, "1.0 KiB"),
        (1536, "1.5 KiB"),
        (150 * 1024, "150 KiB"),
        (5 * 1024**3, "5.0 GiB"),
        (3 * 1024**5, "3.0 PiB"),
        (5000 * 1024**5, "5000 PiB"),
    ],
)
def test_human(size: int, expected: str) -> None:
    assert fmt.human(size) == expected


def test_plural() -> None:
    assert fmt.plural(1, "item") == "1 item"
    assert fmt.plural(0, "item") == "0 items"
    assert fmt.plural(1234, "item") == "1,234 items"


def test_clean_replaces_unprintable_and_undecodable_characters() -> None:
    assert fmt.clean("ok é.txt") == "ok é.txt"
    assert fmt.clean("a\nb\x1b[31m") == "a?b?[31m"
    fmt.clean(b"bad\xff".decode("utf-8", "surrogateescape")).encode("utf-8")  # must not raise


@pytest.mark.parametrize("unicode", [True, False])
@pytest.mark.parametrize("frac", [-1, 0, 0.0001, 0.33, 0.5, 0.999, 1, 7])
@pytest.mark.parametrize("width", [1, 8, 30])
def test_bar_always_fills_its_width(unicode: bool, frac: float, width: int) -> None:
    fmt.set_unicode(unicode)
    filled, rest = fmt.bar_text(frac, width)
    assert len(filled) + rest == width
    assert bool(filled) == (frac > 0)  # anything above zero is visible


def test_bar_values() -> None:
    assert fmt.bar_text(1, 4) == ("████", 0)
    assert fmt.bar_text(0.5, 3) == ("█▌", 1)
    assert fmt.bar_text(0.5, 0) == ("", 0)


def test_shorten() -> None:
    assert fmt.shorten_left("/a/b/c", 10) == "/a/b/c"
    assert fmt.shorten_left("/usr/local/lib", 6) == "…l/lib"
    assert fmt.shorten_right("filename.txt", 6) == "filen…"
    assert fmt.shorten_left("abc", 0) == fmt.shorten_right("abc", 0) == ""
    assert fmt.shorten_right("abc", -3) == ""


def test_ascii_mode() -> None:
    fmt.set_unicode(False)
    assert fmt.glyph("…", "...") == "..."
    assert fmt.to_ascii("▌ a → b · é").isascii()
