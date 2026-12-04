"""Characters that a text holds but nobody sees: Unicode's default ignorable code points."""

import re
from typing import Final

# Default_Ignorable_Code_Point (Unicode 15.0 and 15.1, DerivedCoreProperties.txt), as inclusive
# ranges: the soft hyphen, the zero-width space and joiners, the direction marks, embeddings and
# isolates, the word joiner and the invisible operators, the byte order mark, the variation
# selectors, the Hangul fillers, the tag characters and the code points reserved as ignorable.
RANGES: Final[tuple[tuple[int, int], ...]] = (
    (0x00AD, 0x00AD),
    (0x034F, 0x034F),
    (0x061C, 0x061C),
    (0x115F, 0x1160),
    (0x17B4, 0x17B5),
    (0x180B, 0x180F),
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x206F),
    (0x3164, 0x3164),
    (0xFE00, 0xFE0F),
    (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0),
    (0xFFF0, 0xFFF8),
    (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A),
    (0xE0000, 0xE0FFF),
)

# A regular expression character class of every invisible character.
ANY_INVISIBLE: Final[str] = (
    "["
    + "".join(
        re.escape(chr(first))
        if first == last
        else f"{re.escape(chr(first))}-{re.escape(chr(last))}"
        for first, last in RANGES
    )
    + "]"
)

_INVISIBLE: Final = re.compile(ANY_INVISIBLE)
_REMOVED: Final = str.maketrans(
    dict.fromkeys((chr(code) for first, last in RANGES for code in range(first, last + 1)), None)
)


def holds_invisible(text: str) -> bool:
    """Whether the text holds an invisible character."""
    return _INVISIBLE.search(text) is not None


def visible(text: str) -> str:
    """The text without its invisible characters."""
    return text.translate(_REMOVED)
