"""Text formatting helpers: sizes, bars, truncation and Unicode/ASCII glyphs."""

from __future__ import annotations

import locale

UNICODE = True
"""Whether the terminal can display Unicode. Set once at start-up with :func:`set_unicode`."""

SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
EIGHTHS = " ▏▎▍▌▋▊▉"
ASCII_MAP = str.maketrans(
    {
        "·": ".",
        "↓": "v",
        "↑": "^",
        "→": "->",
        "←": "<-",
        "⌫": "BS",
        "…": "~",
        "◆": "*",
        "✓": "ok",
        "⇢": "->",
        "█": "#",
        "▌": ">",
        "─": "-",
        "│": "|",
        "┌": "+",
        "┐": "+",
        "└": "+",
        "┘": "+",
    }
)

_UNITS = ("KiB", "MiB", "GiB", "TiB", "PiB")


def set_unicode(enabled: bool) -> None:
    """Choose between Unicode glyphs and a plain-ASCII fallback."""
    global UNICODE
    UNICODE = enabled


def detect_unicode() -> bool:
    """True if the current locale's character set is UTF-8.

    Uses the C library's view of the locale rather than Python's preferred
    encoding, because Python's UTF-8 mode can claim UTF-8 in a plain C locale
    where ncurses would still draw ASCII only.
    """
    try:
        codeset = locale.nl_langinfo(locale.CODESET)
    except (AttributeError, ValueError):
        return False
    return "utf8" in codeset.lower().replace("-", "")


def glyph(unicode: str, ascii: str) -> str:
    """Pick the Unicode or ASCII spelling of a symbol."""
    return unicode if UNICODE else ascii


def to_ascii(text: str) -> str:
    """Replace the symbols this app uses with ASCII look-alikes."""
    return text.translate(ASCII_MAP).encode("ascii", "replace").decode("ascii")


def human(n: float) -> str:
    """Format a byte count with binary units: ``1536`` -> ``"1.5 KiB"``."""
    if abs(n) < 1024:
        return f"{int(n)} B"
    value = float(n)
    for unit in _UNITS:
        value /= 1024
        if abs(value) < 1024 or unit == _UNITS[-1]:
            return f"{value:.1f} {unit}" if abs(value) < 100 else f"{value:.0f} {unit}"
    raise AssertionError("unreachable")  # pragma: no cover


def plural(n: int, word: str) -> str:
    """``plural(1, "item")`` -> ``"1 item"``; ``plural(2000, "item")`` -> ``"2,000 items"``."""
    return f"{n:,} {word}" + ("" if n == 1 else "s")


def clean(name: str) -> str:
    """Make a file name safe to draw: undecodable bytes and control characters become '?'."""
    name = name.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    return "".join(c if c.isprintable() else "?" for c in name)


def bar_text(frac: float, width: int) -> tuple[str, int]:
    """Return ``(filled, remaining)`` for a horizontal bar ``width`` cells wide.

    With Unicode the bar has eighth-of-a-cell resolution. Any non-zero fraction
    gets at least a sliver so small items are still visible.
    """
    if width <= 0:
        return "", 0
    frac = max(0.0, min(1.0, frac))
    if UNICODE:
        units = round(frac * width * 8)
        full, rem = divmod(units, 8)
        filled = "█" * full + (EIGHTHS[rem] if rem else "")
        if frac > 0 and not filled:
            filled = EIGHTHS[1]
    else:
        filled = "#" * round(frac * width)
        if frac > 0 and not filled:
            filled = "#"
    filled = filled[:width]
    return filled, width - len(filled)


def shorten_left(text: str, width: int) -> str:
    """Trim the start of ``text`` to fit ``width`` (good for paths)."""
    if len(text) <= width:
        return text
    if width <= 1:
        return text[-width:] if width > 0 else ""
    return glyph("…", "~") + text[-(width - 1) :]


def shorten_right(text: str, width: int) -> str:
    """Trim the end of ``text`` to fit ``width`` (good for names)."""
    if len(text) <= width:
        return text
    if width <= 1:
        return text[:width] if width > 0 else ""
    return text[: width - 1] + glyph("…", "~")
