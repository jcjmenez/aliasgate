import posixpath
import re
import string
from pathlib import Path
from urllib.parse import unquote

import httpx
import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from aliasgate.config import (
    Settings,
    UpstreamSettings,
    UpstreamsSettings,
    load_settings,
    load_terms,
)
from aliasgate.detectors.dictionary import Term
from aliasgate.detectors.rules import DEFAULT_RULE_TYPES
from aliasgate.proxy.headers import TRANSPORT_HEADERS

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"

DEFAULTS = {
    "listen": {"host": "127.0.0.1", "port": 8080, "max_request_bytes": 10_485_760},
    "upstreams": {
        "openai": {"base_url": "https://api.openai.com"},
        "anthropic": {"base_url": "https://api.anthropic.com"},
        "timeout_seconds": 600,
        "passthrough_paths": (),
        "forward_headers": (),
    },
    "detection": {
        "rules": {
            "enabled_types": (
                "EMAIL",
                "PHONE",
                "IBAN",
                "CREDIT_CARD",
                "NATIONAL_ID",
                "TAX_ID",
                "IP_ADDRESS",
                "SECRET",
            ),
            "phone_regions": ("ES", "US"),
        },
        "dictionary": {"files": ()},
        "allow_list": (),
        "ml": {
            "enabled": False,
            "model": "urchade/gliner_multi_pii-v1",
            "revision": "1fcf13e85f4eef5394e1fcd406cf2ca9ea82351d",
            "threshold": 0.4,
            "labels": {"person": "PERSON", "organization": "ORG", "address": "ADDRESS"},
            "window_words": 250,
            "overlap_words": 50,
            "cache_entries": 4096,
        },
        "propagate": True,
        "min_propagation_length": 3,
        "person_tokens": True,
        "org_tokens": True,
    },
    "policy": {
        "unsupported_content": "block",
        "strip_user_identifiers": True,
        "strip_user_location": True,
        "tool_definitions": True,
        "leak_audit": True,
        "tool_arguments": {"default": "restore", "exceptions": ()},
    },
    "logging": {"level": "INFO"},
    "metrics": {"enabled": True},
}


def _config(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "aliasgate.yaml"
    path.write_text(content, encoding="utf-8")
    return path


def test_defaults_without_file_or_environment() -> None:
    settings = load_settings(None, env={})
    assert settings.model_dump() == DEFAULTS
    assert set(settings.detection.rules.enabled_types) == DEFAULT_RULE_TYPES


def test_constructing_settings_directly_gives_defaults_and_ignores_the_process_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ALIASGATE_LISTEN__PORT", "9999")
    assert Settings().model_dump() == DEFAULTS
    assert load_settings(None).listen.port == 9999


def test_yaml_file_values_are_honoured_and_the_rest_keeps_its_defaults(tmp_path: Path) -> None:
    settings = load_settings(_config(tmp_path, "listen:\n  port: 9001\n"), env={})
    assert settings.listen.port == 9001
    assert settings.listen.host == "127.0.0.1"


def test_environment_overrides_the_file_key_by_key(tmp_path: Path) -> None:
    path = _config(tmp_path, "listen:\n  host: 192.0.2.10\n  port: 9001\n")
    settings = load_settings(path, env={"ALIASGATE_LISTEN__PORT": "9002"})
    assert (settings.listen.host, settings.listen.port) == ("192.0.2.10", 9002)


def test_environment_lists_and_mappings_are_json(tmp_path: Path) -> None:
    env = {
        "ALIASGATE_DETECTION__ALLOW_LIST": '["ACME Corporation", "Globex S.L."]',
        "ALIASGATE_DETECTION__ML__LABELS": '{"person": "PERSON"}',
        "aliasgate_policy__unsupported_content": "pass",
    }
    settings = load_settings(None, env=env)
    assert settings.detection.allow_list == ("ACME Corporation", "Globex S.L.")
    assert settings.detection.ml.labels == {"person": "PERSON"}
    assert settings.policy.unsupported_content == "pass"


def test_environment_ml_labels_replace_the_files_labels(tmp_path: Path) -> None:
    path = _config(tmp_path, "detection:\n  ml:\n    labels: {person: PERSON, company: ORG}\n")
    env = {"ALIASGATE_DETECTION__ML__LABELS": '{"address": "ADDRESS"}'}
    assert load_settings(path, env=env).detection.ml.labels == {"address": "ADDRESS"}


def test_file_ml_labels_replace_the_default_labels(tmp_path: Path) -> None:
    path = _config(tmp_path, "detection:\n  ml:\n    labels: {person: PERSON}\n")
    assert load_settings(path, env={}).detection.ml.labels == {"person": "PERSON"}


def test_environment_overrides_the_ml_section_key_by_key(tmp_path: Path) -> None:
    path = _config(
        tmp_path, "detection:\n  ml:\n    threshold: 0.5\n    labels: {person: PERSON}\n"
    )
    settings = load_settings(path, env={"ALIASGATE_DETECTION__ML__ENABLED": "true"})
    ml = settings.detection.ml
    assert (ml.enabled, ml.threshold, ml.labels) == (True, 0.5, {"person": "PERSON"})


def test_a_section_given_as_json_in_the_environment_still_merges_key_by_key(
    tmp_path: Path,
) -> None:
    path = _config(tmp_path, "detection:\n  ml:\n    threshold: 0.5\n")
    settings = load_settings(path, env={"ALIASGATE_DETECTION__ML": '{"enabled": true}'})
    assert (settings.detection.ml.enabled, settings.detection.ml.threshold) == (True, 0.5)


def test_ml_revision_may_be_null_for_a_local_model(tmp_path: Path) -> None:
    path = _config(tmp_path, "detection:\n  ml:\n    model: /models/gliner\n    revision: null\n")
    ml = load_settings(path, env={}).detection.ml
    assert (ml.model, ml.revision) == ("/models/gliner", None)


def test_metrics_and_the_leak_audit_can_be_turned_off(tmp_path: Path) -> None:
    path = _config(tmp_path, "metrics:\n  enabled: false\npolicy:\n  leak_audit: false\n")
    settings = load_settings(path, env={})
    assert (settings.metrics.enabled, settings.policy.leak_audit) == (False, False)


def test_person_tokens_can_be_turned_off_in_the_file_and_from_the_environment(
    tmp_path: Path,
) -> None:
    path = _config(tmp_path, "detection:\n  person_tokens: false\n")
    assert load_settings(path, env={}).detection.person_tokens is False
    env = {"ALIASGATE_DETECTION__PERSON_TOKENS": "true"}
    assert load_settings(path, env=env).detection.person_tokens is True
    env = {"ALIASGATE_DETECTION__PERSON_TOKENS": "false"}
    assert load_settings(None, env=env).detection.person_tokens is False


def test_org_tokens_are_on_by_default_and_can_be_set_in_the_file_and_from_the_environment(
    tmp_path: Path,
) -> None:
    assert load_settings(None, env={}).detection.org_tokens is True
    path = _config(tmp_path, "detection:\n  org_tokens: false\n")
    assert load_settings(path, env={}).detection.org_tokens is False
    env = {"ALIASGATE_DETECTION__ORG_TOKENS": "true"}
    assert load_settings(path, env=env).detection.org_tokens is True
    env = {"ALIASGATE_DETECTION__ORG_TOKENS": "false"}
    assert load_settings(None, env=env).detection.org_tokens is False


def test_user_location_stripping_is_on_by_default_and_can_be_set_in_the_file_and_environment(
    tmp_path: Path,
) -> None:
    assert load_settings(None, env={}).policy.strip_user_location is True
    path = _config(tmp_path, "policy:\n  strip_user_location: false\n")
    assert load_settings(path, env={}).policy.strip_user_location is False
    env = {"ALIASGATE_POLICY__STRIP_USER_LOCATION": "true"}
    assert load_settings(path, env=env).policy.strip_user_location is True
    env = {"ALIASGATE_POLICY__STRIP_USER_LOCATION": "false"}
    assert load_settings(None, env=env).policy.strip_user_location is False


def test_tool_arguments_come_from_the_file_and_the_environment(tmp_path: Path) -> None:
    content = "policy:\n  tool_arguments:\n    default: placeholders\n"
    content += "    exceptions: [lookup_customer, lookup_customer, mcp__crm__search]\n"
    settings = load_settings(_config(tmp_path, content), env={})
    assert settings.policy.tool_arguments.default == "placeholders"
    assert settings.policy.tool_arguments.exceptions == (
        "lookup_customer",
        "lookup_customer",
        "mcp__crm__search",
    )
    env = {"ALIASGATE_POLICY__TOOL_ARGUMENTS__EXCEPTIONS": '["fetch_url"]'}
    settings = load_settings(None, env=env)
    assert settings.policy.tool_arguments.default == "restore"
    assert settings.policy.tool_arguments.exceptions == ("fetch_url",)


def test_a_rejected_tool_argument_default_is_not_repeated_in_the_error(tmp_path: Path) -> None:
    content = "policy:\n  tool_arguments:\n    default: restore-everything-for-acme\n"
    with pytest.raises(ValidationError) as excinfo:
        load_settings(_config(tmp_path, content), env={})
    assert "acme" not in str(excinfo.value)
    assert "tool_arguments" in str(excinfo.value)


def test_unrelated_environment_variables_are_ignored() -> None:
    assert load_settings(None, env={"HOME": "/home/example", "PORT": "1"}).model_dump() == DEFAULTS


@pytest.mark.parametrize(
    "content",
    [
        "listn:\n  port: 1\n",
        "listen:\n  prot: 1\n",
        "upstreams:\n  openai:\n    baseurl: https://api.openai.com\n",
        "upstreams:\n  azure:\n    base_url: https://example.com\n",
        "detection:\n  rules:\n    enabled: [EMAIL]\n",
        "detection:\n  dictionary:\n    file: [a.yaml]\n",
        "detection:\n  ml:\n    modle: x\n",
        "detection:\n  allowlist: []\n",
        "policy:\n  unsuported_content: pass\n",
        "logging:\n  lvl: DEBUG\n",
        "metrics:\n  enable: true\n",
    ],
)
def test_unknown_key_in_any_section_is_rejected(tmp_path: Path, content: str) -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        load_settings(_config(tmp_path, content), env={})


@pytest.mark.parametrize(
    "name",
    ["ALIASGATE_LISTN__PORT", "ALIASGATE_LISTEN__PROT", "ALIASGATE_LISTEN_PORT", "ALIASGATE_X"],
)
def test_unknown_aliasgate_environment_variable_is_rejected(name: str) -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        load_settings(None, env={name: "1"})


@pytest.mark.parametrize(
    "content",
    [
        "upstreams:\n  openai:\n    base_url: ftp://api.example.com\n",
        "upstreams:\n  openai:\n    base_url: https://api.example.com/?x=1\n",
        "upstreams:\n  openai:\n    base_url: https://user:pass@api.example.com\n",
        "upstreams:\n  openai:\n    base_url: https://\n",
        "upstreams:\n  passthrough_paths: [openai PATCH /v1/models]\n",
        "upstreams:\n  passthrough_paths: [openai GET v1/models]\n",
        "upstreams:\n  passthrough_paths: [GET /v1/models]\n",
        "upstreams:\n  passthrough_paths: [mistral GET /v1/models]\n",
        "upstreams:\n  passthrough_paths: [OpenAI GET /v1/models]\n",
        "upstreams:\n  passthrough_paths: [openai  GET /v1/models]\n",
        "upstreams:\n  passthrough_paths: [openai GET /v1/models, anthropic GET /v1/models]\n",
        "upstreams:\n  timeout_seconds: 0\n",
        "listen:\n  port: 0\n",
        "listen:\n  max_request_bytes: 0\n",
        "detection:\n  rules:\n    enabled_types: [email]\n",
        "detection:\n  rules:\n    phone_regions: [ESP]\n",
        "detection:\n  rules:\n    phone_regions: [es]\n",
        "detection:\n  ml:\n    threshold: 1.5\n",
        "detection:\n  ml:\n    labels: {person: person}\n",
        "detection:\n  ml:\n    labels: {}\n",
        "detection:\n  ml:\n    labels: {'': PERSON}\n",
        "detection:\n  ml:\n    model: ''\n",
        "detection:\n  ml:\n    model: null\n",
        "detection:\n  ml:\n    revision: ''\n",
        "detection:\n  ml:\n    window_words: 0\n",
        "detection:\n  ml:\n    overlap_words: -1\n",
        "detection:\n  ml:\n    window_words: 50\n",
        "detection:\n  ml:\n    window_words: 10\n    overlap_words: 20\n",
        "detection:\n  ml:\n    cache_entries: -1\n",
        "detection:\n  min_propagation_length: 0\n",
        "policy:\n  unsupported_content: maybe\n",
        "policy:\n  tool_arguments:\n    default: maybe\n",
        "policy:\n  tool_arguments:\n    exceptions: ['']\n",
        "policy:\n  tool_arguments:\n    exceptions: fetch_url\n",
        "policy:\n  tool_arguments:\n    restore: [fetch_url]\n",
        "logging:\n  level: LOUD\n",
    ],
    ids=[
        "url-scheme",
        "url-query",
        "url-credentials",
        "url-without-host",
        "passthrough-method",
        "passthrough-path",
        "passthrough-without-upstream",
        "passthrough-unknown-upstream",
        "passthrough-upstream-case",
        "passthrough-double-space",
        "passthrough-same-path-twice",
        "timeout-zero",
        "port-zero",
        "max-request-bytes-zero",
        "lower-case-entity-type",
        "three-letter-region",
        "lower-case-region",
        "threshold-above-one",
        "lower-case-label-type",
        "no-labels",
        "empty-label",
        "empty-model",
        "null-model",
        "empty-revision",
        "window-zero",
        "overlap-negative",
        "overlap-equal-to-window",
        "overlap-larger-than-window",
        "cache-entries-negative",
        "min-propagation-zero",
        "unsupported-content-maybe",
        "tool-arguments-default-maybe",
        "tool-arguments-empty-name",
        "tool-arguments-name-not-a-list",
        "tool-arguments-unknown-key",
        "log-level",
    ],
)
def test_invalid_values_are_rejected(tmp_path: Path, content: str) -> None:
    with pytest.raises(ValidationError):
        load_settings(_config(tmp_path, content), env={})


def test_validation_errors_do_not_repeat_the_input_value(tmp_path: Path) -> None:
    content = "upstreams:\n  openai:\n    base_url: ftp://internal-host.example.org\n"
    with pytest.raises(ValidationError) as excinfo:
        load_settings(_config(tmp_path, content), env={"ALIASGATE_API_KEY": "sk-" + "x" * 24})
    message = str(excinfo.value)
    assert "internal-host" not in message
    assert "x" * 24 not in message


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://api.example.com/", "https://api.example.com"),
        ("http://localhost:4000", "http://localhost:4000"),
        ("HTTPS://api.example.com", "HTTPS://api.example.com"),
        ("https://api.example.com/openai", "https://api.example.com/openai"),
        ("https://api.example.com/openai/", "https://api.example.com/openai"),
        ("https://api.example.com/openai//", "https://api.example.com/openai"),
        ("http://localhost:4000/proxy/llm/", "http://localhost:4000/proxy/llm"),
        ("https://api.example.com/tenant%2Fa/openai", "https://api.example.com/tenant%2Fa/openai"),
        ("https://api.example.com/caf%c3%a9", "https://api.example.com/caf%c3%a9"),
        (
            "https://api.example.com/v-1.0_b~/a;v=1/x:y@z",
            "https://api.example.com/v-1.0_b~/a;v=1/x:y@z",
        ),
        ("https://api.example.com/.well-known/...", "https://api.example.com/.well-known/..."),
    ],
    ids=[
        "root-slash",
        "port",
        "upper-case-scheme",
        "path",
        "path-slash",
        "path-slashes",
        "nested-path",
        "encoded-slash",
        "encoded-lower-case",
        "sub-delims",
        "dots-in-segments",
    ],
)
def test_valid_base_urls_are_kept_without_a_trailing_slash(value: str, expected: str) -> None:
    settings = load_settings(None, env={"ALIASGATE_UPSTREAMS__OPENAI__BASE_URL": value})
    assert settings.upstreams.openai.base_url == expected


def test_a_base_path_is_accepted_for_every_upstream_and_from_the_file(tmp_path: Path) -> None:
    content = (
        "upstreams:\n"
        "  openai:\n    base_url: https://openai-resource.example.com/openai/\n"
        "  anthropic:\n    base_url: https://anthropic-resource.example.com/anthropic\n"
    )
    upstreams = load_settings(_config(tmp_path, content), env={}).upstreams
    assert upstreams.openai.base_url == "https://openai-resource.example.com/openai"
    assert upstreams.anthropic.base_url == "https://anthropic-resource.example.com/anthropic"


@pytest.mark.parametrize(
    "value",
    [
        "ftp://api.example.com/openai",
        "https:///openai",
        "https:api.example.com/openai",
        "https://api.example.com/openai?api-version=1",
        "https://api.example.com/openai?",
        "https://api.example.com?",
        "https://api.example.com/?",
        "https://api.example.com/openai#part",
        "https://api.example.com/openai#",
        "https://api.example.com#",
        "https://user:pass@api.example.com/openai",
        "https://user@api.example.com/openai",
        "https://api.example.com/a/../openai",
        "https://api.example.com/./openai",
        "https://api.example.com/openai/..",
        "https://api.example.com/openai/./",
        "https://api.example.com/%2e%2E/openai",
        "https://api.example.com/.%2e/openai",
        "https://api.example.com/openai/%2E",
        "https://api.example.com//openai",
        "https://api.example.com/a//openai",
        "https://api.example.com/open ai",
        "https://api.example.com/openai ",
        " https://api.example.com/openai",
        "https://api.example.com/op\nenai",
        "https://api.example.com/op\tenai",
        "https://api.example.com/café",
        "https://api.example.com/a\\b",
        "https://api.example.com/a%zz",
        "https://api.example.com/a%2",
        "https://api.example.com/a%",
        "https://api.example.com/{deployment}",
        "https://api.example.com/a[1]",
        "https://api.example.com/a|b",
        'https://api.example.com/a"b',
    ],
    ids=[
        "scheme",
        "no-host",
        "no-authority",
        "query",
        "empty-query",
        "empty-query-without-path",
        "empty-query-after-slash",
        "fragment",
        "empty-fragment",
        "empty-fragment-without-path",
        "credentials",
        "username",
        "dot-dot-segment",
        "dot-segment",
        "trailing-dot-dot-segment",
        "trailing-dot-segment",
        "encoded-dot-dot-segment",
        "half-encoded-dot-dot-segment",
        "encoded-dot-segment",
        "leading-empty-segment",
        "inner-empty-segment",
        "space",
        "trailing-space",
        "leading-space",
        "newline",
        "tab",
        "non-ascii",
        "backslash",
        "invalid-escape",
        "truncated-escape",
        "lone-percent",
        "braces",
        "brackets",
        "pipe",
        "quote",
    ],
)
def test_invalid_base_urls_are_rejected_without_repeating_the_value(value: str) -> None:
    with pytest.raises(ValidationError) as excinfo:
        load_settings(None, env={"ALIASGATE_UPSTREAMS__OPENAI__BASE_URL": value})
    assert "api.example.com" not in str(excinfo.value)


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ("https://api.example.com/openai?", "'?', '#'"),
        ("https://api.example.com/open ai", "whitespace"),
        ("ftp://api.example.com", "http or https"),
        ("https://user@api.example.com", "credentials"),
        ("https://api.example.com//openai", "empty segments"),
        ("https://api.example.com/a%zz", "%XX escapes"),
        ("https://api.example.com/%2e%2e/openai", "'.' or '..' segments"),
    ],
)
def test_a_rejected_base_url_names_the_reason(value: str, reason: str) -> None:
    with pytest.raises(ValidationError, match=re.escape(reason)):
        UpstreamSettings(base_url=value)


_ORIGIN = "https://api.example.com"
_URL_CHARACTERS = string.ascii_letters + string.digits + "-._~!$&'()*+,;=:@/%?#\\ \t\n[]{}|\"é"
_SEGMENT = st.lists(
    st.sampled_from([*"az09-._~!$&'()*+,;=:@", "%2F", "%2e", "%2E", "%C3%A9", "%7e"]),
    min_size=1,
    max_size=6,
).map("".join)
_BASE_PATHS = st.builds(
    lambda path, end: path + end,
    st.one_of(
        st.text(alphabet=_URL_CHARACTERS, max_size=30).map(lambda text: "/" + text),
        st.lists(_SEGMENT, max_size=4).map(lambda segments: "".join(f"/{s}" for s in segments)),
    ),
    st.sampled_from(["", "/", "//"]),
)


@given(_BASE_PATHS, st.sampled_from(["/v1/chat/completions", "/v1/models"]))
def test_property_an_accepted_base_url_plus_a_route_path_is_sent_exactly_as_concatenated(
    base_path: str, route_path: str
) -> None:
    try:
        base_url = UpstreamSettings(base_url=_ORIGIN + base_path).base_url
    except ValidationError:
        return
    url = httpx.URL(base_url + route_path)
    assert (url.scheme, url.host, url.port) == ("https", "api.example.com", None)
    assert (url.query, url.fragment) == (b"", "")
    assert url.raw_path.decode("ascii") == base_url.removeprefix(_ORIGIN) + route_path


def test_valid_passthrough_paths_are_accepted() -> None:
    entries = '["openai GET /v1/models", "anthropic DELETE /v1/files/x", "anthropic POST /v1/x"]'
    env = {"ALIASGATE_UPSTREAMS__PASSTHROUGH_PATHS": entries}
    assert load_settings(None, env=env).upstreams.passthrough_paths == (
        "openai GET /v1/models",
        "anthropic DELETE /v1/files/x",
        "anthropic POST /v1/x",
    )


def test_the_same_path_with_two_methods_may_be_listed() -> None:
    env = {"ALIASGATE_UPSTREAMS__PASSTHROUGH_PATHS": '["openai GET /v1/x", "openai DELETE /v1/x"]'}
    assert len(load_settings(None, env=env).upstreams.passthrough_paths) == 2


def test_a_repeated_passthrough_path_error_does_not_repeat_the_path() -> None:
    entries = '["openai GET /v1/secret-path", "openai GET /v1/secret-path"]'
    with pytest.raises(ValidationError) as excinfo:
        load_settings(None, env={"ALIASGATE_UPSTREAMS__PASSTHROUGH_PATHS": entries})
    assert "secret-path" not in str(excinfo.value)


@pytest.mark.parametrize(
    "path",
    [
        "/v1/models",
        "/v1/models/claude-example",
        "/v1/files/file_01~x",
        "/v1/a:b@c!$&'()*+,;=",
        "/v1.2/models",
        "/...",
    ],
)
def test_passthrough_paths_made_of_plain_segments_are_accepted(path: str) -> None:
    entry = f"anthropic GET {path}"
    assert UpstreamsSettings(passthrough_paths=(entry,)).passthrough_paths == (entry,)


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        ("/x7q/models?limit=2", "letters, digits"),
        ("/x7q#models", "letters, digits"),
        ("/x7q/a%3Fb", "letters, digits"),
        ("/x7q/mod%65ls", "letters, digits"),
        ("/x7q/%2e%2e/admin", "letters, digits"),
        ("/x7q/mod\u00e8ls", "letters, digits"),
        ("/x7q/a\\b", "letters, digits"),
        ("/x7q/{id}", "letters, digits"),
        ("/x7q/a\tb", "letters, digits"),
        ("/x7q/../admin", "'.' or '..' segments"),
        ("/x7q/./models", "'.' or '..' segments"),
        ("/x7q//models", "empty segments"),
        ("/x7q/", "empty segments"),
        ("/", "empty segments"),
        ("x7q/models", "a path starting with '/'"),
    ],
    ids=[
        "query",
        "fragment",
        "escaped-question-mark",
        "escaped-letter",
        "escaped-dot-dot",
        "non-ascii",
        "backslash",
        "braces",
        "tab",
        "dot-dot-segment",
        "dot-segment",
        "inner-empty-segment",
        "trailing-slash",
        "root",
        "relative",
    ],
)
def test_passthrough_paths_outside_plain_segments_are_rejected_with_the_reason(
    path: str, reason: str
) -> None:
    with pytest.raises(ValidationError, match=re.escape(reason)) as excinfo:
        UpstreamsSettings(passthrough_paths=(f"openai GET {path}",))
    assert "x7q" not in str(excinfo.value)


def test_every_upstream_can_be_named_in_a_passthrough_entry() -> None:
    upstreams = [
        name
        for name, field in UpstreamsSettings.model_fields.items()
        if field.annotation is UpstreamSettings
    ]
    assert upstreams == ["openai", "anthropic"]
    for name in upstreams:
        entry = f"{name} GET /v1/models"
        assert UpstreamsSettings(passthrough_paths=(entry,)).passthrough_paths == (entry,)


_PASSTHROUGH_CHARACTERS = string.ascii_letters + string.digits + "-._~!$&'()*+,;=:@/%?#\\ é"


@given(st.text(alphabet=_PASSTHROUGH_CHARACTERS, max_size=20).map(lambda text: "/" + text))
def test_property_an_accepted_passthrough_path_is_its_own_decoded_form_and_is_sent_as_written(
    path: str,
) -> None:
    try:
        UpstreamsSettings(passthrough_paths=(f"openai GET {path}",))
    except ValidationError:
        return
    assert unquote(path) == path
    assert posixpath.normpath(path) == path
    url = httpx.URL(_ORIGIN + "/base" + path)
    assert (url.query, url.fragment) == (b"", "")
    assert url.raw_path.decode("ascii") == "/base" + path


def test_relative_dictionary_paths_are_resolved_against_the_config_directory(
    tmp_path: Path,
) -> None:
    config_dir = tmp_path / "conf"
    config_dir.mkdir()
    absolute = tmp_path / "elsewhere" / "terms.yaml"
    path = _config(config_dir, f"detection:\n  dictionary:\n    files: [terms.yaml, {absolute}]\n")
    assert load_settings(path, env={}).detection.dictionary.files == (
        config_dir / "terms.yaml",
        absolute,
    )


def test_dictionary_paths_from_the_environment_follow_the_same_rule(tmp_path: Path) -> None:
    path = _config(tmp_path, "")
    env = {"ALIASGATE_DETECTION__DICTIONARY__FILES": '["terms.yaml"]'}
    assert load_settings(path, env=env).detection.dictionary.files == (tmp_path / "terms.yaml",)


def test_without_a_config_file_relative_paths_use_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    env = {"ALIASGATE_DETECTION__DICTIONARY__FILES": '["terms.yaml"]'}
    assert load_settings(None, env=env).detection.dictionary.files == (tmp_path / "terms.yaml",)


def test_missing_config_file_raises_with_the_path(tmp_path: Path) -> None:
    missing = tmp_path / "nowhere.yaml"
    with pytest.raises(FileNotFoundError, match=r"nowhere\.yaml"):
        load_settings(missing, env={})


def test_empty_config_file_gives_defaults(tmp_path: Path) -> None:
    assert load_settings(_config(tmp_path, ""), env={}).model_dump() == DEFAULTS


def test_config_file_that_is_not_a_mapping_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        load_settings(_config(tmp_path, "- listen\n"), env={})


def test_settings_are_immutable() -> None:
    settings = load_settings(None, env={})
    with pytest.raises(ValidationError):
        settings.listen.port = 1


def test_example_config_loads_and_points_at_the_example_dictionary() -> None:
    settings = load_settings(EXAMPLES / "aliasgate.example.yaml", env={})
    assert settings.detection.dictionary.files == (EXAMPLES / "dictionary.example.yaml",)
    assert settings.detection.dictionary.files[0].is_file()


def test_the_commented_azure_base_urls_in_the_example_config_are_valid() -> None:
    text = (EXAMPLES / "aliasgate.example.yaml").read_text(encoding="utf-8")
    commented = re.findall(r"^\s*# base_url: (\S+)$", text, flags=re.MULTILINE)
    assert commented == [
        "https://YOUR-RESOURCE.openai.azure.com/openai",
        "https://YOUR-RESOURCE.services.ai.azure.com/anthropic",
    ]
    for base_url in commented:
        assert UpstreamSettings(base_url=base_url).base_url == base_url


# Dictionary files -----------------------------------------------------------------------------


def _file(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "dictionary.yaml"
    path.write_text(content, encoding="utf-8")
    return path


def test_example_dictionary_has_three_terms() -> None:
    terms = load_terms(EXAMPLES / "dictionary.example.yaml")
    assert len(terms) == 3
    assert all(isinstance(term, Term) for term in terms)


def test_load_terms_reads_terms_in_order(tmp_path: Path) -> None:
    path = _file(
        tmp_path,
        "terms:\n"
        "  - term: ACME Corporation\n    type: ORG\n"
        "  - term: Project Falcon\n    type: PROJECT\n",
    )
    assert load_terms(path) == [Term("ACME Corporation", "ORG"), Term("Project Falcon", "PROJECT")]


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("terms:\n  - term: ACME Corporation\n    type: ORG\n  - term: Globex S.L.\n", "entry 2"),
        ("terms:\n  - type: ORG\n", "entry 1"),
        ("terms:\n  - term: Globex S.L.\n    type: org\n", "entry 1"),
        ("terms:\n  - term: ACME\n    type: ORG\n  - term: '   '\n    type: ORG\n", "entry 2"),
        ("terms:\n  - term: NO\n    type: ORG\n", "entry 1"),
        ("terms:\n  - term: Globex S.L.\n    type: ORG\n    note: x\n", "entry 1"),
        ("terms:\n  - Globex S.L.\n", "entry 1"),
        ("terms: Globex S.L.\n", "list"),
        ("- term: Globex S.L.\n", "terms"),
        ("words: []\n", "terms"),
    ],
    ids=[
        "missing-type",
        "missing-term",
        "invalid-type",
        "empty-term",
        "yaml-boolean-term",
        "unknown-key",
        "entry-not-a-mapping",
        "terms-not-a-list",
        "top-level-list",
        "no-terms-key",
    ],
)
def test_invalid_dictionary_files_raise_with_the_position_not_the_term(
    tmp_path: Path, content: str, message: str
) -> None:
    with pytest.raises(ValueError, match=message) as excinfo:
        load_terms(_file(tmp_path, content))
    assert "Globex" not in str(excinfo.value)


def test_load_terms_reads_aliases_as_a_tuple(tmp_path: Path) -> None:
    path = _file(
        tmp_path,
        "terms:\n"
        "  - term: ACME Corporation\n    type: ORG\n    aliases: [ACME, ACME Corp.]\n"
        "  - term: Project Falcon\n    type: PROJECT\n    aliases: []\n"
        "  - term: Globex S.L.\n    type: ORG\n",
    )
    terms = load_terms(path)
    assert terms == [
        Term("ACME Corporation", "ORG", ("ACME", "ACME Corp.")),
        Term("Project Falcon", "PROJECT"),
        Term("Globex S.L.", "ORG"),
    ]
    assert [term.aliases for term in terms] == [("ACME", "ACME Corp."), (), ()]


@pytest.mark.parametrize(
    ("aliases", "message"),
    [
        ("Globex", "entry 2: 'aliases' must be a list of strings"),
        ("null", "entry 2: 'aliases' must be a list of strings"),
        ("{Globex: 1}", "entry 2: 'aliases' must be a list of strings"),
        ("[Globex, 7]", "entry 2: 'aliases' must be a list of strings"),
        ("[Globex, NO]", "entry 2: 'aliases' must be a list of strings"),
        ("[Globex, [GSL]]", "entry 2: 'aliases' must be a list of strings"),
        ("[Globex, '  ']", "entry 2, alias 2: the alias is empty"),
        ("['']", "entry 2, alias 1: the alias is empty"),
    ],
    ids=[
        "string",
        "null",
        "mapping",
        "number-item",
        "boolean-item",
        "list-item",
        "whitespace-alias",
        "empty-alias",
    ],
)
def test_invalid_aliases_raise_with_the_position_not_the_alias(
    tmp_path: Path, aliases: str, message: str
) -> None:
    path = _file(
        tmp_path,
        "terms:\n"
        "  - term: ACME Corporation\n    type: ORG\n"
        f"  - term: Globex S.L.\n    type: ORG\n    aliases: {aliases}\n",
    )
    with pytest.raises(ValueError, match="entry 2") as excinfo:
        load_terms(path)
    assert str(excinfo.value) == f"dictionary file {path}, {message}"
    for surface in ("Globex", "GSL", "ACME"):
        assert surface not in str(excinfo.value)


def test_an_unknown_key_names_the_three_allowed_keys(tmp_path: Path) -> None:
    path = _file(tmp_path, "terms:\n  - term: Globex S.L.\n    type: ORG\n    alias: [Globex]\n")
    with pytest.raises(ValueError, match="allowed") as excinfo:
        load_terms(path)
    assert str(excinfo.value) == (
        f"dictionary file {path}, entry 1: only 'term', 'type' and 'aliases' are allowed"
    )


def test_yaml_syntax_error_reports_the_position_without_the_content(tmp_path: Path) -> None:
    path = _file(tmp_path, "terms:\n  - term: Globex S.L.\n    type: [ORG\n")
    with pytest.raises(ValueError, match="line") as excinfo:
        load_terms(path)
    assert "Globex" not in str(excinfo.value)
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__suppress_context__


def test_empty_terms_list_is_allowed(tmp_path: Path) -> None:
    assert load_terms(_file(tmp_path, "terms:\n")) == []
    assert load_terms(_file(tmp_path, "terms: []\n")) == []


def test_missing_dictionary_file_raises_file_not_found(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_terms(tmp_path / "missing.yaml")


# Forwarded header names (slice 40) -------------------------------------------------------------


def test_forward_headers_default_to_none() -> None:
    assert Settings().upstreams.forward_headers == ()


def test_forward_headers_are_stored_in_lower_case(tmp_path: Path) -> None:
    content = "upstreams:\n  forward_headers: [X-Trace-Id, Authorization, x-b3-traceid]\n"
    settings = load_settings(_config(tmp_path, content), env={})
    assert settings.upstreams.forward_headers == ("x-trace-id", "authorization", "x-b3-traceid")


@pytest.mark.parametrize("name", ["x trace", "", "x:y", "x-trace\u00e9", "x(y)"])
def test_forward_headers_refuse_a_name_that_is_not_a_token(name: str) -> None:
    with pytest.raises(ValidationError, match="forward_headers"):
        UpstreamsSettings(forward_headers=(name,))


@pytest.mark.parametrize("name", sorted(TRANSPORT_HEADERS))
def test_forward_headers_refuse_a_transport_header(tmp_path: Path, name: str) -> None:
    content = f"upstreams:\n  forward_headers: [x-trace-id, {name.upper()}]\n"
    with pytest.raises(ValidationError) as excinfo:
        load_settings(_config(tmp_path, content), env={})
    message = str(excinfo.value)
    assert "upstreams.forward_headers" in message
    assert name.upper() not in message
