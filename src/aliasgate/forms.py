"""Characters that write an ASCII digit, letter or punctuation mark in another form: the decimal
digits of other scripts, the full-width forms, the mathematical letters and digits, the
letterlike letters and the Latin ligatures (slice 33)."""

import re
import unicodedata
from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

# The zero of each run of ten decimal digits other than ASCII (Unicode 15.0 and 15.1): Arabic-
# Indic, extended Arabic-Indic, NKo, Devanagari, Bengali, Gurmukhi, Gujarati, Oriya, Tamil,
# Telugu, Kannada, Malayalam, Sinhala, Thai, Lao, Tibetan, Myanmar, Khmer, Mongolian, ...,
# full-width, the five mathematical styles and the segmented digits.
DIGIT_ZEROS: Final[tuple[int, ...]] = (
    0x0660, 0x06F0, 0x07C0, 0x0966, 0x09E6, 0x0A66, 0x0AE6, 0x0B66, 0x0BE6, 0x0C66, 0x0CE6,
    0x0D66, 0x0DE6, 0x0E50, 0x0ED0, 0x0F20, 0x1040, 0x1090, 0x17E0, 0x1810, 0x1946, 0x19D0,
    0x1A80, 0x1A90, 0x1B50, 0x1BB0, 0x1C40, 0x1C50, 0xA620, 0xA8D0, 0xA900, 0xA9D0, 0xA9F0,
    0xAA50, 0xABF0, 0xFF10, 0x104A0, 0x10D30, 0x11066, 0x110F0, 0x11136, 0x111D0, 0x112F0,
    0x11450, 0x114D0, 0x11650, 0x116C0, 0x11730, 0x118E0, 0x11950, 0x11C50, 0x11D50, 0x11DA0,
    0x11F50, 0x16A60, 0x16AC0, 0x16B50, 0x1D7CE, 0x1D7D8, 0x1D7E2, 0x1D7EC, 0x1D7F6, 0x1E140,
    0x1E2F0, 0x1E4F0, 0x1E950, 0x1FBF0,
)  # fmt: skip

# The blocks whose characters are read as their compatibility (NFKC) form where that form is
# printable ASCII; in the letterlike symbols, only where it is one letter.
BLOCKS: Final[tuple[tuple[int, int], ...]] = (
    (0x2100, 0x214F),  # letterlike symbols: the letters the mathematical styles lack, Kelvin
    (0xFB00, 0xFB06),  # Latin ligatures
    (0xFF01, 0xFF5E),  # full-width forms
    (0x1D400, 0x1D7FF),  # mathematical alphanumeric symbols
)
_LETTERLIKE: Final = BLOCKS[0]


def _table() -> dict[str, str]:
    """Each character of the table and its ASCII form."""
    table = {chr(zero + digit): str(digit) for zero in DIGIT_ZEROS for digit in range(10)}
    for first, last in BLOCKS:
        for code in range(first, last + 1):
            character = chr(code)
            form = unicodedata.normalize("NFKC", character)
            if form == character or not form.isascii() or not form.isprintable():
                continue
            if (first, last) == _LETTERLIKE and not (len(form) == 1 and form.isalpha()):
                continue
            table[character] = form
    return table


FOLDS: Final[Mapping[str, str]] = MappingProxyType(_table())


def _character_class(characters: list[str]) -> str:
    """A regular expression character class of the characters, consecutive ones as ranges."""
    codes = sorted(map(ord, characters))
    parts: list[str] = []
    start = previous = codes[0]
    for code in [*codes[1:], -1]:
        if code == previous + 1:
            previous = code
            continue
        if start == previous:
            parts.append(re.escape(chr(start)))
        else:
            parts.append(f"{re.escape(chr(start))}-{re.escape(chr(previous))}")
        start = previous = code
    return "[" + "".join(parts) + "]"


# A regular expression character class of every character of the table.
ANY_FOLDED: Final[str] = _character_class(list(FOLDS))

_FOLDED: Final = re.compile(ANY_FOLDED)
_TRANSLATION: Final = str.maketrans(dict(FOLDS))


def holds_folded(text: str) -> bool:
    """Whether the text holds a character written in another form."""
    return _FOLDED.search(text) is not None


def folded(text: str) -> str:
    """The text with every character written in another form read as its ASCII form."""
    return text.translate(_TRANSLATION)
