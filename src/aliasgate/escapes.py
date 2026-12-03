"""Escape sequences and encodings inside a text (architecture §4.6): its decoded form, and
the range of the text each character of that form came from. JSON string escapes, percent
escapes and HTML character references are decoded together, level after level."""

import re
from bisect import bisect_right
from dataclasses import dataclass, field
from html.entities import html5
from typing import Final

# A document nested deeper than this is decoded this many levels: `\u005c` decodes to a
# backslash (and `%25` to a percent sign, `&amp;` to an ampersand), so without a cap a chain of
# them would cost the square of its length.
MAX_LEVELS: Final = 8

# One sequence, tried left to right as a JSON parser reads a string: a surrogate pair, then any
# \uXXXX, then a one-letter escape. Letters are matched case-sensitively on purpose: `\N` or
# `\U` are not JSON escapes.
_JSON_SEQUENCE: Final = (
    r"\\u(?P<high>[dD][89abAB][0-9a-fA-F]{2})\\u(?P<low>[dD][c-fC-F][0-9a-fA-F]{2})"
    r"|\\u(?P<code>[0-9a-fA-F]{4})"
    r'|\\(?P<letter>["\\/bfnrt])'
)
# Then a run of percent escapes, decoded byte by byte; a numeric character reference, whose `;`
# HTML lets a writer leave out; a named one, only with its `;`, so that a query string such as
# `?a=1&copy=2` stays as written.
_ENCODED_SEQUENCE: Final = (
    r"|(?P<percent>(?:%[0-9A-Fa-f]{2})+)"
    r"|&#(?P<decimal>[0-9]{1,7});?"
    r"|&#[xX](?P<hexadecimal>[0-9A-Fa-f]{1,6});?"
    r"|&(?P<name>[A-Za-z][A-Za-z0-9]{1,31});"
)
# In a percent-encoded level, a form's space: a + between two letters or digits.
_PLUS_SEQUENCE: Final = r"|(?<=[^\W_])(?P<plus>\+)(?=[^\W_]|%[0-9A-Fa-f]{2})"

_JSON_ONLY: Final = re.compile(_JSON_SEQUENCE)
_ENCODED: Final = re.compile(_JSON_SEQUENCE + _ENCODED_SEQUENCE)
_ENCODED_WITH_PLUS: Final = re.compile(_JSON_SEQUENCE + _ENCODED_SEQUENCE + _PLUS_SEQUENCE)
_PERCENT_ESCAPE: Final = re.compile(r"%[0-9A-Fa-f]{2}")

_SIMPLE: Final = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}
# Lead bytes of UTF-8 sequences, by the number of bytes of the sequence.
_UTF8_LENGTH: Final = {**dict.fromkeys(range(0xC2, 0xE0), 2), **dict.fromkeys(range(0xE0, 0xF0), 3)}
_UTF8_LENGTH.update(dict.fromkeys(range(0xF0, 0xF5), 4))


@dataclass(frozen=True, slots=True)
class _Level:
    """The sequences one level decoded, in the coordinates of the level before: each
    one's index in the decoded form and its [start, end) range. Every other character was
    copied."""

    decoded_at: tuple[int, ...]
    starts: tuple[int, ...]
    ends: tuple[int, ...]

    def range_of(self, index: int) -> tuple[int, int]:
        """The range of the level before that the character at `index` came from."""
        k = bisect_right(self.decoded_at, index) - 1
        if k < 0:
            return index, index + 1
        if self.decoded_at[k] == index:
            return self.starts[k], self.ends[k]
        position = self.ends[k] + index - self.decoded_at[k] - 1
        return position, position + 1

    def forward(self, position: int) -> tuple[bool, int]:
        """Whether a position of the level before lies strictly inside a decoded sequence, and
        otherwise the position it becomes in this level."""
        k = bisect_right(self.starts, position) - 1
        if k < 0:
            return False, position
        if position == self.starts[k]:
            return False, self.decoded_at[k]
        if position < self.ends[k]:
            return True, position
        return False, self.decoded_at[k] + 1 + position - self.ends[k]


@dataclass(frozen=True, slots=True)
class Decoded:
    """A text with its escape sequences and encodings decoded, and the range of the text each
    character came from. Its repr shows no text."""

    text: str = field(repr=False)  # the decoded form; the text itself when nothing decoded
    _levels: tuple[_Level, ...] = field(default=(), repr=False)

    @property
    def changed(self) -> bool:
        """Whether any sequence was decoded."""
        return bool(self._levels)

    def original(self, start: int, end: int) -> tuple[int, int]:
        """The range of the text that the decoded form's [start, end) came from; an empty range
        maps to itself."""
        if start == end:
            return start, end
        for level in reversed(self._levels):
            start, end = level.range_of(start)[0], level.range_of(end - 1)[1]
        return start, end

    def inside_escape(self, position: int) -> bool:
        """Whether a position of the text lies strictly inside a sequence that was decoded."""
        for level in self._levels:
            inside, position = level.forward(position)
            if inside:
                return True
        return False


# One decoded character: its range in the level and the character.
_Item = tuple[int, int, str]


def _windows_1252(byte: int) -> str | None:
    """The character a byte stands for in Windows-1252; None where the code page has none."""
    try:
        return bytes([byte]).decode("cp1252")
    except UnicodeDecodeError:
        return None


def _percent_run(run: str, offset: int) -> list[_Item]:
    """The characters of a run of percent escapes starting at `offset`: each valid UTF-8
    sequence of its bytes as one character, any other byte as Windows-1252, or left as written
    where Windows-1252 has no character for it."""
    data = bytes(int(run[i + 1 : i + 3], 16) for i in range(0, len(run), 3))
    items: list[_Item] = []
    index = 0
    while index < len(data):
        size = 1 if data[index] < 0x80 else _UTF8_LENGTH.get(data[index], 0)
        try:
            character: str | None = data[index : index + size].decode("utf-8") if size else None
        except UnicodeDecodeError:
            character = None
        if character is None:
            size = 1
            character = _windows_1252(data[index])
        if character is not None:
            items.append((offset + 3 * index, offset + 3 * (index + size), character))
        index += size
    return items


def _code_point(value: int) -> str | None:
    """The character a numeric character reference stands for, as HTML reads it: Windows-1252
    from 0x80 to 0x9F where the code page has a character; None for 0, a surrogate or a value
    beyond Unicode."""
    if value == 0 or value > 0x10FFFF or 0xD800 <= value <= 0xDFFF:
        return None
    if 0x80 <= value <= 0x9F:
        return _windows_1252(value) or chr(value)
    return chr(value)


def _characters(match: re.Match[str]) -> list[_Item]:
    """The characters one match decodes to, each with its range; none when it stays as written
    (a lone surrogate, an unknown name or one of two characters, a reference to no character)."""
    start, end = match.span()
    kind = match.lastgroup
    if kind == "low":
        high, low = int(match["high"], 16), int(match["low"], 16)
        return [(start, end, chr(0x10000 + ((high - 0xD800) << 10) + (low - 0xDC00)))]
    if kind == "code":
        value = int(match["code"], 16)
        return [] if 0xD800 <= value <= 0xDFFF else [(start, end, chr(value))]
    if kind == "letter":
        return [(start, end, _SIMPLE[match["letter"]])]
    if kind == "percent":
        return _percent_run(match["percent"], start)
    if kind == "plus":
        return [(start, end, " ")]
    if kind == "name":
        named = html5.get(match["name"] + ";")
        return [(start, end, named)] if named is not None and len(named) == 1 else []
    digits = match["decimal"] if kind == "decimal" else match["hexadecimal"]
    character = _code_point(int(digits, 10 if kind == "decimal" else 16))
    return [] if character is None else [(start, end, character)]


def _pattern(text: str, json_only: bool) -> re.Pattern[str]:
    """The sequences one level of `text` decodes."""
    if json_only:
        return _JSON_ONLY
    return _ENCODED_WITH_PLUS if _PERCENT_ESCAPE.search(text) else _ENCODED


def _may_decode(text: str, json_only: bool) -> bool:
    """Whether a text holds a character that starts a sequence."""
    return "\\" in text or (not json_only and ("%" in text or "&" in text))


def _decode_level(text: str, json_only: bool) -> tuple[str, _Level] | None:
    """One level: every sequence replaced by its character, or None if none decodes."""
    pieces: list[str] = []
    decoded_at: list[int] = []
    starts: list[int] = []
    ends: list[int] = []
    position = 0
    length = 0  # of the decoded form so far
    for match in _pattern(text, json_only).finditer(text):
        # A sequence that stays as written is copied with the text that follows it.
        for start, end, character in _characters(match):
            pieces.append(text[position:start])
            length += start - position
            decoded_at.append(length)
            starts.append(start)
            ends.append(end)
            pieces.append(character)
            length += 1
            position = end
    if not decoded_at:
        return None
    pieces.append(text[position:])
    return "".join(pieces), _Level(tuple(decoded_at), tuple(starts), tuple(ends))


def decode(text: str, *, json_only: bool = False) -> Decoded:
    """The decoded form of a text: its JSON string escapes and, unless `json_only`, its percent
    escapes and HTML character references decoded level after level, at most MAX_LEVELS times,
    while a level decodes anything."""
    levels: list[_Level] = []
    current = text
    while len(levels) < MAX_LEVELS and _may_decode(current, json_only):
        decoded = _decode_level(current, json_only)
        if decoded is None:
            break
        current, level = decoded
        levels.append(level)
    return Decoded(current, tuple(levels))
