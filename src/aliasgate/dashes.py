"""Hyphens and dashes that people and documents write where the hyphen-minus `-` stands."""

import re
from typing import Final

# Unicode's dash punctuation (category Pd) but the hyphen-minus itself, split by name: a hyphen
# (named HYPHEN, and the Hebrew maqaf U+05BE) joins the parts of a word or a number, a dash
# punctuates a sentence or a range. The minus sign U+2212 (category Sm) is written between digit
# groups too, so it counts as a dash.
HYPHENS: Final[str] = (
    "\u058a\u05be\u1400\u1806\u2010\u2011\u2e17\u2e1a\u2e40\u2e5d\u30a0\ufe63\uff0d\U00010ead"
)
DASHES: Final[str] = "\u2012\u2013\u2014\u2015\u2212\u2e3a\u2e3b\u301c\u3030\ufe31\ufe32\ufe58"

# A regular expression character class: the hyphen-minus and every hyphen and dash.
ANY_HYPHEN: Final[str] = f"[-{re.escape(HYPHENS + DASHES)}]"

_TO_HYPHEN_MINUS: Final = str.maketrans(dict.fromkeys(HYPHENS + DASHES, "-"))


def hyphen_minus(text: str) -> str:
    """The text with every hyphen and dash replaced by `-`, one character for one."""
    return text.translate(_TO_HYPHEN_MINUS)
