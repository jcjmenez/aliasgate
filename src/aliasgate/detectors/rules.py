"""Rule-based detection of structured identifiers, validated by checksums or libraries."""

import base64
import binascii
import ipaddress
import itertools
import re
import string
import sys
from bisect import bisect_right
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

import phonenumbers

from aliasgate.dashes import DASHES, HYPHENS
from aliasgate.detectors.checksums import (
    IBAN_LENGTHS,
    es_cif_valid,
    es_dni_valid,
    es_nie_valid,
    iban_valid,
    luhn_valid,
    us_ssn_plausible,
)
from aliasgate.escapes import decode
from aliasgate.terms import WORD_END, WORD_START
from aliasgate.types import (
    CREDIT_CARD,
    EMAIL,
    IBAN,
    IP_ADDRESS,
    NATIONAL_ID,
    PHONE,
    PRIORITY_RULE,
    SECRET,
    TAX_ID,
    URL,
    Span,
)

DEFAULT_RULE_TYPES: Final[frozenset[str]] = frozenset(
    {EMAIL, PHONE, IBAN, CREDIT_CARD, NATIONAL_ID, TAX_ID, IP_ADDRESS, SECRET}
)  # "URL" exists but is off by default

_RULE_TYPES: Final = DEFAULT_RULE_TYPES | {URL}
_SOURCE: Final = "rules"
_PHONE_SCORE: Final = 0.9
_ISBN_LENGTH: Final = 13
_ISBN_PREFIXES: Final = ("978", "979")
_INTERNATIONAL_SOURCES: Final = frozenset(
    {
        phonenumbers.CountryCodeSource.FROM_NUMBER_WITH_PLUS_SIGN,
        phonenumbers.CountryCodeSource.FROM_NUMBER_WITH_IDD,
    }
)
_SECRET_SCORE: Final = 1.0
_BEARER_MIN: Final = 16
# How Basic credentials are read (RFC 7617 leaves the charset undefined). Windows-1252 reads
# Latin-1's printable characters the same way, and the bytes it cannot read are control
# characters in Latin-1, so a Latin-1 reading would accept nothing more.
_BASIC_ENCODINGS: Final = ("utf-8", "cp1252")
# Above the phone score: nine digits grouped 3-2-4 with hyphens are written as an SSN, even
# when they also form a valid Spanish number.
_SSN_SCORE: Final = 0.95
# Python's \w does not match combining marks, so a decomposed accent would cut an address.
_MARKS: Final = "\u0300-\u036f"


def _ipv4_valid(candidate: str) -> bool:
    try:
        ipaddress.IPv4Address(candidate)
    except ValueError:
        return False
    return True


def _ipv6_valid(candidate: str) -> bool:
    # "::" alone parses, but it identifies nobody and is common in code ("x :: Int").
    if not any(char in string.hexdigits for char in candidate):
        return False
    try:
        ipaddress.IPv6Address(candidate)
    except ValueError:
        return False
    return True


def _bearer_credentials(token: str) -> bool:
    """At least 16 characters: shorter, the English words after "bearer" would be taken."""
    return len(token) >= _BEARER_MIN


def _basic_credentials(token: str) -> bool:
    """The token is the base64 of a user-id, a colon and a password (RFC 7617): read as UTF-8
    or Windows-1252 (the RFC leaves the charset undefined), it is printable text that holds a
    colon."""
    try:
        decoded = base64.b64decode(token + "=" * (-len(token) % 4), validate=True)
    except binascii.Error:
        return False
    return any(_credentials_text(decoded, encoding) for encoding in _BASIC_ENCODINGS)


def _credentials_text(data: bytes, encoding: str) -> bool:
    """`data`, read in `encoding`, is printable text that holds a colon."""
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        return False
    return ":" in text and text.isprintable()


def _card_valid(candidate: str) -> bool:
    """Luhn-valid, and not 13 digits starting with 978 or 979: that is an ISBN-13 (the EAN
    "Bookland" prefix), and no card network issues 13-digit numbers with that prefix."""
    digits = candidate.replace(" ", "").replace("-", "")
    if len(digits) == _ISBN_LENGTH and digits.startswith(_ISBN_PREFIXES):
        return False
    return luhn_valid(candidate)


def _without_dots(validate: Callable[[str], bool]) -> Callable[[str], bool]:
    """Validator that ignores the dots grouping the digits, as in 12.345.678-Z."""

    def check(candidate: str) -> bool:
        return validate(candidate.replace(".", ""))

    return check


def _drop_last_group(separators: str, min_length: int) -> Callable[[str], str | None]:
    """Shortener that drops the last separator-delimited group, while at least `min_length`
    non-separator characters would remain."""

    def shorten(candidate: str) -> str | None:
        cut = max(candidate.rfind(separator) for separator in separators)
        if cut <= 0:
            return None
        shorter = candidate[:cut]
        remaining = len(shorter) - sum(shorter.count(separator) for separator in separators)
        return shorter if remaining >= min_length else None

    return shorten


_DROP_IBAN_GROUP: Final = _drop_last_group(" -", min_length=15)
_ALNUM: Final = re.compile(r"[A-Za-z0-9]")
# The groups of an IBAN without letters or digits glued after them: an IBAN of a country outside
# the registry is accepted only so, as before slice 38.
_IBAN_GROUPS: Final = re.compile(
    r"[A-Za-z]{2}\d{2}(?:(?:[ ]?[A-Za-z0-9]{4}){2,7}(?:[ ]?[A-Za-z0-9]{1,3})?"
    r"|(?:-[A-Za-z0-9]{4}){2,7}(?:-[A-Za-z0-9]{1,3})?)"
)


def _iban_candidate_valid(candidate: str) -> bool:
    """`iban_valid`, and for a country outside the registry, the groups alone."""
    return iban_valid(candidate) and (
        candidate[:2].upper() in IBAN_LENGTHS or _IBAN_GROUPS.fullmatch(candidate) is not None
    )


def _iban_shorten(candidate: str) -> str | None:
    """An IBAN of a registry country is cut after its country's length in letters and digits,
    wherever that falls; any other drops its last group while 15 letters and digits remain."""
    length = IBAN_LENGTHS.get(candidate[:2].upper())
    if length is None:
        return _DROP_IBAN_GROUP(candidate)
    ends = [match.end() for match in _ALNUM.finditer(candidate)]
    return candidate[: ends[length - 1]] if len(ends) > length else None


@dataclass(frozen=True, slots=True)
class _Rule:
    """A candidate pattern, an optional validator, how to shorten a rejected candidate,
    whether a value may start inside an accepted one, and the group of the pattern that is the
    value (the whole match by default)."""

    entity_type: str
    pattern: re.Pattern[str]
    score: float
    validate: Callable[[str], bool] | None = None
    shorten: Callable[[str], str | None] | None = None
    inside: bool = False
    group: int = 0


# Unicode's space separators (category Zs) but the space itself: people and documents copied
# from the web separate the groups of an IBAN or a phone number with a no-break, narrow
# no-break or thin space. Each is read as a space, one character for one, so offsets hold.
_SPACES: Final = dict.fromkeys(
    (0x00A0, 0x1680, *range(0x2000, 0x200B), 0x202F, 0x205F, 0x3000), " "
)
# Every rule reads the Unicode hyphens as "-", one character for one (slice 30).
_PLAIN: Final = {**_SPACES, **dict.fromkeys(map(ord, HYPHENS), "-")}
# The rules for numbers read the dashes as "-" too: between digit groups a dash is a separator,
# while next to an address or a key in prose it is punctuation.
_DASHES: Final = dict.fromkeys(map(ord, DASHES), "-")
# They also read each dash as a space: between two numbers a dash separates them (slice 32).
_DASH_SPACES: Final = dict.fromkeys(map(ord, DASHES), " ")
_NUMBER_TYPES: Final = frozenset({IBAN, CREDIT_CARD, NATIONAL_ID, TAX_ID})
# A + between two ASCII letters or digits, which forms and the logs that copy them write for a
# space: the rules for numbers read it as one (slice 36).
_PLUS_SPACE: Final = re.compile(r"(?<=[A-Za-z0-9])\+(?=[A-Za-z0-9])")
# Phone numbers read only a + between two digits, and keep a number found so only when it starts
# with a plus sign: sums such as 612+345+678 would often read as national phone numbers.
_PLUS_DIGIT_SPACE: Final = re.compile(r"(?<=[0-9])\+(?=[0-9])")

# An email address, letters of any script. An apostrophe only between two other characters, so
# that quotes around an address stay outside it. No domain holds a `_`, so one ends the address
# (slice 49).
_ADDRESS: Final = (
    rf"(?:[\w.%+-]|[{_MARKS}])+(?:'(?:[\w.%+-]|[{_MARKS}])+)*"
    rf"@(?:[^\W_]|[{_MARKS}]|-)+(?:\.(?:[^\W_]|[{_MARKS}]|-)+)+"
    rf"(?!-)(?![^\W_])(?![{_MARKS}])"
)
# An address that starts at the `_` that ends another.
_NEXT_ADDRESS: Final = re.compile(rf"(?=_){_ADDRESS}")

_RULES: Final[tuple[_Rule, ...]] = (
    _Rule(
        EMAIL,
        # (?<!\w') keeps the scan from starting again after every apostrophe, which would make it
        # quadratic.
        re.compile(rf"(?<![\w.%+-])(?<![{_MARKS}])(?<!\w'){_ADDRESS}"),
        1.0,
    ),
    _Rule(
        IBAN,
        re.compile(
            # Any letter case: people write IBANs in lower case too, and the checksum still
            # filters out words that happen to have the shape. The groups are separated by
            # optional spaces or by a hyphen before every one: an optional hyphen would read
            # the first groups of a UUID as an IBAN whenever they pass the checksum. The letters
            # and digits glued after the last group belong to the candidate, which is cut at the
            # length of its country when the registry gives one (slice 38).
            r"(?<![A-Za-z0-9])[A-Za-z]{2}\d{2}"
            r"(?:(?:[ ]?[A-Za-z0-9]{4}){2,7}(?:[ ]?[A-Za-z0-9]{1,3})?"
            r"|(?:-[A-Za-z0-9]{4}){2,7}(?:-[A-Za-z0-9]{1,3})?)[A-Za-z0-9]*"
        ),
        1.0,
        _iban_candidate_valid,
        _iban_shorten,
    ),
    # A hyphen next to a card or an SSN makes it part of a longer number only when a digit
    # stands on its other side, so "Visa-4111111111111111" is found (slice 30). One in ten
    # candidates passes the Luhn check, so one that starts in the number before a card may end
    # inside it: the card that starts inside it is reported too, and the engine merges them.
    _Rule(
        CREDIT_CARD,
        re.compile(r"(?<!\d)(?<!\d-)\d(?:[ -]?\d){12,18}(?!-?\d)"),
        1.0,
        _card_valid,
        _drop_last_group(" -", min_length=13),
        inside=True,
    ),
    # Spanish identifiers: the digits may be grouped with dots as Spanish numbers are written
    # (12.345.678-Z); the lookarounds keep a dotted form out of a longer dotted number.
    _Rule(
        NATIONAL_ID,
        re.compile(
            r"(?<![A-Za-z0-9])(?<!\d\.)(?:\d{8}|\d{2}\.\d{3}\.\d{3})[- ]?[A-Za-z](?![A-Za-z0-9])"
        ),
        1.0,
        _without_dots(es_dni_valid),
    ),
    _Rule(
        NATIONAL_ID,
        re.compile(
            r"(?<![A-Za-z0-9])[XYZxyz][- ]?(?:\d{7}|\d\.\d{3}\.\d{3})[- ]?[A-Za-z](?![A-Za-z0-9])"
        ),
        1.0,
        _without_dots(es_nie_valid),
    ),
    _Rule(
        NATIONAL_ID,
        re.compile(r"(?<!\d)(?<!\d-)\d{3}-\d{2}-\d{4}(?!-?\d)"),
        _SSN_SCORE,
        us_ssn_plausible,
    ),
    _Rule(
        TAX_ID,
        re.compile(
            r"(?<![A-Za-z0-9])[A-Za-z][- ]?(?:\d{7}[0-9A-Ja-j]|\d{2}\.\d{3}\.\d{3})"
            r"(?![A-Za-z0-9])(?!\.\d)"
        ),
        1.0,
        _without_dots(es_cif_valid),
    ),
    _Rule(
        IP_ADDRESS,
        # A sentence may end right after the address, so a dot is a boundary unless a digit
        # follows it.
        re.compile(r"(?<!\d)(?<!\d\.)(?:\d{1,3}\.){3}\d{1,3}(?!\d)(?!\.\d)"),
        0.9,
        _ipv4_valid,
    ),
    _Rule(
        IP_ADDRESS,
        re.compile(
            rf"(?<!:){WORD_START}(?:[0-9A-Fa-f]{{0,4}}:){{2,8}}"
            rf"(?:(?:\d{{1,3}}\.){{3}}\d{{1,3}}|[0-9A-Fa-f]{{1,4}})?(?!:){WORD_END}(?!\.\d)"
        ),
        0.9,
        _ipv6_valid,
    ),
    _Rule(
        URL,
        # The last character excludes .,;:!? so that sentence punctuation is not part of it.
        re.compile(r"https?://[^\s<>\"')\]]*[^\s<>\"')\].,;:!?]"),
        0.9,
    ),
    _Rule(SECRET, re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}"), _SECRET_SCORE),
    _Rule(SECRET, re.compile(r"(?<![A-Za-z0-9])gh[pousr]_[A-Za-z0-9]{36,}"), _SECRET_SCORE),
    _Rule(SECRET, re.compile(r"(?<![A-Za-z0-9])github_pat_[A-Za-z0-9_]{50,}"), _SECRET_SCORE),
    _Rule(SECRET, re.compile(r"(?<![A-Z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Z0-9])"), _SECRET_SCORE),
    _Rule(SECRET, re.compile(r"(?<![A-Za-z0-9])xox[baprs]-[A-Za-z0-9-]{10,}"), _SECRET_SCORE),
    _Rule(
        SECRET,
        re.compile(
            r"(?<![A-Za-z0-9])eyJ[A-Za-z0-9_-]{5,}\.eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}"
        ),
        _SECRET_SCORE,
    ),
    # Stripe secret and restricted keys, live, test or of an organisation, and webhook signing
    # secrets (slice 42).
    _Rule(
        SECRET,
        re.compile(r"(?<![A-Za-z0-9])(?:(?:sk|rk)_(?:org_)?(?:live|test)|whsec)_[A-Za-z0-9]{20,}"),
        _SECRET_SCORE,
    ),
    # Google API keys: AIza and 35 more characters, as the example key on Google Cloud's page.
    _Rule(SECRET, re.compile(r"(?<![A-Za-z0-9])AIza[A-Za-z0-9_-]{35,}"), _SECRET_SCORE),
    _Rule(SECRET, re.compile(r"(?<![A-Za-z0-9])hf_(?:oauth_)?[A-Za-z0-9]{20,}"), _SECRET_SCORE),
    # Every token prefix of GitLab's table; a routable token may hold dots.
    _Rule(
        SECRET,
        re.compile(
            r"(?<![A-Za-z0-9])(?:glpat|gloas|gldt|glrtr|glrt|glcbt|gljsrt|glptt|glft|glimt"
            r"|glagent|glwt|glsoat|glffct)-[A-Za-z0-9_-]{20,}(?:\.[A-Za-z0-9_-]+)*"
        ),
        _SECRET_SCORE,
    ),
    _Rule(SECRET, re.compile(r"(?<=_gitlab_session=)[A-Za-z0-9]{16,}"), _SECRET_SCORE),
    # The credentials of a Bearer scheme (RFC 6750 b64token) of at least 16 characters, without
    # a dot that ends a sentence, and those of a Basic scheme that decode to user:password.
    _Rule(
        SECRET,
        re.compile(r"(?<![A-Za-z0-9])(?i:bearer)[ \t]+([A-Za-z0-9._~+/-]*[A-Za-z0-9_~+/-]=*)"),
        _SECRET_SCORE,
        _bearer_credentials,
        group=1,
    ),
    _Rule(
        SECRET,
        re.compile(r"(?<![A-Za-z0-9])(?i:basic)[ \t]+([A-Za-z0-9+/]+={0,2})(?![A-Za-z0-9+/=])"),
        _SECRET_SCORE,
        _basic_credentials,
        group=1,
    ),
)

# Nine digits without hyphens are an SSN only in a text that names an SSN keyword, anywhere in
# that text: a table whose header says SSN, a keyword on the line before (slice 25).
_SSN_KEYWORD: Final = re.compile(r"(?i)(?<![a-z0-9])(?:ssns?|ss\#|social[ \t]+security)(?![a-z])")
# The words of a key: letters split where the case changes (an acronym keeps its plural `s`, as
# in `customerSSNs`), and digits.
_KEY_WORD: Final = re.compile(r"[A-Z]+s(?![a-z])|[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")


def names_ssn(key: str) -> bool:
    """Whether a key names an SSN: it holds an SSN keyword as a text would, or its words, split
    at punctuation and case changes, hold `ssn`, `ssns` or `social` then `security`."""
    if _SSN_KEYWORD.search(key) is not None:
        return True
    words = [word.lower() for word in _KEY_WORD.findall(key)]
    return any(word in ("ssn", "ssns") for word in words) or any(
        pair == ("social", "security") for pair in itertools.pairwise(words)
    )


# A name names a secret when its joined words end with one of these (slice 43): passwords, the
# keys of decision 1 and the tokens it lists (`authtoken` covers `oauthtoken`). `pwd` and `token`
# must be the whole name, and an environment variable's name in capitals that ends in `_TOKEN`
# names one too.
_SECRET_ENDINGS: Final = (
    "password", "passwd", "passphrase", "secret", "apikey", "accesskey", "secretkey",
    "privatekey", "signingkey", "encryptionkey", "masterkey", "authorization", "accesstoken",
    "refreshtoken", "authtoken", "apitoken", "bearertoken", "sessiontoken", "idtoken",
    "bottoken", "usertoken",
)  # fmt: skip
_SECRET_NAMES: Final = frozenset({"pwd", "token"})
_CAPITAL_TOKEN: Final = re.compile(r"[A-Z0-9_]*_TOKEN")


def _joined(name: str) -> str:
    return "".join(_KEY_WORD.findall(name)).lower()


def names_secret(key: str) -> bool:
    """Whether a key or a field name names a secret: its words, split at punctuation and case
    changes and joined, are `pwd` or `token` or end in a password, key or token of
    `_SECRET_ENDINGS`, or it is written in capitals and ends in `_TOKEN`."""
    joined = _joined(key)
    return (
        joined in _SECRET_NAMES
        or (joined != "" and joined.endswith(_SECRET_ENDINGS))
        or _CAPITAL_TOKEN.fullmatch(key) is not None
    )


_BARE_SSN: Final = _Rule(
    NATIONAL_ID,
    re.compile(r"(?<!\d)\d{3}[ ]?\d{2}[ ]?\d{4}(?!-?\d)"),
    _SSN_SCORE,
    us_ssn_plausible,
)

# What phonenumbers' matcher accepts between the digit groups of one number, as the rules read
# a text (every Unicode space is " " and every hyphen and dash "-"), but the letter x; and what
# it accepts before the first group: plus signs and opening brackets. A plus sign only leads.
_PHONE_PUNCTUATION: Final = (
    " ().\\-/\\[\\]\\\\~\u00ad\u200b\u2060"
    "\u2053\u223c\u30fc\uff08\uff09\uff0e\uff0f\uff3b\uff3d\uff5e"
)
_PLUS_SIGNS: Final = "+\uff0b"
_OPENING: Final = "([\uff08\uff3b"
_CLOSING: Final = ")]\uff09\uff3d"
_PHONE_LEADS: Final = "+\uff0b([\uff08\uff3b"
# A run: digit groups joined by up to four of those characters, after up to two leading signs
# each followed by up to four of them, as the matcher reads one candidate (slice 32).
_PHONE_RUN: Final = re.compile(
    rf"(?:[{re.escape(_PHONE_LEADS)}][{_PHONE_PUNCTUATION}]{{0,4}}){{0,2}}"
    rf"\d+(?:[{_PHONE_PUNCTUATION}]{{1,4}}\d+)*"
)
_DIGIT_GROUP: Final = re.compile(r"\d+")
# The 15 digits of the longest international number and the 5 of the longest international
# prefix: a window with more digits holds no phone number whole.
_PHONE_MAX_DIGITS: Final = 20

_PEM_BEGIN: Final = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
_PEM_END: Final = re.compile(r"-----END [A-Z ]*PRIVATE KEY-----")
# A line break, or its JSON escape: a key can sit inside a JSON document that is one string.
_PEM_BREAK: Final = re.compile(r"\r?\n|\\r\\n|\\n")
_PEM_HEADER: Final = re.compile(r"(?:Proc-Type|DEK-Info):[^\r\n\\]*")
# Group 1 is the base64 of one line (with \/, the JSON escape of /); the line may end in spaces
# or tabs and must end at a break, at the end of the text or before a closing quote.
_PEM_BODY_LINE: Final = re.compile(r"((?:[A-Za-z0-9+/=]|\\/)+)[ \t]*(?=\r?\n|\\r\\n|\\n|\Z|[\"'])")
# A run of base64 characters, and the spaces or tabs that may stand between two runs on a line.
_PEM_CHUNK: Final = re.compile(r"(?:[A-Za-z0-9+/=]|\\/)+")
_PEM_GAP: Final = re.compile(r"[ \t]+")
# The length of a full base64 line in a PEM file (RFC 7468): a chunk this long is not the last.
_PEM_FULL_LINE: Final = 64


def _scan(rule: _Rule, text: str) -> Iterator[tuple[int, int]]:
    """Yield (start, end) of every accepted candidate, the rule's group of each match,
    leftmost first.

    A rejected candidate is shortened while that is possible; if no version validates, the
    search resumes one character after the start of the match, so a valid value that begins
    inside a rejected candidate is still found. For a rule whose values may start inside an
    accepted one, the search resumes there after an accepted candidate too, and a candidate is
    yielded only if it ends after every one yielded before it.
    """
    position = 0
    reported = 0  # the end of the last candidate yielded
    while (match := rule.pattern.search(text, position)) is not None:
        start = match.start(rule.group)
        length = _accepted_length(rule, match.group(rule.group))
        if length is None:
            position = match.start() + 1
        elif not rule.inside:
            yield start, start + length
            position = start + length
        else:
            if start + length > reported:
                yield start, start + length
                reported = start + length
            position = start + 1


def _scan_addresses(rule: _Rule, text: str, plain: str) -> Iterator[tuple[int, int]]:
    """Yield every email address of a text, `plain` being the text without its marks
    (`_without_marks`): each without the `_` that open an emphasis before it, and also those that
    start at the `_` that ends another (`a@example.org_b@example.org`), where the rule, which reads
    a `_` as a character of an address, would start none (slice 49)."""
    position = 0
    while (match := rule.pattern.search(text, position)) is not None:
        start, position = match.span()
        opened = start
        while plain[opened] == " ":
            opened += 1
        # A mark that closes before the address ends is a character of it (`_a_b_@example.org`).
        marked = text[opened] != "@" and plain[opened:position] == text[opened:position]
        yield opened if marked else start, position
        while (match := _NEXT_ADDRESS.match(text, position)) is not None:
            start, position = match.span()
            while text[start] == "_" and text[start + 1] != "@":
                start += 1
            yield start, position


def _accepted_length(rule: _Rule, candidate: str) -> int | None:
    if rule.validate is None:
        return len(candidate)
    current: str | None = candidate
    while current is not None:
        if rule.validate(current):
            return len(current)
        current = rule.shorten(current) if rule.shorten is not None else None
    return None


# A URL up to the colon after its user, which may be empty: a password may follow (slice 42). The
# user may hold an @ (`ana.vidal@example.org`, `app@myserver`), as Python's `urllib.parse` reads it,
# when what follows each @ has the characters of a host (slice 44). A colon followed by `//` is the
# scheme of the next URL of a list, never the user's (slice 44).
_URL_USER: Final = re.compile(
    r"(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]*://([^\s:/?#@\"'<>]*)(?:@[\w.%+-]*)*:(?!//)"
)
# What a URL's user holds unescaped, but `;` and `,`, which also separate the items of a list: a
# user that holds anything else may have run from one item of a list, or of a text without spaces,
# into the next (`https://www.example.org;email:ana.vidal@…`, or a word of another script)
# (slice 44).
_PLAIN_USER: Final = re.compile(r"[A-Za-z0-9._~%!$&'()*+=-]*")
# Where the run of characters that holds a URL ends, if not at the end of the text.
_URL_RUN_END: Final = re.compile(r"[\s\"'<>]")
# A port and the path after it, which follow the colon after a host in place of a password.
_PORT_AND_PATH: Final = re.compile(r"\d+[/?#]")
# The characters that end a URL's authority or its userinfo (RFC 3986).
_URL_DELIMITERS: Final = frozenset("@/?#")
# What a host holds, in ASCII: what follows the @ that ends a password, up to a later @, when
# nothing else follows it. A word of another script after it is something else, written without
# a space.
_HOST_CHARACTERS: Final = re.compile(r"[A-Za-z0-9_.%-]*")
# The characters that end a URL's authority, where a URL parser stops reading its userinfo.
_AUTHORITY_END: Final = re.compile(r"[/?#]")
# Digits, then a character that no email address's local part holds: a port, and what follows it
# in a list (`:587,ana.vidal@…`), rather than a password. An address that starts after it is no
# part of the password.
_PORT_LIKE: Final = re.compile(rf"\d+[^\w.%+'{_MARKS}-]")


def _scan_url_passwords(text: str) -> Iterator[tuple[int, int, bool]]:
    """Yield the password of each URL that holds one, in each reading a reader may take, and
    whether the user holds a character a URL's user does not, such as the separator of a list,
    so that the reading may be no password.

    The password starts after the colon that follows the user. It runs to the last @ of the
    run of characters without a space, a quote or an angle bracket, so that a password keeps a
    #, a / or an @ written unescaped (slice 42); that reading is yielded once per run. Each URL of
    the run, a later one included, also has the password a URL parser reads, which ends before
    the next URL of the run: at the last @ before the first /, ? or #, or, when no @ lies before
    it, at the first @ after it (slice 44). Linear: the end of a run and its last @ are found
    once per run, and the other searches stop at the next URL of the run."""
    position = 0
    run_end = -1
    last_at = -1
    covered = -1
    while (match := _URL_USER.search(text, position)) is not None:
        start = match.end()
        if start > run_end:
            end = _URL_RUN_END.search(text, start)
            run_end = end.start() if end is not None else len(text)
            last_at = text.rfind("@", start, run_end)
        if last_at <= start or _PORT_AND_PATH.match(text, start, last_at) is not None:
            position = start
            continue
        ends = set()
        if start > covered:
            ends.add(last_at)
            covered = last_at
        later = _URL_USER.search(text, start, last_at)
        parsed = _parsed_password_end(text, start, last_at + 1 if later is None else later.start())
        if parsed > start:
            ends.add(parsed)
        listed = _PLAIN_USER.fullmatch(match.group(1)) is None
        yield from ((start, end, listed) for end in sorted(ends))
        position = start if later is not None else last_at + 1


def _parsed_password_end(text: str, start: int, limit: int) -> int:
    """Where a URL parser ends the password that starts at `start`, before `limit`: at the last @
    before the first /, ? or #, or, when no @ lies before it, at the first @ after it. Without a
    /, a ? or a #, at the first @ that a host and another character follow before the next @
    (`<pw>@db.example.com,ana.vidal@…`), or else at the last @. -1 when there is no such @."""
    cut = _AUTHORITY_END.search(text, start, limit)
    if cut is None:
        at = text.find("@", start, limit)
        while at >= 0 and (following := text.find("@", at + 1, limit)) >= 0:
            if _HOST_CHARACTERS.fullmatch(text, at + 1, following) is None:
                return at
            at = following
        return text.rfind("@", start, limit)
    parsed = text.rfind("@", start, cut.start())
    return parsed if parsed > start else text.find("@", cut.start(), limit)


# A run of one of Markdown's marks of emphasis or code, or a line break.
_MARK_RUN: Final = re.compile(r"\*+|_+|`+|\n")
# Emphasis is one mark, two or three (both kinds at once).
_LONGEST_MARK: Final = 3
# Right after these a `*` or a `_` is a character of the value (`Password=*a1*;`) or masks it.
_SEPARATORS: Final = ("=", ":")


def _without_marks(text: str) -> tuple[str, Mapping[int, int]]:
    """The text with Markdown's marks of emphasis and code written as spaces, one character for
    one, which keeps the offsets; and the end of what each pair of backquotes holds, by its start
    (slice 49).

    A mark is a run of one to three `*`, `_` or backquotes that opens and closes on one line. One
    opens before anything but whitespace, not after a letter or a digit nor, but for backquotes,
    right after a separator; one closes the last same run left open, after anything but
    whitespace and not before a letter or a digit. The marks between two backquotes are
    characters. Linear: one pass over the runs, where each pair is recorded and dropped once."""
    pairs: list[tuple[re.Match[str], re.Match[str]]] = []
    opened: dict[str, re.Match[str]] = {}
    code: dict[int, int] = {}
    for run in _MARK_RUN.finditer(text):
        mark = run.group()
        if mark == "\n":
            opened.clear()
            continue
        if len(mark) > _LONGEST_MARK:
            continue
        before = text[max(0, run.start() - 1) : run.start()]
        after = text[run.end() : run.end() + 1]
        first = opened.get(mark)
        if first is not None and not before.isspace() and not after.isalnum():
            if mark[0] == "`":
                while pairs and pairs[-1][1].start() > first.start():
                    pairs.pop()
                opened = {key: one for key, one in opened.items() if one.start() < first.start()}
                code[first.end()] = run.start()
            else:
                del opened[mark]
            pairs.append((first, run))
        elif not (
            before.isalnum()
            or after == ""
            or after.isspace()
            or (mark[0] != "`" and before in _SEPARATORS)
        ):
            opened[mark] = run
    if not pairs:
        return text, code
    pieces: list[str] = []
    position = 0
    for start, end in sorted(run.span() for pair in pairs for run in pair):
        pieces += (text[position:start], " " * (end - start))
        position = end
    return "".join((*pieces, text[position:])), code


# A field of a text (slice 43): a name, not preceded by a name's character, with up to two `-`
# before it for a command option; the quote that closes a quoted name; `=` or `:`, with spaces
# or tabs around it. The value starts at the end of the match.
_NAME: Final = r"[A-Za-z_][A-Za-z0-9_.-]*"
_KEY_IN_TWO_WORDS: Final = r"(?i:api|access|secret|private|signing|encryption|master)[ \t]+(?i:key)"


def _field(name: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![A-Za-z0-9_.-])-{{0,2}}({name})[\"']?[ \t]*[=:][ \t]*")


_FIELD: Final = _field(_NAME)
# The same with the names of a key in two words (`API key: …`), which only the second reading of
# the fields takes, so that they hide no field from the first (slice 49).
_FIELD_IN_WORDS: Final = _field(f"{_KEY_IN_TWO_WORDS}|{_NAME}")
_KEY_FIELD: Final = _field(_KEY_IN_TWO_WORDS)
# An XML start tag (slice 45): its qualified name (group 1), with an optional namespace prefix,
# its local name (group 2) and its attributes (group 3). Group 4 is the `/` of an empty element.
_XML_START: Final = re.compile(
    r"<((?:[A-Za-z_][A-Za-z0-9_.-]*:)?([A-Za-z_][A-Za-z0-9_.-]*))(\s[^<>]*?)?(/?)>"
)
# An attribute after a space, its name (group 1) and its quoted value (group 2 or 3).
_XML_ATTRIBUTE: Final = re.compile(
    r"""\s([A-Za-z_][A-Za-z0-9_.:-]*)\s*=\s*(?:"([^"]*)"|'([^']*)')"""
)
# The attributes that name the value of an element (`<add key="…" value="…"/>`,
# `<property name="…">…</property>`), and the one that holds it.
_XML_NAMING: Final = frozenset({"key", "name"})
# XAML's `x:Name` names a control, as `id` does, and its content is a label (slice 45).
_XAML_NAME: Final = "x:name"
_XML_VALUE: Final = "value"
# The elements of C# and Visual Basic documentation comments, whose content describes the
# parameter it names (`<param name="token">The token to use.</param>`): read only when the
# content is one word (Struts 2's `<param name="password">…</param>`).
_XML_DOCUMENTATION: Final = frozenset({"param", "typeparam"})
_XML_END: Final = re.compile(r"\s*</([^<>\s]+)\s*>")
_CDATA_OPEN: Final = "<![CDATA["
_CDATA_CLOSE: Final = "]]>"
# The scheme word of an Authorization value, and the spaces after it.
_SCHEME: Final = re.compile(r"([A-Za-z][A-Za-z0-9_-]*)[ \t]+")
# A scheme word alone, and a credential of letters only: no scheme of letters only is 16 letters
# long (the longest registered one, `PrivateToken`, has 12), and slice 42 asks 16 of `Bearer`
# credentials (slice 45).
_SCHEME_WORD: Final = re.compile(r"[A-Za-z]{1,15}")
_LETTERS_CREDENTIAL: Final = re.compile(r"[A-Za-z]{16,}")
# Where an unquoted value ends, and what ends a sentence after it.
_UNQUOTED_END: Final = re.compile(r"[\s;&\"'<>,`()\[\]{}]")
_SENTENCE_END: Final = ".,:;"
_WHITESPACE: Final = re.compile(r"\s")
# An unquoted value that reads as code, data or prose: letters, `_`, `-` and `.` only, or a
# number; and a name that is called or indexed.
_CODE_LIKE: Final = re.compile(r"[A-Za-z_.-]+|[-+]?[0-9]+(?:\.[0-9]+)?")
# Letters of any script, `_`, `-` and `.` only (`_word_of_letters`).
_WORD_OF_LETTERS: Final = re.compile(r"(?:[^\W\d]|[.-])+")
_CALLED: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")
# What stands for a value rather than being one: one character repeated, `<name>` pieces, a
# template or shell variable, a format field, a null or a boolean. An elided value (an ellipsis,
# `***` or `...` in it) is one too, checked apart so that no pattern backtracks over a value.
_PLACEHOLDER: Final = re.compile(
    r"(?:(.)\1*|(?:<[^<>]*>[^<>A-Za-z0-9]*)+"
    r"|\$\{[^}]*\}|\{\{.*\}\}|\$[A-Za-z_][A-Za-z0-9_]*|%[A-Za-z_]+%"
    r"|\$[0-9@*#?!$-]|\$\(.*\)|\{[A-Za-z_][A-Za-z0-9_.]*\}|%\([A-Za-z_][A-Za-z0-9_]*\)[sdr]"
    r"|(?i:null|none|nil|true|false|undefined|redacted))"
)
_ELIDED: Final = ("\u2026", "***", "...")
# A value that may be a name: letters, `_`, `.`, `-` and spaces.
_NAME_SHAPE: Final = re.compile(r"[A-Za-z_. -]+")
# The joined words of a value that is itself the name of a secret (decision 3).
_SECRET_WORDS: Final = _SECRET_NAMES | frozenset(_SECRET_ENDINGS)
# A value written as a name: words of letters joined by `_`, `-` or spaces, or words of capitals
# and digits joined by `_` (decision 11).
_SEPARATED_NAME: Final = re.compile(r"[A-Za-z]+(?:[_ -]+[A-Za-z]+)+")
_CAPITALS_NAME: Final = re.compile(r"[A-Z0-9]+(?:_+[A-Z0-9]+)+")
# The start of a path, which the shell's PWD holds.
_PATH: Final = re.compile(r"[/~]|[A-Za-z]:\\")
# What may follow the closing brace of an ODBC value whatever it holds. In code anything but a
# letter, a digit or `_` may follow it, and the braces must then hold no format field
# (`{name!r}`, `{name:>10}`).
_AFTER_BRACE: Final = ";\r\n"
# A field with an index (`{names[0]}`) holds a bracket, which `_BRACED_CODE` rejects.
_FORMAT_FIELD: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*(?:![rsa](?::.*)?|:.*)")
_BRACED_CODE: Final = re.compile(r"[^\s()\[\]{}]*")
# The schemes of an Authorization value that look like a credential: a first word that holds a
# digit or is 16 letters or more is a credential unless it is one of these (slice 45 added Azure
# Service Bus's `SharedAccessSignature`, 21 letters).
_KNOWN_SCHEMES: Final = frozenset(
    {"scram-sha-1", "scram-sha-256", "aws4-hmac-sha256", "sharedaccesssignature"}
)


def _placeholder(text: str, start: int, end: int) -> bool:
    """Whether the value is a placeholder: a pattern of `_PLACEHOLDER`, or an elided value on one
    line."""
    if _PLACEHOLDER.fullmatch(text, start, end) is not None:
        return True
    return text.find("\n", start, end) < 0 and any(
        text.find(mark, start, end) >= 0 for mark in _ELIDED
    )


def _secret_value(
    text: str, start: int, end: int, name: str, *, credentials: bool = False
) -> tuple[int, int] | None:
    """The value between `start` and `end`, trimmed, unless it is empty, a placeholder, a path
    under `pwd`, a scheme word alone under an Authorization name (unless it follows a scheme
    word: `credentials`), its name, or the name of a secret."""
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    if start == end or _placeholder(text, start, end):
        return None
    value = text[start:end]
    joined = _joined(name)
    if joined == "pwd" and _PATH.match(value) is not None:
        return None
    authorization = joined.endswith("authorization")
    scheme = _SCHEME_WORD.fullmatch(value) is not None or value.lower() in _KNOWN_SCHEMES
    if authorization and not credentials and scheme:
        return None
    if value.casefold() == name.casefold() or _a_secret_name(value):
        return None
    return start, end


def _a_secret_name(value: str) -> bool:
    """Whether a value is itself the name of a secret (decisions 3, 6, 10 and 11): exactly one
    of the names (`password`, `api key`), or a name of a secret written as a name, in words of
    letters joined by `_`, `-` or spaces (`my-secret`) or in capitals and digits joined by `_`
    (`GITHUB_TOKEN`, `S3_SECRET`). One word in any case (`mysecretpassword`, `ADMINPASSWORD`),
    and words with digits otherwise (`Summer2024-Secret`), are passwords."""
    if _NAME_SHAPE.fullmatch(value) is not None and _joined(value) in _SECRET_WORDS:
        return True
    written_as_a_name = (
        _SEPARATED_NAME.fullmatch(value) is not None or _CAPITALS_NAME.fullmatch(value) is not None
    )
    return written_as_a_name and names_secret(value)


def _a_credential_word(word: str) -> bool:
    """Whether the first word of an Authorization value is a credential written without a
    scheme rather than a scheme word: it holds a digit or is 16 letters or more, and is no
    scheme that does."""
    if word.lower() in _KNOWN_SCHEMES:
        return False
    return any(char.isdigit() for char in word) or _LETTERS_CREDENTIAL.fullmatch(word) is not None


def _credential_word(text: str, scheme: re.Match[str], name: str) -> list[tuple[int, int]]:
    """The first word of an Authorization value, when it is a credential (`_a_credential_word`)."""
    if not _a_credential_word(scheme.group(1)):
        return []
    value = _secret_value(text, scheme.start(1), scheme.end(1), name)
    return [] if value is None else [value]


def _credentials(text: str, start: int, end: int, name: str) -> list[tuple[int, int]]:
    """The secrets of an Authorization value: the credentials after its scheme word, letters
    only included, and the first word too when it is a credential (`_credential_word`); the
    whole value when nothing follows its first word."""
    scheme = _SCHEME.match(text, start, end)
    if scheme is None or text[scheme.end() : end].isspace() or scheme.end() == end:
        whole = _secret_value(text, start, end, name)
        return [] if whole is None else [whole]
    found = _credential_word(text, scheme, name)
    credentials = not _a_credential_word(scheme.group(1))
    value = _secret_value(text, scheme.end(), end, name, credentials=credentials)
    return found if value is None else [*found, value]


def _named_secret(text: str, start: int, end: int, name: str) -> list[tuple[int, int]]:
    """The secrets of a value written whole under a name that names one (an object key, an XML
    element or attribute): the value, trimmed, or under an Authorization name its credentials
    (`_credentials`)."""
    if not _joined(name).endswith("authorization"):
        value = _secret_value(text, start, end, name)
        return [] if value is None else [value]
    while start < end and text[start].isspace():
        start += 1
    return _credentials(text, start, end, name)


def _key_names(key: str) -> tuple[str, ...]:
    """The key decoded as the engine reads a text (architecture §4.6: escapes decoded, invisible
    characters removed, other forms read as ASCII) and as the request writes it; the key once
    when both are the same. Removing an invisible character can join two words of a key
    (`ssn` U+200B `number`), so a key names a value when either reading does (slice 46)."""
    read = decode(key).text
    return (key,) if read == key else (read, key)


def _keyed_secret(text: str, key: str) -> list[tuple[int, int]]:
    """The secrets of a value whose key names one (`_named_secret`)."""
    return _named_secret(text, 0, len(text), key)


def _quoted_end(text: str, start: int) -> int | None:
    """The quote that closes the value opened at `start`, on its line: a backslash escapes the
    next character but a line break, and the quote written twice stands for itself."""
    quote = text[start]
    index = start + 1
    while index < len(text) and text[index] != "\n":
        char = text[index]
        if char == "\\":
            index += 1 if text[index + 1 : index + 2] == "\n" else 2
        elif char == quote and text[index + 1 : index + 2] == quote:
            index += 2
        elif char == quote:
            return index
        else:
            index += 1
    return None


def _unquoted_value(text: str, start: int, stop: int, name: str) -> tuple[int, int] | None:
    """An unquoted value without the punctuation that ends a sentence after it, unless it reads
    as code, data or prose (decision 2); under an Authorization name, 16 letters or more are a
    credential (slice 45)."""
    if _placeholder(text, start, stop):
        return None
    while stop > start and text[stop - 1] in _SENTENCE_END:
        stop -= 1
    value = _secret_value(text, start, stop, name)
    if value is None or _CODE_LIKE.fullmatch(text, *value) is None:
        return value
    if _joined(name).endswith("authorization") and _LETTERS_CREDENTIAL.fullmatch(text, *value):
        return value
    return None


def _word_of_letters(text: str, start: int, end: int) -> bool:
    """Whether a value is a word of letters that ASCII does not write, such as `Contraseña`: the
    credentials of letters after an Authorization name are ASCII."""
    return (
        _WORD_OF_LETTERS.fullmatch(text, start, end) is not None and not text[start:end].isascii()
    )


def _unmarked_value(
    text: str, plain: str, start: int, stop: int, name: str
) -> tuple[int, int] | None:
    """An unquoted value (`_unquoted_value`), and when Markdown's marks stand around it and none
    inside, the value inside them, unless that one alone would not count (`**postgres**`); `plain`
    is the text without its marks (slice 49)."""
    value = _unquoted_value(text, start, stop, name)
    if value is None:
        return None
    first, last = value
    while first < last and plain[first] == " ":
        first += 1
    while last > first and plain[last - 1] == " ":
        last -= 1
    if (first, last) == value or plain[first:last] != text[first:last]:
        return value
    return _unquoted_value(text, first, last, name) or value


def _braced_value(text: str, start: int, close: int, name: str) -> tuple[int, int] | None:
    """The value between an opening brace before `start` and the closing brace at `close`: an
    ODBC value when `;`, a line break or the end follows; otherwise, as in a connection string
    written in code, only when no letter, digit or `_` follows, the braces hold no format field,
    no whitespace, bracket or parenthesis, and the value would count unquoted."""
    after = text[close + 1 : close + 2]
    if after in ("", *_AFTER_BRACE):
        return _secret_value(text, start, close, name)
    if after.isalnum() or after == "_" or _FORMAT_FIELD.fullmatch(text, start, close):
        return None
    if _BRACED_CODE.fullmatch(text, start, close) is None:
        return None
    return _unquoted_value(text, start, close, name)


def _scan_named_secrets(
    text: str, plain: str, code: Mapping[int, int]
) -> Iterator[tuple[int, int]]:
    """Yield the value of each field of the text whose name names a secret, and of each XML
    element so named (slice 43); `plain` and `code` are what `_without_marks` gives for the text.

    The fields are read as written, and again without Markdown's marks and with the names of a
    key in two words. The second reading only adds the values that lie in none of the first, so
    nothing the first finds is lost (slice 49)."""
    values = sorted(_scan_fields(text, plain))
    yield from values
    yield from _scan_xml_secrets(text)
    if plain == text and _KEY_FIELD.search(text) is None:
        return
    starts = [start for start, _ in values]
    ends = list(itertools.accumulate((end for _, end in values), max))
    for start, end in _scan_fields(text, plain, code):
        index = bisect_right(starts, start) - 1
        if index < 0 or ends[index] < end:
            yield start, end


def _scan_fields(
    text: str, plain: str, code: Mapping[int, int] | None = None
) -> Iterator[tuple[int, int]]:
    """Yield the value of each field of the text whose name names a secret (slice 43), read as
    written or, with `code`, without its marks and with the names of a key in two words; `plain`
    and `code` are what `_without_marks` gives for the text (slice 49).

    A value is quoted, braced (an ODBC value on one line), or unquoted; a quote or a brace that
    is never closed is read as unquoted after it. An unquoted value that reads as code, data or
    prose is skipped, and one between Markdown's marks is the value inside them
    (`_unmarked_value`). Without the marks, one that starts where a pair of backquotes does, and
    holds no whitespace, runs to the end of the pair, and a word of letters of any script is
    prose (`**Password:** Contraseña de acceso`) or a name. A value between quotes or braces
    counts as written. After an Authorization name the scheme word is skipped.

    Linear: the search goes on after each value and each unquoted run, so each character is in
    one run; a closing brace and the last opening brace before it are found once, and for each
    closing brace only two braced values are read: that of the field that found it and that of
    the last opening brace.
    """
    read, field = (text, _FIELD) if code is None else (plain, _FIELD_IN_WORDS)
    position = 0
    close = -1  # the last closing brace found, or len(text) when none is left
    newline = -1  # the last line break before `close`, after the field that found it
    opening = -1  # the last opening brace before `close`, after the field that found it
    while (match := field.search(read, position)) is not None:
        position = match.end()
        name = match.group(1)
        if not names_secret(name):
            continue
        start = match.end()
        authorization = _joined(name).endswith("authorization")
        first = text[start : start + 1]
        values: list[tuple[int, int]] = []
        if first in ('"', "'"):
            end = _quoted_end(text, start)
            start += 1
            if end is not None:
                if authorization:
                    values = _credentials(text, start, end, name)
                elif (value := _secret_value(text, start, end, name)) is not None:
                    values = [value]
                yield from values
                position = max([position, *(end for _, end in values)])
                continue
        elif first == "{":
            first_to_close = close < start
            if first_to_close:
                found = text.find("}", start)
                close = found if found >= 0 else len(text)
                newline = text.rfind("\n", start, close)
                opening = text.rfind("{", start, close)
            start += 1
            if close < len(text):
                if (
                    (first_to_close or start - 1 == opening)
                    and newline < start
                    and (value := _braced_value(text, start, close, name)) is not None
                ):
                    yield value
                    position = max(position, value[1])
                continue
        held = code.get(start) if code is not None else None
        if held is not None and _WHITESPACE.search(text, start, held) is None:
            position = held
            value = _unquoted_value(text, start, held, name)
            if value is not None and not _word_of_letters(text, *value):
                yield start, held
            continue
        run_end = _UNQUOTED_END.search(read, start)
        stop = run_end.start() if run_end is not None else len(text)
        position = max(position, stop)
        if authorization and (scheme := _SCHEME.match(read, start)) is not None:
            after = _UNQUOTED_END.search(read, scheme.end())
            credentials_end = after.start() if after is not None else len(text)
            position = max(position, credentials_end)
            values = _credential_word(text, scheme, name)
            value = _unmarked_value(read, plain, scheme.end(), credentials_end, name)
            if value is not None:
                values.append(value)
        called = text[stop : stop + 1] in ("(", "[") and _CALLED.fullmatch(text, start, stop)
        if not values and not called:
            value = _unmarked_value(read, plain, start, stop, name)
            values = [] if value is None else [value]
        if code is not None:
            values = [value for value in values if not _word_of_letters(text, *value)]
        yield from values
        position = max([position, *(end for _, end in values)])


def _scan_xml_secrets(text: str) -> Iterator[tuple[int, int]]:
    """Yield the value of each XML element whose local name names a secret, or whose `key` or
    `name` attribute does (slice 45): its `value` attribute, or else its content up to the end
    tag, text or one CDATA section, unless it is a `param` or `typeparam` whose content holds
    several words (a documentation comment's); under an Authorization name, its credentials
    (`_named_secret`). The namespace prefix of an element or an attribute does not matter.

    Linear: the content of an element is read up to the next `<`, so the contents read never
    overlap; the end of a CDATA section is found once for every section that opens before it,
    and only the last section opened before it is read.
    """
    cdata_end = -1  # the end of the CDATA section found last, or len(text) when none is left
    cdata_open = -1  # the last CDATA section opened before `cdata_end`
    for match in _XML_START.finditer(text):
        local = match.group(2)
        named = local if names_secret(local) else None
        value: tuple[int, int] | None = None
        if match.group(3) is not None:
            for attribute in _XML_ATTRIBUTE.finditer(text, match.start(3), match.end(3)):
                group = 2 if attribute.group(2) is not None else 3
                if attribute.group(1).lower() == _XAML_NAME:
                    continue
                kind = attribute.group(1).rpartition(":")[2].lower()
                if kind in _XML_NAMING and named is None and names_secret(attribute.group(group)):
                    named = attribute.group(group)
                elif kind == _XML_VALUE:
                    value = attribute.span(group)
        if named is None:
            continue
        if value is not None:
            start, end = value
        elif match.group(4):
            continue
        else:
            start = match.end()
            while start < len(text) and text[start].isspace():
                start += 1
            if text.startswith(_CDATA_OPEN, start):
                start += len(_CDATA_OPEN)
                if cdata_end < start:
                    close = text.find(_CDATA_CLOSE, start)
                    cdata_end = close if close >= 0 else len(text)
                    cdata_open = text.rfind(_CDATA_OPEN, start, cdata_end)
                if cdata_end == len(text) or cdata_open >= start:
                    continue
                end, after = cdata_end, cdata_end + len(_CDATA_CLOSE)
            else:
                start = match.end()
                tag = text.find("<", start)
                end = after = tag if tag >= 0 else len(text)
            closing = _XML_END.match(text, after)
            if closing is None or closing.group(1) != match.group(1):
                continue
            if local.lower() in _XML_DOCUMENTATION and len(text[start:end].split()) > 1:
                continue
        yield from _named_secret(text, start, end, named)


def _scan_pem(text: str) -> Iterator[tuple[int, int]]:
    """Yield each private key block from its BEGIN line to the first END line after it, or,
    when no END line follows, to the end of its base64 chunks (`_pem_body_end`).

    Linear: once a BEGIN line has no END line after it, no later BEGIN line has one either, so
    the END line is searched for only until it is missing once.
    """
    position = 0
    end_lines_left = True
    while (begin := _PEM_BEGIN.search(text, position)) is not None:
        end = _PEM_END.search(text, begin.end()) if end_lines_left else None
        if end is not None:
            stop = end.end()
        else:
            end_lines_left = False
            stop = _pem_body_end(text, begin.end())
        yield begin.start(), stop
        position = stop


def _pem_body_end(text: str, position: int) -> int:
    """End of a key without END line: the header lines of an encrypted key and the blank line
    after them, then its base64 chunks.

    A chunk continues the key when it stands on the BEGIN line itself, when the chunk before it
    has a full line's length (on the same line or across one line break), or when it makes up
    its whole line after a line break. Anything else ends the key. Each character is read once.
    """
    end = position
    has_headers = False
    while (newline := _PEM_BREAK.match(text, end)) and (
        header := _PEM_HEADER.match(text, newline.end())
    ):
        end = header.end()
        has_headers = True
    cursor = end
    if (
        has_headers
        and (newline := _PEM_BREAK.match(text, cursor))
        and _PEM_BREAK.match(text, newline.end())
    ):
        cursor = newline.end()
    previous = 0  # the length of the last chunk taken
    on_begin_line = not has_headers  # a header runs to the end of its line
    while True:
        gap = _PEM_GAP.match(text, cursor)
        after_gap = gap.end() if gap else cursor
        if newline := _PEM_BREAK.match(text, after_gap):
            chunk = _PEM_CHUNK.match(text, newline.end())
            continues = chunk is not None and (
                _PEM_BODY_LINE.match(text, newline.end()) is not None
                or max(previous, chunk.end() - chunk.start()) >= _PEM_FULL_LINE
            )
        else:
            chunk = _PEM_CHUNK.match(text, after_gap)
            continues = chunk is not None and (on_begin_line or previous >= _PEM_FULL_LINE)
        if chunk is None or not continues:
            return end
        end = cursor = chunk.end()
        previous = chunk.end() - chunk.start()
        on_begin_line = False


class RuleDetector:
    """Finds structured identifiers with patterns plus checksum or library validation.

    Deterministic: the same text always yields the same spans, sorted by (start, end), and a span
    two rules report is reported once. Overlaps between rules are kept, and resolving them is the
    engine's job (it merges those of numbers, and absorbs the spans inside a URL into it), with
    one exception: when SECRET is enabled, an email whose @ ends the password of a URL is
    dropped, so the host stays, unless the password holds an @, a /, a ? or a #. A US SSN
    without hyphens is reported only in a text that names an SSN keyword, wherever
    the keyword is, and, through `detect_keyed`, in a value whose key names an SSN
    (`names_ssn`). A secret is also found by its name: the value of a field of the text whose
    name names a secret (`names_secret`), and, through `detect_keyed`, a value whose key names
    one. A key names an SSN or a secret when it does as written or decoded as the engine reads
    a text (architecture §4.6). Every rule reads the Unicode hyphens as "-", and the rules for
    numbers (IBAN, card, identifiers, phone numbers) read the dashes as "-" too; but for phone
    numbers, they also read each dash as a space. They also read a `+` between two letters or
    digits as a space, with the dashes read either way, phone numbers only between two digits
    and in a number that starts with a plus sign. A phone number is also found where it shares
    a run of digit groups with other numbers.
    """

    name = "rules"

    def __init__(
        self,
        *,
        enabled_types: Collection[str] = DEFAULT_RULE_TYPES,
        phone_regions: Sequence[str] = ("ES", "US"),
    ) -> None:
        enabled = frozenset(enabled_types)
        unknown = enabled - _RULE_TYPES
        if unknown:
            raise ValueError(
                f"{len(unknown)} unknown rule type(s) in enabled_types; "
                f"known types are {', '.join(sorted(_RULE_TYPES))}"
            )
        regions = tuple(_phone_region(region) for region in dict.fromkeys(phone_regions))
        if PHONE in enabled and not regions:
            raise ValueError("phone_regions must not be empty when PHONE is enabled")
        self._rules = tuple(rule for rule in _RULES if rule.entity_type in enabled)
        self._secrets = SECRET in enabled
        self._bare_ssns = NATIONAL_ID in enabled
        self._phone_regions = regions if PHONE in enabled else ()

    def detect_keyed(self, text: str, key: str) -> list[Span]:
        """The spans of `detect`, bare SSNs too when `key` names an SSN, and the secrets of the
        value under each reading of `key` that names a secret (`names_secret`): the key as
        written and decoded (`escapes.decode`)."""
        return self._detect(text, key)

    def detect(self, text: str) -> list[Span]:
        """Spans of every enabled rule, sorted by (start, end); every Unicode space is read as a
        space and every Unicode hyphen as "-", and the rules for numbers read every dash as "-"
        and, in other readings, every dash as a space, every `+` between two letters or digits as
        a space (phone numbers: between two digits, after a plus sign), and both at once, one
        character for one, which keeps the offsets."""
        return self._detect(text, None)

    def _detect(self, text: str, key: str | None) -> list[Span]:
        names = () if key is None else _key_names(key)
        text = text.translate(_PLAIN)
        numbers = text.translate(_DASHES)
        separated = text.translate(_DASH_SPACES)
        plus = _PLUS_SPACE.sub(" ", numbers)
        readings = [numbers]
        if separated != text:
            readings.append(separated)
        if plus != numbers:
            readings.append(plus)
            if separated != text:
                readings.append(_PLUS_SPACE.sub(" ", separated))
        plain, code = _without_marks(text)
        spans = [
            Span(start, end, rule.entity_type, rule.score, _SOURCE, PRIORITY_RULE)
            for rule in self._rules
            for start, end in (
                _scan_addresses(rule, text, plain)
                if rule.entity_type == EMAIL
                else _read(rule, readings if rule.entity_type in _NUMBER_TYPES else (text,))
            )
        ]
        if self._secrets:
            scanned = list(_scan_url_passwords(text))
            passwords = [(start, end) for start, end, _ in scanned]
            # The password and the host after it have the shape of an email address, which
            # would take the host with the password (slice 42). A password that holds an @, a /,
            # a ? or a # may have run past the URL's host to a later @, an address's: that
            # address is kept, and the engine replaces it with the password as one value; so is
            # one after a port and a separator, or after a user that holds a character a URL's
            # user does not (slice 44).
            ends = {
                end
                for start, end, listed in scanned
                if not listed
                and _URL_DELIMITERS.isdisjoint(text[start:end])
                and _PORT_LIKE.match(text, start, end) is None
            }
            spans = [
                span
                for span in spans
                if span.entity_type != EMAIL or text.find("@", span.start, span.end) not in ends
            ]
            spans.extend(
                Span(start, end, SECRET, _SECRET_SCORE, _SOURCE, PRIORITY_RULE)
                for start, end in itertools.chain(
                    _scan_pem(text), passwords, _scan_named_secrets(text, plain, code)
                )
            )
            # Read under each reading of the key that names a secret: two readings may name
            # different ones (`password` and an `Authorization` in full-width letters), and the
            # engine merges the secrets that overlap (slice 46, after the security review).
            spans.extend(
                Span(start, end, SECRET, _SECRET_SCORE, _SOURCE, PRIORITY_RULE)
                for name in names
                if names_secret(name)
                for start, end in _keyed_secret(text, name)
            )
        spans.extend(
            Span(start, end, PHONE, _PHONE_SCORE, _SOURCE, PRIORITY_RULE)
            for start, end in self._phones(text, numbers)
        )
        keyed = any(names_ssn(name) for name in names)
        if self._bare_ssns and (keyed or _SSN_KEYWORD.search(text) is not None):
            spans.extend(
                Span(start, end, NATIONAL_ID, _SSN_SCORE, _SOURCE, PRIORITY_RULE)
                for start, end in _read(_BARE_SSN, readings)
            )
        # Two rules may report one value (a Bearer token after an Authorization name): once.
        return sorted(dict.fromkeys(spans), key=lambda span: (span.start, span.end))

    def _phones(self, text: str, numbers: str) -> list[tuple[int, int]]:
        """The phone numbers of `numbers`, and those of its reading with each + between two
        digits as a space that start with a plus sign in `text`, each once, in order."""
        found = self._phone_offsets(numbers)
        plus = _PLUS_DIGIT_SPACE.sub(" ", numbers)
        if plus == numbers:
            return found
        signed = (
            offsets for offsets in self._phone_offsets(plus) if text[offsets[0]] in _PLUS_SIGNS
        )
        return sorted({*found, *signed})

    def _phone_offsets(self, text: str) -> list[tuple[int, int]]:
        """Numbers written with an international prefix (+ or the region's IDD) need only be
        valid; national numbers must also be grouped as their country writes them, so that
        digit groups such as "2013-015180" in an order code are not taken for a phone. The
        matcher reads a phone number and the digit groups next to it as one candidate, so every
        run it does not report whole is also searched window by window (slice 32)."""
        if not self._phone_regions:
            return []
        found = {
            offsets
            for region in self._phone_regions
            for offsets in _region_phones(text, region.code)
        }
        found.update(self._window_phones(text, frozenset(found)))
        return sorted(found)

    def _window_phones(
        self, text: str, whole: frozenset[tuple[int, int]]
    ) -> Iterator[tuple[int, int]]:
        """The longest phone number that starts at each digit group of every run not in
        `whole`, the search going on after each one found."""
        for run in _PHONE_RUN.finditer(text):
            if run.span() in whole:
                continue
            groups = [group.span() for group in _DIGIT_GROUP.finditer(text, *run.span())]
            index = 0
            while index < len(groups):
                found = self._longest_phone(text, run, groups[index:])
                if found is None:
                    index += 1
                    continue
                yield found
                while index < len(groups) and groups[index][0] < found[1]:
                    index += 1

    def _longest_phone(
        self, text: str, run: re.Match[str], groups: list[tuple[int, int]]
    ) -> tuple[int, int] | None:
        """The longest window that starts at the first of `groups` (with the plus signs and
        opening brackets written right before it) and holds a phone number."""
        first = groups[0][0]
        lead = first
        while lead > run.start() and text[lead - 1] in _PHONE_LEADS:
            lead -= 1
        plus = any(char in _PLUS_SIGNS for char in text[lead:first])
        digits = ""
        ends: list[tuple[int, int]] = []  # each window's end and digit count
        for start, end in groups:
            digits += text[start:end]
            if len(digits) > _PHONE_MAX_DIGITS:
                break
            ends.append((end, len(digits)))
        regions = [
            (region, plus or region.international_prefix.match(digits) is not None)
            for region in self._phone_regions
        ]
        for end, count in reversed(ends):
            for region, international in regions:
                if international or region.may_have(count):
                    window = text[lead:end]
                    if _valid(window, region.code) and (
                        found := _held(text, run, lead, first, end, region.code)
                    ):
                        return found
        return None


@dataclass(frozen=True, slots=True)
class _PhoneRegion:
    """A region of `phone_regions`: its code, the pattern of its international prefix, and the
    digit counts its national numbers are written with (None: any count)."""

    code: str
    international_prefix: re.Pattern[str]
    lengths: frozenset[int] | None

    def may_have(self, count: int) -> bool:
        """Whether a national number of the region may be written with `count` digits."""
        return self.lengths is None or count in self.lengths


def _phone_region(code: str) -> _PhoneRegion:
    metadata = phonenumbers.PhoneMetadata.metadata_for_region(code)
    if metadata is None:
        raise ValueError("phone_regions must contain only supported upper-case region codes")
    prefix = re.compile(metadata.international_prefix or r"(?!)")
    return _PhoneRegion(code, prefix, _national_lengths(metadata))


def _national_lengths(metadata: phonenumbers.PhoneMetadata) -> frozenset[int] | None:
    """The digit counts of a national number of the region: one of its possible lengths, alone,
    after its national prefix or after its country code; None, meaning any count, when it
    strips other prefixes when parsing (carrier codes) or lists no possible length."""
    general = metadata.general_desc
    possible = general.possible_length if general is not None else ()
    prefix = metadata.national_prefix
    if not possible or metadata.national_prefix_for_parsing not in (None, prefix):
        return None
    extras = {len(digits) for digits in ("", prefix or "", str(metadata.country_code or ""))}
    return frozenset(length + extra for length in possible for extra in extras)


def _held(
    text: str, run: re.Match[str], lead: int, first: int, end: int, region: str
) -> tuple[int, int] | None:
    """The window from `lead` to `end` if the matcher finds it whole as a phone number of
    `region`, or from a later start up to `first`, dropping its leading signs one at a time."""
    for start in range(lead, first + 1):
        # The matcher reads one character on each side: the text's where the window ends the
        # run, so that a run glued to a letter is rejected as it is today, else a line break.
        left = text[start - 1] if start == run.start() and start > 0 else "\n"
        right = text[end] if end == run.end() and end < len(text) else "\n"
        offset = start - len(left)
        if (start - offset, end - offset) in set(
            _region_phones(left + text[start:end] + right, region)
        ):
            return start, end
    return None


def _valid(window: str, region: str) -> bool:
    """Whether `window` parses as a valid number of `region`: a quick check before the matcher,
    which accepts no window that fails it."""
    try:
        number = phonenumbers.parse(window, region)
    except phonenumbers.NumberParseException:
        return False
    return phonenumbers.is_valid_number(number)


def _read(rule: _Rule, readings: Sequence[str]) -> list[tuple[int, int]]:
    """The offsets `rule` accepts in any of the readings of a text, each once, in order."""
    return list(dict.fromkeys(offsets for reading in readings for offsets in _scan(rule, reading)))


def _region_phones(text: str, region: str) -> Iterator[tuple[int, int]]:
    """Offsets of the phone numbers of `region` in `text`: grouped as the region writes them,
    or valid and written with an international prefix, each from its first sign or digit."""
    for match in _phone_matches(text, region, phonenumbers.Leniency.STRICT_GROUPING):
        yield _trimmed(match)
    for match in _phone_matches(text, region, phonenumbers.Leniency.VALID):
        if _has_international_prefix(match.raw_string, region):
            yield _trimmed(match)


def _trimmed(match: phonenumbers.PhoneNumberMatch) -> tuple[int, int]:
    """The match without the space the matcher keeps after a slash (`/ 612 345 678`) and
    without the opening brackets it keeps but the number does not close (`(612 345 678)`), so
    that the brackets around a value stay outside its placeholder (slice 32)."""
    raw = match.raw_string
    start = 0
    while start < len(raw) and (
        raw[start].isspace() or (raw[start] in _OPENING and _opened(raw[start:]) > 0)
    ):
        start += 1
    return match.start + start, match.end


def _opened(raw: str) -> int:
    """How many more opening brackets than closing ones `raw` holds."""
    return sum(raw.count(char) for char in _OPENING) - sum(raw.count(char) for char in _CLOSING)


def _phone_matches(
    text: str, region: str, leniency: int
) -> Iterator[phonenumbers.PhoneNumberMatch]:
    # The library gives up silently after max_tries invalid candidates (65535 by default),
    # which would leave later numbers in a long text undetected.
    return iter(
        phonenumbers.PhoneNumberMatcher(text, region, leniency=leniency, max_tries=sys.maxsize)
    )


def _has_international_prefix(raw: str, region: str) -> bool:
    # The matcher clears the country code source of the numbers it returns, so parse again.
    number = phonenumbers.parse(raw, region, keep_raw_input=True)
    return number.country_code_source in _INTERNATIONAL_SOURCES
