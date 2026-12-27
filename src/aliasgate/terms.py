"""Whole-term search patterns, shared by propagation, the dictionary and the leak audit."""

import re
from typing import Final

from aliasgate.dashes import ANY_HYPHEN, DASHES, HYPHENS
from aliasgate.forms import folded
from aliasgate.invisible import visible

# A word has no letter or digit right before or after it, nor beyond a run of one to three `_`
# that touches it: such a run joins the words of an identifier (`customer_name`), while a run with
# nothing beyond it is Markdown's emphasis (`_name_`), and a longer one is a line to fill in
# (slice 49).
WORD_START: Final[str] = r"(?<![^\W_])(?<![^\W_]_)(?<![^\W_]__)(?<![^\W_]___)"
WORD_END: Final[str] = r"(?!_{0,3}[^\W_])"
# A whole term is a word, and is not followed by an apostrophe and a "t" that ends the word, so
# that "Don" never matches in "Don't" (slice 17).
TERM_START: Final[str] = WORD_START
TERM_END: Final[str] = WORD_END + "(?!['\u2019]t(?!\\w))"
_HYPHEN_CHARACTERS: Final = frozenset("-" + HYPHENS + DASHES)
# Between two tokens of a term: any whitespace run, or one + as forms and logs write a space.
_JOINER: Final = r"(?:\s+|\+)"


def term_body(surface: str) -> str:
    """The regular expression for `surface` without word boundaries: the tokens of its visible
    form (invisible characters ignored) with its characters written in another form read as
    ASCII, escaped and joined by any whitespace run or one `+` (slice 36), with each hyphen or
    dash of a token matching any hyphen or dash."""
    tokens = folded(visible(surface)).split()
    if not tokens:
        raise ValueError("term must contain at least one non-whitespace character")
    return _JOINER.join(_token(token) for token in tokens)


def _token(token: str) -> str:
    return "".join(ANY_HYPHEN if char in _HYPHEN_CHARACTERS else re.escape(char) for char in token)


def build_term_pattern(surface: str) -> re.Pattern[str]:
    """Pattern matching `surface` as a whole term, case-insensitively, its invisible characters
    ignored and its characters written in another form read as ASCII, with any whitespace run or
    one `+` between its tokens and any hyphen or dash where it has one,
    and never directly before an apostrophe (`'` or U+2019) and a `t` that ends a word
    (architecture §4.3 step 3). The first character of the term is looked for first, which finds
    the same matches in less time."""
    body = term_body(surface)
    first = _token(folded(visible(surface)).split()[0][0])
    return re.compile(f"(?={first}){TERM_START}(?:{body}){TERM_END}", re.IGNORECASE)


def starts_upper(text: str) -> bool:
    """Whether `text` starts with an upper-case or title-case letter, the only places where a
    capitalised entity is replaced and audited (architecture §4.3 step 3, §8)."""
    return text[:1].isupper() or text[:1].istitle()
