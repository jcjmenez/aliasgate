"""The leak probe's oracle, matrix and counting (tools/leak_probe.py). Synthetic values only; the
gateway runs in process with both upstreams mocked."""

import asyncio
import json
import logging
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

import leak_probe as probe
from aliasgate.config import Settings
from aliasgate.engine import Pseudonymizer
from aliasgate.factory import build_pseudonymizer

BACKSLASH = chr(92)


def _body(value: Any) -> bytes:
    return json.dumps({"messages": [{"content": value}]}).encode()


# --- fold ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("written", "read"),
    [
        ("078" + chr(0x2011) + "05" + chr(0x2013) + "1120", "078051120"),
        ("078" + chr(0x2212) + "05+1120", "078051120"),
        ("078 05" + chr(0xA0) + "1120", "078051120"),
        ("Ana" + chr(0xAD) + "Mar" + chr(0x200B) + "ía" + chr(0x2060) + chr(0xFEFF), "anamaría"),
        ("4111" + chr(0xFE0F) + "1111", "41111111"),
        ("".join(map(chr, (0xB9, 0xB2, 0xB3, 0x2074))), "1234"),
        ("".join(map(chr, (0x2081, 0x2082, 0x2460, 0x24EA))), "1210"),
        ("".join(chr(0x0660 + digit) for digit in (0, 7, 8)), "078"),
        ("".join(chr(0xFF10 + digit) for digit in (0, 7, 8)), "078"),
        ("".join(chr(0xE0000 + ord(char)) for char in "SSN 078"), "ssn078"),
        (chr(0x0415) + "S91", "es91"),
        ("12345678" + chr(0x0396), "12345678z"),
        (chr(0x0430) + "na.vidal@example.org", "ana.vidal@example.org"),
        ("Norte", "norte"),
    ],
    ids=[
        "unicode-hyphen-and-dash",
        "minus-and-plus",
        "spaces",
        "invisible",
        "variation-selector",
        "superscript",
        "subscript-and-circled",
        "arabic-indic",
        "full-width",
        "tag-characters",
        "cyrillic-capital",
        "greek-capital",
        "cyrillic-small",
        "already-latin",
    ],
)
def test_fold_reads_a_value_as_a_reader_would(written: str, read: str) -> None:
    assert probe.fold(written) == read


def test_fold_keeps_letters_digits_and_punctuation_a_reader_needs() -> None:
    assert probe.fold("Ana.Vidal@Example.org, 078/05") == "ana.vidal@example.org,078/05"


# --- decode and readings ------------------------------------------------------------------------


def test_decode_reads_json_escapes_references_and_percent_escapes_one_level_at_a_time() -> None:
    once = BACKSLASH + "u0030" + "&#55;" + "%38" + BACKSLASH + "n"
    assert probe.decode(once) == "078\n"
    twice = BACKSLASH + BACKSLASH + "u0030"
    assert probe.decode(twice) == BACKSLASH + "u0030"
    assert probe.decode(probe.decode(twice)) == "0"


def test_decode_joins_a_surrogate_pair_and_replaces_a_lone_surrogate() -> None:
    pair = BACKSLASH + "udb40" + BACKSLASH + "udc30"
    assert probe.decode(pair) == chr(0xE0030)
    assert probe.decode(BACKSLASH + "udb40x") == chr(0xFFFD) + "x"


def test_readings_read_every_string_key_and_number_and_skip_constants() -> None:
    body = b'{"ssn": [219099999, 2.19099999e8, "x"], "flag": true, "none": null, "078": {}}'
    views = probe.readings(body)
    assert "ssn" in views
    assert "078" in views
    assert "219099999" in views
    assert "2.19099999e8" in views
    assert "x" in views
    assert not {"true", "false", "null"} & set(views)


def test_readings_keep_a_huge_exponent_as_written() -> None:
    assert probe.readings(b"[1e999999, NaN]") == ["1e999999"] * probe.LEVELS + ["nan"] * (
        probe.LEVELS
    )


def _percent(text: str, times: int) -> str:
    for _ in range(times):
        text = "".join(f"%{ord(char):02X}" for char in text)
    return text


def test_readings_decode_up_to_the_stated_number_of_levels() -> None:
    assert probe.recoverable(("078051120",), _body(_percent("078051120", probe.LEVELS - 1)))
    assert not probe.recoverable(("078051120",), _body(_percent("078051120", probe.LEVELS)))


def test_readings_decode_a_json_document_inside_a_string() -> None:
    arguments = json.dumps({"ssn": "0" + BACKSLASH + "u0037" + "8051120"})
    assert probe.recoverable(("078051120",), _body(arguments))


def test_readings_read_a_value_a_regular_expression_escapes() -> None:
    body = _body("^ana" + BACKSLASH + ".vidal@example" + BACKSLASH + ".org$")
    assert probe.recoverable(("ana.vidal@example.org",), body)


def test_recoverable_is_true_when_any_fragment_is_readable() -> None:
    body = _body("Ask Ana [PERSON_1] López about it.")
    assert probe.recoverable(("anamaría", "lópez"), body)
    assert not probe.recoverable(("anamaría",), body)
    assert not probe.recoverable(("078051120",), _body("SSN [NATIONAL_ID_1]"))


# --- the matrix ---------------------------------------------------------------------------------


def test_the_ssn_under_a_key_matrix_is_that_of_slice_35() -> None:
    built = probe.cases(probe.CANDIDATES["ssn-under-a-key"])
    tested = [case for case in built if not case.control]
    assert Counter(case.place for case in tested) == {
        "openai-arguments": 168,
        "openai-metadata": 28,
        "anthropic-input": 168,
        "anthropic-input-examples": 168,
        "openai-schema": 42,
    }
    assert len(tested) == 574
    assert len(built) - len(tested) == 14 * 14


@pytest.mark.parametrize("name", probe.CANDIDATES)
def test_every_candidate_has_controls_and_forms_under_test_in_valid_requests(name: str) -> None:
    built = probe.cases(probe.CANDIDATES[name])
    assert any(case.control for case in built)
    assert any(not case.control for case in built)
    for case in built:
        assert case.route == probe.PLACES[case.place].route
        assert case.body["messages"]
        assert case.body["model"]
        if case.route == "anthropic":
            assert case.body["max_tokens"] > 0


def test_a_form_the_oracle_cannot_read_as_written_is_refused() -> None:
    candidate = probe.Candidate("bad", "x", (probe.Form("bare", "078051120", ("078-05",)),))
    with pytest.raises(ValueError, match=r"bad/bare"):
        probe.cases(candidate)


def test_metadata_takes_flat_string_values_only_and_text_places_take_strings_only() -> None:
    candidate = probe.Candidate(
        "c",
        "x",
        (probe.Form("number", 219099999, ("219099999",)),),
        places=("openai-text", "openai-metadata", "openai-arguments"),
        shapes=tuple(probe.SHAPES),
    )
    assert [case.place for case in probe.cases(candidate)] == ["openai-arguments"] * 4
    text = probe.Candidate(
        "c",
        "x",
        (probe.Form("bare", "078051120", ("078051120",)),),
        places=("openai-metadata",),
        shapes=tuple(probe.SHAPES),
    )
    bodies = [case.body["metadata"] for case in probe.cases(text)]
    assert bodies == [{"note": "078051120"}]


def test_schema_places_write_examples_and_enum_as_lists() -> None:
    candidate = probe.Candidate(
        "c",
        "x",
        (probe.Form("bare", "078051120", ("078051120",)),),
        places=("anthropic-schema",),
        keys=("ssn",),
        schema_keywords=(("examples", "default"), ("enum", "const")),
    )
    schemas = [
        case.body["tools"][0]["input_schema"]["properties"]["ssn"]
        for case in probe.cases(candidate)
    ]
    assert schemas == [
        {"type": "string", "examples": ["078051120"], "default": "078051120"},
        {"type": "string", "enum": ["078051120"], "const": "078051120"},
    ]


def test_object_shapes_hold_the_value_under_the_key() -> None:
    shapes = {name: shape("ssn", 1) for name, shape in probe.SHAPES.items()}
    assert shapes == {
        "flat": {"ssn": 1},
        "nested": {"customer": {"name": "x", "ssn": 1}},
        "list": {"ssn": [1, "x"]},
        "object-in-a-list": {"people": [{"ssn": 1}]},
    }


def test_control_forms_go_to_control_places_when_a_candidate_names_them() -> None:
    forms = (
        probe.Form("bare", "078051120", ("078051120",)),
        probe.Form("control", "078-05-1120", ("078051120",), control=True),
    )
    candidate = probe.Candidate(
        "c", "x", forms, places=("openai-annotation",), control_places=("anthropic-text",)
    )
    placed = [(case.form, case.place) for case in probe.cases(candidate)]
    assert placed == [("bare", "openai-annotation"), ("control", "anthropic-text")]
    unnamed = probe.Candidate("c", "x", forms, places=("openai-text",))
    assert [case.place for case in probe.cases(unnamed)] == ["openai-text"] * 2


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in _strings(item)]
    if isinstance(value, list):
        return [text for item in value for text in _strings(item)]
    return []


def test_the_citation_places_hold_the_value_in_every_string_field() -> None:
    value = "Ana María López"
    openai = probe.PLACES["openai-annotation"].build(value)
    assert openai is not None
    annotations = openai["messages"][1]["annotations"]
    assert [item["url_citation"]["title"] for item in annotations] == [value]
    assert [item["url_citation"]["url"] for item in annotations] == ["https://example.com/" + value]
    anthropic = probe.PLACES["anthropic-citation"].build(value)
    assert anthropic is not None
    citations = anthropic["messages"][1]["content"][0]["citations"]
    assert [citation["type"] for citation in citations] == [
        "char_location",
        "page_location",
        "content_block_location",
        "web_search_result_location",
        "search_result_location",
    ]
    for citation in citations:
        for key, text in citation.items():
            if key in ("url", "source"):
                assert text == "https://example.com/" + value
            elif key not in ("type", "encrypted_index") and isinstance(text, str):
                assert text == value
    held = [text for text in _strings(citations) if value in text]
    assert len(held) == 12
    spoken = probe.PLACES["openai-transcript"].build(value)
    assert spoken is not None
    assert spoken["messages"][1] == {
        "role": "assistant",
        "content": None,
        "audio": {"id": "audio_example", "transcript": value},
    }


# --- running and counting -----------------------------------------------------------------------


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return probe.settings_for(tmp_path, ml=False)


def test_settings_hold_the_synthetic_dictionary_and_no_ml(settings: Settings) -> None:
    assert not settings.detection.ml.enabled
    pseudonymizer = build_pseudonymizer(settings)
    batch = pseudonymizer.pseudonymize(["Ana María López at Logística Norte Sur S.L."])
    assert "López" not in batch.texts[0]
    assert "Norte" not in batch.texts[0]


def test_a_found_value_is_replaced_and_a_missed_one_leaks(settings: Settings) -> None:
    candidate = probe.Candidate(
        "c",
        "x",
        (
            probe.Form("missed", "Order 078051120 shipped.", ("078051120",)),
            probe.Form("found", "SSN 078-05-1120.", ("078051120",), control=True),
        ),
        places=("openai-text", "anthropic-tool-result", "anthropic-input"),
    )
    outcomes = asyncio.run(
        probe.run(probe.cases(candidate), settings, build_pseudonymizer(settings))
    )
    assert [(o.case.form, o.case.place, o.status, o.leaked) for o in outcomes] == [
        ("missed", "openai-text", 200, True),
        ("missed", "anthropic-tool-result", 200, True),
        ("missed", "anthropic-input", 200, True),
        ("found", "openai-text", 200, False),
        ("found", "anthropic-tool-result", 200, False),
        ("found", "anthropic-input", 200, False),
    ]
    assert all(outcome.forwarded for outcome in outcomes)


def test_a_place_of_kind_query_puts_the_value_in_the_query_string_only() -> None:
    candidate = probe.Candidate(
        "c", "x", (probe.Form("bare", "a b@c", ("ab@c",)),), places=probe.QUERY_PLACES
    )
    built = probe.cases(candidate)
    assert [(case.route, case.query) for case in built] == [
        ("openai", "note=a%20b%40c"),
        ("anthropic", "note=a%20b%40c"),
    ]
    assert not any(probe.recoverable(case.fragments, _body(case.body)) for case in built)


def _openai_body() -> dict[str, Any]:
    return {"model": "gpt-example", "messages": [{"role": "user", "content": "Hi"}]}


def test_a_value_in_the_query_string_of_a_forwarded_request_leaks(settings: Settings) -> None:
    case = probe.Case("c", "p", "openai", "f", False, ("true",), _openai_body(), "beta=true")
    missed = probe.Case("c", "p", "openai", "f", False, ("false",), _openai_body(), "beta=true")
    outcomes = asyncio.run(probe.run([case, missed], settings, build_pseudonymizer(settings)))
    assert [(o.status, o.leaked) for o in outcomes] == [(200, True), (200, False)]


class _Failing(Pseudonymizer):
    def pseudonymize(self, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("synthetic failure")


def test_a_rejected_request_reaches_no_upstream_and_does_not_leak(settings: Settings) -> None:
    candidate = probe.Candidate(
        "c", "x", (probe.Form("missed", "Order 078051120.", ("078051120",)),)
    )
    outcomes = asyncio.run(probe.run(probe.cases(candidate), settings, _Failing([])))
    assert outcomes
    assert all(o.rejected and not o.leaked and o.status >= 500 for o in outcomes)


def _outcome(place: str, *, control: bool, forwarded: bool, readable: bool) -> probe.Outcome:
    case = probe.Case("c", place, "openai", "f", control, ("x",), {})
    return probe.Outcome(case, 200 if forwarded else 500, forwarded, readable)


def test_summaries_count_leaks_and_rejections_per_place_and_controls_apart() -> None:
    outcomes = [
        _outcome("b", control=False, forwarded=True, readable=True),
        _outcome("a", control=False, forwarded=True, readable=False),
        _outcome("b", control=False, forwarded=False, readable=False),
        _outcome("b", control=True, forwarded=True, readable=True),
        _outcome("a", control=True, forwarded=True, readable=False),
    ]
    other = probe.Outcome(probe.Case("d", "a", "openai", "f", False, (), {}), 200, True, True)
    summary = probe.summarize("c", [*outcomes, other])
    assert summary.places == {"b": probe.Counts(2, 1, 1), "a": probe.Counts(1, 0, 0)}
    assert list(summary.places) == ["b", "a"]
    assert summary.total == probe.Counts(3, 1, 1)
    assert summary.controls == probe.Counts(2, 1, 0)
    assert probe.as_json(summary) == {
        "candidate": "c",
        "places": {
            "b": {"leaked": 1, "requests": 2, "rejected": 1},
            "a": {"leaked": 0, "requests": 1, "rejected": 0},
        },
        "total": {"leaked": 1, "requests": 3, "rejected": 1},
        "controls": {"leaked": 1, "requests": 2, "rejected": 0},
    }
    lines = probe.render(summary, "a title").splitlines()
    assert lines[0] == "c: a title"
    assert lines[1].split() == ["place", "leaked", "of", "rejected"]
    assert [line.split() for line in lines[2:]] == [
        ["b", "1", "2", "1"],
        ["a", "0", "1", "0"],
        ["total", "1", "3", "1"],
        ["controls", "1", "2", "0"],
    ]


# --- the command line ---------------------------------------------------------------------------


def test_list_names_every_candidate(capsys: pytest.CaptureFixture[str]) -> None:
    assert probe.main(["--list"]) == 0
    names = [line.split(":")[0] for line in capsys.readouterr().out.splitlines()]
    assert names == list(probe.CANDIDATES)


def test_an_unknown_candidate_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        probe.main(["no-such-candidate"])
    assert raised.value.code == 2
    assert "no-such-candidate" in capsys.readouterr().err


def test_a_run_prints_every_request_of_the_candidate_and_no_leaked_control(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert probe.main(["ssn-in-tool-schema", "--json"]) == 0
    (summary,) = json.loads(capsys.readouterr().out)
    assert summary["candidate"] == "ssn-in-tool-schema"
    assert set(summary["places"]) == {"openai-schema", "anthropic-schema"}
    assert summary["total"]["requests"] == 72
    assert summary["controls"] == {"leaked": 0, "requests": 24, "rejected": 0}
    assert probe.main(["email-with-a-dash"]) == 0
    assert capsys.readouterr().out.startswith("email-with-a-dash: an email address")


def test_a_leaked_control_fails_the_run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    leaky = probe.Summary("tag-characters", {}, probe.Counts(1, 0, 0), probe.Counts(1, 1, 0))
    monkeypatch.setattr(probe, "probe", lambda *args: [leaky])
    assert probe.main(["tag-characters"]) == 1
    assert "a control leaked in tag-characters" in capsys.readouterr().err


def test_a_gateway_that_cannot_be_built_fails_the_run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse(settings: Settings) -> Pseudonymizer:
        raise RuntimeError("install the ml extra")

    monkeypatch.setattr(probe, "build_pseudonymizer", refuse)
    assert probe.main(["tag-characters", "--ml"]) == 1
    assert "cannot build the gateway: install the ml extra" in capsys.readouterr().err


def test_a_run_leaves_the_gateway_log_level_as_it_was() -> None:
    logger = logging.getLogger("aliasgate")
    before = logger.level
    probe.main(["email-with-a-dash"])
    assert logger.level == before
