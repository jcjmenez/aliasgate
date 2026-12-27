import base64
import re
import string
import sys
import time
import unicodedata

import phonenumbers
import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from aliasgate.dashes import DASHES, HYPHENS
from aliasgate.detectors.checksums import es_cif_valid, es_dni_valid, luhn_valid, us_ssn_plausible
from aliasgate.detectors.rules import (
    _SPACES,
    DEFAULT_RULE_TYPES,
    RuleDetector,
    _keyed_secret,
    _national_lengths,
    _scan_fields,
    _scan_xml_secrets,
    _without_marks,
    names_secret,
    names_ssn,
)
from aliasgate.escapes import decode
from aliasgate.resolve import resolve_overlaps
from aliasgate.types import PRIORITY_RULE, Span
from test_forms import MATH_BOLD, full_width, mathematical

DETECTOR = RuleDetector()
WITH_URL = RuleDetector(enabled_types=DEFAULT_RULE_TYPES | {"URL"})

PEM_BEGIN = "-----BEGIN " + "PRIVATE KEY-----"
PEM_END = "-----END " + "PRIVATE KEY-----"
PEM_BODY = "QUJDREVGR0hJSktMTU5PUFFSU1RVVldY"
RSA_PEM_BEGIN = "-----BEGIN " + "RSA PRIVATE KEY-----"


def _pem(begin: str = PEM_BEGIN, end: str = PEM_END) -> str:
    return f"{begin}\n{PEM_BODY}\n{end}"


# Secret-shaped values are assembled at run time so that no credential-like literal exists in
# the source tree (docs/plan/README.md, "Secrets").
SECRETS = [
    "sk-" + "proj_" + "Ab1-" * 6,
    "gh" + "p_" + "a1B2" * 9,
    "gh" + "s_" + "Z9y8" * 10,
    "github" + "_pat_" + "11AB_" * 11,
    "AK" + "IA" + "Z2" * 8,
    "AS" + "IA" + "Q7" * 8,
    "xo" + "xb-" + "1234567890-abcdef",
    "ey" + "JhbGciOi" + ".ey" + "JzdWIiOi" + ".c2lnbmF0dXJl",
    _pem(),
    _pem("-----BEGIN " + "RSA PRIVATE KEY-----", "-----END " + "RSA PRIVATE KEY-----"),
    "sk" + "_live_" + "51H" + "Ab1x" * 6,
    "sk" + "_test_" + "Ab1x" * 6,
    "rk" + "_live_" + "Ab1x" * 6,
    "rk" + "_test_" + "Ab1x" * 6,
    "sk" + "_org_live_" + "Ab1x" * 6,
    "wh" + "sec_" + "Ab1x" * 8,
    "AI" + "za" + "Sy" + "Ab1x" * 8 + "_",
    "hf" + "_" + "AbCx" * 8 + "Yz",
    "hf" + "_oauth_" + "Ab1x" * 6,
    "gl" + "pat-" + "Ab1x_" * 4,
    "gl" + "dt-" + "Ab1x" * 5,
]

VALID = [
    ("EMAIL", "juan.perez@example.com"),
    ("EMAIL", "a.b+tag@mail.example.org"),
    ("EMAIL", "jos\u00e9@example.com"),
    ("EMAIL", "jose\u0301@example.com"),
    ("EMAIL", "o'connor@example.com"),
    ("EMAIL", "n\u00fa\u00f1ez@example.org"),
    ("EMAIL", "juan@b\u00fccher.example"),
    ("IBAN", "ES91 2100 0418 4502 0005 1332"),
    ("IBAN", "ES9121000418450200051332"),
    ("IBAN", "DE89 3704 0044 0532 0130 00"),
    ("IBAN", "GB82 WEST 1234 5698 7654 32"),
    ("CREDIT_CARD", "4111 1111 1111 1111"),
    ("CREDIT_CARD", "5555-5555-5555-4444"),
    ("CREDIT_CARD", "378282246310005"),
    ("NATIONAL_ID", "12345678Z"),
    ("NATIONAL_ID", "X1234567L"),
    ("NATIONAL_ID", "078-05-1120"),
    ("NATIONAL_ID", "12.345.678-Z"),
    ("NATIONAL_ID", "12.345.678Z"),
    ("NATIONAL_ID", "12.345.678 Z"),
    ("NATIONAL_ID", "X-1.234.567-L"),
    ("NATIONAL_ID", "X1.234.567L"),
    ("TAX_ID", "A58818501"),
    ("TAX_ID", "B-58818501"),
    ("TAX_ID", "B 58818501"),
    ("TAX_ID", "B-58.818.501"),
    ("TAX_ID", "P-2800000H"),
    ("PHONE", "+34 612 345 678"),
    ("PHONE", "+1 415 555 2671"),
    ("IP_ADDRESS", "192.0.2.44"),
    ("IP_ADDRESS", "2001:db8::8a2e:370:7334"),
    *(("SECRET", secret) for secret in SECRETS),
]

INVALID = [
    ("EMAIL", "juan.perez@"),
    ("EMAIL", "@example.com"),
    ("IBAN", "ES91 2100 0418 4502 0005 1333"),
    ("CREDIT_CARD", "4111 1111 1111 1112"),
    ("NATIONAL_ID", "12345678A"),
    ("NATIONAL_ID", "X1234567A"),
    ("NATIONAL_ID", "000-12-3456"),
    ("NATIONAL_ID", "666-12-3456"),
    ("NATIONAL_ID", "900-12-3456"),
    ("TAX_ID", "A58818502"),
    ("TAX_ID", "B-58818502"),
    ("TAX_ID", "B-58.818.502"),
    ("NATIONAL_ID", "12.345.678-A"),
    ("NATIONAL_ID", "X-1.234.567-A"),
    ("PHONE", "+34 12"),
    ("PHONE", "12345"),
    ("IP_ADDRESS", "999.1.1.1"),
]

NO_IDENTIFIERS = [
    "La reunión del 12/05/2024 se aplazó hasta nuevo aviso.",
    "El presupuesto total asciende a 1.250,00 € para el año 2025.",
    "Hemos recibido 37 solicitudes durante el primer trimestre de 2024.",
    "El pedido 4521 saldrá del almacén el lunes a las 10:30.",
    "La tasa de conversión subió un 3,5 % respecto al mes anterior.",
    "The meeting on 12/05/2024 was moved to next week.",
    "Our budget for 2025 is $1,250.00 per team member.",
    "We published task-specific-fine-tuning recipes in version 2.3.",
    "Please review the report before 5:30 pm on Friday.",
    "Revenue grew 12% year over year, reaching 4.5 million in Q3 2024.",
    "Order ORD-2013-015180 and invoice 2024-001234 were paid.",
    "The ISBN of the book is 978-0-00-000004-0.",
]


def _found(detector: RuleDetector, text: str, entity_type: str | None = None) -> list[str]:
    return [
        text[span.start : span.end]
        for span in detector.detect(text)
        if entity_type is None or span.entity_type == entity_type
    ]


@pytest.mark.parametrize(
    ("entity_type", "value"), VALID, ids=[f"{t}-{i}" for i, (t, _) in enumerate(VALID)]
)
def test_valid_vector_in_a_sentence_yields_one_span_with_the_exact_surface(
    entity_type: str, value: str
) -> None:
    assert _found(DETECTOR, f"Contact: {value}.", entity_type) == [value]


@pytest.mark.parametrize(
    ("entity_type", "value"), INVALID, ids=[f"{t}-{i}" for i, (t, _) in enumerate(INVALID)]
)
def test_invalid_vector_yields_no_span_of_its_type(entity_type: str, value: str) -> None:
    assert _found(DETECTOR, f"Contact: {value}.", entity_type) == []


def test_spans_carry_source_priority_and_the_rule_score() -> None:
    text = "Mail juan.perez@example.com, SSN 078-05-1120, IP 192.0.2.44, tel +34 612 345 678."
    scores = {span.entity_type: span.score for span in DETECTOR.detect(text)}
    assert scores == {"EMAIL": 1.0, "NATIONAL_ID": 0.95, "IP_ADDRESS": 0.9, "PHONE": 0.9}
    assert all(
        (span.source, span.priority) == ("rules", PRIORITY_RULE) for span in DETECTOR.detect(text)
    )


@pytest.mark.parametrize(
    ("entity_type", "value"),
    [("CREDIT_CARD", "4111111111111112"), ("IBAN", "ES9121000418450200051333")],
)
def test_rejected_candidate_without_separators_yields_no_span(entity_type: str, value: str) -> None:
    assert _found(DETECTOR, f"Contact: {value}.", entity_type) == []


def test_email_iban_and_phone_in_one_text_yield_three_spans_with_correct_offsets() -> None:
    email, iban, phone = (
        "juan.perez@example.com",
        "ES91 2100 0418 4502 0005 1332",
        "+34 612 345 678",
    )
    text = f"Write to {email}, pay {iban} or call {phone}."
    expected = [
        Span(text.index(value), text.index(value) + len(value), entity_type, score, "rules", 60)
        for entity_type, value, score in [
            ("EMAIL", email, 1.0),
            ("IBAN", iban, 1.0),
            ("PHONE", phone, 0.9),
        ]
    ]
    assert DETECTOR.detect(text) == expected


def test_iban_followed_by_upper_case_words_detects_only_the_iban() -> None:
    text = "ES9121000418450200051332 IS MINE"
    assert DETECTOR.detect(text) == [Span(0, 24, "IBAN", 1.0, "rules", PRIORITY_RULE)]


def test_two_ibans_separated_by_a_space_are_both_detected() -> None:
    first, second = "ES91 2100 0418 4502 0005 1332", "GB82 WEST 1234 5698 7654 32"
    assert _found(DETECTOR, f"{first} {second}", "IBAN") == [first, second]


def test_iban_after_an_iban_shaped_word_is_detected() -> None:
    iban = "ES91 2100 0418 4502 0005 1332"
    assert _found(DETECTOR, f"Ref XX12 {iban}", "IBAN") == [iban]


@pytest.mark.parametrize(
    "text",
    [
        "Card 4111 1111 1111 1111 12/27",
        "Card 4111 1111 1111 1111 123",
        "Card 4111-1111-1111-1111-99",
    ],
    ids=["expiry", "cvv", "hyphenated-suffix"],
)
def test_card_followed_by_more_digit_groups_is_detected(text: str) -> None:
    assert [value.replace("-", " ") for value in _found(DETECTOR, text, "CREDIT_CARD")] == [
        "4111 1111 1111 1111"
    ]


def test_card_after_an_unrelated_digit_group_is_detected() -> None:
    assert _found(DETECTOR, "Ref 98 4111 1111 1111 1111", "CREDIT_CARD") == ["4111 1111 1111 1111"]


def test_digits_followed_by_a_word_are_not_a_national_id() -> None:
    assert _found(DETECTOR, "order 12345678 Zebra", "NATIONAL_ID") == []


def test_enabled_types_restricts_the_output() -> None:
    text = "juan.perez@example.com ES91 2100 0418 4502 0005 1332 +34 612 345 678 192.0.2.44"
    spans = RuleDetector(enabled_types={"EMAIL"}).detect(text)
    assert [(span.entity_type, text[span.start : span.end]) for span in spans] == [
        ("EMAIL", "juan.perez@example.com")
    ]


def test_url_is_off_by_default_and_excludes_trailing_punctuation_when_enabled() -> None:
    text = "See https://example.com/a?b=1."
    assert "URL" not in DEFAULT_RULE_TYPES
    assert _found(DETECTOR, text, "URL") == []
    assert _found(WITH_URL, text, "URL") == ["https://example.com/a?b=1"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Docs at http://example.org/x?!", "http://example.org/x"),
        ("(see https://example.com/path)", "https://example.com/path"),
        ('href="https://example.com/a"', "https://example.com/a"),
        ("Go to https://example.com/a;b, then", "https://example.com/a;b"),
    ],
)
def test_url_boundaries(text: str, expected: str) -> None:
    assert _found(WITH_URL, text, "URL") == [expected]


def test_unknown_type_in_enabled_types_raises_without_echoing_it() -> None:
    with pytest.raises(ValueError, match="unknown") as excinfo:
        RuleDetector(enabled_types={"EMAIL", "PASSPORT"})
    assert "PASSPORT" not in str(excinfo.value)


@pytest.mark.parametrize("regions", [(), ("XX",), "ES"], ids=["empty", "unknown", "bare-string"])
def test_invalid_phone_regions_raise(regions: tuple[str, ...]) -> None:
    with pytest.raises(ValueError, match="region"):
        RuleDetector(phone_regions=regions)


def test_phone_regions_may_be_empty_when_phone_is_disabled() -> None:
    detector = RuleDetector(enabled_types={"EMAIL"}, phone_regions=())
    assert _found(detector, "Call 612 345 678 or juan.perez@example.com") == [
        "juan.perez@example.com"
    ]


def test_national_phone_format_needs_the_region() -> None:
    text = "Call 612 345 678 now"
    assert _found(RuleDetector(phone_regions=("ES",)), text, "PHONE") == ["612 345 678"]
    assert _found(RuleDetector(phone_regions=("US",)), text, "PHONE") == []


def test_phone_is_found_after_more_invalid_candidates_than_the_library_default_budget() -> None:
    text = "1;" * 70_000 + " +34 612 345 678"
    detector = RuleDetector(enabled_types={"PHONE"}, phone_regions=("ES",))
    assert _found(detector, text) == ["+34 612 345 678"]


def test_pem_block_spanning_three_lines_is_one_secret() -> None:
    pem = _pem()
    text = f"key:\n{pem}\nthanks"
    assert pem.count("\n") == 2
    assert _found(DETECTOR, text) == [pem]


def test_each_pem_block_ends_at_its_own_end_line() -> None:
    text = f"{_pem()}\nbetween\n{_pem()}"
    assert _found(DETECTOR, text, "SECRET") == [_pem(), _pem()]


def test_pem_key_without_end_line_is_a_secret_up_to_its_last_base64_line() -> None:
    # Slice 14 reverses the v0.2.0 expectation, which forwarded such a key unchanged.
    assert _found(DETECTOR, f"{PEM_BEGIN}\n{PEM_BODY}\n", "SECRET") == [f"{PEM_BEGIN}\n{PEM_BODY}"]


@pytest.mark.parametrize(
    "text",
    [
        "task-specific-fine-tuning-approach",
        "risk-assessment-framework-v2",
        "desk-sharing_policy_2024",
    ],
)
def test_key_prefix_inside_a_word_is_not_a_secret(text: str) -> None:
    assert _found(DETECTOR, text, "SECRET") == []


@pytest.mark.parametrize(
    "text",
    [
        "Use std::vector in C++.",
        "map :: Int -> Int",
        "Doors open at 10:30:45.",
        "MAC 00:1A:2B:3C:4D:5E",
        "Version 1.2.3.4.5 is out.",
        "Ratio 1:2:3 and A:B:C",
    ],
)
def test_ip_lookalikes_are_not_ip_addresses(text: str) -> None:
    assert _found(DETECTOR, text, "IP_ADDRESS") == []


@pytest.mark.parametrize(
    "value", ["::1", "fe80::1ff:fe23:4567:890a", "::ffff:192.0.2.1", "1:2:3:4:5:6:7::"]
)
def test_ipv6_forms_are_detected(value: str) -> None:
    assert value in _found(DETECTOR, f"Host {value}, ok", "IP_ADDRESS")


@pytest.mark.parametrize("text", NO_IDENTIFIERS)
def test_sentences_without_identifiers_produce_no_spans(text: str) -> None:
    assert DETECTOR.detect(text) == []
    assert WITH_URL.detect(text) == []


def test_detect_is_deterministic() -> None:
    text = " ".join(value for _, value in VALID)
    assert DETECTOR.detect(text) == DETECTOR.detect(text)


@pytest.mark.parametrize(
    ("entity_type", "text"),
    [
        # The two cases that were quadratic with the starting-point patterns are sized so that a
        # regression takes well over the bound (about 30 s locally, longer in CI).
        ("EMAIL", "%" * 300_000),
        ("EMAIL", "a." * 50_000),
        ("EMAIL", "a@" * 50_000),
        ("EMAIL", "a'" * 50_000),
        ("EMAIL", "\u00e9." * 50_000),
        ("EMAIL", "\u00e9@" * 50_000),
        # Validated rules retry every candidate start, so they get smaller inputs.
        ("IBAN", "ES12 " * 8_000),
        # The letters and digits glued after an IBAN are read once per start (slice 38).
        ("IBAN", (" ES12 3456 7890 " + "a" * 1_000) * 100),
        ("IBAN", (" ZZ12 3456 7890 " + "a" * 1_000) * 100),
        ("IBAN", "de12 " * 7 + "de12" + "a" * 100_000),
        ("IBAN", "es12 " * 20_000),
        ("IBAN", "ES12" + "a" * 100_000),
        ("CREDIT_CARD", "1 " * 20_000),
        ("CREDIT_CARD", "1-" * 20_000),
        ("NATIONAL_ID", "12.345." * 20_000),
        ("NATIONAL_ID", "ssn " * 30_000),
        ("NATIONAL_ID", "SSN" + " " * 100_000),
        ("TAX_ID", "B-58.818." * 20_000),
        ("IP_ADDRESS", "1." * 50_000),
        ("IP_ADDRESS", "a:" * 50_000),
        ("SECRET", (PEM_BEGIN + "\n") * 24_000),
        # Sized so that searching for an END line again after every BEGIN line, which is
        # quadratic, takes over a minute locally.
        ("SECRET", (PEM_BEGIN + "\n") * 100_000),
        ("SECRET", PEM_BEGIN + "\nA" * 100_000),
        ("SECRET", (PEM_BEGIN + "\nAAAA ") * 20_000),
        ("SECRET", PEM_BEGIN + (" " + "A" * 64) * 30_000),
        ("SECRET", (PEM_BEGIN + " AAAA ") * 50_000),
        ("SECRET", PEM_BEGIN + ("\n" + "A" * 64 + " " + "A" * 64) * 20_000),
        ("NATIONAL_ID", "SSN " + " 078051120" * 100_000),
        ("CREDIT_CARD", "1+" * 10_000),
        ("CREDIT_CARD", "1\u20131+" * 5_000),
        ("SECRET", "sk-" * 33_000),
        ("SECRET", "ey" + "J." * 50_000),
        ("SECRET", "a://b:" * 20_000),
        ("SECRET", "a://:" * 25_000),
        ("SECRET", "a://b:" * 20_000 + "@h"),
        # Slice 44: a user that holds an @, and the reading of a URL parser.
        ("SECRET", "a://b@" * 20_000),
        ("SECRET", "a://" + "@" * 100_000),
        ("SECRET", "a://b@c:" * 15_000),
        ("SECRET", "a://b:" + "/@" * 50_000),
        ("SECRET", "a://b:c@d/" * 10_000),
        ("SECRET", "a://@a:" * 15_000),
        ("SECRET", "x://u@h:" + "@#" * 50_000),
        ("SECRET", "a://b:" * 15_000 + "@h"),
        ("SECRET", "a://u@h:" * 12_000 + "@h"),
        ("SECRET", "a://b:x@" * 12_000),
        ("SECRET", "a://b:/" + "x@" * 50_000),
        ("SECRET", "a://b:x@;a://c:" * 7_000 + "y@h"),
        # The reading to the run's last @ once per run, not once per URL: per URL, it is quadratic.
        ("SECRET", "a://b:" * 60_000 + "@h"),
        ("SECRET", "a://b://" * 12_000 + "@h"),
        ("SECRET", "a://b;c:" * 12_000 + "@h"),
        ("SECRET", "a://" + "b;" * 50_000 + ":x@h"),
        ("SECRET", "a://b:" + "x@" * 50_000),
        ("SECRET", "p://u:p@" + "a@example.com " * 15_000),
        ("SECRET", "bearer " * 15_000),
        ("SECRET", "Bearer " + "." * 100_000),
        ("SECRET", ("bearer " + "a" * 15) * 5_000),
        ("SECRET", "Basic " + "A" * 100_000 + "==="),
        ("SECRET", "glpat-" + "a" * 20 + ".a" * 50_000),
        ("SECRET", "AIza" * 25_000),
        # Slice 43: sized so that looking for the end of a value again from each name, which is
        # quadratic, takes over 15 s locally.
        ("SECRET", "password=" * 30_000),
        ("SECRET", "token=x(" * 30_000),
        ("SECRET", "password={" * 300_000),
        ("SECRET", "password={a}b" * 30_000),
        ("SECRET", 'password="' * 30_000),
        ("SECRET", '"password": "' * 20_000),
        ("SECRET", ("password=" + "'" * 3) * 25_000),
        ("SECRET", "Authorization: Token " * 15_000),
        ("SECRET", "<password>a" * 30_000),
        # Slice 45: XML start tags, attributes and CDATA sections that never close.
        # Sized so that finding the end of a CDATA section again from each opening, which is
        # quadratic, takes about 50 s locally (found by the mutation check).
        ("SECRET", "<password><![CDATA[" * 100_000),
        ("SECRET", "<password><![CDATA[" * 100_000 + "]]></password>"),
        ("SECRET", "<password><![CDATA[a]]>" * 30_000),
        ("SECRET", "<password a" * 30_000),
        ("SECRET", '<add key="password" value="' * 30_000),
        ("SECRET", "<add" + " a='\"" * 60_000 + ">"),
        ("SECRET", "<add" + " a" * 200_000 + ">"),
        ("SECRET", "<a:b:c" * 60_000),
        ("SECRET", "<password>a</password " * 40_000),
        ("SECRET", "<password>" + " " * 400_000),
        ("SECRET", "Authorization: Token " + "A" * 400_000),
        ("SECRET", "token: a1 " * 30_000),
        ("SECRET", "token=***" + ":token=***" * 60_000),
        # Braced values that share one closing brace (found by the second security review).
        ("SECRET", "password={" * 300_000 + "***}"),
        ("SECRET", "pwd={/" * 100_000 + "}"),
        ("SECRET", "token={x:" * 100_000 + '}"'),
        ("SECRET", "token={x[" * 100_000 + '}"'),
        ("URL", "http://" * 15_000),
    ],
    ids=lambda value: value if len(value) < 20 else repr(value[:6]),
)
def test_adversarial_input_is_scanned_in_linear_time(entity_type: str, text: str) -> None:
    detector = RuleDetector(enabled_types={entity_type}, phone_regions=())
    started = time.perf_counter()
    detector.detect(text)
    # Linear scanning takes at most about 2 s here on a slow CI runner with coverage tracing (the
    # card cases); a quadratic scan takes over 30 s. The bound sits between the two.
    assert time.perf_counter() - started < 15.0


_PIECES = st.sampled_from(
    [value for _, value in VALID + INVALID]
    + [" ", ".", "-", "\n", "@", ":", "'", "\u00e9", "SSN ", PEM_BEGIN, "\\n", "https://"]
    + ["Bearer ", "Basic ", base64.b64encode(b"Aladdin:open sesame").decode(), "#", "/", "://"]
    + ["postgres://app:"]
)
_TEXTS = st.one_of(st.text(), st.lists(_PIECES | st.text(max_size=3), max_size=8).map("".join))


@given(_TEXTS)
def test_detect_returns_well_formed_sorted_spans_for_arbitrary_text(text: str) -> None:
    spans = WITH_URL.detect(text)
    assert spans == sorted(spans, key=lambda span: (span.start, span.end))
    for span in spans:
        assert 0 <= span.start < span.end <= len(text)
        assert (span.source, span.priority) == ("rules", PRIORITY_RULE)
        assert span.entity_type in DEFAULT_RULE_TYPES | {"URL"}


# Found in slice 11, with the evaluation corpus -----------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "es91 2100 0418 4502 0005 1332",
        "es9121000418450200051332",
        "gb82 west 1234 5698 7654 32",
        "De89 3704 0044 0532 0130 00",
    ],
)
def test_iban_in_lower_or_mixed_case_is_detected(value: str) -> None:
    assert _found(DETECTOR, f"Contact: {value}.", "IBAN") == [value]


def test_lower_case_iban_with_wrong_checksum_is_not_detected() -> None:
    assert _found(DETECTOR, "Contact: es91 2100 0418 4502 0005 1333.", "IBAN") == []


def test_lower_case_words_after_a_lower_case_iban_are_not_part_of_it() -> None:
    text = "es91 2100 0418 4502 0005 1332 para pagar esto"
    assert _found(DETECTOR, text, "IBAN") == ["es91 2100 0418 4502 0005 1332"]


def test_iban_shaped_lower_case_words_are_not_an_iban() -> None:
    assert _found(DETECTOR, "ab12 this that with them", "IBAN") == []


@pytest.mark.parametrize("isbn", ["978-0-00-000004-0", "9790000000049", "979 0 00 000004 9"])
def test_isbn_13_that_passes_luhn_is_not_a_card(isbn: str) -> None:
    assert luhn_valid(isbn)
    assert _found(DETECTOR, f"ISBN {isbn}.", "CREDIT_CARD") == []


@pytest.mark.parametrize("value", ["4222222222222", "9780000000000007"])
def test_other_13_digit_cards_and_long_cards_with_an_isbn_prefix_are_cards(value: str) -> None:
    assert _found(DETECTOR, f"Card {value}.", "CREDIT_CARD") == [value]


@pytest.mark.parametrize(
    ("region", "text"),
    [
        ("US", "Order ORD-2013-015180 has shipped."),
        ("US", "Factura 2024-001234 pagada."),
        ("US", "Call 415 55 52 671 now"),
        ("ES", "Llama al 6123 456 78 ya"),
    ],
)
def test_national_number_grouped_against_its_country_format_is_not_a_phone(
    region: str, text: str
) -> None:
    detector = RuleDetector(enabled_types={"PHONE"}, phone_regions=(region,))
    assert detector.detect(text) == []


@pytest.mark.parametrize(
    ("region", "value"),
    [
        ("ES", "612 345 678"),
        ("ES", "612 34 56 78"),
        ("ES", "612-345-678"),
        ("ES", "612.34.56.78"),
        ("ES", "612345678"),
        ("ES", "91 123 45 67"),
        ("ES", "911 234 567"),
        ("US", "(415) 555-2671"),
        ("US", "(415)555-2671"),
        ("US", "415-555-2671"),
        ("US", "415.555.2671"),
        ("US", "415 555 2671"),
        ("US", "4155552671"),
        ("US", "1-415-555-2671"),
    ],
)
def test_national_number_grouped_as_its_country_writes_it_is_a_phone(
    region: str, value: str
) -> None:
    detector = RuleDetector(enabled_types={"PHONE"}, phone_regions=(region,))
    assert _found(detector, f"Tel {value} ok") == [value]


@pytest.mark.parametrize(
    ("region", "value"),
    [
        ("ES", "+33 123 456 789"),
        ("ES", "+34 61 234 56 78"),
        ("ES", "+49 3012 345678"),
        ("ES", "0034 6123 45678"),
        ("ES", "+1 415 5552671"),
        ("US", "011 33 123 456 789"),
    ],
)
def test_number_with_an_international_prefix_is_a_phone_in_any_grouping(
    region: str, value: str
) -> None:
    detector = RuleDetector(enabled_types={"PHONE"}, phone_regions=(region,))
    assert _found(detector, f"Tel {value} ok") == [value]


# Slice 14: rule coverage gaps -------------------------------------------------------------------


@pytest.mark.parametrize("text", ["9.12.345.678-Z", "112.345.678-Z", "12.3456.78-Z"])
def test_digits_inside_a_longer_dotted_number_are_not_a_national_id(text: str) -> None:
    assert _found(DETECTOR, f"Ref {text} ok", "NATIONAL_ID") == []


@pytest.mark.parametrize("text", ["B-58.818.501.2", "B-5881.8501"])
def test_cif_with_dots_elsewhere_is_not_a_tax_id(text: str) -> None:
    assert _found(DETECTOR, f"Ref {text} ok", "TAX_ID") == []


@given(st.integers(0, 99_999_999), st.sampled_from(string.ascii_uppercase))
def test_dotted_dni_with_a_hyphen_is_detected_only_with_its_control_letter(
    number: int, letter: str
) -> None:
    digits = f"{number:08d}"
    value = f"{digits[:2]}.{digits[2:5]}.{digits[5:]}-{letter}"
    expected = [value] if es_dni_valid(digits + letter) else []
    assert _found(DETECTOR, f"DNI {value}.", "NATIONAL_ID") == expected


@given(
    st.integers(0, 9_999_999),
    st.sampled_from("ABCDEFGHJNPQRSUVW"),
    st.sampled_from(["", "-", " "]),
)
def test_cif_with_its_control_digit_is_detected_in_every_written_form(
    number: int, letter: str, separator: str
) -> None:
    digits = f"{number:07d}"
    control = next(digit for digit in string.digits if es_cif_valid(letter + digits + digit))
    plain = digits + control
    for value in (
        f"{letter}{separator}{plain}",
        f"{letter}{separator}{plain[:2]}.{plain[2:5]}.{plain[5:]}",
    ):
        assert _found(DETECTOR, f"CIF {value}.", "TAX_ID") == [value]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Write to 'juan.perez@example.com' now", "juan.perez@example.com"),
        ("See juan.perez@example.com's inbox", "juan.perez@example.com"),
    ],
)
def test_quotes_and_apostrophes_around_an_email_are_not_part_of_it(
    text: str, expected: str
) -> None:
    assert _found(DETECTOR, text, "EMAIL") == [expected]


@pytest.mark.parametrize("text", ["Write to '@example.com", "Write to o'@example.com"])
def test_apostrophe_at_the_end_of_a_local_part_is_not_an_email(text: str) -> None:
    assert _found(DETECTOR, text, "EMAIL") == []


def test_email_between_words_of_a_script_written_without_spaces_is_detected() -> None:
    text = "\u30e1\u30fc\u30eb\u306fjuan@example.com\u3067\u3059"
    (surface,) = _found(DETECTOR, text, "EMAIL")
    assert "juan@example.com" in surface


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("SSN: 078051120", "078051120"),
        ("SSN 078 05 1120", "078 05 1120"),
        ('{"ssn": "078051120"}', "078051120"),
        ("Social Security number of the client: 078051120", "078051120"),
        ("ss# 078051120", "078051120"),
        ("user_ssn=078051120", "078051120"),
        ("SSNs: 078051120", "078051120"),
        ("SSN" + " " * 25 + "078051120", "078051120"),
        # Slice 25 (decision 2): the keyword may be anywhere in the same text.
        ("SSN (2024): 078051120", "078051120"),
        ("SSN\n078051120", "078051120"),
        ("SSN" + " " * 26 + "078051120", "078051120"),
        ("| Name | SSN |\n|---|---|\n| Ana | 078051120 |", "078051120"),
        ("name,ssn\nAna,078051120\n", "078051120"),
        ("name\tSSN\nAna\t078 05 1120\n", "078 05 1120"),
        ("SSN:\n078051120", "078051120"),
        ("SSN of the customer whose account was opened: 078051120", "078051120"),
        ("078051120 is the SSN", "078051120"),
    ],
)
def test_ssn_without_hyphens_in_a_text_with_a_keyword_is_a_national_id(
    text: str, number: str
) -> None:
    spans = [span for span in DETECTOR.detect(text) if span.entity_type == "NATIONAL_ID"]
    assert [(text[span.start : span.end], span.score) for span in spans] == [(number, 0.95)]


@pytest.mark.parametrize(
    "text",
    [
        "078051120",
        "Order 078051120 shipped.\n| Name | Id |\n| Ana | 219099999 |",
        "classn 078051120",
        "ssnrecord 078051120",
        "SSN: 000051120",
        "SSN: 666051120",
        "SSN: 900051120",
        "SSN: 0780511201",
        "SSN: 078-051120",
    ],
)
def test_bare_nine_digits_without_a_keyword_in_the_same_text_are_not_a_national_id(
    text: str,
) -> None:
    assert _found(DETECTOR, text, "NATIONAL_ID") == []


def test_one_keyword_makes_every_bare_ssn_of_the_text_a_national_id() -> None:
    assert _found(DETECTOR, "SSNs: 078051120, 219099999", "NATIONAL_ID") == [
        "078051120",
        "219099999",
    ]
    text = "078051120 and 219 09 9999 are the SSNs; 123456789 is another."
    assert _found(DETECTOR, text, "NATIONAL_ID") == ["078051120", "219 09 9999", "123456789"]


def test_a_bare_ssn_keyword_counts_only_in_its_own_text() -> None:
    assert _found(DETECTOR, "ssn", "NATIONAL_ID") == []
    assert _found(DETECTOR, "078051120", "NATIONAL_ID") == []


def test_bare_ssns_are_not_reported_when_national_ids_are_disabled() -> None:
    detector = RuleDetector(enabled_types={"EMAIL"}, phone_regions=())
    assert detector.detect("SSN: 078051120, and a@example.org") == [
        Span(20, 33, "EMAIL", 1.0, "rules", PRIORITY_RULE)
    ]


_PLAUSIBLE_SSNS = st.builds(
    lambda area, group, serial: f"{area:03d}{group:02d}{serial:04d}",
    st.integers(1, 899).filter(lambda area: area != 666),
    st.integers(1, 99),
    st.integers(1, 9999),
)


@given(_PLAUSIBLE_SSNS)
def test_any_plausible_ssn_after_the_keyword_is_detected(digits: str) -> None:
    assert us_ssn_plausible(digits)
    assert _found(DETECTOR, f"SSN: {digits}", "NATIONAL_ID") == [digits]


# A US SSN without hyphens as the value of a key that names it (slice 35)

SSN_KEYS = [
    "ssn", "SSN", "Ssn", "customer_ssn", "customerSSN", "ssn_number", "ssnNumber",
    "social_security_number", "socialSecurityNumber", "SocialSecurityNumber",
    "social-security-number", "Social Security Number", "social_security", "SSN#", "SS#",
    "customerSSNs", "customerSsns", "ssnsOnFile",
]  # fmt: skip
OTHER_KEYS = [
    "order_id", "account", "zip", "id", "tax_id", "tin", "ss_number", "session", "classname",
    "assn", "",
]  # fmt: skip


def _keyed(detector: RuleDetector, text: str, key: str, entity_type: str) -> list[str]:
    return [
        text[span.start : span.end]
        for span in detector.detect_keyed(text, key)
        if span.entity_type == entity_type
    ]


@pytest.mark.parametrize("key", SSN_KEYS)
def test_a_key_whose_words_name_an_ssn_names_an_ssn(key: str) -> None:
    assert names_ssn(key)


@pytest.mark.parametrize("key", OTHER_KEYS)
def test_a_key_whose_words_name_no_ssn_does_not_name_one(key: str) -> None:
    assert not names_ssn(key)


@pytest.mark.parametrize("key", SSN_KEYS)
@pytest.mark.parametrize("value", ["078051120", "078 05 1120"])
def test_a_bare_ssn_under_a_key_that_names_an_ssn_is_a_national_id(key: str, value: str) -> None:
    spans = [
        span for span in DETECTOR.detect_keyed(value, key) if span.entity_type == "NATIONAL_ID"
    ]
    assert [(value[span.start : span.end], span.score) for span in spans] == [(value, 0.95)]


@pytest.mark.parametrize("key", OTHER_KEYS)
@pytest.mark.parametrize(
    "text", ["078051120", "078-05-1120", "SSN: 078051120", "4111 1111 1111 1111", "x"]
)
def test_under_a_key_that_names_no_ssn_the_spans_are_those_of_detect(key: str, text: str) -> None:
    assert DETECTOR.detect_keyed(text, key) == DETECTOR.detect(text)


@pytest.mark.parametrize("value", ["000051120", "666051120", "900051120", "0780511201"])
def test_an_implausible_number_under_an_ssn_key_is_not_a_national_id(value: str) -> None:
    assert _keyed(DETECTOR, value, "ssn", "NATIONAL_ID") == []


def test_the_last_four_digits_under_an_ssn_key_are_not_a_national_id() -> None:
    assert DETECTOR.detect_keyed("1120", "ssn_last4") == []


def test_a_hyphenated_ssn_is_a_national_id_under_any_key() -> None:
    for key in ("ssn", "order_id"):
        assert _keyed(DETECTOR, "078-05-1120", key, "NATIONAL_ID") == ["078-05-1120"]


def test_bare_ssns_under_an_ssn_key_are_not_reported_when_national_ids_are_disabled() -> None:
    detector = RuleDetector(enabled_types={"EMAIL"}, phone_regions=())
    assert detector.detect_keyed("078051120", "ssn") == []


_ZWSP, _SHY = chr(0x200B), chr(0x00AD)


def _key_forms(key: str, at: int) -> dict[str, str]:
    """The key written in each form the engine reads in a text (architecture §4.6): an invisible
    character before its character at `at`, all of it full-width or its letters in bold, that
    character as a percent escape, an HTML character reference or a JSON escape written as six
    characters, or a percent-encoded U+200B before it (slice 46)."""
    head, char, tail = key[:at], key[at], key[at + 1 :]
    return {
        "zwsp": head + _ZWSP + char + tail,
        "soft-hyphen": head + _SHY + char + tail,
        "full-width": full_width(key),
        "bold": mathematical(key, MATH_BOLD),
        "percent": f"{head}%{ord(char):02X}{tail}",
        "reference": f"{head}&#{ord(char)};{tail}",
        "json-escape": f"{head}{chr(92)}u{ord(char):04x}{tail}",
        "percent-zwsp": f"{head}%E2%80%8B{char}{tail}",
    }


_KEY_FORM_NAMES = sorted(_key_forms("ab", 1))


def _keys_in_a_form(keys: list[str]) -> st.SearchStrategy[str]:
    """A key of `keys` written in one of the forms of `_key_forms`, at a drawn position."""
    return st.sampled_from([key for key in keys if key]).flatmap(
        lambda key: st.builds(
            lambda at, form: _key_forms(key, at)[form],
            st.integers(0, len(key) - 1),
            st.sampled_from(_KEY_FORM_NAMES),
        )
    )


_KEYS = st.one_of(
    st.sampled_from(SSN_KEYS + OTHER_KEYS),
    _keys_in_a_form(SSN_KEYS + OTHER_KEYS),
    st.text(max_size=12),
)
_NUMBER_TEXTS = st.one_of(_PLAUSIBLE_SSNS, st.text(alphabet="0123456789 -SsNn:x", max_size=24))


@given(_NUMBER_TEXTS, _KEYS)
def test_detect_keyed_holds_every_span_of_detect_and_no_more_under_other_keys(
    text: str, key: str
) -> None:
    plain = DETECTOR.detect(text)
    keyed = DETECTOR.detect_keyed(text, key)
    assert set(plain) <= set(keyed)
    # Since slice 43 a key that names a secret adds its value, and since slice 46 a key names
    # one as written or decoded (both approved by the maintainer).
    readings = (key, decode(key).text)
    if not any(names_ssn(name) or names_secret(name) for name in readings):
        assert keyed == plain


@pytest.mark.parametrize("text", ["Ref 782-77-8477 on file", "Ref (782-77-8477) on file"])
def test_ssn_that_is_also_a_spanish_phone_is_resolved_as_a_national_id(text: str) -> None:
    spans = DETECTOR.detect(text)
    assert "PHONE" in {span.entity_type for span in spans}
    assert [
        (span.entity_type, text[span.start : span.end]) for span in resolve_overlaps(spans)
    ] == [("NATIONAL_ID", "782-77-8477")]


_URL_WITH_A_SECRET = "https://example.com/hook?key=" + "sk-" + "proj_" + "Ab1-" * 6


@pytest.mark.parametrize(
    ("url", "inside"),
    [
        (
            "https://example.com/reset?user=juan.perez@example.com&token=abc123",
            [("EMAIL", "juan.perez@example.com"), ("SECRET", "abc123")],
        ),
        ("https://juan:pw@example.com/x", [("SECRET", "pw")]),
        (_URL_WITH_A_SECRET, [("SECRET", _URL_WITH_A_SECRET.split("=")[1])]),
        ("http://192.0.2.44/status", [("IP_ADDRESS", "192.0.2.44")]),
        ("https://example.com/pay/4111-1111-1111-1111", [("CREDIT_CARD", "4111-1111-1111-1111")]),
    ],
    ids=["email", "credentials", "secret", "ip", "card"],
)
def test_rule_spans_inside_a_url_are_reported_when_url_is_enabled(
    url: str, inside: list[tuple[str, str]]
) -> None:
    # Since slice 44 (decision 3, approved by the maintainer) the rule detector reports the
    # values inside a URL: the engine absorbs them into the URL and keeps them as entities.
    text = f"See {url} now"
    found = [(span.entity_type, text[span.start : span.end]) for span in WITH_URL.detect(text)]
    assert sorted(found) == sorted([("URL", url), *inside])


def test_email_inside_a_url_is_an_email_when_url_is_disabled() -> None:
    text = "See https://example.com/reset?user=juan.perez@example.com&token=abc123 now"
    # Since slice 43 (decision 4, approved by the maintainer) the query's token is a secret.
    assert _found(DETECTOR, text) == ["juan.perez@example.com", "abc123"]


def test_value_that_only_partly_overlaps_a_url_still_wins_the_overlap() -> None:
    text = "Card at https://example.com/pay/4111 1111 1111 1111 now"
    spans = resolve_overlaps(WITH_URL.detect(text))
    assert [(span.entity_type, text[span.start : span.end]) for span in spans] == [
        ("CREDIT_CARD", "4111 1111 1111 1111")
    ]


_URL_TEXTS = st.lists(
    st.sampled_from(
        [
            "https://example.com/",
            "juan.perez@example.com",
            "192.0.2.44",
            "4111 1111 1111 1111",
            "4111-1111-1111-1111",
            "?u=",
            "&",
            "/",
            " ",
            "\n",
        ]
    ),
    max_size=10,
).map("".join)


@given(_URL_TEXTS)
def test_with_url_enabled_the_spans_are_those_without_it_and_the_urls(text: str) -> None:
    # Since slice 44 (decision 3, approved by the maintainer) no span inside a URL is dropped.
    with_url = WITH_URL.detect(text)
    others = [span for span in with_url if span.entity_type != "URL"]
    assert others == DETECTOR.detect(text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            f"{PEM_BEGIN}\n{PEM_BODY}\n{PEM_BODY}\nQUJD\nwhy does it fail?",
            f"{PEM_BEGIN}\n{PEM_BODY}\n{PEM_BODY}\nQUJD",
        ),
        (
            f"{PEM_BEGIN}\r\n{PEM_BODY}  \r\nQUJD\r\nThanks, bye",
            f"{PEM_BEGIN}\r\n{PEM_BODY}  \r\nQUJD",
        ),
        (
            f"{RSA_PEM_BEGIN}\nProc-Type: 4,ENCRYPTED\nDEK-Info: AES-128-CBC,0A1B2C3D\n\n"
            f"{PEM_BODY}\nQUJD==\n\nThanks",
            f"{RSA_PEM_BEGIN}\nProc-Type: 4,ENCRYPTED\nDEK-Info: AES-128-CBC,0A1B2C3D\n\n"
            f"{PEM_BODY}\nQUJD==",
        ),
        (
            '{"key": "' + PEM_BEGIN + "\\n" + PEM_BODY + "\\nQUJD\\/REVG" + '"}',
            PEM_BEGIN + "\\n" + PEM_BODY + "\\nQUJD\\/REVG",
        ),
        (f"{PEM_BEGIN}\nhello there\n{PEM_BODY}", PEM_BEGIN),
        (f"Key: {PEM_BEGIN}\n{PEM_BODY}", f"{PEM_BEGIN}\n{PEM_BODY}"),
    ],
    ids=["prose-after", "crlf", "encrypted-headers", "json-escaped", "prose-first", "end-of-text"],
)
def test_pem_key_without_end_line_ends_where_its_base64_lines_end(text: str, expected: str) -> None:
    assert _found(DETECTOR, text, "SECRET") == [expected]


def test_two_pem_keys_without_end_lines_are_two_secrets() -> None:
    text = f"{PEM_BEGIN}\n{PEM_BODY}\nsee above, and\n{PEM_BEGIN}\nQUJD"
    assert _found(DETECTOR, text, "SECRET") == [f"{PEM_BEGIN}\n{PEM_BODY}", f"{PEM_BEGIN}\nQUJD"]


def test_pem_begin_line_pairs_with_the_first_end_line_after_it() -> None:
    text = f"{PEM_BEGIN}\n{PEM_BODY}\nand the full one:\n{_pem()}"
    assert _found(DETECTOR, text, "SECRET") == [text]


# A key without END line joined on its BEGIN line (slice 25). Chunks are built at run time.
FULL_CHUNK = "QUJD" * 16  # 64 characters, a full PEM line
LAST_CHUNK = "QUJDREVGR0g="
CHUNKS = [FULL_CHUNK] * 6 + [LAST_CHUNK]


@pytest.mark.parametrize(
    "key",
    [
        PEM_BEGIN + " " + " ".join(CHUNKS),
        PEM_BEGIN + "\t" + "\t".join(CHUNKS),
        PEM_BEGIN + "  " + "   ".join(CHUNKS),
        PEM_BEGIN + "\n" + " ".join(CHUNKS),
        PEM_BEGIN + "\n" + FULL_CHUNK + " " + FULL_CHUNK + "\n" + " ".join(CHUNKS[2:]),
        PEM_BEGIN + "\\n" + " ".join(CHUNKS),
        RSA_PEM_BEGIN + " " + " ".join(CHUNKS),
    ],
)
def test_pem_key_without_end_line_joined_on_its_begin_line_is_one_secret(key: str) -> None:
    assert _found(DETECTOR, f"Key: {key} Thanks for the help", "SECRET") == [key]


@pytest.mark.parametrize(
    "key",
    [
        PEM_BEGIN + "".join(CHUNKS),
        PEM_BEGIN + " " + "".join(CHUNKS),
        PEM_BEGIN + " " + " ".join(CHUNKS[:3]),
    ],
)
def test_pem_key_without_end_line_ending_in_a_full_chunk_is_one_secret(key: str) -> None:
    assert _found(DETECTOR, f"Key: {key}", "SECRET") == [key]
    assert _found(DETECTOR, f"Key: {key}\n\nThanks", "SECRET") == [key]


def test_a_word_after_a_full_last_chunk_is_taken_with_the_key() -> None:
    key = f"{PEM_BEGIN} {FULL_CHUNK} {FULL_CHUNK}"
    assert _found(DETECTOR, f"{key} Thanks for the help", "SECRET") == [f"{key} Thanks"]
    one_chunk = PEM_BEGIN + "".join(CHUNKS)
    assert _found(DETECTOR, f"{one_chunk} ok then", "SECRET") == [f"{one_chunk} ok"]


def test_a_word_after_a_chunk_one_short_of_a_full_line_is_kept() -> None:
    key = f"{PEM_BEGIN} {FULL_CHUNK} {FULL_CHUNK[:63]}"
    assert _found(DETECTOR, f"{key} Thanks", "SECRET") == [key]


def test_a_word_right_after_a_begin_line_without_base64_is_taken_with_it() -> None:
    text = f"{PEM_BEGIN} please see the attached file"
    assert _found(DETECTOR, text, "SECRET") == [f"{PEM_BEGIN} please"]


def test_a_short_chunk_after_a_line_break_is_not_taken_when_its_line_goes_on() -> None:
    text = f"{PEM_BEGIN}\nhello there\n{FULL_CHUNK}"
    assert _found(DETECTOR, text, "SECRET") == [PEM_BEGIN]
    text = f"{PEM_BEGIN}\n{LAST_CHUNK} and more"
    assert _found(DETECTOR, text, "SECRET") == [PEM_BEGIN]


def test_a_full_chunk_after_a_line_break_starts_a_joined_body() -> None:
    text = f"{PEM_BEGIN}\n{FULL_CHUNK} {LAST_CHUNK} Thanks"
    assert _found(DETECTOR, text, "SECRET") == [f"{PEM_BEGIN}\n{FULL_CHUNK} {LAST_CHUNK}"]


def test_the_short_last_line_after_full_lines_is_taken_when_text_follows_it() -> None:
    body = f"{FULL_CHUNK}\n{FULL_CHUNK}\n{LAST_CHUNK}"
    text = f"{PEM_BEGIN}\n{body} Thanks for the help"
    assert _found(DETECTOR, text, "SECRET") == [f"{PEM_BEGIN}\n{body}"]


def test_encrypted_key_headers_are_read_as_before_with_joined_chunks_after_them() -> None:
    headers = "Proc-Type: 4,ENCRYPTED\nDEK-Info: AES-128-CBC,0A1B2C3D"
    key = f"{RSA_PEM_BEGIN}\n{headers}\n\n" + " ".join(CHUNKS)
    assert _found(DETECTOR, f"{key} Thanks", "SECRET") == [key]


def test_a_pem_key_with_an_end_line_and_joined_chunks_is_unchanged() -> None:
    key = f"{PEM_BEGIN} " + " ".join(CHUNKS) + f" {PEM_END}"
    assert _found(DETECTOR, f"Key: {key} Thanks", "SECRET") == [key]


def test_spaces_before_the_line_break_after_a_begin_line_do_not_end_the_key() -> None:
    key = f"{PEM_BEGIN}   \n{PEM_BODY}"
    assert _found(DETECTOR, f"{key}\n\nThanks", "SECRET") == [key]


# Unicode spaces between groups (slice 29) ---------------------------------------------------

_UNICODE_SPACES = ["\u00a0", "\u202f", "\u2009"]


@pytest.mark.parametrize("space", _UNICODE_SPACES, ids=["no-break", "narrow-no-break", "thin"])
@pytest.mark.parametrize(
    ("value", "entity_type"),
    [
        ("ES91 2100 0418 4502 0005 1332", "IBAN"),
        ("4111 1111 1111 1111", "CREDIT_CARD"),
        ("+34 612 345 678", "PHONE"),
        ("X 1234567 L", "NATIONAL_ID"),
    ],
)
def test_groups_separated_by_a_unicode_space_are_found_as_with_a_plain_space(
    space: str, value: str, entity_type: str
) -> None:
    plain = f"Ref: {value}, thanks."
    spaced = plain.replace(value, value.replace(" ", space))
    expected = [(span.start, span.end, span.entity_type) for span in DETECTOR.detect(plain)]
    assert (plain.index(value), plain.index(value) + len(value), entity_type) in expected
    assert [(span.start, span.end, span.entity_type) for span in DETECTOR.detect(spaced)] == (
        expected
    )


def test_the_unicode_spaces_read_as_spaces_are_the_zs_category_but_the_space() -> None:
    expected = {
        code
        for code in range(sys.maxunicode + 1)
        if code != 0x20 and unicodedata.category(chr(code)) == "Zs"
    }
    assert set(_SPACES) == expected
    assert set(_SPACES.values()) == {" "}


# Hyphens and dashes between groups (slice 30) ------------------------------------------------

_HYPHENS_AND_DASHES = HYPHENS + DASHES
_DASH_IDS = [f"U+{ord(char):04X}" for char in _HYPHENS_AND_DASHES]
_HYPHENATED = [
    ("078-05-1120", "NATIONAL_ID"),
    ("4111-1111-1111-1111", "CREDIT_CARD"),
    ("ES91-2100-0418-4502-0005-1332", "IBAN"),
    ("+34-612-345-678", "PHONE"),
    ("12345678-Z", "NATIONAL_ID"),
    ("X-1234567-L", "NATIONAL_ID"),
    ("A-58818501", "TAX_ID"),
]


def _typed_spans(text: str) -> list[tuple[int, int, str]]:
    return [(span.start, span.end, span.entity_type) for span in DETECTOR.detect(text)]


@pytest.mark.parametrize("char", _HYPHENS_AND_DASHES, ids=_DASH_IDS)
@pytest.mark.parametrize(("value", "entity_type"), _HYPHENATED)
def test_groups_joined_by_a_unicode_hyphen_or_dash_are_found_as_with_the_hyphen_minus(
    char: str, value: str, entity_type: str
) -> None:
    plain = f"Ref: {value}, thanks."
    expected = _typed_spans(plain)
    assert (plain.index(value), plain.index(value) + len(value), entity_type) in expected
    assert _typed_spans(plain.replace("-", char)) == expected


@pytest.mark.parametrize(
    "char", ["\u2010", "\u2011", "\uff0d"], ids=["hyphen", "nb-hyphen", "full"]
)
def test_an_email_with_a_unicode_hyphen_in_its_local_part_is_found_whole(char: str) -> None:
    email = f"ana{char}maria.lopez@example.org"
    assert _found(DETECTOR, f"Mail {email} today.", "EMAIL") == [email]


@pytest.mark.parametrize("char", ["\u2013", "\u2014"], ids=["en-dash", "em-dash"])
def test_an_email_with_a_dash_in_its_local_part_is_found_from_after_the_dash(char: str) -> None:
    text = f"Mail ana{char}maria.lopez@example.org today."
    assert _found(DETECTOR, text, "EMAIL") == ["maria.lopez@example.org"]


def test_an_em_dash_glued_to_an_email_in_prose_stays_outside_it() -> None:
    text = "Write to our team\u2014support@example.com\u2014for more."
    assert _found(DETECTOR, text, "EMAIL") == ["support@example.com"]


def test_an_em_dash_glued_to_a_key_in_prose_stays_outside_it() -> None:
    key = "sk-" + "Ab1x" * 6
    assert _found(DETECTOR, f"Use {key}\u2014don't share it.", "SECRET") == [key]


def test_an_iban_with_a_hyphen_before_every_group_is_found() -> None:
    iban = "ES91-2100-0418-4502-0005-1332"
    assert _found(DETECTOR, f"IBAN {iban}.", "IBAN") == [iban]


def test_an_iban_mixing_spaces_and_hyphens_is_not_found() -> None:
    assert _found(DETECTOR, "IBAN ES91 2100-0418-4502-0005-1332.", "IBAN") == []


def test_a_uuid_whose_first_groups_pass_the_iban_checksum_is_not_an_iban() -> None:
    # An optional hyphen before each group would take ea190b2a-5806-4a9d-8c31 for an IBAN.
    assert _found(DETECTOR, "id ea190b2a-5806-4a9d-8c31-406deea3d685 ok", "IBAN") == []


def test_an_iban_glued_to_words_by_hyphens_is_found_without_them() -> None:
    text = "Ref-ES91-2100-0418-4502-0005-1332-ok"
    assert _found(DETECTOR, text, "IBAN") == ["ES91-2100-0418-4502-0005-1332"]


_IBAN_ES = "ES91 2100 0418 4502 0005 1332"
_IBAN_DE = "DE89 3704 0044 0532 0130 00"
_IBAN_GB = "GB82 WEST 1234 5698 7654 32"


@pytest.mark.parametrize(
    ("text", "iban"),
    [
        # Each word passes the mod-97 check written after its IBAN (slice 38).
        (f"Datos: {_IBAN_ES} gracias", _IBAN_ES),
        ("Datos: ES91+2100+0418+4502+0005+1332+gracias", "ES91+2100+0418+4502+0005+1332"),
        (f"Titular: {_IBAN_ES} Ortiz", _IBAN_ES),
        (f"Titular: {_IBAN_DE} Leire", _IBAN_DE),
        (f"Titular: {_IBAN_GB} Amaia", _IBAN_GB),
    ],
)
def test_a_word_that_passes_the_check_after_an_iban_is_not_part_of_it(text: str, iban: str) -> None:
    assert _found(DETECTOR, text, "IBAN") == [iban]


@pytest.mark.parametrize(
    ("text", "iban"),
    [
        (f"Datos: {_IBAN_ES}hola", _IBAN_ES),
        # `Fecha` passes the mod-97 check glued to this IBAN: `main` took it with the IBAN.
        (f"Datos: {_IBAN_ES}Fecha: 2026-12-01", _IBAN_ES),
        (f"{_IBAN_ES}Beneficiario: Leire", _IBAN_ES),
        ("ES9121000418450200051332Ref", "ES9121000418450200051332"),
        ("es9121000418450200051332hola", "es9121000418450200051332"),
        ("ES91-2100-0418-4502-0005-1332Ref", "ES91-2100-0418-4502-0005-1332"),
        (f"Datos: {_IBAN_ES}99 ok", _IBAN_ES),
        (f"Datos: {_IBAN_ES} 7788 9900 ok", _IBAN_ES),
        ("DE89370400440532013000extraordinariamente", "DE89370400440532013000"),
    ],
)
def test_an_iban_of_a_registry_country_glued_to_letters_or_digits_is_found_at_its_length(
    text: str, iban: str
) -> None:
    assert _found(DETECTOR, text, "IBAN") == [iban]


def _iban(country: str, bban: str) -> str:
    remainder = int("".join(str(int(char, 36)) for char in bban + country + "00")) % 97
    return f"{country}{98 - remainder:02d}{bban}"


@pytest.mark.parametrize(
    ("bban_length", "found"), [(10, False), (11, True), (30, True), (31, False)]
)
def test_an_iban_outside_the_registry_keeps_the_length_range(bban_length: int, found: bool) -> None:
    iban = _iban("ZZ", "1" * bban_length)
    assert _found(DETECTOR, f"Ref {iban} ok", "IBAN") == ([iban] if found else [])


def test_an_iban_outside_the_registry_glued_to_a_word_is_not_found() -> None:
    assert _found(DETECTOR, f"Ref {_iban('ZZ', '1' * 16)}hola ok", "IBAN") == []


def test_an_iban_outside_the_registry_keeps_the_groups_it_had() -> None:
    # The check digits make `ZZkk34567890REF` pass: written with hyphens and `Ref` glued, it was
    # no candidate before slice 38, and it stays none; with a hyphen before `REF` it is found.
    iban = _iban("ZZ", "34567890REF")
    glued, grouped = f"{iban[:4]}-3456-7890Ref", f"{iban[:4]}-3456-7890-REF"
    assert _found(DETECTOR, f"Ref {glued} ok", "IBAN") == []
    assert _found(DETECTOR, f"Ref {grouped} ok", "IBAN") == [grouped]


@given(
    st.sampled_from([_IBAN_ES, _IBAN_DE, _IBAN_GB]),
    st.sampled_from([" ", "", "-"]),
    st.one_of(
        st.text(alphabet=string.ascii_letters + string.digits, max_size=40),
        st.text(alphabet=string.ascii_lowercase, min_size=1, max_size=12).map(" ".__add__),
    ),
)
def test_an_iban_followed_by_glued_letters_and_digits_or_a_word_is_found_over_its_own_range(
    iban: str, separator: str, after: str
) -> None:
    written = iban.replace(" ", separator)
    assert _found(DETECTOR, f"Ref {written}{after} ok", "IBAN") == [written]


@pytest.mark.parametrize(
    ("text", "entity_type", "value"),
    [
        ("SSN-078-05-1120", "NATIONAL_ID", "078-05-1120"),
        ("Ref 078-05-1120-ok", "NATIONAL_ID", "078-05-1120"),
        ("Visa-4111111111111111", "CREDIT_CARD", "4111111111111111"),
        ("Visa\u20134111111111111111", "CREDIT_CARD", "4111111111111111"),
        ("Card 4111-1111-1111-1111-", "CREDIT_CARD", "4111-1111-1111-1111"),
        ("SSN: 078051120-ok", "NATIONAL_ID", "078051120"),
        ("SSN: 078051120\u2013ok", "NATIONAL_ID", "078051120"),
    ],
)
def test_a_card_or_an_ssn_next_to_a_hyphen_and_a_letter_is_found(
    text: str, entity_type: str, value: str
) -> None:
    assert _found(DETECTOR, text, entity_type) == [value]


@pytest.mark.parametrize(
    ("text", "entity_type"),
    [
        ("Call 1-078-05-1120", "NATIONAL_ID"),
        ("Ref 078-05-1120-5", "NATIONAL_ID"),
        ("Batch 2024-4111111111111111", "CREDIT_CARD"),
        ("SSN: 078051120-5", "NATIONAL_ID"),
        # Read with each dash as a space, the SSN's own dashes are spaces too (slice 32).
        ("Ref 078\u201305\u20131120\u20135", "NATIONAL_ID"),
    ],
)
def test_a_card_or_an_ssn_next_to_a_hyphen_and_a_digit_is_not_found(
    text: str, entity_type: str
) -> None:
    assert _found(DETECTOR, text, entity_type) == []


def test_number_ranges_written_with_an_en_dash_are_not_replaced() -> None:
    assert DETECTOR.detect("Pages 12\u201334 and the range 2019\u20132024.") == []


_HYPHENATED_PIECES = st.sampled_from(
    [value for value, _ in _HYPHENATED]
    + ["ana-maria.lopez@example.org", "Ref-", "-ok", " - ", "SSN ", "and", " ", ", ", ":", "\n"]
)


@given(st.lists(_HYPHENATED_PIECES, min_size=1, max_size=6).map("".join), st.data())
def test_a_hyphen_minus_replaced_by_a_hyphen_or_a_dash_keeps_the_spans(
    text: str, data: st.DataObject
) -> None:
    count = text.count("-")
    dashes = data.draw(
        st.lists(st.sampled_from(_HYPHENS_AND_DASHES), min_size=count, max_size=count)
    )
    hyphens = data.draw(st.lists(st.sampled_from(HYPHENS), min_size=count, max_size=count))
    pieces = text.split("-")

    def joined(chars: list[str]) -> str:
        return pieces[0] + "".join(c + piece for c, piece in zip(chars, pieces[1:], strict=True))

    expected = _typed_spans(text)
    numbers = [span for span in expected if span[2] not in ("EMAIL", "SECRET")]
    # A dash may also separate two values (slice 32), so it keeps every span and may add some.
    with_dashes = _typed_spans(joined(dashes))
    assert all(span in with_dashes for span in numbers)
    assert _typed_spans(joined(hyphens)) == expected


# Values next to another number (slice 32) ------------------------------------------------------

ADJACENT_PHONES = [
    "+34 612 345 678",
    "612 345 678",
    "0034 612 345 678",
    "612 34 56 78",
    "+1 415 555 0123",
    "(415) 555-0123",
    "415-555-0123",
    "+44 20 7946 0123",
]
NEIGHBOURS = ["4111 1111 1111 1111", "12345678Z", "078-05-1120", "3", "2026", "28013", "100234"]
# The ways of the reproduction that lose the phone number on main: {p} is the phone number and
# {n} the other number.
LOST_ON_MAIN = [
    "{p} {n}",
    "{p}   {n}",
    "{p}\u00a0{n}",
    "({p}) {n}",
    "{p}\u2013{n}",
    "{p}\u2014{n}",
    "{p}\u2212{n}",
    "{p}-{n}",
    "{p}\u2010{n}",
    "{n} {p}",
    "{n}   {p}",
    "({n}) {p}",
    "{n}\u2013{p}",
    "{n}-{p}",
]


def _phones(detector: RuleDetector, text: str) -> list[tuple[int, int]]:
    return [(span.start, span.end) for span in detector.detect(text) if span.entity_type == "PHONE"]


@pytest.mark.parametrize("way", LOST_ON_MAIN)
@pytest.mark.parametrize("phone", ADJACENT_PHONES)
def test_a_phone_number_next_to_another_number_is_found_with_its_own_offsets(
    phone: str, way: str
) -> None:
    for neighbour in NEIGHBOURS:
        text = f"Contacto: {way.format(p=phone, n=neighbour)} gracias"
        start = text.index(phone)
        assert (start, start + len(phone)) in _phones(DETECTOR, text), text


@pytest.mark.parametrize(
    ("text", "phones"),
    [
        ("Contacto: 12 612 345 678 99 gracias", ["612 345 678"]),
        ("Contacto: 612 345 678 912 345 678 gracias", ["612 345 678", "912 345 678"]),
        ("Contacto: 34 612 345 678 4111 1111 1111 1111 gracias", ["34 612 345 678"]),
        ("Pedido 4521 612 345 678", ["612 345 678"]),
    ],
)
def test_phone_numbers_that_share_a_run_with_other_numbers_are_found(
    text: str, phones: list[str]
) -> None:
    assert _found(DETECTOR, text, "PHONE") == phones


@pytest.mark.parametrize("phone", ["+34 612 345 678", "(415) 555-0123", "612 34 56 78"])
def test_a_run_the_matcher_reads_whole_gives_one_span(phone: str) -> None:
    assert _found(DETECTOR, f"Tel {phone} ok", "PHONE") == [phone]


@pytest.mark.parametrize(
    ("text", "phone"),
    [
        ("Tel (612 345 678) ok", "612 345 678"),
        ("Tel (+34 612 345 678) 12345678Z", "+34 612 345 678"),
        ("Tel ((415) 555-0123) 3", "(415) 555-0123"),
        ("Tel [612 34 56 78] ok", "612 34 56 78"),
    ],
)
def test_a_phone_number_leaves_out_the_opening_brackets_it_does_not_close(
    text: str, phone: str
) -> None:
    assert _found(DETECTOR, text, "PHONE") == [phone]


def test_the_matchers_misaligned_phone_and_the_windows_phone_are_both_reported() -> None:
    text = "Contacto: 612 345 678\u2013100234 gracias"
    assert sorted(_found(DETECTOR, text, "PHONE")) == ["612 345 678", "678\u2013100234"]


def test_the_longest_window_that_holds_a_phone_number_wins() -> None:
    # Berlin numbers vary in length: +49 30 123456 is one too. The run as a whole is too long.
    text = "Tel +49 30 123456 7 00000000000 fin"
    assert _found(DETECTOR, text, "PHONE") == ["+49 30 123456 7"]


def test_a_number_the_matcher_finds_after_a_slash_starts_at_its_first_digit() -> None:
    text = "Contacto: +34 612 345 678 612 345 678 / 612 345 678 gracias"
    assert _found(DETECTOR, text, "PHONE") == ["+34 612 345 678", "612 345 678", "612 345 678"]


def test_a_run_glued_to_a_letter_gives_no_phone_number() -> None:
    assert _found(DETECTOR, "Ref612 345 678 4111 1111 1111 1111", "PHONE") == []


def test_a_run_glued_to_a_letter_on_its_right_gives_no_phone_number() -> None:
    # The matcher rejects "612 345 678abc" alone too.
    assert _found(DETECTOR, "Contacto: 3 612 345 678abc", "PHONE") == []


def test_a_window_the_matcher_finds_only_in_part_is_not_taken_whole() -> None:
    # 030123456 7 parses as a valid German number, but it splits a group of the number as
    # Germany writes it, so the matcher finds only 030123456, the shorter window.
    detector = RuleDetector(enabled_types={"PHONE"}, phone_regions=("DE",))
    assert _found(detector, "Tel 030123456 7 fin") == ["030123456"]


def test_a_national_number_grouped_against_its_format_next_to_a_number_is_not_a_phone() -> None:
    assert RuleDetector(phone_regions=("US",)).detect("Call 415 55 52 671 3 now") == []


def test_a_long_number_grouped_in_threes_may_hold_a_phone_number() -> None:
    # Decision 1 of slice 32: every run is searched, amounts included.
    assert _found(DETECTOR, "Total 13.712.345.678 euros", "PHONE") == ["712.345.678"]


@pytest.mark.parametrize(
    "text", ["Pages 12\u201334 and the range 2019\u20132024.", "Hoy 2026 12 05 08 30 ok"]
)
def test_ranges_dates_and_times_give_no_phone_number(text: str) -> None:
    assert DETECTOR.detect(text) == []


def _digits(text: str) -> int:
    return sum(char.isdigit() for char in text)


@pytest.mark.parametrize("region", sorted(phonenumbers.SUPPORTED_REGIONS))
def test_the_example_numbers_of_every_region_pass_the_digit_count_filter(region: str) -> None:
    metadata = phonenumbers.PhoneMetadata.metadata_for_region(region)
    assert metadata is not None
    lengths = _national_lengths(metadata)
    if lengths is None:
        return
    for number_type in range(phonenumbers.PhoneNumberType.UNKNOWN + 1):
        example = phonenumbers.example_number_for_type(region, number_type)
        if example is None:
            continue
        national = phonenumbers.national_significant_number(example)
        written = [
            phonenumbers.format_number(example, phonenumbers.PhoneNumberFormat.NATIONAL),
            national,
            f"{example.country_code}{national}",
        ]
        if metadata.national_prefix:
            written.append(metadata.national_prefix + national)
        assert all(_digits(form) in lengths for form in written), (region, number_type)


@pytest.mark.parametrize(
    "text",
    [
        "1 " * 10_000,
        "1-" * 10_000,
        "1\u2013" * 10_000,
        "12 " * 10_000,
        "612 345 678 " * 3_000,
        "1+" * 10_000,
        "612+345+678 " * 3_000,
        "+34+612+345+678 " * 2_500,
    ],
    ids=["ones", "hyphens", "dashes", "twos", "phones", "plus-ones", "sums", "plus-phones"],
)
def test_the_phone_number_search_takes_linear_time(text: str) -> None:
    detector = RuleDetector(enabled_types={"PHONE"})
    started = time.perf_counter()
    detector.detect(text)
    # About 1.5 s locally under coverage, 0.8 s without; a search that compared every group with
    # every match, as a first prototype did, takes minutes. The bound is the adversarial one.
    assert time.perf_counter() - started < 15.0


@pytest.mark.parametrize(
    ("text", "entity_type", "value"),
    [
        ("Contacto: 612 345 678\u20134111 1111 1111 1111", "CREDIT_CARD", "4111 1111 1111 1111"),
        ("Contacto: 4111 1111 1111 1111\u2014612 345 678", "CREDIT_CARD", "4111 1111 1111 1111"),
        ("Contacto: 612 345 678\u2212078-05-1120", "NATIONAL_ID", "078-05-1120"),
        ("Batch 2024\u20134111111111111111", "CREDIT_CARD", "4111111111111111"),
        ("SSN: 078051120\u20135", "NATIONAL_ID", "078051120"),
    ],
)
def test_a_card_or_an_ssn_joined_to_another_number_by_a_dash_is_found(
    text: str, entity_type: str, value: str
) -> None:
    assert value in _found(DETECTOR, text, entity_type)


@pytest.mark.parametrize(
    ("value", "entity_type"),
    [
        ("4111\u20131111\u20131111\u20131111", "CREDIT_CARD"),
        ("ES91\u20132100\u20130418\u20134502\u20130005\u20131332", "IBAN"),
        ("12345678\u2013Z", "NATIONAL_ID"),
        ("078\u201305\u20131120", "NATIONAL_ID"),
    ],
)
def test_a_value_written_with_dashes_is_reported_once(value: str, entity_type: str) -> None:
    assert _found(DETECTOR, f"Ref {value} ok", entity_type) == [value]


def test_a_card_that_starts_inside_an_accepted_card_and_goes_on_after_it_is_reported() -> None:
    # A candidate from "67" to the card's third group passes the Luhn check.
    text = "Contacto: +33 1 23 45 67 89 4111 1111 1111 1111 gracias"
    cards = _found(DETECTOR, text, "CREDIT_CARD")
    assert "67 89 4111 1111 1111" in cards
    assert "4111 1111 1111 1111" in cards


def test_a_card_candidate_inside_an_accepted_card_that_ends_with_it_is_not_reported() -> None:
    # "4111 1111 1111 009" passes the Luhn check too, and ends where the card does.
    card = "1009 4111 1111 1111 009"
    assert _found(DETECTOR, f"Card {card} ok", "CREDIT_CARD") == [card]


# Slice 36: a + between two letters or digits, as a space, outside a URL query or a form body.

PLUS_VALUES = [
    ("IBAN", "ES91 2100 0418 4502 0005 1332"),
    ("IBAN", "GB82 WEST 1234 5698 7654 32"),
    ("CREDIT_CARD", "4111 1111 1111 1111"),
    ("CREDIT_CARD", "5555 5555 5555 4444"),
    ("NATIONAL_ID", "12345678 Z"),
    ("NATIONAL_ID", "12.345.678 Z"),
    ("NATIONAL_ID", "X 1234567 L"),
    ("TAX_ID", "B 58818501"),
    ("PHONE", "+34 612 345 678"),
    ("PHONE", "+1 415 555 2671"),
]
PLUS_PLACES = ["Wire it to {} today.", "level=info value={} status=ok", "{}"]


@pytest.mark.parametrize("place", PLUS_PLACES)
@pytest.mark.parametrize(("entity_type", "value"), PLUS_VALUES)
def test_a_value_written_with_plus_for_its_spaces_is_found_over_its_whole_range(
    entity_type: str, value: str, place: str
) -> None:
    written = value.replace(" ", "+")
    assert written in _found(DETECTOR, place.format(written), entity_type)


@pytest.mark.parametrize("text", ["SSN 078+05+1120 on file.", "level=info ssn=078+05+1120 ok=1"])
def test_an_ssn_written_with_plus_is_found_in_a_text_that_names_a_keyword(text: str) -> None:
    assert _found(DETECTOR, text, "NATIONAL_ID") == ["078+05+1120"]


def test_an_ssn_written_with_plus_is_found_under_a_key_that_names_an_ssn() -> None:
    assert _keyed(DETECTOR, "078+05+1120", "customer_ssn", "NATIONAL_ID") == ["078+05+1120"]


@pytest.mark.parametrize("text", ["Datos: 078+05+1120 gracias", "order=078+05+1120"])
def test_an_ssn_written_with_plus_in_a_text_without_a_keyword_is_not_found(text: str) -> None:
    assert _found(DETECTOR, text, "NATIONAL_ID") == []
    assert _keyed(DETECTOR, text, "order_id", "NATIONAL_ID") == []


@pytest.mark.parametrize(
    "text", ["tel=612+345+678", "Total: 612+345+678 = ?", "Llama al 612+345+678 hoy"]
)
def test_a_national_phone_number_written_with_plus_is_not_found(text: str) -> None:
    assert _found(DETECTOR, text, "PHONE") == []


def test_an_international_phone_number_written_with_plus_is_found_from_its_plus_sign() -> None:
    text = "tel=+34+612+345+678 ok=1"
    assert _phones(DETECTOR, text) == [(4, 4 + len("+34+612+345+678"))]


def test_an_international_phone_number_written_with_plus_right_after_a_letter_is_found() -> None:
    # Phone numbers read only a + between two digits, so the sign after the letter stays a sign.
    text = "tel+34+612+345+678"
    assert _phones(DETECTOR, text) == [(3, len(text))]


@pytest.mark.parametrize(
    ("entity_type", "written"),
    [
        ("CREDIT_CARD", "4111+1111+1111+1112"),
        ("IBAN", "ES91+2100+0418+4502+0005+1333"),
        ("NATIONAL_ID", "12345678+A"),
    ],
)
def test_an_invalid_value_written_with_plus_is_not_found(entity_type: str, written: str) -> None:
    assert _found(DETECTOR, f"Ref {written} ok", entity_type) == []


@pytest.mark.parametrize(
    ("text", "entity_type", "value"),
    [
        ("Contacto: 612 345 678\u20134111+1111+1111+1111", "CREDIT_CARD", "4111+1111+1111+1111"),
        ("Contacto: 4111+1111+1111+1111\u2014612 345 678", "CREDIT_CARD", "4111+1111+1111+1111"),
        ("SSN: 612 345 678\u2013078+05+1120", "NATIONAL_ID", "078+05+1120"),
        ("SSN: 078+05+1120\u20135", "NATIONAL_ID", "078+05+1120"),
        ("Batch 2024\u20134111+1111+1111+1111", "CREDIT_CARD", "4111+1111+1111+1111"),
    ],
)
def test_a_value_written_with_plus_joined_to_another_number_by_a_dash_is_found(
    text: str, entity_type: str, value: str
) -> None:
    # Found by the security review: a dash read as a space and a + read as a space in one reading.
    assert value in _found(DETECTOR, text, entity_type)


def test_a_plus_with_a_space_next_to_it_is_not_a_separator() -> None:
    assert _found(DETECTOR, "Suma 4111 + 1111 + 1111 + 1111 hoy", "CREDIT_CARD") == []


def test_an_address_with_a_subaddress_is_one_email_and_nothing_else() -> None:
    text = "user=ana+billing@mail.example.com"
    assert [(s.entity_type, text[s.start : s.end]) for s in DETECTOR.detect(text)] == [
        ("EMAIL", "ana+billing@mail.example.com")
    ]


@pytest.mark.parametrize("text", ["C++ code", "y=mx+b", "token QUJD+ZGVm== ok", "a+b+c+d"])
def test_a_plus_in_code_or_base64_gives_nothing(text: str) -> None:
    assert DETECTOR.detect(text) == []


@given(
    st.sampled_from(PLUS_VALUES),
    st.lists(st.booleans(), min_size=8, max_size=8),
    st.sampled_from(PLUS_PLACES),
)
def test_a_value_with_any_of_its_spaces_written_as_plus_is_found_whole(
    typed: tuple[str, str], pluses: list[bool], place: str
) -> None:
    entity_type, value = typed
    pieces = value.split(" ")
    written = pieces[0] + "".join(
        ("+" if plus else " ") + piece for plus, piece in zip(pluses, pieces[1:], strict=False)
    )
    assert written in _found(DETECTOR, place.format(written), entity_type)


# --- Slice 42: keys of common providers, URL passwords, Authorization credentials -------------
# Secret-shaped values are assembled at run time (docs/plan/README.md, "Secrets").

GITLAB_PREFIXES = (
    "glpat", "gloas", "gldt", "glrt", "glrtr", "glcbt", "gljsrt", "glptt", "glft", "glimt",
    "glagent", "glwt", "glsoat", "glffct",
)  # fmt: skip
_TAB, _NEWLINE = chr(9), chr(10)
# A synthetic password, assembled so that no URL with credentials is written in the source.
_PASSWORD = "Zq7v" + "Px3L" + "m9Kd"
_BEARER = _PASSWORD + "Ab1x" * 3
_ALNUM = string.ascii_letters + string.digits
_B64TOKEN = _ALNUM + "-._~+/"


def _b64(text: str, encoding: str = "utf-8") -> str:
    return base64.b64encode(text.encode(encoding)).decode()


def _url(scheme: str, user: str, password: str, rest: str) -> str:
    return scheme + "://" + user + ":" + password + "@" + rest


def _secret_offsets(text: str) -> list[tuple[int, int]]:
    return [
        (span.start, span.end) for span in DETECTOR.detect(text) if span.entity_type == "SECRET"
    ]


def _only_secret(text: str, start: int, end: int) -> bool:
    """The span is a secret, and every secret of the text lies inside it."""
    offsets = _secret_offsets(text)
    return (start, end) in offsets and all(start <= a and b <= end for a, b in offsets)


@pytest.mark.parametrize("prefix", GITLAB_PREFIXES)
def test_every_gitlab_token_prefix_is_a_secret(prefix: str) -> None:
    token = prefix + "-" + "Ab1x" * 5
    assert _found(DETECTOR, f"Token: {token}.", "SECRET") == [token]


def test_routable_gitlab_token_keeps_its_dots_but_not_one_that_ends_a_sentence() -> None:
    token = "gl" + "pat-" + "Ab1x" * 6 + ".01." + "q2w3e4r5t"
    assert _found(DETECTOR, f"Use {token}. Thanks", "SECRET") == [token]


def test_gitlab_session_cookie_gives_its_value() -> None:
    value = "Ab1x" * 8
    text = f"Cookie: _gitlab_session={value}; path=/"
    assert _found(DETECTOR, text, "SECRET") == [value]


@pytest.mark.parametrize(
    "key",
    ["AI" + "za" + "Sy" + "Ab1x" * 8 + "_" + "Ab1x", "sk" + "_live_" + "Ab1x" * 6 + "Zz9"],
    ids=["google", "stripe"],
)
def test_key_glued_to_more_letters_is_taken_whole(key: str) -> None:
    assert _found(DETECTOR, f"Key: {key} ok", "SECRET") == [key]


@pytest.mark.parametrize(
    "value",
    [
        "sk" + "_org_live_" + "Ab1x" * 6,
        "sk" + "_org_test_" + "Ab1x" * 6,
        "hf" + "_oauth_" + "Ab1x" * 6,
    ],
    ids=["stripe-organisation-live", "stripe-organisation-test", "hugging-face-oauth"],
)
def test_organisation_and_oauth_keys_are_secrets(value: str) -> None:
    assert _found(DETECTOR, f"Key: {value} ok", "SECRET") == [value]


@pytest.mark.parametrize(
    "value",
    [
        "sk" + "_live_" + "A" * 19,
        "rk" + "_test_" + "A" * 19,
        "wh" + "sec_" + "A" * 19,
        "AI" + "za" + "A" * 34,
        "hf" + "_" + "A" * 19,
        "gl" + "pat-" + "A" * 19,
        "pk" + "_live_" + "Ab1x" * 6,
        "pk" + "_test_" + "Ab1x" * 6,
        "desk" + "_live_" + "Ab1x" * 6,
        "xhf" + "_" + "Ab1x" * 6,
        "my" + "glpat-" + "Ab1x" * 5,
        "_gitlab_session=" + "a" * 15,
    ],
)
def test_short_publishable_or_embedded_keys_are_not_secrets(value: str) -> None:
    assert _found(DETECTOR, f"Key: {value} ok", "SECRET") == []


@pytest.mark.parametrize(
    ("template", "token"),
    [
        ("Authorization: Bearer {}", _BEARER),
        ("authorization: bearer {}", _BEARER),
        ("AUTHORIZATION: BEARER {}", _BEARER),
        ("Authorization: Bearer" + _TAB + "{}", _BEARER),
        ("curl -H 'Authorization: Bearer {}' https://api.example.com/v1", _BEARER),
        ('{{"Authorization": "Bearer {}"}}', _BEARER),
        ("Bearer {}", _BEARER),
        ("Send Bearer {}. Then retry.", _BEARER),
        ("Bearer {}", "Ab1x" * 4),
        ("Bearer {}", "Ab1x" * 4 + "+/=="),
        ("Bearer {}", "Ab1x.Ab1x-Ab1x_Ab1x~1"),
    ],
)
def test_bearer_credentials_are_a_secret_without_the_scheme(template: str, token: str) -> None:
    assert _found(DETECTOR, template.format(token), "SECRET") == [token]


@pytest.mark.parametrize(
    "text",
    [
        # RFC 6750's example token, 15 characters. After an Authorization name it is a secret
        # since slice 43 (decision 4, approved by the maintainer).
        "Bearer " + "mF_9.B5f-4.1JqM",
        "Use Bearer authentication for the API.",
        "Bearer bonds pay their holder.",
        "Bearer " + "Ab1x" * 3 + "abc.",
    ],
)
def test_bearer_credentials_shorter_than_16_characters_are_not_a_secret(text: str) -> None:
    assert _found(DETECTOR, text, "SECRET") == []


_ALADDIN = _b64("Aladdin:open sesame")  # RFC 7617's example


@pytest.mark.parametrize(
    ("text", "token"),
    [
        (f"Authorization: Basic {_ALADDIN}", _ALADDIN),
        (f"Authorization: Basic {_ALADDIN.rstrip('=')}", _ALADDIN.rstrip("=")),
        (f"authorization: basic {_ALADDIN}.", _ALADDIN),
        ('{"Authorization": "Basic ' + _ALADDIN + '"}', _ALADDIN),
        ("Basic " + _b64(":" + _PASSWORD), _b64(":" + _PASSWORD)),
        # Not UTF-8: the RFC leaves the charset undefined, and Windows-1252 is read too.
        (
            "Basic " + _b64("deploy:contrase\u00f1a", "latin-1"),
            _b64("deploy:contrase\u00f1a", "latin-1"),
        ),
        (
            "Basic " + _b64("deploy:contrase\u00f1a\u20ac", "cp1252"),
            _b64("deploy:contrase\u00f1a\u20ac", "cp1252"),
        ),
    ],
)
def test_basic_credentials_are_a_secret_without_the_scheme(text: str, token: str) -> None:
    assert _found(DETECTOR, text, "SECRET") == [token]


@pytest.mark.parametrize(
    "text",
    [
        "Basic authentication is enabled.",
        "Basic internationalization comes first.",
        "Basic " + _b64("no colon here"),
        # Not Windows-1252 (0x81 is undefined there), and control characters in Latin-1.
        "Basic " + base64.b64encode(bytes([0x80, 0x3A, 0x81])).decode(),
        "Basic " + _b64("user:" + _TAB + "pw"),
    ],
)
def test_basic_word_without_credentials_is_not_a_secret(text: str) -> None:
    assert _found(DETECTOR, text, "SECRET") == []


@pytest.mark.parametrize(
    ("scheme", "user", "password", "rest"),
    [
        ("postgres", "app", _PASSWORD, "localhost:5432/app"),
        ("postgresql", "app", _PASSWORD, "db:5432/app"),
        ("mysql", "root", _PASSWORD, "192.0.2.44:3306/shop"),
        ("redis", "", _PASSWORD, "cache:6379/0"),
        ("mongodb+srv", "admin", _PASSWORD, "cluster0.example.com/test"),
        ("https", "deploy", _PASSWORD, "git.example.com/repo.git"),
        ("amqp", "guest", "Zq7v" + "#Px3L", "rabbit.example.com:5672/"),
        ("postgres", "app", "Zq7v" + "&Px3L!", "db.example.com/app"),
        ("postgres", "app", "Zq7v" + "/Px3L", "db.example.com/app"),
        ("postgres", "app", "Zq7v" + "@Px3L", "db.example.com/app"),
        ("postgres", "app", "Zq7v" + "%40Px3L", "db.example.com/app"),
        ("https", "user", "1234", "host.example.com/"),
    ],
)
def test_url_password_is_a_secret_up_to_the_last_at(
    scheme: str, user: str, password: str, rest: str
) -> None:
    url = _url(scheme, user, password, rest)
    assert _found(DETECTOR, f"DATABASE_URL={url} now", "SECRET") == [password]


def test_url_password_and_its_host_are_not_an_email() -> None:
    text = "postgres://app:" + _PASSWORD + "@db.example.com/app"
    found = [(span.entity_type, text[span.start : span.end]) for span in DETECTOR.detect(text)]
    assert found == [("SECRET", _PASSWORD)]


def test_other_email_addresses_next_to_a_url_password_are_kept() -> None:
    text = "postgres://app:" + _PASSWORD + "@db.example.com/app, ana.vidal@example.org"
    found = [(span.entity_type, text[span.start : span.end]) for span in DETECTOR.detect(text)]
    assert found == [("SECRET", _PASSWORD), ("EMAIL", "ana.vidal@example.org")]


def test_url_password_is_still_an_email_with_its_host_when_secrets_are_off() -> None:
    detector = RuleDetector(enabled_types=DEFAULT_RULE_TYPES - {"SECRET"})
    text = "postgres://app:" + _PASSWORD + "@db.example.com/app"
    assert _found(detector, text) == [_PASSWORD + "@db.example.com"]


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:3000/@alice",
        "http://example.com:8080/users/@bob",
        "https://host.example.com:443?x=@y",
        "https://host.example.com:8080#@frag",
    ],
)
def test_port_and_path_are_not_a_password(url: str) -> None:
    assert _found(DETECTOR, f"See {url} now", "SECRET") == []


@pytest.mark.parametrize(
    "text",
    [
        "https://user@host.example.com/",
        "https://host.example.com/a:b@c",
        "mailto:ana@example.org",
        "redis://:@cache:6379",
        "a://b: with no at sign",
        "postgres://app:pw",
    ],
)
def test_url_without_a_password_has_no_secret(text: str) -> None:
    assert _found(DETECTOR, text, "SECRET") == []


@pytest.mark.parametrize("end", ['"', "'", "<", ">", " ", _NEWLINE])
def test_url_password_ends_at_a_space_a_quote_or_an_angle_bracket(end: str) -> None:
    text = _url("postgres", "app", _PASSWORD, f"db{end}ana.vidal@example.org")
    assert _found(DETECTOR, text, "SECRET") == [_PASSWORD]


def test_url_password_runs_to_the_last_at_of_its_run_and_keeps_the_address_there() -> None:
    text = _url("https", "u", _PASSWORD, "host.example.com/?to=ana.vidal@example.org")
    # Since slice 44 (decision 2, approved by the maintainer) the password as a URL parser reads
    # it is a secret too.
    assert _found(DETECTOR, text, "SECRET") == [
        _PASSWORD,
        _PASSWORD + "@host.example.com/?to=ana.vidal",
    ]
    assert "ana.vidal@example.org" in _found(DETECTOR, text, "EMAIL")


@pytest.mark.parametrize(
    "text",
    [
        "dsn=" + _url("postgres", "app", "Zq7v", "db/app,owner=ana.vidal@vidal.example.org"),
        "http://localhost:${PORT}/api/invite?email=ana.vidal@vidal.example.org",
        "http://localhost:PORT/x?e=ana.vidal@vidal.example.org",
        "http://[2001:db8::1]:8080/?email=ana.vidal@vidal.example.org",
        "http://localhost:PORT#ana.vidal@vidal.example.org",
    ],
    ids=["an-at", "template-port", "word-port", "ipv6", "fragment"],
)
def test_an_address_after_a_url_password_that_may_run_past_the_host_is_kept(text: str) -> None:
    assert "ana.vidal@vidal.example.org" in _found(DETECTOR, text, "EMAIL")


# A URL password written again after the URL (slice 44) -----------------------------------------


@pytest.mark.parametrize(
    ("scheme", "user", "rest"),
    [
        ("smtp", "ana.vidal@example.org", "mail:587"),
        ("smtp", "ana.vidal@example.org", "mail.example.com:587"),
        ("postgres", "app@myserver", "localhost:5432/app"),
        ("ftp", "deploy@example.org", "files.example.com/"),
    ],
)
def test_url_password_after_a_user_with_an_at_is_a_secret(
    scheme: str, user: str, rest: str
) -> None:
    text = "URL=" + _url(scheme, user, _PASSWORD, rest) + " now"
    assert _found(DETECTOR, text, "SECRET") == [_PASSWORD]
    if user.endswith(".org"):
        assert _found(DETECTOR, text, "EMAIL") == [user]
    else:
        assert _found(DETECTOR, text, "EMAIL") == []


@pytest.mark.parametrize(
    "text",
    [
        "https://ana@example.org:8443/x?to=bob@example.com",
        "ssh://deploy@build.example.com:2222/srv/app",
        "https://ana@example.org:8443 now",
    ],
)
def test_a_user_with_an_at_and_a_port_has_no_password(text: str) -> None:
    assert _found(DETECTOR, text, "SECRET") == []


@pytest.mark.parametrize(
    ("password", "rest", "run"),
    [
        (_PASSWORD, "db.example.com/i?to=ana.vidal@example.org", "@db.example.com/i?to=ana.vidal"),
        (_PASSWORD, "localhost/u/@ana", "@localhost/u/"),
        (_PASSWORD, "localhost#x@y", "@localhost#x"),
        (_PASSWORD, "localhost?a@b", "@localhost?a"),
        ("Zq7v" + "@Px3L", "db/x?to=ana.vidal@example.org", "@db/x?to=ana.vidal"),
    ],
    ids=["query", "path", "fragment", "question-mark", "password-with-an-at"],
)
def test_url_password_before_a_later_at_is_also_read_as_a_parser_reads_it(
    password: str, rest: str, run: str
) -> None:
    text = "URL=" + _url("https", "app", password, rest)
    assert _found(DETECTOR, text, "SECRET") == [password, password + run]


@pytest.mark.parametrize("mark", ["#", "/", "?"])
@pytest.mark.parametrize("host", ["db.example.com/api", "localhost/api"])
def test_a_password_with_a_delimiter_before_its_only_at_has_one_reading(
    mark: str, host: str
) -> None:
    password = "Zq7vPx3L" + mark + "m9Kd"
    assert _found(DETECTOR, "URL=" + _url("https", "app", password, host), "SECRET") == [password]


def test_a_parser_reading_drops_the_email_it_forms_with_the_host() -> None:
    text = _url("https", "app", _PASSWORD, "db.example.com/i?to=ana.vidal@example.org")
    assert _found(DETECTOR, text, "EMAIL") == ["ana.vidal@example.org"]


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        (
            "https://app:@db.example.com/i?to=ana.vidal@example.org",
            "@db.example.com/i?to=ana.vidal",
        ),
        ("x://app:@db,ana.vidal@example.org", "@db,ana.vidal"),
    ],
    ids=["delimiter", "host-and-another-item"],
)
def test_an_empty_password_before_a_later_at_has_no_parser_reading(text: str, secret: str) -> None:
    assert _found(DETECTOR, text, "SECRET") == [secret]


def test_a_password_that_starts_with_an_at_and_holds_a_delimiter_is_read_to_its_own_at() -> None:
    text = "x://app:@Zq7v#m9Kd@db.example.com/i?to=ana.vidal@example.org"
    assert "@Zq7v#m9Kd" in _found(DETECTOR, text, "SECRET")


@pytest.mark.parametrize("mark", ["#", "/", "?"])
def test_a_password_with_a_delimiter_before_a_host_and_another_at_is_read_to_its_own_at(
    mark: str,
) -> None:
    password = "Zq7v" + mark + "m9Kd"
    text = "x://app:" + password + "@db.example.org@ana"
    assert password in _found(DETECTOR, text, "SECRET")


_OTHER = "Xr4w" + "Nq8T" + "b2Hs"


@pytest.mark.parametrize(
    ("text", "passwords"),
    [
        (
            "amqp://guest@rabbit1.example.org;amqp://app:" + _PASSWORD + "@rabbit2.example.org",
            [_PASSWORD],
        ),
        ("amqp://guest@h1.example.org|amqp://app:" + _PASSWORD + "@h2.example.org", [_PASSWORD]),
        (
            "amqp://guest@h1.example.org:5672;amqp://app:" + _PASSWORD + "@h2.example.org:5672",
            [_PASSWORD],
        ),
        (
            "amqp://app:" + _PASSWORD + "@h1.example.org;amqp://app:" + _OTHER + "@h2.example.org",
            [_PASSWORD, _OTHER],
        ),
        (
            "postgres://app:" + _PASSWORD + "@h1,postgres://app:" + _OTHER + "@h2/db",
            [_PASSWORD, _OTHER],
        ),
    ],
    ids=["semicolon-list", "bar-list", "port-list", "two-passwords", "two-passwords-comma"],
)
def test_each_url_of_a_list_gives_its_own_password(text: str, passwords: list[str]) -> None:
    found = _found(DETECTOR, text, "SECRET")
    assert all(password in found for password in passwords)


def test_a_user_with_an_at_does_not_run_into_the_next_item_of_a_list() -> None:
    text = "amqp://guest@h1.example.org;mailto:ana.vidal@vidal.example.org"
    assert _found(DETECTOR, text, "SECRET") == []
    assert _found(DETECTOR, text, "EMAIL") == [
        "guest@h1.example.org",
        "ana.vidal@vidal.example.org",
    ]


@pytest.mark.parametrize(
    "text",
    [
        "smtp://relay@example.org:587,ana.vidal@vidal.example.org",
        "smtp://relay:587,ana.vidal@vidal.example.org",
        "smtp://relay:587|ana.vidal@vidal.example.org",
        "smtp://relay:587;ana.vidal@vidal.example.org",
    ],
    ids=["user-with-an-at", "comma", "bar", "semicolon"],
)
def test_an_address_after_a_port_and_a_separator_is_kept(text: str) -> None:
    assert "ana.vidal@vidal.example.org" in _found(DETECTOR, text, "EMAIL")


@pytest.mark.parametrize(
    ("password", "rest"),
    [
        ("Zq7vPx3L#m9Kd", "db.example.com/i?to=ana.vidal@example.org"),
        ("Zq7vPx3L/m9Kd", "localhost/u/@ana"),
        ("Zq7vPx3L?m9Kd", "db.example.com/a#b@c"),
    ],
    ids=["hash", "slash", "question-mark"],
)
def test_a_password_with_a_delimiter_before_a_later_at_is_read_to_its_first_at(
    password: str, rest: str
) -> None:
    text = "URL=" + _url("https", "app", password, rest)
    assert password in _found(DETECTOR, text, "SECRET")


@pytest.mark.parametrize(
    "joint",
    [chr(0x548C), "_", ".", "+", "-", ";", ","],
    ids=["cjk", "underscore", "dot", "plus", "hyphen", "semicolon", "comma"],
)
def test_a_user_never_takes_the_scheme_of_the_next_url_for_its_colon(joint: str) -> None:
    text = "amqp://guest@h1.example.org" + joint + "amqp://app:" + _PASSWORD + "@h2.example.org"
    assert _found(DETECTOR, text, "SECRET") == [_PASSWORD]


def test_a_url_of_a_list_without_a_user_does_not_take_the_next_url() -> None:
    text = "redis://cache1.example.org;redis://app:" + _PASSWORD + "@cache2.example.org"
    assert _found(DETECTOR, text, "SECRET") == [_PASSWORD]


@pytest.mark.parametrize("password", ["2024-Spring", "2024.Spring", "1+Secret", "2024_Spring"])
def test_a_password_that_starts_with_digits_and_an_address_character_drops_the_email(
    password: str,
) -> None:
    text = _url("postgres", "app", password, "db.example.com/app")
    assert _found(DETECTOR, text) == [password]


@pytest.mark.parametrize(
    "text",
    [
        "https://www.example.org;email:ana.vidal@vidal.example.org",
        "amqp://h1.example.org;mailto:ana.vidal@vidal.example.org",
        "x://a,b:ana.vidal@vidal.example.org",
        "x://a|b:ana.vidal@vidal.example.org",
        "https://www.example.org" + chr(0x90AE) + chr(0x7BB1) + ":ana.vidal@vidal.example.org",
        "https://www.example.org" + chr(0xFF0C) + "email:ana.vidal@vidal.example.org",
        "smb://CORP;ana:ana.vidal@vidal.example.org/share",
    ],
    ids=["semicolon", "mailto", "comma", "bar", "cjk", "full-width-comma", "smb-domain"],
)
def test_an_address_after_a_user_with_a_list_separator_is_kept(text: str) -> None:
    assert "ana.vidal@vidal.example.org" in _found(DETECTOR, text, "EMAIL")


@pytest.mark.parametrize(
    "rest",
    [
        "db.example.com,ana.vidal@example.org",
        "mail.example.org;ana.vidal@example.org",
        "db.example.com:5432,ana.vidal@example.org",
        "db.example.com" + chr(0x548C) + "ana.vidal@example.org",
    ],
    ids=["comma", "semicolon", "port-then-comma", "word-of-another-script"],
)
def test_a_password_before_a_host_and_another_item_is_read_to_its_own_at(rest: str) -> None:
    text = _url("postgres", "app", _PASSWORD, rest)
    assert _PASSWORD in _found(DETECTOR, text, "SECRET")


@pytest.mark.parametrize("password", ["Zq7v" + "@Px3L", "Zq7v" + "@Px3L@m9Kd"])
def test_a_password_with_an_at_before_a_host_alone_has_one_reading(password: str) -> None:
    text = _url("postgres", "app", password, "db.example.com")
    assert _found(DETECTOR, text, "SECRET") == [password]


def test_a_password_that_starts_with_two_slashes_is_not_a_url_password() -> None:
    # Decision 8: a colon followed by `//` is a scheme's. Such a password is still replaced in its
    # text as part of the address its host forms.
    text = "postgres://app://" + _PASSWORD + "@db.example.com/app"
    assert _found(DETECTOR, text) == [_PASSWORD + "@db.example.com"]


@pytest.mark.parametrize(
    ("text", "token"),
    [
        ("Authorization: Bearer Bearer " + _BEARER, _BEARER),
        ("Authorization: Basic Basic " + _ALADDIN, _ALADDIN),
    ],
    ids=["bearer", "basic"],
)
def test_a_scheme_written_twice_still_gives_its_credentials(text: str, token: str) -> None:
    assert _found(DETECTOR, text, "SECRET") == [token]


_URL_PASSWORD_CHARACTERS = st.characters(
    codec="utf-8", exclude_categories=("Cc", "Cs", "Zs", "Zl", "Zp"), exclude_characters="\"'<>"
)


@given(
    st.text(_URL_PASSWORD_CHARACTERS, min_size=1),
    st.sampled_from(["app", "", "user.name", "ana%40example.org"]),
    st.sampled_from(["db", "localhost:5432/app", "db.example.com/app?ssl=true"]),
)
def test_url_password_of_any_characters_is_one_secret(password: str, user: str, host: str) -> None:
    assume(re.match(r"\d+[/?#]", password) is None)
    # Since slice 44 (decision 8, approved by the maintainer) a colon followed by `//` is the
    # scheme of the next URL of a list, so a password that starts with `//` is no URL password.
    assume(not password.startswith("//"))
    prefix = f"Use postgres://{user}:"
    text = f"{prefix}{password}@{host} now"
    assert _only_secret(text, len(prefix), len(prefix) + len(password))


@given(
    st.text(_URL_PASSWORD_CHARACTERS, min_size=1),
    st.sampled_from(["ana.vidal@example.org", "app@myserver", "a@b@c"]),
    st.sampled_from(["db", "localhost:5432/app", "db.example.com/app?ssl=true"]),
)
def test_url_password_after_any_user_with_an_at_is_one_secret(
    password: str, user: str, host: str
) -> None:
    assume(re.match(r"\d+[/?#]", password) is None)
    assume(not password.startswith("//"))  # decision 8
    prefix = f"Use smtp://{user}:"
    text = f"{prefix}{password}@{host} now"
    assert _only_secret(text, len(prefix), len(prefix) + len(password))


_PRINTABLE = st.characters(codec="utf-8", categories=("L", "M", "N", "P", "S")) | st.just(" ")


@given(st.text(_PRINTABLE.filter(lambda char: char != ":")), st.text(_PRINTABLE))
def test_basic_credentials_of_any_user_and_password_are_one_secret(
    user: str, password: str
) -> None:
    token = _b64(f"{user}:{password}")
    prefix = "Authorization: Basic "
    assert _only_secret(prefix + token, len(prefix), len(prefix) + len(token))


@given(
    st.text(st.sampled_from(_B64TOKEN), min_size=15),
    st.sampled_from(_ALNUM + "-_~+/"),
    st.sampled_from(["", "=", "=="]),
)
def test_bearer_credentials_of_any_b64token_are_one_secret(
    body: str, last: str, padding: str
) -> None:
    token = body + last + padding
    prefix = "Authorization: Bearer "
    assert _only_secret(prefix + token, len(prefix), len(prefix) + len(token))


_PROVIDER_KEYS = [
    ("sk" + "_live_", _ALNUM, 20),
    ("sk" + "_test_", _ALNUM, 20),
    ("rk" + "_live_", _ALNUM, 20),
    ("rk" + "_test_", _ALNUM, 20),
    ("sk" + "_org_live_", _ALNUM, 20),
    ("wh" + "sec_", _ALNUM, 20),
    ("AI" + "za", _ALNUM + "_-", 35),
    ("hf" + "_", _ALNUM, 20),
    ("hf" + "_oauth_", _ALNUM, 20),
    *((prefix + "-", _ALNUM + "_-", 20) for prefix in GITLAB_PREFIXES),
]


@given(st.sampled_from(_PROVIDER_KEYS), st.data())
def test_provider_key_with_any_body_is_one_secret(
    key: tuple[str, str, int], data: st.DataObject
) -> None:
    prefix, alphabet, minimum = key
    body = data.draw(st.text(st.sampled_from(alphabet), min_size=minimum, max_size=minimum + 40))
    text = f"Key: {prefix}{body} ok"
    assert _only_secret(text, 5, 5 + len(prefix) + len(body))


# Slice 43: a password, a key or a token under a name that names it ----------------------------

# Forty hexadecimal digits, the shape of a Django REST framework token.
_HEX = "9f3c" * 10
_BACKSLASH = chr(92)
_ELLIPSIS = chr(0x2026)

SECRET_NAMES = [
    "password", "Password", "PASSWORD", "db_password", "DB_PASSWORD", "adminPassword",
    "admin-password", "passwd", "passphrase", "secret", "client_secret", "clientSecret",
    "webhook_secret", "api_key", "apiKey", "APIKey", "apikey", "x-api-key", "X-API-Key",
    "access_key", "secret_key", "AWS_SECRET_ACCESS_KEY", "secretAccessKey", "private_key",
    "signing_key", "encryption_key", "master_key", "token", "Token", "TOKEN", "access_token",
    "accessToken", "refresh_token", "refreshToken", "auth_token", "X-Auth-Token", "api_token",
    "bearer_token", "session_token", "id_token", "oauth_token", "bot_token", "SLACK_BOT_TOKEN",
    "user_token", "GITHUB_TOKEN", "NPM_TOKEN", "VAULT_TOKEN", "CI_JOB_TOKEN", "pwd", "PWD", "Pwd",
    "authorization", "Authorization", "Proxy-Authorization", "S3_SECRET",
]  # fmt: skip
NOT_SECRET_NAMES = [
    "max_tokens", "tokens", "tokenizer", "token_type", "unk_token", "page_token", "NextToken",
    "password_hint", "passwordLength", "public_key", "sort_key", "key", "primary_key", "pass",
    "bypass", "auth", "credentials", "OLDPWD", "cwd", "contrase" + chr(0xF1) + "a", "secretary",
    "secrets_dir", "githubToken", "name", "",
]  # fmt: skip


@pytest.mark.parametrize("name", SECRET_NAMES)
def test_names_that_name_a_secret(name: str) -> None:
    assert names_secret(name)


@pytest.mark.parametrize("name", NOT_SECRET_NAMES)
def test_names_that_name_no_secret(name: str) -> None:
    assert not names_secret(name)


NAMED_IN_TEXT = [
    ("Server=db.example.com;Database=app;User Id=app;Password=" + _PASSWORD + ";", _PASSWORD),
    ("Server=db;Password='" + _PASSWORD + "';", _PASSWORD),
    ('Server=db;Password="' + _PASSWORD + '";', _PASSWORD),
    # ADO.NET writes the enclosing quote twice inside the value.
    ("Server=db;Password='Zq7v''Px3L';", "Zq7v''Px3L"),
    ("Driver={PostgreSQL};Server=db;Uid=app;Pwd=" + _PASSWORD + ";", _PASSWORD),
    ("Driver={PostgreSQL};Uid=app;Pwd={Zq7v;Px3L};", "Zq7v;Px3L"),
    ("Driver={PostgreSQL};Uid=app;Pwd={" + _PASSWORD + "}", _PASSWORD),
    ("Uid=app;Pwd={" + _PASSWORD + "}\nnext", _PASSWORD),
    ("DB_HOST=db.example.com\nDB_PASSWORD=" + _PASSWORD + "\n", _PASSWORD),
    ('export API_KEY="' + _HEX + '"', _HEX),
    ("database:\n  user: app\n  password: " + _PASSWORD + "\n", _PASSWORD),
    ("[db]\nhost = db.example.com\npassword = " + _PASSWORD + "\n", _PASSWORD),
    ('{"user": "app", "password": "' + _PASSWORD + '"}', _PASSWORD),
    ('{"password": "Zq7v' + _BACKSLASH + '"Px3L"}', "Zq7v" + _BACKSLASH + '"Px3L'),
    ("X-API-Key: " + _HEX, _HEX),
    ('{"access_token": "' + _HEX + '", "token_type": "Bearer", "expires_in": 3600}', _HEX),
    ("GET /v1/items?page=2&api_key=" + _HEX + "&q=x", _HEX),
    ("mysql -h db.example.com -u app --password=" + _PASSWORD, _PASSWORD),
    ('connect(host="db", user="app", password="' + _PASSWORD + '")', _PASSWORD),
    ("<user>app</user><password>" + _PASSWORD + "</password>", _PASSWORD),
    ("It fails with password=" + _PASSWORD + ".", _PASSWORD),
    ("PASSWORD = " + _PASSWORD, _PASSWORD),
    ("password : " + _PASSWORD, _PASSWORD),
    ("password=Zq7vPx3L!", "Zq7vPx3L!"),
    ("token=" + _HEX, _HEX),
    ("GITHUB_TOKEN=" + _HEX, _HEX),
    # An unclosed quote: the value is read as if it had none.
    ('password="' + _PASSWORD, _PASSWORD),
    ("Uid=app;Pwd={" + _PASSWORD, _PASSWORD),
    # Found by the security review of slice 43.
    ("DB_PASSWORD=!Tangerine" + "harbor", "!Tangerineharbor"),
    ("<password> " + _PASSWORD + " </password>", _PASSWORD),
    ("<password>\n  " + _PASSWORD + "\n</password>", _PASSWORD),
    ('conn = "DRIVER={ODBC Driver 18};SERVER=db;UID=app;PWD={Zq7v;Px3L}"', "Zq7v;Px3L"),
    ("PWD={" + _PASSWORD + "} ok", _PASSWORD),
    ("connect(pwd={" + _PASSWORD + "})", _PASSWORD),
    ("Use `Driver={x};Uid=app;Pwd={" + _PASSWORD + "}`.", _PASSWORD),
    ("Uid=app;Pwd={" + _PASSWORD + "}.", _PASSWORD),
    ("Uid=app;Pwd={a{Zq7v;Px3L};", "a{Zq7v;Px3L"),
    ("x = 'PWD={" + _PASSWORD + "}'", _PASSWORD),
    ("PWD={" + _PASSWORD + "}\tok", _PASSWORD),
    ("f(pwd={" + _PASSWORD + "}, 1)", _PASSWORD),
    # A backslash before a line break does not let a quoted value cross it.
    ('password = "Zq7vPx' + _BACKSLASH + '\nLm9Kd"', "Zq7vPx" + _BACKSLASH),
    ("token={*** password={Zq7v;Px3L}", "Zq7v;Px3L"),
    ('{"password": "mysecret' + 'password"}', "mysecretpassword"),
    ('"client_secret": "TopSecret"', "TopSecret"),
    ('_password = "' + _PASSWORD + '"', _PASSWORD),
    ('{"_api_key": "' + _HEX + '"}', _HEX),
]


@pytest.mark.parametrize(("text", "value"), NAMED_IN_TEXT)
def test_a_field_in_a_text_gives_its_value(text: str, value: str) -> None:
    assert _found(DETECTOR, text, "SECRET") == [value]


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("Authorization: Token " + _HEX, _HEX),
        ("authorization: token " + _HEX, _HEX),
        ("Authorization: ApiKey " + _HEX, _HEX),
        # RFC 6750's example token, 15 characters (decision 4).
        ("Authorization: Bearer " + "mF_9.B5f-4.1JqM", "mF_9.B5f-4.1JqM"),
        ("Proxy-Authorization: Token " + _HEX, _HEX),
        ('{"Authorization": "Token ' + _HEX + '"}', _HEX),
        ("Authorization: " + _HEX, _HEX),
        # A credential without a scheme, followed by a space (found by the security review).
        ("Authorization: " + _PASSWORD + " \nnext", _PASSWORD),
        ("| Authorization: " + _PASSWORD + " | 401 |", _PASSWORD),
        ('{"Authorization": "' + _PASSWORD + ' "}', _PASSWORD),
        # A first word that holds a digit is a credential too (decision 9).
        ('{"Authorization": "' + _PASSWORD + ' expired"}', _PASSWORD),
        # A first word without a digit before a credential is the scheme.
        ("Authorization: Digest-Auth " + _PASSWORD, _PASSWORD),
        ('{"Authorization": "Digest-Auth ' + _PASSWORD + '"}', _PASSWORD),
        # One word of letters, `-` and `_` and a trailing space is the credential itself.
        ('{"Authorization": "tok-en_ZqvPxL "}', "tok-en_ZqvPxL"),
    ],
)
def test_an_authorization_name_gives_the_credentials_without_the_scheme(
    text: str, value: str
) -> None:
    assert _found(DETECTOR, text, "SECRET") == [value]


@pytest.mark.parametrize(
    "text",
    [
        "token: str",
        "password: The password to use.",
        "token = self.get_token()",
        "token = b64encode(raw)",
        "password=password",
        "password: Optional[str] = None",
        "Token: Keyword.Type",
        "Cache for the token: re-exchanging is slow.",
        "{'token': 3291, 'token_str': 'x'}",
        "DB_PASSWORD=postgres",
        "If `token=True` the saved token is sent.",
        "token = -index",
        '"Authorization": "Bearer"',
        "Authorization: Bearer",
        "Authorization: Bearer ",
        "OPENAI_API_KEY=sk-proj-abc123...",
    ],
)
def test_a_code_like_unquoted_value_is_not_a_secret(text: str) -> None:
    assert _found(DETECTOR, text, "SECRET") == []


@pytest.mark.parametrize(
    "text",
    [
        'f"token: {token_name}."',
        'f"token: {token_name}"',
        'token = {\n    "a": 1}',
        "password={a1}b",
        'print(f"password={password!r}")',
        'f"token={len(self.tokens)}"',
        'f"token: {value:>10}"',
        'f"password: {passwords[0]}"',
        'cfg = "token={Zq7vPx3L}_old"',
    ],
)
def test_braces_that_are_no_odbc_value_give_nothing(text: str) -> None:
    assert _found(DETECTOR, text, "SECRET") == []


PLACEHOLDERS = [
    "********", "xxxx", "<password>", "<user>:<password>", "hf_...", "sk-" + _ELLIPSIS,
    "abc***", "${DB_PASSWORD}", "{{ vault_password }}", "$DB_PASSWORD", "$1", "$@",
    "$(cat /run/secrets/db)", "%DB_PASSWORD%", "{password}", "%(password)s", "null", "None",
    "nil", "TRUE", "false", "undefined", "REDACTED",
]  # fmt: skip


@pytest.mark.parametrize("value", PLACEHOLDERS)
def test_a_placeholder_is_not_a_secret(value: str) -> None:
    assert _found(DETECTOR, f'password: "{value}"', "SECRET") == []
    assert _found(DETECTOR, f"password={value}", "SECRET") == []
    assert _found(DETECTOR, f"<password>{value}</password>", "SECRET") == []
    assert _keyed(DETECTOR, value, "password", "SECRET") == []


@pytest.mark.parametrize(
    "text",
    [
        'password: "password"',
        '{"secret": "SECRET"}',
        '"api_key": "api key"',
        '"token": "Token"',
        '"S3_SECRET": "s3_secret"',
        "<password>password</password>",
    ],
)
def test_a_value_that_names_a_secret_is_not_one(text: str) -> None:
    assert _found(DETECTOR, text, "SECRET") == []


def test_a_value_ending_in_a_secret_word_is_a_secret_under_a_key() -> None:
    # Decision 3 skips only the exact name of a secret (narrowed after the security review).
    words = ("supersecret", "mysecret" + "password", "TopSecret", "adminpassword")
    # With digits, or one word in capitals, it is a password too (decision 11).
    with_digits = ("Summer2024-Secret", "Acme_2024_Password", "ADMIN" + "PASSWORD", "MYSECRET")
    for value in (*words, *with_digits, "keep the vault code 4821 secret"):
        assert _keyed(DETECTOR, value, "password", "SECRET") == [value]


def test_one_character_repeated_in_mixed_case_is_a_secret_under_a_key() -> None:
    assert _keyed(DETECTOR, "AaAaAaAa", "password", "SECRET") == ["AaAaAaAa"]
    assert _keyed(DETECTOR, "xxxx", "password", "SECRET") == []


@pytest.mark.parametrize(
    ("value", "key"),
    [
        ("password", "password"),
        ("SECRET", "client_secret"),
        ("api key", "apiKey"),
        ("access_token", "token"),
        ("s3_secret", "S3_SECRET"),
        # A name written with separators or in capitals (decision 10).
        ("my-secret", "secret"),
        ("my_secret_key", "webhook_secret"),
        ("your-replicate-api-key", "api_key"),
        ("GITHUB_TOKEN", "token"),
        ("S3_SECRET", "password"),
        ("X-Xet-Access-Token", "token"),
        ("a secret", "password"),
    ],
)
def test_a_value_that_names_a_secret_is_not_one_under_a_key(value: str, key: str) -> None:
    assert _keyed(DETECTOR, value, key, "SECRET") == []


@pytest.mark.parametrize("path", ["/home/app", "~/projects", "C:" + _BACKSLASH + "Users"])
def test_a_path_under_pwd_is_not_a_secret(path: str) -> None:
    assert _found(DETECTOR, f"PWD={path}", "SECRET") == []
    assert _keyed(DETECTOR, path, "pwd", "SECRET") == []
    assert _found(DETECTOR, f"Pwd={_PASSWORD};", "SECRET") == [_PASSWORD]


@pytest.mark.parametrize("text", ['password="', "password='", "Pwd={", 'password=""', "Pwd={}"])
def test_an_empty_or_unclosed_value_gives_nothing(text: str) -> None:
    assert _found(DETECTOR, text, "SECRET") == []


KEYED_VALUES = [
    _PASSWORD,
    "Kd9" + "xP2q",
    "tangerine" + "harbor",
    "violet tangerine harbor 42",
    _HEX,
    "3f2b9c1e-7a4d-4e8b-9c2f-1a2b3c4d5e6f",
    "12345678",
]


@pytest.mark.parametrize("key", ["password", "apiKey", "client_secret", "GITHUB_TOKEN"])
@pytest.mark.parametrize("value", KEYED_VALUES)
def test_a_value_under_a_key_that_names_a_secret_is_one(value: str, key: str) -> None:
    assert _keyed(DETECTOR, value, key, "SECRET") == [value]
    assert _keyed(DETECTOR, f"  {value}\n", key, "SECRET") == [value]


@pytest.mark.parametrize("key", ["note", "max_tokens", "public_key", "token_type"])
@pytest.mark.parametrize("value", KEYED_VALUES)
def test_a_value_under_a_key_that_names_no_secret_is_not_one(value: str, key: str) -> None:
    assert _keyed(DETECTOR, value, key, "SECRET") == []


@pytest.mark.parametrize(
    ("value", "secret"),
    [
        ("Token " + _HEX, _HEX),
        ("Bearer " + "mF_9.B5f-4.1JqM", "mF_9.B5f-4.1JqM"),
        (_HEX, _HEX),
    ],
)
def test_an_authorization_key_gives_the_credentials_without_the_scheme(
    value: str, secret: str
) -> None:
    assert _keyed(DETECTOR, value, "Authorization", "SECRET") == [secret]
    assert _keyed(DETECTOR, "Bearer", "Authorization", "SECRET") == []


def test_secrets_under_a_key_are_not_reported_when_secrets_are_disabled() -> None:
    detector = RuleDetector(enabled_types={"EMAIL"}, phone_regions=())
    assert detector.detect_keyed(_PASSWORD, "password") == []
    assert detector.detect("Password=" + _PASSWORD + ";") == []


@pytest.mark.parametrize(
    "text",
    [
        "Authorization: Bearer " + _BEARER,
        "GITHUB_TOKEN=" + "gh" + "p_" + "a1B2" * 9,
        'export OPENAI_API_KEY="' + "sk-" + "proj_" + "Ab1-" * 6 + '"',
    ],
)
def test_a_value_found_twice_is_reported_once(text: str) -> None:
    assert len(_secret_offsets(text)) == 1


@pytest.mark.parametrize(
    "text",
    [
        'password="a token=' + _PASSWORD + '"',
        '{"password": "x; api_key=' + _PASSWORD + '"}',
    ],
)
def test_a_field_inside_a_quoted_secret_is_not_reported_apart(text: str) -> None:
    # The scan goes on after the value it reports (found by the mutation check).
    assert len(_secret_offsets(text)) == 1


def test_a_field_inside_a_skipped_run_is_not_read() -> None:
    # The scan goes on after an unquoted run it skips (found by the mutation check).
    assert _found(DETECTOR, "password=***:token=" + _PASSWORD, "SECRET") == []


# The characters an unquoted value may hold, but `_`, `-` and `.`, which alone read as a name.
_UNQUOTED_SYMBOLS = "!#*+/=?@^|~:0123456789"
_UNQUOTED = string.ascii_letters + "_-." + _UNQUOTED_SYMBOLS


@given(st.text(st.sampled_from(_UNQUOTED), min_size=1, max_size=40))
def test_a_password_of_any_characters_after_its_name_is_one_secret(value: str) -> None:
    assume(any(char in _UNQUOTED_SYMBOLS for char in value))
    assume(len(set(value)) > 1 and value[-1] not in ".:")
    assume("..." not in value and "***" not in value)
    # Not code-like (decision 2): letters, `_`, `-` and `.` only, or a number.
    assume(re.fullmatch(r"[A-Za-z_.-]+|[-+]?[0-9]+(?:\.[0-9]+)?", value) is None)
    text = "Server=db;Password=" + value + ";"
    start = text.index(";Password=") + len(";Password=")
    assert _only_secret(text, start, start + len(value))


_NOT_PLACEHOLDER_WORDS = {"null", "none", "nil", "true", "false", "undefined", "redacted"}


def _placeholder_free(value: str) -> bool:
    """A value none of whose characters or words could make it read as a placeholder."""
    # The rules read every Unicode hyphen as "-", so two of them are one character repeated.
    plain = "".join("-" if char in HYPHENS else char for char in value)
    return (
        value == value.strip()
        and len(set(plain)) > 1
        and not any(mark in value for mark in ("$", "%", "<", ">", "{", "}", _ELLIPSIS))
        and "..." not in value
        and "***" not in value
        and value.casefold() not in _NOT_PLACEHOLDER_WORDS
        and not names_secret(value)
    )


@given(st.text(st.characters(codec="utf-8", exclude_characters='"\\\n'), min_size=1))
def test_any_quoted_value_after_a_secret_name_is_one_secret(value: str) -> None:
    assume(_placeholder_free(value) and value.casefold() != "password")
    prefix = '{"password": "'
    text = prefix + value + '"}'
    assert _only_secret(text, len(prefix), len(prefix) + len(value))


@given(
    st.text(st.characters(codec="utf-8"), min_size=1),
    st.sampled_from(
        [name for name in SECRET_NAMES if "authorization" not in name.lower()] + ["db_password"]
    ),
)
def test_any_value_under_a_secret_key_is_one_secret(value: str, key: str) -> None:
    assume(_placeholder_free(value) and value.casefold() != key.casefold())
    assume(key.lower() != "pwd" or not value.startswith(("/", "~")))
    assume(re.match(r"[A-Za-z]:\\", value) is None)
    offsets = [
        (span.start, span.end)
        for span in DETECTOR.detect_keyed(value, key)
        if span.entity_type == "SECRET"
    ]
    assert (0, len(value)) in offsets


@pytest.mark.parametrize(
    "text",
    [
        "<password>" + "." * 200_000 + "\nx</password>",
        'password="' + "." * 200_000 + '\\\nx"',
        "password=" + "." * 200_000 + "\nx",
    ],
    ids=["xml", "quoted-with-a-backslash-before-a-line-break", "unquoted"],
)
def test_a_long_value_with_a_line_break_is_scanned_in_linear_time(text: str) -> None:
    # Found by the security review: a pattern that backtracked over a value with a line break
    # took about n squared steps.
    started = time.perf_counter()
    DETECTOR.detect(text)
    DETECTOR.detect_keyed(text, "password")
    assert time.perf_counter() - started < 15.0


def test_a_first_word_with_a_digit_after_an_authorization_name_is_a_credential() -> None:
    # Decision 9: a credential without a scheme, followed by another word.
    text = "Authorization: " + _PASSWORD + " user=app"
    assert _PASSWORD in _found(DETECTOR, text, "SECRET")
    assert _keyed(DETECTOR, _PASSWORD + " expired", "Authorization", "SECRET") == [_PASSWORD]


@pytest.mark.parametrize("scheme", ["SCRAM-SHA-256", "SCRAM-SHA-1", "AWS4-HMAC-SHA256"])
def test_a_scheme_that_holds_a_digit_stays(scheme: str) -> None:
    text = "Authorization: " + scheme + " " + _HEX
    assert _found(DETECTOR, text, "SECRET") == [_HEX]


@pytest.mark.parametrize("value", ["Bearer <token>", "Bearer ${TOKEN}", "Bearer null", "Token ***"])
def test_a_placeholder_after_a_scheme_is_not_a_secret(value: str) -> None:
    assert _found(DETECTOR, '{"Authorization": "' + value + '"}', "SECRET") == []
    assert _keyed(DETECTOR, value, "Authorization", "SECRET") == []


def test_a_value_on_several_lines_with_an_ellipsis_is_a_secret_under_a_key() -> None:
    value = _PASSWORD + "\nrotate soon..."
    assert _keyed(DETECTOR, value, "secret", "SECRET") == [value]
    assert _keyed(DETECTOR, "rotate soon...", "secret", "SECRET") == []


# --- Slice 45: XML elements with attributes, a prefix, CDATA or a naming attribute, and ----------
# --- credentials of letters only after an Authorization name -------------------------------------

# Twenty letters, the shape of a credential written without a digit.
_LETTERS = "AbCdEf" + "GhIjKlMnOpQrSt"
# WS-Security's password type: a long URI ending in `#PasswordText`, on a synthetic host.
_WSSE_TYPE = "http://docs.example.org/wss/2004/01/username-token-profile-1.0#PasswordText"

XML_NAMED = [
    '<password type="string">' + _PASSWORD + "</password>",
    "<password type='string' encrypted=\"no\">" + _PASSWORD + "</password>",
    "<ns:password>" + _PASSWORD + "</ns:password>",
    '<wsse:Password Type="' + _WSSE_TYPE + '">' + _PASSWORD + "</wsse:Password>",
    '<password\n    type="string">\n  ' + _PASSWORD + "\n</password>",
    "<Password>" + _PASSWORD + "</Password >",
    "<ns:token>" + _PASSWORD + "</ns:token>",
    "<password><![CDATA[" + _PASSWORD + "]]></password>",
    "<password>\n  <![CDATA[" + _PASSWORD + "]]>\n</password>",
    '<add key="DbPassword" value="' + _PASSWORD + '" />',
    "<add key='Password' value='" + _PASSWORD + "'/>",
    '<add value="' + _PASSWORD + '" key="DbPassword"/>',
    '<add KEY="DbPassword" VALUE="' + _PASSWORD + '"/>',
    '<property name="password" value="' + _PASSWORD + '"/>',
    '<property name="spring.datasource.password">' + _PASSWORD + "</property>",
    '<entry key="db.password">' + _PASSWORD + "</entry>",
    '<entry key="db.password"><![CDATA[' + _PASSWORD + "]]></entry>",
    '<Parameter name="password" value="' + _PASSWORD + '" override="false"/>',
    '<input type="password" name="password" value="' + _PASSWORD + '">',
    '<password value="' + _PASSWORD + '"/>',
    # Found by the security review: a prefixed naming attribute, and Struts 2's `<param>`.
    '<meta-data android:name="com.example.API_SECRET" android:value="' + _PASSWORD + '"/>',
    '<sys:String x:Key="ApiKey">' + _PASSWORD + "</sys:String>",
    '<param name="password">' + _PASSWORD + "</param>",
]


@pytest.mark.parametrize("text", XML_NAMED)
def test_an_xml_element_named_for_a_secret_gives_its_value(text: str) -> None:
    assert _found(DETECTOR, text, "SECRET") == [_PASSWORD]


def test_a_cdata_section_gives_a_value_with_markup_characters() -> None:
    value = "Zq7v<Px3L&m9Kd>"
    assert _found(DETECTOR, "<password><![CDATA[" + value + "]]></password>", "SECRET") == [value]


@pytest.mark.parametrize(
    "text",
    [
        '<add key="PasswordMinLength" value="8"/>',
        '<add key="RequirePassword" value="true"/>',
        '<add key="Password" value=""/>',
        '<add key="Password" value="${DB_PASSWORD}"/>',
        '<add key="password" value="password"/>',
        '<add key="ApiKeyHeader" value="X-Api-Key"/>',
        '<property name="password"/>',
        "<password/>",
        '<password type="string"/>',
        '<input type="password" name="password">',
        "<password>" + _PASSWORD,
        "<password>" + _PASSWORD + "</passwd>",
        "<a:password>" + _PASSWORD + "</b:password>",
        "<password><![CDATA[" + _PASSWORD,
        "<password><![CDATA[" + _PASSWORD + "]]>",
        "<passwordPolicy>" + _PASSWORD + "</passwordPolicy>",
        '<add name="Default" connectionString="Server=db"/>',
        # An empty element has no content, and an element's own name is the one its value is
        # checked against (found by the mutation check).
        "<password/>" + _PASSWORD + "</password>",
        '<authorization name="password">Bearer</authorization>',
        '<DbPassword name="api_key">dbpassword</DbPassword>',
        # XAML's `x:Name` names a control and its content is a label (second security review).
        '<Button x:Name="btnSavePassword">Save</Button>',
        '<TextBlock x:Name="lblApiKey">API key:</TextBlock>',
        # A documentation comment describes the parameter it names (found while specifying:
        # 24 spans in .NET's IntelliSense files).
        '/// <param name="token">The token to trigger shutdown.</param>',
        '<typeparam name="TSecret">The type of the secret.</typeparam>',
        "<PARAM name='password'>A password of 8 characters or more.</PARAM>",
    ],
)
def test_an_xml_element_without_a_secret_gives_nothing(text: str) -> None:
    assert _found(DETECTOR, text, "SECRET") == []


def test_a_value_attribute_of_a_param_element_is_read() -> None:
    # An HTML `<param>` of an `<object>` holds its value in an attribute, not a description.
    text = '<param name="password" value="' + _PASSWORD + '">'
    assert _found(DETECTOR, text, "SECRET") == [_PASSWORD]


def test_only_the_last_cdata_section_opened_before_its_end_is_read() -> None:
    # Linear: every section opened before one end shares it, and only the last one is read.
    text = "<password><![CDATA[a<password><![CDATA[" + _PASSWORD + "]]></password>"
    assert _found(DETECTOR, text, "SECRET") == [_PASSWORD]


@pytest.mark.parametrize("scheme", ["Token", "ApiKey", "Bearer", "Digest-Auth"])
@pytest.mark.parametrize("credential", ["AbCd" + "EfGh", _LETTERS])
def test_letters_after_a_scheme_are_a_credential_quoted_and_under_a_key(
    scheme: str, credential: str
) -> None:
    # Slice 43 says so (decision 2: a quoted value counts as written; under a key, letters only
    # count); the code dropped them as a scheme word alone.
    value = scheme + " " + credential
    assert _found(DETECTOR, '{"Authorization": "' + value + '"}', "SECRET") == [credential]
    assert _keyed(DETECTOR, value, "Authorization", "SECRET") == [credential]
    assert _keyed(DETECTOR, value, "proxy_authorization", "SECRET") == [credential]


@pytest.mark.parametrize(
    "text",
    [
        "Authorization: Token " + _LETTERS,
        "authorization: token " + _LETTERS + ".",
        "Proxy-Authorization: ApiKey " + _LETTERS,
        "| Authorization: Token " + _LETTERS + " | 401 |",
        "curl -H 'Authorization: Token " + _LETTERS + "' https://api.example.com/v1",
        "Authorization: Token " + _LETTERS[:16],
    ],
)
def test_sixteen_letters_after_a_scheme_are_a_credential_unquoted(text: str) -> None:
    # Decision 2 of this slice: 16 letters, as slice 42 asks of `Bearer` credentials.
    credential = _LETTERS[:16] if text.endswith(_LETTERS[:16]) else _LETTERS
    assert _found(DETECTOR, text, "SECRET") == [credential]


@pytest.mark.parametrize(
    "text",
    [
        "Authorization: Token " + _LETTERS[:15],
        "Authorization: Bearer tokens are sent in a header.",
        "Authorization: Basic authentication is not enough.",
        "Authorization: Token abc_def-ghi.jklmnop",
    ],
)
def test_fewer_than_sixteen_letters_after_a_scheme_stay_unquoted(text: str) -> None:
    # Decision 2 of slice 43 still holds below 16 letters, and for values of letters, `_`, `-`
    # and `.`.
    assert _found(DETECTOR, text, "SECRET") == []


@pytest.mark.parametrize(
    ("text", "credential"),
    [
        ('{"Authorization": "' + _LETTERS + '"}', _LETTERS),
        ('{"Authorization": "' + _LETTERS[:16] + '"}', _LETTERS[:16]),
        ("Authorization: " + _LETTERS, _LETTERS),
        ("Authorization: " + _LETTERS + "\nnext", _LETTERS),
        ("Authorization: " + _LETTERS + " expired", _LETTERS),
        ('{"Authorization": "' + _LETTERS + ' expired"}', _LETTERS),
        ('<add key="Authorization" value=\'' + _LETTERS + "'/>", _LETTERS),
    ],
)
def test_sixteen_letters_alone_after_an_authorization_name_are_a_credential(
    text: str, credential: str
) -> None:
    assert _found(DETECTOR, text, "SECRET") == [credential]


@pytest.mark.parametrize(
    "value", ["PrivateToken", "SharedKeyLite", "Negotiate", "Bearer", _LETTERS[:15]]
)
def test_fewer_than_sixteen_letters_alone_are_a_scheme_word(value: str) -> None:
    assert _found(DETECTOR, '{"Authorization": "' + value + '"}', "SECRET") == []
    assert _found(DETECTOR, "Authorization: " + value, "SECRET") == []
    assert _keyed(DETECTOR, value, "Authorization", "SECRET") == []


@pytest.mark.parametrize(
    "key", ["Authorization", "authorization", "Proxy-Authorization", "proxy_authorization"]
)
def test_sixteen_letters_alone_under_an_authorization_key_are_a_credential(key: str) -> None:
    assert _keyed(DETECTOR, _LETTERS, key, "SECRET") == [_LETTERS]
    assert _keyed(DETECTOR, _LETTERS + " expired", key, "SECRET") == [_LETTERS]


_SCHEMES = st.sampled_from(["Token", "ApiKey", "Bearer", "Basic", "Digest-Auth", "SSWS"])


def _credential_letters(value: str) -> bool:
    return _placeholder_free(value) and value.casefold() != "authorization"


@given(_SCHEMES, st.text(st.sampled_from(string.ascii_letters), min_size=1, max_size=40))
def test_any_letters_after_a_scheme_are_one_secret_quoted_and_under_a_key(
    scheme: str, letters: str
) -> None:
    assume(_credential_letters(letters))
    prefix = '{"Authorization": "' + scheme + " "
    text = prefix + letters + '"}'
    assert _only_secret(text, len(prefix), len(prefix) + len(letters))
    assert _keyed(DETECTOR, scheme + " " + letters, "Authorization", "SECRET") == [letters]


@given(
    st.one_of(st.just(""), _SCHEMES.map(lambda scheme: scheme + " ")),
    st.text(st.sampled_from(string.ascii_letters), min_size=16, max_size=40),
    st.sampled_from(["", "\n", " | 401", ". Retry."]),
)
def test_any_sixteen_letters_after_an_authorization_name_are_one_secret(
    scheme: str, letters: str, after: str
) -> None:
    assume(_credential_letters(letters))
    prefix = "Authorization: " + scheme
    text = prefix + letters + after
    assert _only_secret(text, len(prefix), len(prefix) + len(letters))


# What an XML value may hold, written as is: no markup and no placeholder.
_XML_TEXT = st.text(st.characters(codec="utf-8", exclude_characters="<>&\"'"), min_size=1)


@given(
    _XML_TEXT,
    st.sampled_from(["", "ns:", "wsse:"]),
    st.sampled_from(["", ' type="string"', " a='1' b=\"2\"", "\n  Type='x'"]),
    st.sampled_from(["password", "Password", "token", "apiKey"]),
    st.booleans(),
)
def test_any_value_of_an_xml_element_named_for_a_secret_is_one_secret(
    value: str, prefix: str, attributes: str, name: str, cdata: bool
) -> None:
    assume(_placeholder_free(value) and value.casefold() != name.casefold())
    # A value that holds a field of its own (`token: x`) gives that secret too.
    assume(_secret_offsets(value) == [])
    opening = "<" + prefix + name + attributes + ">" + ("<![CDATA[" if cdata else "")
    closing = ("]]>" if cdata else "") + "</" + prefix + name + ">"
    text = opening + value + closing
    assert _only_secret(text, len(opening), len(opening) + len(value))


@given(
    _XML_TEXT,
    st.sampled_from(['<add key="{}" value="', "<property name='{}' value='"]),
    st.sampled_from(["DbPassword", "password", "spring.datasource.password", "API_KEY"]),
)
def test_any_value_attribute_under_a_naming_attribute_is_one_secret(
    value: str, template: str, name: str
) -> None:
    assume(_placeholder_free(value) and value.casefold() != name.casefold())
    assume(_secret_offsets(value) == [])
    opening = template.format(name)
    text = opening + value + opening[-1] + "/>"
    assert _only_secret(text, len(opening), len(opening) + len(value))


# --- Found by the security review of slice 45 ---------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        '<add key="Authorization" value="Token ' + _PASSWORD + '"/>',
        "<Authorization>\n  Token " + _PASSWORD + "\n</Authorization>",
        "<ns:authorization type='x'><![CDATA[Bearer " + _PASSWORD + "]]></ns:authorization>",
    ],
)
def test_an_xml_authorization_value_gives_its_credentials_without_the_scheme(text: str) -> None:
    # The scheme word stays, so the credential alone is the entity, replaced where it is written
    # again.
    assert _found(DETECTOR, text, "SECRET") == [_PASSWORD]


@pytest.mark.parametrize("scheme", ["SharedAccessSignature", "sharedaccesssignature"])
def test_a_long_scheme_word_that_is_known_stays(scheme: str) -> None:
    # Azure Service Bus, Event Hubs and IoT Hub: `SharedAccessSignature`, 21 letters.
    credentials = "sr=sb%3a%2f%2fns.example.org%2fq&sig=" + _PASSWORD + "%3d&se=1700000000&skn=app"
    value = scheme + " " + credentials
    assert _found(DETECTOR, '{"Authorization": "' + value + '"}', "SECRET") == [credentials]
    assert _keyed(DETECTOR, value, "Authorization", "SECRET") == [credentials]
    assert _keyed(DETECTOR, scheme, "Authorization", "SECRET") == []
    assert _found(DETECTOR, "Authorization: " + scheme, "SECRET") == []
    assert scheme not in _found(DETECTOR, "Authorization: " + value, "SECRET")


def test_a_known_scheme_alone_is_not_a_credential() -> None:
    for scheme in ("SCRAM-SHA-256", "AWS4-HMAC-SHA256"):
        assert _keyed(DETECTOR, scheme, "Authorization", "SECRET") == []


def test_a_placeholder_first_word_is_no_credential_and_what_follows_is_a_scheme_word() -> None:
    # Found by the security review: twenty `x` are a placeholder, not a credential, so what
    # follows them is read as a value alone.
    assert _found(DETECTOR, '{"Authorization": "' + "x" * 20 + ' expired"}', "SECRET") == []


@pytest.mark.parametrize(
    "text",
    [
        '<param name="password">The password of the user.</param>',
        "<param name='apiKey'>\n  The key to use.\n</param>",
    ],
)
def test_a_param_whose_content_holds_several_words_is_a_description(text: str) -> None:
    assert _found(DETECTOR, text, "SECRET") == []


# --- Found by the mutation check of slice 45 ----------------------------------------------------


def test_a_first_word_of_fewer_than_sixteen_letters_is_a_scheme_word() -> None:
    word = _LETTERS[:15]
    assert _found(DETECTOR, "Authorization: " + word + " " + _HEX, "SECRET") == [_HEX]
    assert _found(DETECTOR, '{"Authorization": "' + word + " " + _HEX + '"}', "SECRET") == [_HEX]
    # So what follows it is credentials after a scheme word, letters only included.
    short = "AbCd" + "EfGh"
    assert _found(DETECTOR, '{"Authorization": "' + word + " " + short + '"}', "SECRET") == [short]


@pytest.mark.parametrize("name", ["password", "DB_PASSWORD", "api_key"])
def test_sixteen_letters_unquoted_under_another_name_stay(name: str) -> None:
    # Only an Authorization name makes 16 letters a credential; elsewhere slice 43's decision 2
    # holds: an unquoted value of letters reads as code or prose.
    assert _found(DETECTOR, name + "=" + _LETTERS, "SECRET") == []


# --- An object key read as a text is read (slice 46) --------------------------------------------


def _forms_of(*keys: tuple[str, int]) -> dict[str, str]:
    return {f"{key}-{name}": form for key, at in keys for name, form in _key_forms(key, at).items()}


SSN_KEY_FORMS = _forms_of(("ssn", 1), ("customer_ssn", 10), ("SSN", 1), ("socialSecurityNumber", 3))
# A percent escape of a percent sign, and an HTML reference written escaped: two levels.
SSN_KEY_FORMS |= {"percent-escaped-percent": "%2573sn", "escaped-reference": "&amp;#115;sn"}
SECRET_KEY_FORMS = _forms_of(
    ("password", 4), ("api_key", 3), ("client_secret", 9), ("pwd", 1), ("GITHUB_TOKEN", 6)
)
OTHER_KEY_FORMS = _forms_of(("note", 1), ("order_id", 5), ("tin", 1), ("tax_id", 3))


@pytest.mark.parametrize("key", list(SSN_KEY_FORMS.values()), ids=list(SSN_KEY_FORMS))
def test_a_key_in_another_form_names_an_ssn(key: str) -> None:
    for value in ("078051120", "078 05 1120"):
        assert _keyed(DETECTOR, value, key, "NATIONAL_ID") == [value]


@pytest.mark.parametrize("key", list(SECRET_KEY_FORMS.values()), ids=list(SECRET_KEY_FORMS))
def test_a_key_in_another_form_names_a_secret(key: str) -> None:
    for value in (_PASSWORD, _HEX, "tangerine" + "harbor"):
        assert _keyed(DETECTOR, value, key, "SECRET") == [value]


@pytest.mark.parametrize(
    "key",
    [full_width("Authorization"), mathematical("Authorization", MATH_BOLD), "A%75thorization"],
    ids=["full-width", "bold", "percent"],
)
def test_an_authorization_key_in_another_form_gives_the_credentials_without_the_scheme(
    key: str,
) -> None:
    assert _keyed(DETECTOR, "Token " + _LETTERS, key, "SECRET") == [_LETTERS]


def test_a_key_that_names_an_ssn_only_as_written_still_names_one() -> None:
    # Removing the invisible character joins the words: `ssnnumber` names no SSN.
    key = "ssn" + _ZWSP + "number"
    assert not names_ssn(decode(key).text)
    assert _keyed(DETECTOR, "078051120", key, "NATIONAL_ID") == ["078051120"]


@pytest.mark.parametrize(
    ("key", "value", "expected"),
    [
        ("password" + full_width("Authorization"), "tangerine" + "harbor", ["tangerineharbor"]),
        ("password" + full_width("Authorization"), "hunter two", ["hunter two", "two"]),
        ("Authorization" + full_width("Password"), "Token super" + "secret", ["supersecret"]),
        ("Authorization" + full_width("Password"), "Bearer super" + "secret", ["supersecret"]),
        # The value repeats the key read decoded, which names it, but not the key as written.
        ("xPass" + _ZWSP + "word", "xPassword", ["xPassword"]),
    ],
    ids=["authorization-folded", "two-words", "token", "bearer", "repeats-the-decoded-key"],
)
def test_a_key_whose_two_readings_name_a_secret_reads_the_value_under_both(
    key: str, value: str, expected: list[str]
) -> None:
    # Found by the security review: read under the decoded key only, each value was sent.
    assert _keyed(DETECTOR, value, key, "SECRET") == expected


def test_a_value_that_repeats_its_key_is_no_secret() -> None:
    assert _keyed(DETECTOR, "xPassword", "xPassword", "SECRET") == []
    assert _keyed(DETECTOR, "xPassword", full_width("xPassword"), "SECRET") == []


def test_a_path_under_a_pwd_key_in_another_form_is_no_secret() -> None:
    for key in ("pwd", full_width("pwd"), "p%77d"):
        assert _keyed(DETECTOR, "/srv/app", key, "SECRET") == []
        assert _keyed(DETECTOR, _PASSWORD, key, "SECRET") == [_PASSWORD]


@pytest.mark.parametrize("key", list(OTHER_KEY_FORMS.values()), ids=list(OTHER_KEY_FORMS))
def test_a_key_in_another_form_that_names_nothing_gives_the_spans_of_detect(key: str) -> None:
    for value in ("078051120", _PASSWORD, "Ana " + _PASSWORD + " 078 05 1120"):
        assert DETECTOR.detect_keyed(value, key) == DETECTOR.detect(value)


_PLAIN_KEYS = [key for key in SSN_KEYS + OTHER_KEYS + SECRET_NAMES + NOT_SECRET_NAMES if key]


@given(
    st.sampled_from(_PLAIN_KEYS).flatmap(
        lambda key: st.tuples(
            st.just(key), st.integers(0, len(key) - 1), st.sampled_from(_KEY_FORM_NAMES)
        )
    ),
    st.sampled_from(["078051120", "078 05 1120", _PASSWORD, _LETTERS, "Token " + _LETTERS]),
)
def test_a_key_in_any_form_names_at_least_what_it_names_written_plainly(
    drawn: tuple[str, int, str], value: str
) -> None:
    key, at, form = drawn
    written = _key_forms(key, at)[form]
    assert decode(written).text == key
    assert set(DETECTOR.detect_keyed(value, key)) <= set(DETECTOR.detect_keyed(value, written))


_NAMES = [name for name in SECRET_NAMES + NOT_SECRET_NAMES + SSN_KEYS if name.isascii() and name]
_FOLDS = st.sampled_from([full_width, lambda name: mathematical(name, MATH_BOLD)])
# A name of these lists joined to another, one of them in folded letters, in any order: the two
# readings of such a key may name two different secrets (found by the security review of slice
# 46). The other name is an Authorization name half the time, which reads a value differently
# from every other name.
_OTHER_NAMES = st.one_of(
    st.sampled_from(["Authorization", "authorization", "Proxy-Authorization"]),
    st.sampled_from(_NAMES),
)
_ORDERS = (
    lambda name, other, fold: fold(name) + other,
    lambda name, other, fold: name + fold(other),
    lambda name, other, fold: fold(other) + name,
    lambda name, other, fold: other + fold(name),
)
_MIXED_KEYS = st.builds(
    lambda order, name, other, fold: order(name, other, fold),
    st.sampled_from(_ORDERS),
    st.sampled_from(_NAMES),
    _OTHER_NAMES,
    _FOLDS,
)
_KEYED_VALUES = st.sampled_from(
    [
        "tangerine" + "harbor",
        "hunter two",
        "Token super" + "secret",
        "Bearer super" + "secret",
        "Token " + _LETTERS,
        _LETTERS,
        _PASSWORD,
        "/srv/app",
        "078051120",
    ]
)


@given(st.one_of(_MIXED_KEYS, _keys_in_a_form(_NAMES)), _KEYED_VALUES)
def test_every_reading_of_a_key_that_names_a_secret_gives_its_secrets(key: str, value: str) -> None:
    keyed = {
        (span.start, span.end)
        for span in DETECTOR.detect_keyed(value, key)
        if span.entity_type == "SECRET"
    }
    for name in (key, decode(key).text):
        if names_secret(name):
            assert set(_keyed_secret(value, name)) <= keyed


@pytest.mark.parametrize(
    "key",
    [
        full_width("a") * 1_000_000,
        "%25" * 300_000 + "41",
        (chr(92) + "u005c") * 150_000 + "ssn",
        (_ZWSP + "a") * 500_000,
    ],
    ids=["full-width", "percent-chain", "backslash-chain", "invisible"],
)
def test_a_long_key_is_read_in_linear_time(key: str) -> None:
    started = time.perf_counter()
    DETECTOR.detect_keyed("078051120", key)
    # Reading a key is linear, at most MAX_LEVELS times (well under 2 s here); the bound sits
    # far above it, as in test_adversarial_input_is_scanned_in_linear_time.
    assert time.perf_counter() - started < 15.0


# --- Slice 49: Markdown's marks of emphasis and code ----------------------------------------------

_MAIL = "ana.vidal@example.org"
_IPV6 = "2001:db8::8a2e:370:7334"
# A generated password: an unquoted value stops at some of its symbols.
_SYMBOLS = "G7#kPz" + "&2m,Qx" + "(9Tw."


@pytest.mark.parametrize("marks", ["_", "__", "___", "*", "**", "`", "**_"])
def test_an_address_between_the_marks_of_emphasis_is_found_without_them(marks: str) -> None:
    text = f"Write to {marks}{_MAIL}{marks[::-1]}, please"
    assert _found(DETECTOR, text) == [_MAIL]


@pytest.mark.parametrize(
    "text",
    [
        f"_Write to {_MAIL}_",
        f"{_MAIL}_2024.mbox",
        f"{_MAIL}___",
        f"_{_MAIL}, and more_",
        f"__{_MAIL} and others__",
    ],
)
def test_an_underscore_ends_an_address(text: str) -> None:
    assert _found(DETECTOR, text) == [_MAIL]


@pytest.mark.parametrize(
    ("text", "addresses"),
    [
        (f"quilezana@example.org_{_MAIL}", ["quilezana@example.org", _MAIL]),
        (f"_a@example.org__{_MAIL}_b@example.com_", ["a@example.org", _MAIL, "b@example.com"]),
        ("a@example.org_@example.com", ["a@example.org", "_@example.com"]),
        ("a@example.org_%x@example.com_", ["a@example.org", "%x@example.com"]),
    ],
)
def test_an_address_may_start_at_the_underscore_that_ends_another(
    text: str, addresses: list[str]
) -> None:
    assert _found(DETECTOR, text) == addresses


@pytest.mark.parametrize(
    "address", ["_ana@example.org", "__ana@example.org", "_@example.org", "_a_b_@example.org"]
)
def test_an_underscore_that_opens_no_emphasis_stays_in_the_address(address: str) -> None:
    assert _found(DETECTOR, f"Write to {address}, please") == [address]


def test_an_address_of_marks_only_is_found_whole() -> None:
    assert _found(DETECTOR, "Write to _@example.org_ now") == ["_@example.org"]


@pytest.mark.parametrize("marks", ["_", "__", "___", "____", "*", "`"])
def test_an_ipv6_address_between_the_marks_of_emphasis_is_found(marks: str) -> None:
    assert _found(DETECTOR, f"Host {marks}{_IPV6}{marks} is up") == [_IPV6]


@pytest.mark.parametrize(
    "text", ["my_abc::def", "abc::def_x", "x__be::ad", ":abc::def", "abc::def:ghi"]
)
def test_an_identifier_with_colons_is_no_ipv6_address(text: str) -> None:
    assert _found(DETECTOR, text, "IP_ADDRESS") == []


_MARKED_PIECES = st.sampled_from(
    ["*", "**", "***", "_", "__", "`", "``", " ", "\n", ":", "=", ": ", "password", "token",
     "API key", "Authorization", "Bearer ", '"', "{", "}", ";", ",", "&", "a", "x1", "9",
     _PASSWORD, "***", "<password>", "</password>"]
)  # fmt: skip
_MARKED_NAMES = [
    "**Password:** ", "**Password**: ", "**Password** : ", "*Password*: ", "*Password:* ",
    "_Password:_ ", "__Password:__ ", "***Password:*** ", "**_Password_**: ",
    "**Database password:** ", "`password`: ", "``password``: ", "**`password`**: ",
    "- **API key**: ", "**DB_PASSWORD**=", "`DB_PASSWORD`=", '**"password"**: ',
    "> **Client secret:** ", "**Authorization:** Token ",
]  # fmt: skip


@pytest.mark.parametrize(
    ("before", "marks"),
    [
        (before, marks)
        for before in _MARKED_NAMES
        for marks in ("", "`", "``", "**", "_")
        # Right after = a star is a character of the value.
        if not (before.endswith("=") and marks in ("**", "_"))
    ],
)
def test_a_secret_whose_name_or_value_has_marks_is_found(before: str, marks: str) -> None:
    text = f"{before}{marks}{_PASSWORD}{marks}\nNext line"
    assert _found(DETECTOR, text) == [_PASSWORD]


@pytest.mark.parametrize("text", [f"**Password: {_PASSWORD}**", f"_token: {_PASSWORD}_, ok"])
def test_the_marks_around_an_unquoted_value_are_no_part_of_the_secret(text: str) -> None:
    assert _found(DETECTOR, text) == [_PASSWORD]


@pytest.mark.parametrize("value", [f"**{_PASSWORD}**", f"_{_PASSWORD}_", f"x *{_PASSWORD}*"])
def test_a_quoted_or_braced_value_keeps_its_marks(value: str) -> None:
    assert _found(DETECTOR, f'password: "{value}"') == [value]
    assert _found(DETECTOR, f"Pwd={{{value}}};") == [value]


@pytest.mark.parametrize("name", ["**Password:** ", "`password`: ", "API key: "])
@pytest.mark.parametrize("value", [f"*{_PASSWORD}*", f"_{_PASSWORD}_", "*Contraseña*", "postgres"])
def test_a_quoted_value_after_a_marked_name_counts_as_written(name: str, value: str) -> None:
    assert _found(DETECTOR, f'{name}"{value}"') == [value]
    assert _found(DETECTOR, f"{name}' {value} '") == [value]


def test_a_value_in_xml_keeps_its_marks() -> None:
    assert _found(DETECTOR, "<password>__01__</password>") == ["__01__"]


def test_a_value_that_reads_as_code_without_its_marks_keeps_them() -> None:
    assert _found(DETECTOR, "Password: **postgres**") == ["**postgres**"]
    assert _found(DETECTOR, "Password: **123456**") == ["**123456**"]


def test_a_value_between_backquotes_ends_at_the_last_one() -> None:
    assert _found(DETECTOR, f"**Password:** `{_SYMBOLS}`, then") == [_SYMBOLS]
    assert _found(DETECTOR, f"password=``{_SYMBOLS}``") == [_SYMBOLS]


@pytest.mark.parametrize(
    "text",
    [
        "`token`: `string`",
        "`password`: `required.`",
        "**Password:** The password to use",
        "KEY_PASSWORD=`openssl rand -hex 16`",
        "**Password:** `correct horse 9`",
        "**Token:** `<token>`",
        "**Password:** `***`",
        "**Password:** ********",
        "`max_tokens`: `4096b`",
    ],
)
def test_a_value_between_backquotes_that_reads_as_code_is_no_secret(text: str) -> None:
    assert _found(DETECTOR, text) == []


@pytest.mark.parametrize("word", ["Contraseña", "Íñigo", "Peña-Vidal", "пароль"])
def test_a_word_of_letters_of_any_script_after_a_marked_name_is_no_secret(word: str) -> None:
    assert _found(DETECTOR, f"**Password:** {word} Vidal") == []
    assert _found(DETECTOR, f"API key: `{word}`") == []
    assert _found(DETECTOR, f'**Password:** "{word}"') == [word]
    # Without marks it is one, as before slice 49.
    assert _found(DETECTOR, f"Password: {word}") == [word]


def test_credentials_of_letters_after_a_marked_authorization_name_are_a_secret() -> None:
    assert _found(DETECTOR, f"**Authorization:** Token {_LETTERS}") == [_LETTERS]
    assert _found(DETECTOR, f"`Authorization`: `Token {_LETTERS}`") == [_LETTERS]
    assert _found(DETECTOR, f"**Authorization:** Token **{_LETTERS}**") == [_LETTERS]


def test_marks_inside_code_are_characters() -> None:
    for value in (f"*{_PASSWORD}*", f"a_*{_PASSWORD}*_b", f"**{_PASSWORD}"):
        assert _found(DETECTOR, f"**Password:** `{value}` and **more**") == [value]


@pytest.mark.parametrize(
    "text",
    [
        "password=*** user=ana2",
        "user=***, password=*** host=db1.example.org",
        "user:***, password:*** host=db1.example.org",
        "password=***&token=***&user=ana2",
        '{"password": "***", "user": "ana2", "token": "***"}',
        "DB_PASSWORD=**** DB_HOST=db1.example.org",
    ],
)
def test_a_masked_value_hides_no_field(text: str) -> None:
    assert _found(DETECTOR, text) == []


@pytest.mark.parametrize(
    "text",
    [
        f"**Password:\n** {_PASSWORD}",
        f"****Password:**** {_PASSWORD}",
        f"a**Password:** {_PASSWORD}",
        f"** Password:** {_PASSWORD}",
        f"**Password: ** {_PASSWORD}",
        f"*Password:** {_PASSWORD}",
        f"Password:** {_PASSWORD}",
    ],
)
def test_marks_that_do_not_pair_are_characters(text: str) -> None:
    assert _found(DETECTOR, text) == []


@pytest.mark.parametrize(
    "text",
    [
        # Backquotes on two lines are no pair, so the marks between them are marks.
        f"Run `make\n**Password:** {_PASSWORD}\nmake` again.",
        # A pair is over once it closes: the next closing run has none to close.
        f"**Note** see** above. **Password:** {_PASSWORD}",
        f"`a` b` c `password`: {_PASSWORD}",
    ],
)
def test_other_marks_around_a_marked_name_do_not_hide_its_value(text: str) -> None:
    # Found by the mutation check.
    assert _found(DETECTOR, text) == [_PASSWORD]


@given(st.lists(_MARKED_PIECES, max_size=24).map("".join))
def test_the_text_without_marks_keeps_every_offset(text: str) -> None:
    plain, code = _without_marks(text)
    assert len(plain) == len(text)
    assert all(new in (old, " ") for old, new in zip(text, plain, strict=True))
    assert {old for old, new in zip(text, plain, strict=True) if new != old} <= set("*_`")
    assert all(0 < start < end < len(text) for start, end in code.items())


@pytest.mark.parametrize("value", [f"*{_PASSWORD}*", f"_{_PASSWORD}_", f"**{_PASSWORD}**"])
@pytest.mark.parametrize("separator", ["=", ":"])
def test_a_star_right_after_the_separator_is_a_character_of_the_value(
    separator: str, value: str
) -> None:
    assert _found(DETECTOR, f"Server=db;Password{separator}{value};") == [value]


@pytest.mark.parametrize(
    "name",
    ["API key", "api key", "Api  Key", "Access key", "Secret key", "AWS Secret Access Key",
     "Private\tkey", "Signing key", "Encryption key", "Master KEY"],
)  # fmt: skip
def test_a_key_named_in_two_words_is_a_secret(name: str) -> None:
    assert _found(DETECTOR, f"{name}: {_PASSWORD}.") == [_PASSWORD]
    assert _found(DETECTOR, f'"{name}" = "{_PASSWORD}"') == [_PASSWORD]


@pytest.mark.parametrize(
    "text",
    [
        "Primary key: id2",
        "Public key: AbC1",
        "keyapi key: AbC1",
        "API\nkey: AbC1",
        "API key: required",
        "API keys: 2b",
    ],
)
def test_other_words_before_key_name_no_secret(text: str) -> None:
    assert _found(DETECTOR, text) == []


def test_a_field_after_a_name_of_two_words_is_still_found() -> None:
    # Read with the name `API key`, the value is `password:`, which would hide the next field.
    assert _found(DETECTOR, f"API key: password={_PASSWORD}")[-1] == _PASSWORD
    assert _found(DETECTOR, f"API key: password: {_PASSWORD}") == [_PASSWORD]


@given(st.lists(_MARKED_PIECES, max_size=24).map("".join))
def test_the_reading_without_marks_loses_no_secret(text: str) -> None:
    held = {index for start, end in _secret_offsets(text) for index in range(start, end)}
    for start, end in (*_scan_fields(text, text), *_scan_xml_secrets(text)):
        lost = {text[index] for index in range(start, end) if index not in held}
        assert lost <= set("*_`")


@given(
    st.sampled_from(["*", "**", "***", "_", "__", "___", "`", "``", "```"]),
    st.sampled_from(["", "*", "**", "_", "`", "``"]),
    st.sampled_from(["password", "DB_PASSWORD", "Client secret", "API key", "access_token"]),
    st.booleans(),
    st.text(st.sampled_from(string.ascii_letters + string.digits), min_size=4, max_size=20),
)
def test_a_password_between_any_marks_is_one_secret(
    around: str, value_marks: str, name: str, inside: bool, value: str
) -> None:
    assume(re.fullmatch(r"[A-Za-z]+|[0-9]+", value) is None)
    named = f"{around}{name}:{around} " if inside else f"{around}{name}{around}: "
    text = f"- {named}{value_marks}{value}{value_marks}"
    assert _found(DETECTOR, text, "SECRET") == [value]


@pytest.mark.parametrize(
    "text",
    [
        "*a* " * 50_000,
        "**a " * 50_000,
        "`a`" * 60_000,
        "`a *b* " * 30_000,
        "*a _b `c **d " * 15_000,
        "_" * 200_000,
        "*_`" * 60_000,
        "**Password:** " * 14_000,
        "password: `x9` " * 13_000,
        "password: `x9" * 15_000,
        "password: `" + "x" * 200_000,
        "password: ` x9` *x9* " * 9_000,
        "API key: " * 22_000,
        "_a@example.org_" * 13_000,
        "_" * 100_000 + "@example.org" + "_" * 100_000,
        "a@example.org" + "_" * 200_000,
        "_abc:" * 40_000,
    ],
    ids=lambda text: text[:12],
)
def test_marks_are_read_in_linear_time(text: str) -> None:
    started = time.perf_counter()
    RuleDetector(enabled_types={"EMAIL", "SECRET", "IP_ADDRESS"}).detect(text)
    # Well under 1 s here; the bound sits far above it, as in the other timing tests.
    assert time.perf_counter() - started < 15.0
