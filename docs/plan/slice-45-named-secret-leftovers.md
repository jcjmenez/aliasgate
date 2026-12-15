# Slice 45: a named secret in XML with attributes, and credentials of letters only after an `Authorization` name

## Goal

The rules find the secrets that slice 43 meant to find by their name but still sent, in the two
forms the audit of 2026-12-12 recorded (backlog §9):
- **An XML element with attributes, a namespace prefix or a CDATA section**
  (`<password type="string">…</password>`, WS-Security's
  `<wsse:Password Type="…#PasswordText">…</wsse:Password>`,
  `<password><![CDATA[…]]></password>`), and **an element named by a `key` or `name` attribute**
  (.NET's `<add key="DbPassword" value="…"/>`, Spring's `<property name="password" value="…"/>`,
  Hibernate's `<property name="hibernate.connection.password">…</property>`, Java's
  `<entry key="db.password">…</entry>`). Slice 43 read only `<name>value</name>`.
- **Credentials of letters only after an `Authorization` name**: after a scheme word, quoted
  (`"Authorization": "Token AbCdEfGh"`) and under a key (`{"Authorization": "Token AbCdEfGh"}`),
  as slice 43 says and its code did not do; unquoted in a text from 16 letters
  (`Authorization: Token AbCdEfGhIjKlMnOpQrSt`); and 16 letters or more without a scheme word,
  quoted, unquoted or under a key, which no scheme word is as long as.

Each is replaced as a `SECRET`, and the name, the attributes and the scheme word stay. Before
this slice every one of them reached the provider: 64 of 64 requests of the new candidate
`secret-in-xml`, 56 of 56 of `letters-after-an-authorization-name` and 56 of 56 of
`letters-under-an-authorization-key`, on `main` (slice 44).

## Depends on

Slice 44 (merged). No pull request is open.

## Decisions taken with the maintainer before implementation (2026-12-15)

The maintainer chose this item over the other open findings of the audit (keys read decoded,
the robustness items, the fields still forwarded) because it leaks with the default settings and
the code contradicted slice 43's spec.

1. **The XML forms.** An element whose local name names a secret gives its content whatever its
   attributes and namespace prefix, as text or as one CDATA section; and an element whose `key`
   or `name` attribute names a secret gives its `value` attribute, or else its content. These are
   the forms of `web.config`, Spring and Hibernate files and Java properties written as XML, and
   `names_secret` already keeps `PasswordMinLength` and `PasswordFormat` out. Rejected: the
   element forms only, leaving the `key`/`name` forms to the backlog; attributes and the prefix
   only, as the backlog recorded.
2. **Unquoted, 16 letters after a scheme word are a credential.** `Authorization: Token
   AbCdEfGhIjKlMnOp` is replaced; `Authorization: Bearer tokens are sent in a header` stays, as
   slice 43's decision 2 says of an unquoted value of letters. Sixteen is the minimum slice 42
   asks of a `Bearer` credential, so every scheme now reads the same. Rejected: any length, which
   would make a word of prose a secret replaced across the request; keeping them unread.
3. **Sixteen letters or more alone are a credential, not a scheme word.** A value of letters only
   after an `Authorization` name, with no scheme word before it, was always read as a scheme word
   alone (`"Authorization": "Bearer"`). From 16 letters it is a credential, quoted, unquoted or
   under a key. No scheme word of letters only is that long: the longest registered one,
   `PrivateToken`, has 12, and Azure Storage's `SharedKeyLite` has 13. Rejected: keeping every
   word of letters a scheme word.

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **Quoted and under a key, letters after a scheme word count at any length.** That is slice
  43's spec (its decision 2 and "Under a key, the whole value counts otherwise, letters only and
  numbers included"). The code applied the "scheme word alone" check to the credentials after
  the scheme too, so `_secret_value` dropped them. The check now applies to a whole value only.
  So `{"Authorization": "Token abc"}` replaces every `abc` of the request, as `{"password":
  "admin"}` replaces every `admin` (slice 43's decision 3).
- **A first word of 16 letters or more is a credential**, as a first word with a digit is (slice
  43's decision 9): `Authorization: AbCdEfGhIjKlMnOpQrSt expired` replaces the 20 letters, and
  `expired` stays a word. What follows a first word that is a credential is read as before: a
  word of letters there is still a scheme word alone.
- **Letters means `A`-`Z` and `a`-`z`.** An unquoted value after a scheme word of letters, `_`,
  `-` and `.` (`abc_def-ghi.jklmnop`), or a number, still reads as code or data and stays (slice
  43's decision 2); so does a value of 15 letters or fewer.
- **The local name decides.** `names_secret` reads the name after the prefix:
  `<ns:token>` names a secret although `nstoken` joined does not. The end tag must repeat the
  qualified name (`</ns:token>`); XML names are case-sensitive.
- **The naming attributes** are `key` and `name`, in any case, and the value attribute is
  `value`; attribute values are between `"` or `'`. Their prefix does not matter either
  (decision 5, after the security review). When the element's own name names a secret,
  that name is the one the value is checked against; otherwise the first naming attribute that
  names one is.
- **A documentation comment is not a value.** C# and Visual Basic write
  `/// <param name="token">The token to trigger shutdown.</param>`: the content of a `param` or
  `typeparam` element describes the parameter it names, so it is not read under its `name`
  attribute. Found while specifying: 24 spans in .NET's IntelliSense files (below). A `value`
  attribute is still read (HTML's `<param name="…" value="…">`). Narrowed after the security
  review to a content of several words (decision 6).
- **The content of an element** is its text up to the next `<`, trimmed, or one CDATA section,
  with whitespace around it, up to the first `]]>`; then the end tag must follow. An empty element
  (`<password/>`) has no content. A nested element (Spring's
  `<property name="password"><value>…</value></property>`), a comment, several CDATA sections,
  and an attribute value that holds `<` or `>` are not read.
- **An XML value counts as written**, as slice 43's decision 2 says of a value inside an XML
  element or between quotes: `<add key="DbPassword" value="admin"/>` replaces every `admin`. The
  checks of `_secret_value` apply: a placeholder (`value="${DB_PASSWORD}"`, `true`), the name of
  a secret and a value equal to its name are not secrets.
- **The scan stays linear.** Start tags are read one after another; the content of an element is
  read up to the next `<`, so the contents read never overlap; the end of a CDATA section is found
  once for every section opened before it, and only the last section opened before it is read
  (as slice 43 reads a closing brace once and the last opening brace before it).

## Decisions taken with the maintainer after the security review (2026-12-15)

4. **Azure's `SharedAccessSignature` is a scheme word.** Azure Service Bus, Event Hubs and IoT
   Hub write `Authorization: SharedAccessSignature sr=…&sig=…&se=…&skn=…` (verified in Microsoft's
   Service Bus SAS documentation), a scheme of 21 letters, which decision 3 read as a credential
   and replaced across the request. It joins `SCRAM-SHA-1`, `SCRAM-SHA-256` and
   `AWS4-HMAC-SHA256` as a known scheme (`_KNOWN_SCHEMES`): never a credential as a first word,
   and a scheme word alone. The threshold stays at 16. Rejected: a first word of 16 letters
   followed by another word read as a scheme word again.
5. **The local name of an attribute decides too.** `android:name` and `android:value` (the
   Android manifest's `<meta-data android:name="com.google.android.geo.API_KEY"
   android:value="…"/>`) and XAML's `x:Key` are read as `name`, `value` and `key`. Rejected:
   listing them as residual risk.
6. **A `param` or `typeparam` is read when its content is one word.** A documentation comment
   describes a parameter in a sentence; Struts 2 writes a value
   (`<param name="password">…</param>`). Rejected: skipping every `<param>`'s content and
   documenting it.
7. **The false positives the review found are accepted and documented** (usage §6.1, "More than
   the secret is sometimes replaced"): a name of 16 letters or more after `Authorization:` in
   code (`headers: { Authorization: authorizationHeader }`; none in 26,460 JavaScript and
   TypeScript files of `node_modules`), and a label under a name that names a secret (Android's
   `<string name="forgot_password">Forgot password?</string>`, as a JSON translation file already
   does since slice 43). `<string>` is not left out: `strings.xml` also holds keys
   (`<string name="api_key">…</string>`).

## Found by the security review (2026-12-15, synthetic data)

No blocker. Fixed without a decision, as the existing contracts say:
- **An `Authorization` value in XML went whole to `_secret_value`**, so the scheme word was part
  of the entity, and the credential alone, written again later in the request
  (`<add key="Authorization" value="Token <pw>"/>` then `It fails with <pw>`), was sent. It now
  goes through `_credentials`, as a key's does (`_named_secret`, shared with `_keyed_secret`),
  so the scheme word stays and the credential alone is the entity. `<Authorization>Token …`
  did the same on `main`.
- **A first word that is a placeholder** (twenty `x`) gave no credential, and what followed it
  was read as credentials after a scheme word (`expired`). Whether the first word is a
  credential is now decided by its shape (`_a_credential_word`), not by `_secret_value`'s answer.
- **Rule 1**: the tests and the probe used WS-Security's real type URI; they use a synthetic host
  (`docs.example.org`) now.
- The residual risk and the backlog gain the XML forms still sent: names and values in sibling
  elements (Hadoop's `<name>`/`<value>`, `web.xml`'s `<param-name>`/`<param-value>`), text mixed
  with CDATA, a comment inside an element, an attribute value holding `>`, curly, doubled or
  missing quotes around an attribute value, an empty `value` attribute with a content; and
  Azure's SAS signature after a `&` unquoted (as on `main`: an unquoted value ends at `&`).

Not changed: an end tag in another case than its start tag (`<PASSWORD>…</password>`, not XML)
is not read, as on `main`.

## Decisions taken with the maintainer after the second security review (2026-12-15)

8. **A narrowing against `main` is accepted and documented.** XML values now go through
   `_credentials` as keys do, so in `<Authorization>OAuth2 AbCdEfGh</Authorization>` the first
   word, which holds a digit and is no known scheme, is the credential, and 15 letters or fewer
   after it are read as a scheme word alone: `AbCdEfGh` is sent. `main` replaced the whole value;
   keys have behaved this way since slice 43 (`{"Authorization": "OAuth2 AbCdEfGh"}`). Residual
   risk 1 and the backlog list it. Rejected: reading what follows a credential word as
   credentials too, which changes slice 43's `<credential> expired` and makes every word after a
   credential a secret replaced across the request.
9. **XAML's `x:Name` is not a naming attribute.** It names a control, as `id` does, and its
   content is a label (`<Button x:Name="btnSavePassword">Save</Button>` made `Save` a secret).
   Decision 5 meant `x:Key`. The other labels under a name are decision 7's class, documented,
   an HTML `<button name="show_password">Show</button>` included. Rejected: accepting `x:Name`'s
   labels too; reading only the `value` attribute under a naming attribute, which drops Java's
   `<entry key>`, Hibernate's body and Struts 2's `<param>`.

## Found by the second security review (2026-12-15, synthetic data)

No blocker; decisions 8 and 9 settle its two concerns. Its nits are fixed in the documents: the
backlog's paragraph on letters after a scheme is in the past tense and the open cases follow it;
residual risk 1 gains a placeholder `value` attribute with a content, an end tag in another case,
and a line break after the scheme word of a quoted, keyed or XML value (the value is replaced
whole where it stands, and the credential written again elsewhere is sent, as for keys on
`main`).

A third review of the last delta found no blocker. Fixed from it: a test case that pinned a
password under `x:Name` as sent is a label now, and residual risk 1 lists the content of an
element named only by `x:Name`; usage and architecture say an unprefixed `Name` is still read
(decision 7's labels).

## Found by the mutation check (2026-12-15)

`tools/mutants.py` with the 32 mutants of "Mutation" against `tests/detectors/test_rules.py` and
`tests/proxy/test_app_named_secrets.py`: 26 killed at first. The survivors, and what killed them:
- `_LETTERS_CREDENTIAL` at 15: a first word of 15 letters is still dropped as a scheme word by
  `_secret_value`, so only what follows it changed. Killed by
  `test_a_first_word_of_fewer_than_sixteen_letters_is_a_scheme_word`.
- The 16-letter check of `_unquoted_value` applied to every name: killed by
  `test_sixteen_letters_unquoted_under_another_name_stay`.
- The empty-element check removed, and an attribute's naming overriding the element's own name:
  killed by three cases added to `test_an_xml_element_without_a_secret_gives_nothing`.
- The CDATA end found again from every opening (quadratic): the two CDATA inputs of the
  linear-time test grow from 30,000 to 100,000 openings (0.3 s, against about 50 s with the
  mutant).
- **Equivalent**: removing `cdata_end == len(text)` from the skip of an unclosed section. With no
  `]]>` left, the end tag is looked for past the end of the text, which fails, so the section is
  skipped anyway.

31 of 32 killed; the one left is equivalent. After the second security review, the `x:Name`
mutant is killed too: 32 of 33.

## Found while specifying (2026-12-15, synthetic data)

**Rules.** On `main`, `RuleDetector.detect` found nothing in `<password type="string">…`,
`<ns:password>…`, `<wsse:Password Type="…">…`, `<password><![CDATA[…]]></password>`,
`<add key="DbPassword" value="…" />`, `<property name="password" value="…"/>` and
`<property name="password">…</property>`, in `Authorization: Token AbCdEfGhIjKlMnOpQrSt` and in
`"Authorization": "Token AbCdEfGhIjKlMnOpQrSt"`; and `detect_keyed` found nothing in
`Token AbCdEfGhIjKlMnOpQrSt` and in the 20 letters alone under `Authorization`. The same
credential after `Bearer` was found (slice 42's `Bearer` rule), and a value with a digit after
`Token` too. The cause of the second form: `_secret_value` drops a value of letters only under
an `Authorization` name as a scheme word alone, and `_credentials` called it on the credentials
after the scheme word as well.

**Leak probe.** Three new candidates (see "Specification"), rules only:

| Candidate | `main` | Prototype (`proto-45`) | Controls |
|---|---|---|---|
| `secret-in-xml` | 64 of 64 | 0 of 64 | 0 of 8 |
| `letters-after-an-authorization-name` | 56 of 56 | 8 of 56 | 0 of 8 |
| `letters-under-an-authorization-key` | 56 of 56 | 0 of 56 | 0 of 14 |

The 8 left are the form `unquoted-short` (`Authorization: Token AbCdEfGh`, 8 letters unquoted),
which decision 2 leaves sent. Every other candidate gives the same counts on the prototype as on
`main`.

**False positives.** Slice 44's recipe (the rule detector over `docs`, `src`, `tests`, `tools`
and `.venv/lib`): `SECRET` spans went from 306 to 307, the new one the audit's own example
`Authorization: Token AbCdEfGhIjKlMnOpQrSt` in backlog §9. That corpus holds 5 XML or HTML files,
so the XML forms were measured on a second one: one file in four of the `.xml`, `.html`, `.htm`,
`.xhtml`, `.plist`, `.config`, `.xsd` and `.wsdl` files under 500 KB in `/System/Library`,
`/usr/share`, `/Applications` and `/opt/homebrew` of a macOS machine, vendor files only: about
24,140 text files (24,146 and 24,137 in two runs). `SECRET` spans went from 7 to 31; all 24 new ones were the content of
`<param name="token">` or `<param name="userToken">` in .NET's IntelliSense files, a description
of the parameter. With `param` and `typeparam` left out ("Decisions made while writing this
spec"), the spans are the same 7 as on `main`.

**Properties.** The property tests of named secrets and `Bearer` and `Basic` credentials in
`tests/detectors/test_rules.py`, and the new ones, at 2,000 examples on the prototype: all pass;
no existing test fails on the prototype.

**Timing.** The prototype's `_scan_named_secrets` on four times the text takes four times as
long on each of `<add key="password" value="` repeated, `<password>a</password ` repeated,
`<password><![CDATA[` repeated, ` a='"` repeated in a start tag, `<a:b:c` repeated and
`<add key="password" value="x"/>` repeated (0.02 to 0.06 s for the shorter); the rule detector
takes 0.2 to 0.6 s on 300,000 to 900,000 characters of each, as on other text.

**Also found** (left out, see "Out of scope"): a property list's
`<key>Password</key><string>…</string>`, where the name is the content of the element before the
value.

## External facts verified (2026-12-15)

- IANA's HTTP Authentication Scheme Registry (last updated 2025-02-18) lists 14 schemes:
  `Basic`, `Bearer`, `Concealed`, `Digest`, `DPoP`, `GNAP`, `HOBA`, `Mutual`, `Negotiate`,
  `OAuth`, `PrivateToken`, `SCRAM-SHA-1`, `SCRAM-SHA-256` and `vapid`. The longest of letters
  only is `PrivateToken`, 12 letters.

## Decisions made while implementing

None changes a decision taken with the maintainer or made while writing this spec. Recorded for
the pull request:

- **More tests than listed**: `test_a_value_attribute_of_a_param_element_is_read` (the
  documentation check leaves the `value` attribute read), the documentation comments in
  `test_an_xml_element_without_a_secret_gives_nothing`, and the timing inputs of an empty start
  tag run, a run of spaces after a start tag and a run of names in one.
- **The properties assume a value that holds no secret of its own**: a value such as `token: x`
  inside an element is a field of its own, read by slice 43's scan, and gives that secret too.

## Dependencies to add

None.

## Files

- `src/aliasgate/detectors/rules.py`: `_secret_value` (a `credentials` flag), `_credential_word`,
  `_credentials`, `_unquoted_value`, `_scan_xml_secrets` (new) in place of `_XML_FIELD`.
- `tools/leak_probe.py`: candidates `secret-in-xml`, `letters-after-an-authorization-name` and
  `letters-under-an-authorization-key`.
- `tests/detectors/test_rules.py`, `tests/proxy/test_app_named_secrets.py`.
- `docs/architecture.md` (§3.2, §10), `docs/threat-model.md` (residual risk 1), `docs/usage.md`
  (§6.1), `docs/plan/backlog.md` (§9), `docs/plan/README.md`, `README.md`, `CHANGELOG.md`.

## Specification

### Rules (`detectors/rules.py`)

- `_SCHEME_WORD` matches 1 to 15 letters, and `_LETTERS_CREDENTIAL` 16 letters or more.
- `_secret_value(text, start, end, name, *, credentials=False)`: the "scheme word alone" check
  applies only when `credentials` is false.
- `_credentials`: the value after the scheme word is checked with `credentials=True` when the
  first word is a scheme word, and with `credentials=False` when the first word has the shape of
  a credential.
- `_a_credential_word(word)`: a first word that holds a digit or is 16 letters or more, and is
  no known scheme (`_KNOWN_SCHEMES`, decision 4), is a credential; `_credential_word` and
  `_credentials` use it.
- `_secret_value`: a value alone that is a known scheme is a scheme word too.
- `_named_secret(text, start, end, name)`: a value written whole under a name, through
  `_credentials` under an `Authorization` name; `_keyed_secret` and the XML values use it.
- `_unquoted_value`: under a name that ends in `authorization`, a value of 16 letters or more
  counts although it reads as code.
- `_scan_xml_secrets(text)` replaces the `_XML_FIELD` loop at the end of `_scan_named_secrets`,
  and yields, for each start tag `<prefix:name attributes>` (prefix and attributes optional):
  - when the local name names a secret, or a `key` or `name` attribute does: the `value`
    attribute if there is one; otherwise, unless the element is empty or its local name is
    `param` or `typeparam` in any case with a content of several words (decision 6), its
    content, as "Decisions made while writing this spec" says, when the end tag follows it;
  - the naming and value attributes by their local name (decision 5), but XAML's `x:Name`
    (decision 9);
  - each through `_named_secret`, with the name that named it.

### Leak probe (`tools/leak_probe.py`)

Synthetic values built at run time: the password `Zq7vPx3Lm9Kd`, the letters
`AbCdEfGhIjKlMnOpQrSt` (20), their first 16, `AbCdEfGh` (8), and the 40 hexadecimal digits of
slice 43.

- `secret-in-xml`: text and object places, key `note`. Forms `attributes`, `prefix`,
  `ws-security`, `cdata`, `app-settings`, `property` (a `value` attribute), `hibernate` (a body),
  `java-properties` (`<entry key>`). Control: `<password>…</password>`.
- `letters-after-an-authorization-name`: text and object places, key `note`. Forms `unquoted`
  (`Token`, 20 letters), `unquoted-16` (`ApiKey`, 16), `quoted` (20), `quoted-short` (8),
  `alone` (20, unquoted), `alone-quoted` (20), and `unquoted-short` (8), which stays sent
  (decision 2). Control: `Authorization: Token <hex>`.
- `letters-under-an-authorization-key`: object places, keys `Authorization` and
  `proxy_authorization`, shapes flat and nested. Forms `token`, `api-key`, `short` (8 letters
  after `Token`) and `alone`. Control: `Token <hex>`.

### Architecture (`docs/architecture.md`)

- §3.2, the paragraph on named secrets: the XML forms; after an `Authorization` name, letters
  after a scheme word count quoted and under a key, and from 16 letters unquoted; 16 letters
  alone, or as the first word, are a credential.
- §10, the slice 43 row: the same, with slice 45's reasons.

### Threat model (`docs/threat-model.md`)

Residual risk 1: "credentials of letters only after an `Authorization` scheme word, in a text or
under a key" becomes "credentials of fewer than 16 letters unquoted after an `Authorization`
scheme word, and a value of letters with `_`, `-` or `.`"; it gains the XML forms not read (a
nested `<value>` element, a property list's `<key>…</key><string>…</string>`, several CDATA
sections) and the content of a documentation comment's `param`.

### Documentation

- `docs/usage.md` §6.1, the named-secret bullet: the XML forms, and the credentials of letters
  only replaced quoted, under a key, and unquoted from 16 letters.
- `docs/plan/backlog.md` §9: the two items are marked as cut into slice 45; the property list
  form is added.
- `CHANGELOG.md` under `## [Unreleased]`, `### Fixed`: a password in an XML element with
  attributes, a namespace prefix or CDATA, or named by a `key` or `name` attribute, and
  credentials of letters only after an `Authorization` name, reached the provider.

## Tests

Synthetic values only. Secret-shaped values are assembled at run time (plan README, "Secrets").

### Changed by this slice

None. No existing test fails on the prototype, at 2,000 examples for the properties.

### New tests

`tests/detectors/test_rules.py`

- `test_an_xml_element_named_for_a_secret_gives_its_value`, parametrised: attributes in both
  quotes and on several lines, a prefix, WS-Security, `<Password>…</Password >`, `<ns:token>`,
  CDATA with and without whitespace, `<add key>` with the attributes in either order and in
  capitals, `<property name value>`, a Hibernate body, `<entry key>` with text and with CDATA,
  Tomcat's `<Parameter>`, an HTML `<input>`, `<password value>`.
- `test_a_cdata_section_gives_a_value_with_markup_characters`.
- `test_an_xml_element_without_a_secret_gives_nothing`, parametrised: names that name no secret,
  placeholders, an empty value, a value equal to its name, empty elements, a start tag without an
  end tag, a mismatched end tag or prefix, an unclosed CDATA section, a CDATA section without the
  end tag, `connectionString` without a password, and three documentation comments.
- `test_a_value_attribute_of_a_param_element_is_read`.
- `test_only_the_last_cdata_section_opened_before_its_end_is_read`.
- `test_letters_after_a_scheme_are_a_credential_quoted_and_under_a_key`, over `Token`, `ApiKey`,
  `Bearer`, `Digest-Auth` and 8 or 20 letters, quoted in a text, under `Authorization` and under
  `proxy_authorization`.
- `test_sixteen_letters_after_a_scheme_are_a_credential_unquoted`, parametrised: lower case, a
  sentence's dot, `Proxy-Authorization`, a table cell, a `curl` header, exactly 16 letters.
- `test_fewer_than_sixteen_letters_after_a_scheme_stay_unquoted`: 15 letters, two sentences of
  prose, a value of letters, `_`, `-` and `.`.
- `test_sixteen_letters_alone_after_an_authorization_name_are_a_credential`: quoted (20 and 16),
  unquoted, before a line break, before a word, quoted before a word, and in `<add key value>`.
- `test_fewer_than_sixteen_letters_alone_are_a_scheme_word`: `PrivateToken`, `SharedKeyLite`,
  `Negotiate`, `Bearer`, 15 letters, quoted, unquoted and under a key.
- `test_sixteen_letters_alone_under_an_authorization_key_are_a_credential`, over four keys.
- Properties `test_any_letters_after_a_scheme_are_one_secret_quoted_and_under_a_key`,
  `test_any_sixteen_letters_after_an_authorization_name_are_one_secret`,
  `test_any_value_of_an_xml_element_named_for_a_secret_is_one_secret` (prefix, attributes, name,
  CDATA or not) and `test_any_value_attribute_under_a_naming_attribute_is_one_secret`.
- `test_adversarial_input_is_scanned_in_linear_time` gains the inputs of "Timing" and an
  `Authorization: Token` followed by 400,000 letters.
- After the second security review: two XAML `x:Name` cases in
  `test_an_xml_element_without_a_secret_gives_nothing`.
- After the mutation check: `test_a_first_word_of_fewer_than_sixteen_letters_is_a_scheme_word`,
  `test_sixteen_letters_unquoted_under_another_name_stay`, three cases of
  `test_an_xml_element_without_a_secret_gives_nothing`, and larger CDATA timing inputs.
- After the security review: `XML_NAMED` gains the Android manifest, XAML and Struts 2 forms;
  `test_an_xml_authorization_value_gives_its_credentials_without_the_scheme`,
  `test_a_long_scheme_word_that_is_known_stays`, `test_a_known_scheme_alone_is_not_a_credential`,
  `test_a_placeholder_first_word_is_no_credential_and_what_follows_is_a_scheme_word` and
  `test_a_param_whose_content_holds_several_words_is_a_description`.

`tests/proxy/test_app_named_secrets.py`

- `test_a_value_named_in_a_text_does_not_reach_the_upstream_and_is_restored` gains
  `xml-attributes`, `ws-security`, `xml-cdata`, `app-settings` and `authorization-letters`.
- `test_letters_under_an_authorization_key_do_not_reach_the_upstream`, after a scheme and alone,
  on both routes: the scheme word stays, and the answer restores the letters.
- After the security review: `xml-authorization`, an `Authorization` value in XML and its
  credential written again on the next line.

**Mutation** (`tools/mutants.py`):
- the `credentials` flag ignored (the old check); `credentials=not found` as `True` and as
  `False`;
- `_SCHEME_WORD` back to any number of letters; `_LETTERS_CREDENTIAL` at 15 and at 17;
- the 16-letter first word in `_credential_word` removed; the 16-letter check in
  `_unquoted_value` removed, and applied to every name;
- in `_scan_xml_secrets`: the local name replaced by the qualified name; the naming attributes
  reduced to `key` and to `name`; the `value` attribute ignored; the end-tag check removed; the
  documentation check removed; the empty-element check removed; the CDATA branch removed; the
  last-section check removed (linear-time test); `.lower()` removed from the attribute name;
- after the security review: `SharedAccessSignature` removed from `_KNOWN_SCHEMES`; the known
  scheme check of a value alone removed; the attribute's prefix kept; the several-words check of
  `param` removed (every `param` read) and widened (no `param` read); `_named_secret` without
  `_credentials`; the leading whitespace kept before `_credentials`; `credentials` decided by
  `_credential_word`'s answer again;
- after the second security review: the `x:Name` check removed.

## Acceptance checklist

- [ ] `leak_probe.py secret-in-xml letters-after-an-authorization-name
      letters-under-an-authorization-key` gives 64, 56 and 56 leaked on `main` and 0, 8 and 0 on
      the branch, controls 0.
- [ ] Every other candidate's counts and the six evaluation reports are identical to `main`'s.
- [ ] No existing expectation changes.
- [ ] The adversarial inputs run in linear time.
- [ ] The mutation checks are done and recorded in the pull request (32 of 33 killed, one
      equivalent).
- [ ] Architecture, threat model, usage, backlog, plan README, README and CHANGELOG are updated
      in the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- An unquoted credential of fewer than 16 letters after a scheme word, and an unquoted value of
  letters, `_`, `-` and `.` or a number after one (decision 2; slice 43's decision 2).
- A property list's `<key>Password</key><string>…</string>`, a nested `<value>` element, several
  CDATA sections, comments inside an element, and an attribute value holding `<` or `>`.
- Decoding XML character references (`&amp;`) in a value: the value is replaced as written.
- The XML forms and the SAS signature listed under "Found by the security review"; an end tag
  in another case than its start tag.
- The other audit findings of backlog §9-§11: keys read as written (S4), keys inside schema
  values, the query string, a custom tool's grammar and Anthropic `metadata` (S2, S6), and the
  robustness items (R1-R4).
