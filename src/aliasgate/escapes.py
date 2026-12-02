"""JSON string escapes inside a text (architecture §4.6): its decoded form, and the range of
the text each character of that form came from."""

import re
from bisect import bisect_right
from dataclasses import dataclass, field
from typing import Final

# A document nested deeper than this is decoded this many levels: `\u005c` decodes to a
# backslash, so without a cap a chain of `u005c` would cost the square of its length.
MAX_LEVELS: Final = 8

# One escape sequence, tried left to right as a JSON parser reads a string: a surrogate pair,
# then any \uXXXX, then a one-letter escape. Letters are matched case-sensitively on purpose:
# `\N` or `\U` are not JSON escapes.
_ESCAPE = re.compile(
    r"\\u([dD][89abAB][0-9a-fA-F]{2})\\u([dD][c-fC-F][0-9a-fA-F]{2})"
    r"|\\u([0-9a-fA-F]{4})"
    r'|\\(["\\/bfnrt])'
)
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


@dataclass(frozen=True, slots=True)
class _Level:
    """The escape sequences one level decoded, in the coordinates of the level before: each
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
    """A text with its JSON string escapes decoded, and the range of the text each character
    came from. Its repr shows no text."""

    text: str = field(repr=False)  # the decoded form; the text itself when nothing decoded
    _levels: tuple[_Level, ...] = field(default=(), repr=False)

    @property
    def changed(self) -> bool:
        """Whether any escape sequence was decoded."""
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
        """Whether a position of the text lies strictly inside an escape sequence that was
        decoded."""
        for level in self._levels:
            inside, position = level.forward(position)
            if inside:
                return True
        return False


def _character(match: re.Match[str]) -> str | None:
    """The character an escape sequence stands for; None for a lone surrogate, which stays as
    written."""
    high, low, code, letter = match.groups()
    if high is not None:
        return chr(0x10000 + ((int(high, 16) - 0xD800) << 10) + (int(low, 16) - 0xDC00))
    if code is not None:
        value = int(code, 16)
        return None if 0xD800 <= value <= 0xDFFF else chr(value)
    return _SIMPLE[letter]


def _decode_level(text: str) -> tuple[str, _Level] | None:
    """One level: every escape sequence replaced by its character, or None if none decodes."""
    pieces: list[str] = []
    decoded_at: list[int] = []
    starts: list[int] = []
    ends: list[int] = []
    position = 0
    length = 0  # of the decoded form so far
    for match in _ESCAPE.finditer(text):
        character = _character(match)
        if character is None:
            continue  # copied with the text that follows it
        pieces.append(text[position : match.start()])
        length += match.start() - position
        decoded_at.append(length)
        starts.append(match.start())
        ends.append(match.end())
        pieces.append(character)
        length += 1
        position = match.end()
    if not decoded_at:
        return None
    pieces.append(text[position:])
    return "".join(pieces), _Level(tuple(decoded_at), tuple(starts), tuple(ends))


def decode(text: str) -> Decoded:
    """The decoded form of a text: its JSON string escapes decoded level after level, at most
    MAX_LEVELS times, while a level decodes anything."""
    levels: list[_Level] = []
    current = text
    while len(levels) < MAX_LEVELS and "\\" in current:
        decoded = _decode_level(current)
        if decoded is None:
            break
        current, level = decoded
        levels.append(level)
    return Decoded(current, tuple(levels))
