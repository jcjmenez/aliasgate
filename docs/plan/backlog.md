# Backlog (after v0.1.0)

Not yet cut into slices. Each item needs its own slice file, written to the format in
[README.md](README.md), before anyone implements it. Ordered by expected value.

## 1. Entity linking (names of people)

**Problem.** "Juan Pérez", "Mr. Pérez" and "Juan" get three placeholders, so the model treats
them as three people.

**Done so far.** Dictionary aliases are cut into
[slice 13](slice-13-dictionary-aliases.md). That slice adds `Span.link`, link groups in the
mapping and variant placeholders: `[ORG_1]` for the first surface seen and `[ORG_1_B]` for the
next. Restoration stays lossless.

**Direction.** Token-subset linking for `PERSON` on top of slice 13. A single token that equals
the first or last token of exactly one person seen earlier in the batch becomes a variant of
that person. Only earlier persons count, so append stability holds. The linking runs in the
engine, not in a detector, because it needs the persons of the whole batch. It needs an
evaluation set for wrong merges, which are worse than missed merges. Specify it once slice 13 is
merged and measured, including whether models keep the variant letters.

**Cut into [slice 15](slice-15-person-evaluation.md) and [slice 16](slice-16-person-tokens.md).**
Slice 13's manual check showed that models keep the variant letters. A prototype then found a
leak: with the full name detected, the shorter forms of a name (`Ms. Johnson`, `Alice`,
`Sr. Pérez`) are forwarded unchanged, because no detector finds them and propagation looks only
for whole surfaces. Slice 15 adds a person corpus with gold entity ids and link scores. Slice 16
replaces and links the shorter forms where they are capitalised. A form is one name word in any
position, or a contiguous run of words. Nicknames, lower-case forms and other types stay here.

**Still open after slice 16.** Lower-case shorter forms (`thanks alice`), nicknames (`Bob` for
`Robert`), diminutives (`Juanito`), transliterations, a part of a hyphenated name (`José` for
`María-José`), the words of a detected name with only one name token (`Dr. Smith`), the
English first name `Don` (read as a title), and linking the words of other types, such as
`ORG`.

**Cut into [slice 17](slice-17-person-forms.md).** Lower-case shorter forms are replaced unless
the word is on a fixed list of English and Spanish common words, which keep the capitalised
rule. A detected name with one name word and a title or an initial counts as a person, each part
of a hyphenated name word is a shorter form of its own, and `Don` is a first name when the rest
of the name has one name word. A prototype measured the leak rate of the person corpus falling
from 0.0425 to 0.0303 in English and from 0.0339 to 0.0225 in Spanish, with the synthetic corpora
unchanged. Still open after it: nicknames, diminutives, transliterations, common words that are
also names written in lower case, and linking the words of other types.

**Cut into [slice 18](slice-18-org-evaluation.md) and [slice 19](slice-19-org-forms.md).**
Organisation names. With a company dictionary, the shorter forms of a term without aliases
(`Brightwater` and `Brightwater Logistics` after `Brightwater Logistics Ltd`) are forwarded
unchanged, and the leak audit cannot see them. The ML model finds most single words, but gives
them a number of their own or the type `PERSON`. Slice 18 adds an organisation corpus with gold
entity ids. Slice 19 replaces and links the distinctive words of a detected organisation and its
name without the legal form; legal forms, connectors, generic words (a fixed list) and common
words never stand for it alone, and a word shared with a person goes to the person. A prototype
measured the leak rate of a corpus like slice 18's falling from 0.2486 to 0.0146 in English and
from 0.2303 to 0.0138 in Spanish with a dictionary, and from 0.2039 to 0.0733 and from 0.1908 to
0.0507 with the ML layer, with no wrong merge and the person and synthetic corpora unchanged.
Still open after them: nicknames, diminutives, transliterations, common words that are also
names written in lower case, acronyms, and the words of other types (`ADDRESS`, `PROJECT`).

## 2. Realistic surrogates, opt-in per entity type

**Problem.** Placeholders reduce answer quality on some tasks (state of the art §5).

**Direction.** A surrogate generator behind the same mapping interface: format-preserving fake
emails, phones and identifiers first, where exact reversal is reliable because the surrogate is
a unique string. Names last, because models inflect and abbreviate them. Requires a collision
check (the surrogate must not occur in the request) and a restoration audit.

## 3. Stateful APIs and an encrypted session vault

**Problem.** The OpenAI Responses API with `previous_response_id`, conversation objects and
similar features keep history on the provider side, so the gateway cannot rebuild the mapping
from the request.

**Direction.** A pluggable `MappingStore` keyed by conversation id, with an in-memory
implementation and an encrypted one (envelope encryption, short TTL, keys from a KMS). This
changes the threat model (something reversible at rest) and must be opt-in. Placeholder ids
derived with HMAC become useful here.

## 4. More endpoints and dialects

OpenAI Responses API (stateless mode first), Google Gemini, AWS Bedrock and Vertex variants of
the Anthropic API, embeddings (one-way: pseudonymise only, with a warning about retrieval
quality).

**Annotation offsets after restoration** (found while specifying slice 41). An OpenAI answer's
`annotations` give a `start_index` and an `end_index` into `message.content`. The provider counts
them in the text with placeholders, so once the content is restored they point at the wrong
characters whenever a placeholder and its value differ in length. Nothing leaks; a client that
underlines the cited span underlines the wrong one. A fix needs `restore` to report where each
placeholder went, and the streamed path the same.

## 5. Utility evaluation

Measure how much answers degrade: a fixed task set (summarise, extract, draft a reply, answer
questions about a document) run with and without the gateway against a real model, scored with
task-specific checks. Needs a budget and a policy for calling external models from CI (probably
manual runs only).

## 6. Documents and images

Text extraction for PDFs and office files in requests, OCR for images, then the normal engine.
Reconstruction of a file with placeholders is hard; a first version can convert attachments to
text parts. Until then they are rejected.

## 7. Alternative detector backends

OpenAI Privacy Filter, Presidio (for its recognisers in many languages), a local small LLM as a
second-opinion detector for high-sensitivity deployments. Each is a `Detector`. Compare them
with the evaluation harness before recommending any. A fast check that answers whether a text
holds sensitive data, without spans (a "System One" check), is §19, parked.

Found in slice 09: GLiNER scores spans of at most `max_width` words (12 for the default
model), so a longer address can only be detected in part. GLiNER2 models
(`fastino/gliner2-privacy-filter-PII-multi`) need the separate `gliner2` package. The default
model's loader also fetches `microsoft/mdeberta-v3-base`'s tokenizer unpinned; a backend that
loads every file from one pinned revision would close that gap.

## 8. Per-tool restore policy

Let the operator list tools whose arguments must not receive restored values (for example a URL
fetcher), to limit the exfiltration path described in the threat model, risk 4.

**Cut into [slice 27](slice-27-tool-restore-policy.md)** (2026-12-01). A reproduction through the
gateway, six answers calling `fetch_url` and `lookup_customer` with `[EMAIL_1]` on both routes,
streamed and not, found every call restored. Slice 27 adds `policy.tool_arguments`, a default
(`restore` or `placeholders`) and exact-name exceptions; a call the policy does not restore
reaches the client with its placeholders. Still open after it:

- Glob patterns for tool names, per-argument and per-entity-type policies.
- The next turn sends the kept placeholders back as `LITERAL` entities, so the model no longer
  sees which value an argument held; recognising them would need state between requests.

## 9. More rule coverage

National identifiers and tax numbers of other countries, passport numbers, licence plates,
national phone formats, more secret formats. One rule, its checksum and its vectors per change.

Lower-case IBANs were fixed in slice 11. [Slice 14](slice-14-rule-gaps.md) fixed the gaps
listed here until then: Spanish identifiers with a separator or dots, emails with non-ASCII
letters or an apostrophe, bare SSNs after a keyword, PEM keys without END line, the SSN replaced
as `PHONE`, and with `URL` enabled, an email or a token inside a URL. Slice 25 fixed the next
three (below): bare SSNs whose keyword is not right before them, PEM keys joined on their BEGIN
line without END line, and URLs that lose an overlap.

**Cut into [slice 25](slice-25-rule-leftovers.md)** (2026-11-29). A reproduction through the
gateway, 52 synthetic requests on both routes, found 38 leaking a value: 12 PEM keys joined on
their BEGIN line without END line, 14 URLs that lost an overlap (with an email inside the URL
sent in 4 of them, because slice 14's filter no longer reports it), 10 bare SSNs whose keyword
was not right before them, and 2 bare SSNs as the value of an `ssn` key in tool arguments.
Slice 25 makes a URL absorb every span that overlaps it, counts a bare SSN anywhere in a text
that names a keyword, and lets a key without END line run over full-line chunks on its BEGIN
line: 38 become 2. Still open after it:

- A US SSN without hyphens in a text that does not name a keyword, which includes the value of
  an `ssn` key in tool arguments or a tool input: the key and the value are two slots.

**Cut into [slice 35](slice-35-ssn-under-a-key.md)** (2026-12-07). A reproduction through the
gateway, the SSN written bare, with spaces and as a JSON number under 14 keys that name an SSN, in
four shapes, as OpenAI tool-call arguments and metadata, as an Anthropic tool input and input
examples, and in the `examples` and `default` of a tool schema property, forwarded it in all 574
requests, with or without the ML layer. Slice 35 has the dialect report the key of each value
inside an object and the rules read a bare SSN in a value whose key names an SSN: the prototype
forwards the 42 in tool schemas, which it leaves. Still open after it:

- A US SSN without hyphens in a text that names no keyword, under a key that names none (`tin`,
  `tax_id`, `order_id`), under an object named like an SSN (`{"ssn": {"value": …}}`), or directly
  in the `examples`, `default`, `enum` or `const` of a tool schema property.
  [Slice 47](slice-47-fields-still-forwarded.md) (2026-12-22) reads the keys of an object in there
  (`"examples": [{"ssn": …}]`) and leaves the property's own name, `ssn` with a `default`: 42 of 42
  and 72 of 72 requests of the candidates `ssn-under-a-key` and `ssn-in-tool-schema`. Direction:
  give the value the property's name as its key, for SSNs first; for secrets it needs a measure of
  false positives, since a `default` under a property `token` is often a word (`none`, `auto`).

Found while implementing [slice 36](slice-36-plus-in-prose.md) (2026-12-07): an IBAN can take the
word after it when the word makes the candidate pass the mod-97 check (`ES91 2100 0418 4502 0005
1332 gracias` is one IBAN), since `iban_valid` checks the length range of all IBANs rather than
the length of the country's. It replaces too much, and it forwards something when the word is
the start of another value, about one time in 97, without the ML layer too: an email or a secret
right after the IBAN, a rule span of the same layer, loses to the longer IBAN and its rest is sent
(`ES91 2100 0418 4502 0005 1332 gracias@example.org` becomes `[IBAN_1]@example.org`), or wins
when it is longer and the IBAN is sent whole (`… 1332 gracias.equipo.soporte.clientes@…`); and
the first word of a name that the ML layer finds loses to the IBAN, a higher layer, and the rest
of the name is sent (`… 1332 Ana López` when `1332ANA` passes). Found by the security reviews of
slice 36 (2026-12-08); the maintainer chose to merge slice 36 first and to check the country's
length in the slice right after it, which closes all of these. That slice must also cover an IBAN
glued to a word (`…1332gracias`): today it is found with the word one time in 97, and with a
country length check alone, which has no separator to cut the word off at, it would never be.

**A dictionary term inside an email, a secret or an IBAN cut into
[slice 37](slice-37-terms-inside-values.md)** (2026-12-08), found by the security review of
slice 36. A dictionary span outranks a rule span, so a term inside a value won and the rest of the
value was forwarded (`juan.perez@[ORG_1].example.com`). The leak probe's
`term-inside-email-or-secret` candidate, three addresses, a PEM key and an `sk-` token with a term
inside, forwarded the value in 40 of 40 requests, with or without the ML layer; slice 37 has such a
value absorb the term, unless the term covers it: the prototype forwards none. Still open after
it: a term with digits that cuts a card or a phone number (`Lote 4111` in
`Lote 4111 1111 1111 1111`); and, with `URL` enabled, a term that a URL absorbs is no entity, so
the audit does not search for it in a field the gateway does not read (slice 37 keeps the terms
an email, a secret or an IBAN absorbs).

Found by the security review of [slice 36](slice-36-plus-in-prose.md) after its rebase
(2026-12-08), left by the maintainer for a slice after it: **a card, an IBAN or a Spanish
identifier that cuts an email or a secret** and is longer wins the resolution, and the email or
the secret is dropped whole. Both are rule spans of one layer, so slice 37 does not absorb it:
`ana@example.org.ES91 2100 0418 4502 0005 1332`, with no space after the dot, is sent as
`ana@example.org.[IBAN_1]`, and an `sk-` token glued to an IBAN by an underscore is sent but the
IBAN. Slice 36's `+` reading reaches the same texts written with `+`, where `main` sent the
IBAN's groups instead (`[EMAIL_1]+2100+…`). A fix: count a winner of another type and the same
priority as a cut for an email and a secret. A candidate for the next slice, with the country
length of an IBAN above.

**Both cut into [slice 38](slice-38-iban-length.md)** (2026-12-09). The leak probe's
`iban-and-the-word-after` candidate, an IBAN followed by an address whose local part passes the
check with it, by a longer address, and glued to four words or suffixes, forwarded the value in 48
of 48 requests (40 with the ML layer); `value-cut-by-a-number`, an address or an `sk-` token glued
to an IBAN, a card or a phone number in both orders, forwarded it in 72 of 72 (48 with the ML
layer): in six of its nine forms the address or the token wins and the number is sent in part,
the direction the review had not named. Slice 38 gives an IBAN of the 89 registry countries its
country's length, cuts it there whatever is glued after it, and has an email or a secret absorb a
value of the rules of another type that cuts it or that it cuts: the prototype forwards none.
Still open after it:

- An IBAN with a letter or a digit glued before it (`IBANES91…`, a second IBAN glued to a
  first): the pattern needs a boundary before the country code.
- The word after an IBAN of a country outside the registry, which keeps the range of 15 to 34
  characters, still passes the check one time in 97.
- A span of the ML layer inside an address, a key or an IBAN that a dictionary term cuts is
  dropped with the group slice 37 absorbs, also where the resolution without that pass would have
  replaced it (`ana.vidal@quintanova.example.org.ES91 …` with `Quintanova`): the audit no longer
  finds the model's name alone in a field it does not read. Slice 38 keeps such spans only for the
  groups its own passes absorb.

[Slice 30](slice-30-dashes.md) (2026-12-04) also finds an IBAN written with a hyphen before every
group, and a card or an SSN right after a word and a hyphen, or followed by one
(`SSN-078-05-1120`, `Visa-4111111111111111`), which the rules took for part of a longer number.

Found while implementing [slice 31](slice-31-invisible-characters.md) (2026-12-04): a phone number
followed by a space or by `) ` and another number reads as one number with it, so the phone number
is sent (`+34 612 345 678 4111 1111 1111 1111` becomes `+34 612 345 678 [CREDIT_CARD_1]`, and
so does `+34 612 345 678) 12345678Z` with a DNI; with a comma between them, both are replaced).

**Cut into [slice 32](slice-32-adjacent-numbers.md)** (2026-12-05). A reproduction through the
gateway, eight phone numbers next to seven other numbers joined in 23 ways on both routes,
forwarded the phone number in 2,096 of 5,152 requests, with or without the ML layer: the matcher
of `phonenumbers` takes the phone number and the digit groups next to it for one candidate and
then tries only the space-free pieces of it, so a phone number written with spaces inside is
lost after or before another number, after `) ` or before a dash. It also found 324 requests
forwarding a card or an SSN joined to the phone number by a hyphen or a dash (a dash since slice
30, which reads it as `-`), and cards whose candidates straddle the phone number. Slice 32
searches every run of digit groups window by window for the longest phone number, has the rules
for numbers also read each dash as a space, and merges overlapping rule spans of numbers in the
engine: the prototype forwards no phone number, and 132 cards and SSNs joined to it by a hyphen.
Still open after it:

- A card or an SSN joined to another number by a hyphen (`612 345 678-4111 1111 1111 1111`),
  which slice 30 decided to read as part of a longer number.

**Keys of common providers, passwords in URLs and Authorization credentials cut into
[slice 42](slice-42-common-credentials.md)** (2026-12-11). The audit of 2026-12-10 found that the
rules knew only `sk-`, GitHub, AWS and Slack tokens, JSON Web Tokens and PEM keys. The leak
probe's `common-credentials` candidate (Stripe, Google, Hugging Face and GitLab keys, URL
passwords with a host without a dot or with `#` or `&` inside, `Bearer` and `Basic`
credentials) forwarded 228 of 228 requests with the rules, 216 of 228 with the ML layer. A URL
password whose host had a dot was replaced only as part of an email address, with the host.
Slice 42 adds the prefixes, scans a URL's password to the last `@` of its run, and finds the
credentials after `Bearer` (16 characters or more) and `Basic` (base64 of `user:password`): the
prototype forwards none. Still open after it:

- **A password or a key under a key that names it.** `Password=…;` and `Pwd=…;` in ADO.NET and
  ODBC connection strings, `DB_PASSWORD=…` in an environment file, `password: …` in YAML,
  `"password": "…"` in a JSON text, `Authorization: Token …`, an OAuth answer's
  `access_token`, and a bare password as the value of an object key `password`, `api_key` or
  `client_secret` in tool-call arguments, tool inputs, input examples and metadata: a scratchpad
  candidate with the probe's settings forwarded 128 of 128 requests, on `main` and on slice 42.
  It needs detection by key, as slice 35 does for SSNs, and its own measure of false positives.
  **Cut into [slice 43](slice-43-named-secrets.md)** (2026-12-11). The leak probe's
  `secret-named-in-text` candidate (15 forms in text and object places) forwarded 120 of 120
  requests, with or without the ML layer, and `secret-under-a-key` (6 values under 17 keys)
  714 of 714 (357 with the ML layer). Slice 43 finds the value after a name of a secret in a text
  and under such a key, skipping unquoted values that read as code: the prototype forwards none,
  and adds 35 spans in 229 million characters of third-party code. It also finds a short
  `Bearer` credential after an `Authorization` name. Still open after it:
  - an unquoted value of letters only (`DB_PASSWORD=postgres`) or a number after a name of a
    secret, a value after a space (`--password value`, `the password is …`), and a YAML or INI
    passphrase without quotes;
  - names outside slice 43's list: `pass`, `auth`, `credentials`, other `*_key` and `*token`
    names (`githubToken`), and Spanish names (`contraseña`, `clave`);
  - a value that is itself the name of a secret (`password: password`, `token: GITHUB_TOKEN`);
  - a span of the ML layer that a secret found in a text cuts at its end rather than covers;
  - a braced value of a field between the one that finds a closing brace and the last opening
    brace before it, when both of those are rejected (`token={... password={Zq7v pwd={/}`), or
    when a `{` that opens no field stands between it and the `}`
    (`token={*** password={Zq7v{Px3L};`);
  - a passphrase of letter words that ends in a secret's word (`violet harbor secret`) and a
    password in capitals joined by `_` (`ACME_2024_PASSWORD`), which decision 11 reads as names;
  - names the security review listed: Django's `password1` and `password2`, `API_KEY_2`,
    `secret_key_base`, `MYSQL_PWD`, and plural keys holding lists (`{"passwords": [...]}`);
  - the part of an unquoted value after a `&`, a `,` or a bracket, and `$NAME` under a key, which
    is read as a shell variable although JSON data is never expanded;
  - Ruby's `=>` and Go's `:=`;
  - the `default`, `examples`, `enum` and `const` of a tool schema property named like a secret
    (a key of an object in there is read since slice 47).
- **A JSON type as the value of a secret** (found by the security review of slice 47).
  `{"username": "string", "password": "string"}`, the example that API tools generate, makes
  `string` a secret, and the audit then finds it in every `"type": "string"`: the request gets
  `500 leak_audit_failed`, in an Anthropic `input_examples` entry since slice 43 and in a schema's
  `examples` or `default` since slice 47. Nothing leaks. Direction: read the names of JSON types
  (`string`, `integer`, `number`, `boolean`) under such a key as the placeholders of slice 43.
- **Markdown escapes** (found while fixing its blocker). A backslash before punctuation, as
  Markdown converters write it (`ana.vidal\@example\.org`, `078\-05\-1120`), is not decoded in a
  text, by the detectors or by the audit; slice 47 reads it only in the grammar of a custom tool.
  An email and an SSN written so in a message, alone or next to the same value written plainly,
  were sent in 4 of 4 requests. **Cut into [slice 48](slice-48-backslashes.md)** (2026-12-22), with a
  backslash before a space, as shells write it. The leak probe's `backslash-before-punctuation`
  candidate (15 forms in 8 places) sent 112 of 120 requests on `main`; none after the slice, which
  also reads every text without those backslashes. Found while specifying it, sent by `main` and
  still open, each measured in the four text places of the probe or through the engine:
  - **Cut into [slice 49](slice-49-markdown-marks.md)** (2026-12-27), this item and the next. The leak
    probe's `markdown-emphasis` and `secret-with-markdown-marks` candidates (13 forms each in 8 places)
    sent 104 of 104 requests each on `main`; none after the slice.
    **Markdown emphasis with `_`** around a dictionary term or an email address (`_Ana María López_`,
    `_Logística Norte Sur S.L._`, `_ana.vidal@example.org_`): 12 of 12 requests. A `_` is a word
    character for the term boundaries, and a character of the local part and of no domain for the
    email rule. Numbers are found, and so is everything between `*`. Direction: a term or an address
    may be bounded by a `_` that has no letter or digit on its other side; measure it on identifiers
    (`__init__`, `_name_`).
  - **A secret whose name or value has Markdown marks**: `**Password:** …`, `**Password**: …` and
    `` password: `…` ``: 12 of 12 requests. Direction: let `*`, `_` and backquotes stand between the
    name, the separator and the value; measure it on READMEs, where the value is often a
    placeholder or code. Found while specifying and implementing slice 49, sent by `main` and still
    open:
    - **A secret in a table**: `| Password | … |`, or a column titled `Password`. The probe candidate
      `secret-in-a-markdown-table` sends 24 of 24 requests, with or without the ML layer. Chosen by
      the maintainer for a slice of its own, with CSV and pasted sheets. A column named `Token` gave
      seven false positives, and no secret, in 15,473 third-party documents.
    - **A term that a `_` joins to a value of the rules**: `12345678Z_Ana María López.pdf`, a usual name
      for a file, sends the name when the request holds it nowhere else (when it does, propagation
      replaces it since slice 49). Direction: run the dictionary again on the text with its detected
      values masked.
    - **HTML's marks around a name**: `<b>Password:</b> …`, `<strong>Password</strong>: …`,
      `<td>Password</td><td>…</td>`; and a value on the line after its name, or after a note in
      parentheses (`Password (admin): …`).
    - **A term with marks between its words**: `**Ana** María López`, `**Logística Norte Sur** S.L.`.
    - **A value the ML layer finds between `_` keeps them** (`_Marta Brightwater_`), so the same value
      without them elsewhere is found only by name linking or by the ML layer itself.
  - **An email address with `%2B` in a URL query** (`?to=ana.vidal%2Bcrm%40example.org`): 4 of 4
    requests send `ana.vidal`. The escape decodes to a `+` in one level, and the next level reads it
    as the space of a query (slice 34), so the address is never read whole. Direction: a `+` that an
    escape gave is not a space, or the email rule also reads the level before.
  - **Cut into [slice 50](slice-50-cut-values.md)** (2026-12-29), the next four items. The leak
    probe's `value-cut-by-another` candidate (six forms in eight places) sent 48 of 48 requests on
    `main`; none after the slice, which joins a detected or known value that another one cuts with it.
    Still open after it: a known value that runs into a longer word of the value next to it,
    `Zq7v:Px3L_x@example.org` with the password `Zq7v:Px3L` in another message, sends `Zq7v:`. The password
    is no whole word there (slice 49), so no search matches it; the audit does not either. The
    maintainer left it here. The same after a value that a `_` joins to it
    (`12345678Z_Zq7v:Px3L.x@example.org`, found by the security review): the password is a word only once
    the identifier is replaced, and then the address has taken its end. Direction: a boundary inside a
    detected value is one, for the entities with a separator inside them, measured for its cost in
    propagation.
  - **A US phone number in parentheses after a placeholder** (`[EMAIL_1] (415) 555-2671`): the phone
    rule reads `1] (415) 555-2671`, with the `1` as its country code, which loses to the
    placeholder. Rare: the client's history holds real values, not placeholders.
  - **An IP address after a card number** (`4111 1111 1111 1111 192.0.2.44`): `1111 1111 1111 192`
    passes the Luhn check too, the card reaches into the address and wins over it, and `.0.2.44` is
    sent. Merging addresses with the numbers they overlap (slice 32) closes it, but the address must
    stay an entity: the first version of slice 48 did not keep it.
  - **A longer value that a term or a secret cuts. Chosen for slice 50** (2026-12-27), with the next item.
    A dictionary term (priority 80) or a secret of the rules (60) wins over a longer value of a lower
    layer that holds it, and the rest is sent: `Quintanova Ruiz`, found whole by the ML layer, with the
    term `Quintanova` sends `Ruiz`; `master_key: 4B Calle Mayor, Madrid`, an address for the ML layer, sends
    all but `4B`; `Lote 4111 1111 1111 1111` with the term `Lote 4111` sends the end of the card. Since
    slice 49 between Markdown's marks too. Slice 37 absorbs such a term for an email, a secret and an
    IBAN only.
  - **A propagated value that a longer one cuts.** A match that overlaps a replaced range is skipped
    and its rest is sent: with a card in one message and a dictionary term `Lote 4111`,
    `Lote 4111 1111 1111 1111` gives `[PROJECT_1] 1111 1111 1111`, and with the password `Zq7v:Px3L` in
    one, `Zq7v:Px3L_x@example.org` gives `Zq7v:[EMAIL_1]`. Replacing the range of both as one value
    closes it (the second version of slice 48 did, and changed no existing test), but it needs one
    entity per final range, or matches that chain build surfaces of quadratic size; a number that a
    text added at the end does not change; and a match that cuts an escape left alone.
- `Bearer` credentials shorter than 16 characters (RFC 6750's own example has 15) without an
  `Authorization` name before them.
- npm (`npm_`), PyPI (`pypi-`), SendGrid (`SG.`) and other providers' prefixes, each verified
  against its vendor's page.

**Found by the audit of 2026-12-12** (reproduced on v0.20.0 with synthetic values, through the
rule detector, the engine or the gateway with a mocked upstream):

- **A URL password repeated in a later text. Cut into [slice 44](slice-44-url-passwords.md)**
  (2026-12-13): a user that holds an `@`, a password with an unescaped `#`, `/` or `?` merged
  with its host, a URL with another `@` after its host (found while specifying), the second URL
  of a list, an address after a port or after the item of a list, and a URL followed by an
  address with no path (found by the security reviews), and, with `URL` enabled, every value a
  URL absorbs. The probe candidate `url-password-repeated` sent 120 of 120 requests on `main`,
  and with `URL` enabled 16 of its 64 controls too; none after the slice.
  An ML name first written only inside a URL is still no entity: the URL beats it anyway.
- **A key read as written. Cut into [slice 46](slice-46-keys-read-decoded.md)** (2026-12-20).
  `detect_keyed` received the key as the request writes it, so a key
  with an invisible character (`s\u200bsn`, or a soft hyphen), in full-width letters
  (`ｐａｓｓｗｏｒｄ`) or with a percent escape (`api%5Fkey`) names no SSN or secret, and the
  value under it was sent. Texts are read in those forms since slices 29, 31 and 33. The probe
  candidates `ssn-key-in-another-form` and `secret-key-in-another-form` (keys in eight forms)
  sent 480 of 480 and 378 of 504 requests on `main` (480 and 252 with the ML layer); none
  after the slice, which reads a key as written and decoded. Still open: a key written with
  superscript or circled letters or with letters of another script that look Latin, which a
  text is not read in either.
- **An XML element with attributes. Cut into
  [slice 45](slice-45-named-secret-leftovers.md)** (2026-12-15), with a namespace prefix
  (WS-Security's `<wsse:Password Type="…">`), a CDATA section, and an element named by a `key` or
  `name` attribute (`<add key="DbPassword" value="…"/>`, `<property name="password">…</property>`).
  Still open: a name and a value in sibling elements, a property list's
  `<key>Password</key><string>…</string>`, Hadoop's `<property><name>fs.s3a.secret.key</name>
  <value>…</value></property>` and `web.xml`'s `<param-name>` and `<param-value>`; Spring's
  nested `<property name="password"><value>…</value></property>`; text mixed with CDATA or
  several sections, a comment inside the element, an attribute value holding `>`, curly, doubled
  (C# verbatim strings) or missing quotes around an attribute value (found by the security
  review of slice 45).
- **Credentials of letters only after an `Authorization` scheme word, in every form. Cut into
  [slice 45](slice-45-named-secret-leftovers.md)** (2026-12-15): replaced quoted and under a
  key at any length, unquoted from 16 letters, and 16 letters alone; an unquoted credential of
  fewer letters is still sent.
  `_secret_value` read a value of letters only after the scheme as the scheme word alone, so
  `Authorization: Token AbCdEfGhIjKlMnOpQrSt` in a text, `"Authorization": "Token …"` quoted,
  and `{"Authorization": "Token …"}` in tool-call arguments were all sent (the last through the
  gateway, HTTP 200), at any length. Slice 43 says that a quoted value counts as written
  (decision 2) and that under a key a value of letters only counts, so the code and the slice
  disagreed in both places. Replaced anyway: a `Bearer` credential of 16
  characters or more and a `Basic` one that decodes, by slice 42's rules. A number after the
  scheme is replaced quoted or under a key, and sent unquoted in a text, as slice 43's rule for
  unquoted values says (`Authorization: Token 123456789012`).
- **Still open after slice 45** (found by its security reviews): Azure's
  `Authorization: SharedAccessSignature sr=…&sig=…&se=…` unquoted in a text sends the signature,
  which follows a `&`; an `Authorization` value whose first word holds a digit and is no known
  scheme, followed by 15 letters or fewer (`OAuth2 AbCdEfGh`), sends the letters; a line break
  after the scheme word makes the whole value one entity, so the credential written again
  elsewhere is sent.

## 10. Request fields forwarded unchanged

Slice 05 leaves some OpenAI request fields that can carry end-user data untouched, because
changing them alters behaviour: `prompt_cache_key` (provider cache routing; OpenAI suggests it
in place of `user`), `web_search_options.user_location` (localised search), `messages[].name`,
and the keys of objects inside tool-call arguments. The leak audit (slice 10) still catches a
surface detected elsewhere in the request if it appears in a value of these fields. Direction:
per-field policy options (strip, pseudonymise, forward), defaulting to the current behaviour,
with the same review for the Anthropic dialect.

**Cut into [slice 20](slice-20-request-fields.md).** A reproduction through the gateway found
each of these fields, and a few more, forwarded unchanged when a value appears only there, and
the whole request rejected by the leak audit when a value detected elsewhere appears there too
(a stop sequence naming a person in the conversation). Slice 20 pseudonymises OpenAI
`messages[].name`, `metadata` values, `prompt_cache_key` and `stop`, Anthropic
`stop_sequences` (restoring the `stop_sequence` the answer repeats), output schema descriptions
and Anthropic tool `input_examples`, and removes `user_location` by default
(`policy.strip_user_location`). Still open after it: `enum`, `const`, `default`, `examples` and
`title` values in tool and output schemas (exact values for strict decoding, and two values
with the same key would become equal placeholders), object keys (metadata keys, the keys of
tool-call arguments), and an option to forward a field unchanged.

**Keys cut into [slice 21](slice-21-object-keys.md), schema values into
[slice 22](slice-22-schema-values.md).** A reproduction found that the leak audit did not check
keys. A value detected in the conversation left the gateway unchanged as an OpenAI `metadata`
key, an Anthropic `tool_use` input key or an `input_examples` key. Slice 21 audits every key and
pseudonymises the keys of data objects (tool-call arguments, tool inputs, input examples,
metadata) as label slots, which the ML layer does not read because it took 22 of 59 common
field names for entities. Slice 22 pseudonymises `enum`, `const`, `default` and `examples` as
label slots, and `title` and `$comment` as text. Still open after both: an option to forward a
field unchanged. Both slices are done as described here. Slice 22 follows only the JSON Schema
keywords that hold subschemas in its table; a value under another keyword (draft-07
`dependencies`, `contentSchema`, `x-` extensions) is still forwarded, and the audit still
rejects it when it is detected elsewhere.

**Structured output answers are restored without JSON escaping** (found while specifying slice
22). An OpenAI `message.content` under a `json_schema` `response_format`, or an Anthropic text
block under `output_config`, is JSON text. Plain `restore` inserts a surface holding `"` or `\`
unescaped (`Ana "La Jefa" Ruiz`), so the client gets invalid JSON. Nothing leaks. The dialects'
`restore_response` does not know the request's output format, so a fix changes that contract;
the streamed path needs the same care.

**Found by the audit of 2026-12-12** (reproduced through the gateway with a mocked upstream,
HTTP 200 and the value in the forwarded body). **All four cut into
[slice 47](slice-47-fields-still-forwarded.md)** (2026-12-22): its probe candidates
`key-in-a-schema-value`, `grammar-and-metadata` and `query-string` sent 40 of 40, 13 of 13 and 6 of
6 requests on `main`, and none after the slice, which replaces the keys and the metadata and
refuses the grammars and the query strings. Still open after it: a value a grammar builds from
pieces (`4{1}1{3}`, `[.]` or `\x2E` for a dot, `"ana" "@"`); a word as the value of `api-version` or
`beta`; the schema keyword `pattern`, a regular expression like a grammar, and the keywords outside
slice 22's table; and a setting that adds query parameters, if a deployment needs one.

- **Keys inside schema values.** Slice 22 makes the strings and numbers of `enum`, `const`,
  `default` and `examples` label slots, but not the keys of an object inside them:
  `"examples": [{"ana.vidal@example.org": "approved"}]` and the same under `default`, `const`
  and `enum` were sent in 8 of 8 requests (OpenAI and Anthropic). When the value is also in a
  message, the audit rejects the request (`500 leak_audit_failed`). Usage now lists these keys
  as forwarded. Such keys are usually property names, which stay; a map-shaped example carries
  data.
- **The query string of the request.** The gateway forwards the client's own query string on
  purpose ([usage §4.1](../usage.md)); neither the engine nor the leak audit reads it, and
  residual risk 9 of the threat model now says so. A value in it (`?user=ana.vidal@example.org`)
  is sent. Direction: name the parameters a route forwards (Azure's `api-version`) and reject
  the others, or audit the decoded values against the request's mapping.
- **The grammar of an OpenAI custom tool** (`tools[].custom.format.grammar.definition`): not a
  slot, so a value that appears only there is sent (the audit rejects one detected elsewhere).
- **Anthropic `metadata` other than `user_id`**: the dialect removes `user_id` and forwards the
  rest unchanged, keys and values. The audit rejects a value detected elsewhere.

## 11. Operations

OpenTelemetry tracing (attributes limited to counts and types), Helm chart, hot reload of
dictionaries, ONNX or quantised model for faster CPU inference, batching of inference across
concurrent requests. The ML detector runs one inference at a time per
process; the windows of one text could also be batched into one `inference` call (measured in
slice 09: 2.6 s for 3,000 words, one window after another).

**Found by the audit of 2026-12-12** (measured on v0.20.0, macOS arm64; nothing leaks in any of
these, each fails closed or only slows down):

- **Runs of digits cost more than linear time.** `RuleDetector` on `"123 " * n` took 0.58 s
  for 40 KB, 3.4 s for 160 KB and 31.7 s for 640 KB; 96% of it is in `phonenumbers`'
  `PhoneNumberMatcher`. Detection runs in a worker thread but holds the GIL, so one request well
  under `max_request_bytes` (10 MiB) slows every other one for minutes. Needs a bound that does
  not skip a phone number, such as a cap on the length of a run handed to the matcher.
- **Recursive walks.** 500 nested Anthropic `tool_result` blocks raise `RecursionError` in
  `prepare_request` (`500 internal_error` instead of `400`); `restore_all_strings`, used on
  error bodies and tool-call inputs of answers, is recursive too. The other walks are
  iterative.
- **`NaN` and `Infinity`** are accepted in a request and forwarded, which is not JSON
  (RFC 8259).
- **Upstream limits.** `timeout_seconds` (600) applies to connecting as well as reading, so a
  dead host holds a request for ten minutes; there is no limit on the size of an answer or of
  one line of a stream (`SSEParser`).
- **Speed** (no behaviour change): the slice 39 loop makes 100 messages with an escape take
  47 ms against 17.5 ms without (part of it is the second reading itself; profile first);
  `DictionaryDetector` takes 36 ms per 10 KB with 5,000 varied terms (a regex trie would make
  it linear in the text); parsing, `prepare_request`, `apply`, encoding and restoring run on
  the event loop.
- **A long key over many values** (found while specifying slice 46). The rules read the key
  of every value again, so the cost is the length of the key times the number of values under
  it: one key of 100 KB over 200 values took 0.2 to 2.3 s of `detect_keyed` on v0.21.0, and
  1.2 to 8.9 s after slice 46, which also decodes it (full-width letters are the slowest).
  At the extreme, a key of a million full-width letters over the about 1.7 million
  one-character items that fit in `max_request_bytes` would hold one worker thread for days
  (more than a day before slice 46); detection fails closed, and has no time limit. Reading
  each distinct key once per request needs a change of the `KeyedDetector` contract.
- **A chain of values glued through escapes costs a pass each** (found by the security review of
  slice 49, older than it): `&amp; Zq7v!Zq7v!…`, with the password `Zq7v!`, is searched once per value,
  the whole text each time, since slice 39 searches again until a pass finds nothing. So does the last
  search of slice 48 in a batch with a backslash before punctuation, where a chain joined by `_`
  (`Zq7v!_Zq7v!…`) costs the same since slice 49. Slice 49 bounds the passes of the first search only,
  in texts without escapes.
- **Propagation costs the number of entities times the length of the texts** (measured again while
  implementing slice 48). A text with 2,000 distinct addresses (45 KB) takes 0.9 s written plainly,
  2.9 s with `%40` and 4.2 s with a backslash in each, where the batch is read twice (0.8, 2.9 and
  0.8 s on v0.21.0, which left the last ones in the text). One
  alternation of all patterns, as the audit uses, would find the texts to search in one pass.
- Read but not reproduced: the non-streamed `unresolved_placeholders` count includes the text
  of `thinking` blocks, the streamed one does not; `aliasgate.eval` compares round trips on the
  text as written, not decoded; the OpenAI stream error path drops `raw_fields`, and
  `isinstance(index, int)` accepts `True`.

## 12. Adapters

A LiteLLM guardrail and a LangChain or LlamaIndex wrapper built on the core library, for teams
that already run those.

## 13. Public evaluation datasets

Review licences and content of public PII datasets and add loaders for the acceptable ones, to
publish numbers comparable with other tools.

## 14. Byte-stable history for signed reasoning

Anthropic models reject a replayed `thinking` block when anything before it changed (preserved
thinking). Slice 08 found three ways the gateway can change an earlier turn on resend:
propagation revealing an entity an earlier text contained undetected, a placeholder variant
written by the model (`[person_1]`) coming back as `[PERSON_1]`, and an unresolved placeholder
becoming `[LITERAL_n]`. Options: restore variants and unresolved placeholders so that they
re-pseudonymise to the same text, and an option to stop propagation into earlier turns.
Measure first with a replay of real conversations.

## 15. Telling the model about placeholders

Models sometimes refuse a task because they see placeholders and take them for an unfilled
template (seen in the slice 08 manual check). An opt-in system note, added by the dialect, would
say that bracketed placeholders stand for real values the model must use as given. Measure its
effect with the utility evaluation (section 5) before turning it on by default.

## 16. Fold-aware propagation

Found in slice 10. Propagation finds other occurrences with a case-insensitive pattern, while
keys use NFKC and full case folding. Variants that share an entity's key but not its pattern
are not replaced: `STRASSE` for `Straße`, a decomposed `é`, full-width letters. The leak audit
catches them, so such a request is rejected rather than leaked. Replacing them instead needs
matching on normalised, case-folded text and mapping the offsets back to the original. NFKC
composes across characters, so this cannot be done one character at a time.

**JSON escapes cut into [slice 28](slice-28-json-escapes.md)** (2026-12-01). A reproduction
through the gateway found the gap wider than the audit: a value written with JSON escapes inside
a text is not detected either. With a dictionary and the default rules, 44 of 60 requests
forwarded a value whole or in part (dictionary terms with `\uXXXX`, an IBAN, a DNI or a name
right after a `\n` or `\t` written as two characters, emails with escaped letters, nested
documents), and 18 of 72 with the ML layer. Slice 28 reads every text as written and with its
JSON escapes decoded, up to eight levels, replaces a value found in either form in the text as
written, and has the audit search decoded forms too: the prototype forwards none. Still open
after it: fold-aware propagation (above), and other encodings (percent-encoding, HTML entities,
base64, escapes JSON does not define such as `\x41`).

**Percent-encoding, HTML references and Unicode spaces cut into
[slice 29](slice-29-encodings.md)** (2026-12-03). A reproduction through the gateway, seven values
written in twelve ways on both routes, found 252 of 336 requests forwarding a value (244 with the
ML layer): percent-encoded links and form values, HTML pages with named and numeric character
references, and IBAN, phone and card numbers whose groups are separated by a no-break, narrow
no-break or thin space, which the rules did not accept even unencoded. Slice 29 decodes percent
escapes and character references in slice 28's decoded form, reads `+` as a space in a
percent-encoded level, has the rules read every Unicode space as a space, and keeps a detected
URL's encodings in its surface: the prototype forwards 8. Still open after it: fold-aware
propagation (above), base64, quoted-printable, escapes JSON does not define such as `\x41`, and a
value written with `+` in a text without percent escapes (`?iban=ES91+2100+…`, the 8).

**Hyphens and dashes cut into [slice 30](slice-30-dashes.md)** (2026-12-04). A reproduction
through the gateway, ten values written in fifteen ways on both routes, found 488 of 600 requests
forwarding a value (326 with the ML layer): SSN, card, IBAN, DNI, NIE and CIF numbers whose groups
are joined by a Unicode hyphen (U+2010, U+2011, U+FF0D) or a dash (U+2012, U+2013, U+2212), also
written as a character reference or a JSON escape; dictionary terms written with another hyphen or
dash than the term (`Ana‑María López`); an email with a Unicode hyphen inside; and, with `-`
itself, an IBAN with hyphens between its groups and a card or an SSN right after a word and a
hyphen (`SSN-078-05-1120`). Slice 30 has every rule read the Unicode hyphens as `-` and the rules
for numbers the dashes too, lets an IBAN have a hyphen before every group, stops a card or an SSN
at a hyphen only next to a digit, has terms, propagation and the audit match any hyphen or dash,
and makes keys read them as `-`: the prototype forwards 60 (42 with the ML layer). Still open
after it:

- **Invisible characters inside a value**: the soft hyphen U+00AD (36 of the 60), the zero-width
  space U+200B, the zero-width joiners U+200C and U+200D, the word joiner U+2060 and U+FEFF. They
  must be removed rather than replaced, so they need a form with offsets mapped back, like the
  decoded form of slice 28.
- **An email with a dash inside it** (`ana–maría.lopez@example.org`, the other 24): the email rule
  reads only the hyphens, so the part before the dash is sent. Reading the dashes makes an em dash
  glued to an address in prose part of it.
- **Digits of other scripts** (full-width `０７８－０５－１１２０`), which the checksums reject.

**Invisible characters cut into [slice 31](slice-31-invisible-characters.md)** (2026-12-04). A
reproduction through the gateway, eight values with an invisible character inside written in 23
ways on both routes, found 668 of 736 requests forwarding a value (450 of 828 with the ML layer):
fifteen invisible characters inserted once inside a word or a digit group (the soft hyphen, the
zero-width space, non-joiner and joiner, the word joiner, the byte order mark, the direction
marks and isolates, the Mongolian vowel separator, the combining grapheme joiner, an invisible
operator, a variation selector, the Hangul filler), a soft hyphen or a zero-width space in place
of each space or hyphen or between every character, and the same written as `&shy;`,
`&#8203;`, `\u200b` and `%E2%80%8B`. Slice 31 removes every default ignorable code point of
Unicode in the decoded form of slice 28, keeps them in surfaces so that a value restores as
written, and has keys and term patterns ignore them: the prototype forwards 16 (8 with the ML
layer). Still open after it:

- **An invisible character in place of a space** between the words of a dictionary term
  (`Ana\u00adMaría\u00adLópez`, the 16): it reads as the words written together, which the
  dictionary does not match written plainly either.
- **Tag characters read as ASCII**: U+E0020 to U+E007E mirror ASCII and some models read them
  as such; slice 31 removes them, so a value written in them alone is sent.
- **An email with a dash inside it** and **digits of other scripts**, above.

**Other forms of digits and letters cut into [slice 33](slice-33-other-forms.md)** (2026-12-06). A
reproduction through the gateway, eight values written in 17 ways on both routes, found 288 of
372 requests forwarding a value (290 of 388 with the ML layer): a card, an IBAN, a DNI or an SSN
written with full-width digits, with Arabic-Indic, Persian, Devanagari, Bengali or Thai digits,
or with mathematical bold or monospace digits, also one such digit alone, and also as character
references, JSON escapes or percent escapes; an email with a full-width `＠`; a dictionary term
written in full-width or mathematical letters, with a ligature (`Oﬁcina`) or with full-width
dots. Only the phone number was found, since `phonenumbers` reads every decimal digit. Slice 33
reads the 670 digits of other scripts, the full-width forms, the mathematical letters and digits,
the letterlike letters and the Latin ligatures as ASCII in the decoded form, keeps them in
surfaces so that a value restores as written, and has keys and term patterns read them as ASCII:
the prototype forwards none. Still open after it:

- **Letters of other scripts that look Latin** (`аna.lopez@example.org` with a Cyrillic `а`),
  which are other letters.
- **Superscript and circled digits**, Roman numerals and the other compatibility characters
  slice 33 leaves (`²`, `①`, `Ⅳ`, `º`).
- **An email with a dash inside it**, **tag characters read as ASCII** and **an invisible
  character in place of a space**, above.

**Values written with `+` for spaces cut into [slice 34](slice-34-plus-in-queries.md)**
(2026-12-06). A reproduction through the gateway, eight values written with `+` for their spaces
in 10 places on both routes, found every one of 320 requests forwarding the value (252 of 360
with the ML layer): an IBAN, a card, a phone number, a DNI, an SSN or a dictionary term in a URL
query, a relative URL, a request line, a form body, a hash route or a link, as forms and logs
write them, and in prose. Slice 29 reads such a `+` as a space only in a level that holds a
percent escape. Slice 34 also reads it inside a URL query or a form body: the prototype forwards
the 32 written in prose (24 with the ML layer). Still open after it:

- **A value written with `+` in prose**, code or the `key=value` pairs of a log line, where a `+`
  is usually a `+`.

**Values written with `+` in prose or a log line cut into [slice 36](slice-36-plus-in-prose.md)**
(2026-12-07). The leak probe's `plus-in-prose` candidate, six values written with `+` for their
spaces in prose or a log line (an IBAN, a card, an international phone number, an SSN next to
its keyword, a DNI and a dictionary person) in eight places on both routes, forwarded the value
in all 48 requests (40 with the ML layer, which finds the person). Slice 36 has the rules for
numbers also read a `+` between two letters or digits as a space, phone numbers only between two
digits and in a number that starts with a plus sign, and the term patterns accept a `+` between
words: the prototype forwards none. Still open after it:

- **A phone number written with `+` that does not start with a plus sign**: a national one
  (`tel=612+345+678`), since reading it would take one sum of three three-digit numbers in three
  for a phone number, and one after an exit code (`tel=0034+612+345+678`,
  `011+1+415+555+2671`).
- **A US SSN written with `+` in a text that names no keyword**, under a key that names none
  (`Datos: 078+05+1120`), as written with spaces.
- **A value detected only with `+` and written plainly in a field the gateway does not read**
  (`card=4111+1111+1111+1111` in a message, `4111 1111 1111 1111` in an unknown field): its
  surface and key keep the `+`, so the leak audit does not search for the plain form; `main`
  sent both. Found by the security review after the rebase and left by the maintainer for a later
  slice (2026-12-08). A fix: the term pattern of a detected value also splits a token at a `+`
  between two letters or digits, which the dictionary's own terms must not do.
- **A percent escape that a replacement next to it leaves at a word boundary.** Found by
  Hypothesis in `test_no_detected_surface_remains_in_the_output_or_its_fully_decoded_form` while
  implementing slice 38 (2026-12-09), the same on `main`: `bob%41lice%40Alice%40Bob`, with
  `Alice` and `Bob` detected, gives `[PERSON_2]%41lice%40[PERSON_1]%40[PERSON_2]`. Decoded,
  `bobAlice` holds no whole `Alice`, so `%41lice` is no occurrence; propagation replaces `bob`, and
  the output's decoded form then reads `[PERSON_2]Alice`. The property fails whenever Hypothesis
  draws such a text (its database keeps the example locally).

**Cut into [slice 39](slice-39-glued-to-propagated.md)** (2026-12-10). The blanked decoded form
that propagation searches held the detected values only, never the occurrences propagation adds:
a value glued, once decoded, to a propagated occurrence was readable after it was replaced. The
leak probe's `glued-to-a-propagated-value` candidate forwarded nothing on `main` but had the leak
audit reject 32 of 32 requests. Slice 39 searches again with every occurrence blanked until a
pass finds nothing new: the prototype forwards and rejects none. Still open after it: a value glued
on both sides once decoded (`bob%41lice%42ob`), which has no boundary in either form, as
`xAlice` has none.

## 17. ML false positives on fields forwarded unchanged

**Problem** (found while implementing slice 22). With the ML layer on, a tool described as
`Creates a user.` is rejected with 500 `leak_audit_failed` on both routes. The model takes
`user` for a person, the description becomes `Creates a [PERSON_1].`, and the leak audit finds
`user` in `"role": "user"`, which is never a slot. Nothing leaks, but the request cannot be
sent. Any false positive whose key equals a string the gateway forwards unchanged does the
same: a message role, `model`, a tool name, a schema property name or a `required` entry.
[Usage §6.2](../usage.md#62-the-ml-detector) says that an extra detection only costs utility;
here it costs the request.

**Measured** (2026-11-26, synthetic texts, the default model at its pinned revision, threshold
0.4, through the gateway with a mocked upstream; the scripts lived outside the repository):

- 80 short texts, 40 in English and 40 in Spanish, using user/usuario, assistant/asistente,
  system/sistema, tool/herramienta, function/función, model/modelo and developer. Each was sent
  as a tool description, or as the system prompt and as the last user message, in a request
  with system, user, assistant (with a tool call) and tool turns, on both routes: 240 requests.
  The same request with neutral texts is forwarded. 68 were rejected: 54 of 120 in English, 14
  of 120 in Spanish. The audit found the value in `messages[].role` in 62 (`user` in 36,
  `assistant` in 26), in `model` in 4 (`Claude` in `claude-sonnet-5-5` and `GPT` in
  `gpt-4.1-mini`, both taken for persons) and in the tool name in 2 (`create_user`, named in a
  Spanish description and taken for a person). The model took `usuario` and `asistente` for
  persons in most Spanish texts, which is harmless because roles are English; the Spanish
  rejections came from English words in Spanish text (`un user`, `el assistant`), `GPT` and
  `create_user`. It never took `system`, `tool` or `function` alone, and took `developer`
  twice, with no developer message in the request. The scores of the `user` and `assistant`
  spans were 0.48 to 0.92, so no threshold that keeps recall separates them.
- 20 common parameter names (`customer`, `owner`, `plan`, `team`, ...), each with a short
  English or Spanish description (`Customer name.`, `Nombre del cliente.`), as the one
  parameter of a tool whose call is in the history, on both routes: 80 requests. 22 were
  rejected, all English: 11 of 20 names on both routes (`customer`, `owner`, `plan`, `team`,
  `manager`, `contact`, `project`, `vendor`, `recipient`, `department`, `client`). The model
  takes `Customer name` for a person, name linking makes the argument key `customer` (a label
  slot) a variant of it, and the audit finds `customer` in the schema's property name and in
  `required`. When no slot held the name on its own (the call in the history used another
  argument name), 2 of 20 were rejected (`manager` and `recipient`, which the model took
  alone). None of these words is on the common or generic
  word lists of name linking.

**Options.**

- **A. The audit skips protocol words.** A string that is exactly a role, a content or schema
  type, or a key of the request shapes, compared case-sensitively, is not searched; or, per
  path, the closed values of `role` and `type`, which each dialect would have to declare,
  because the audit is a core module. Simulated: 68 rejections become 6. The false positive
  still reaches the provider (`Creates a [PERSON_1].`), and propagation still replaces the word
  in every text of the request (`Ask the [PERSON_1] politely.`). It changes the last check
  before forwarding, and the word list must cover every key of both APIs (Anthropic's top-level
  `system` included).
- **B. Contextual detectors never report a protocol word.** The engine drops a span of a
  contextual detector whose key is `system`, `developer`, `user`, `assistant`, `tool` or
  `function`, as it drops allow-listed spans, before overlap resolution and name linking.
  Simulated: 68 rejections become the same 6, and the text is forwarded as written. A value
  whose whole key is `user` is never a name; longer spans (`current user`, `User Group Ltd`)
  are kept, and dictionary and rule spans are not affected. The same words in
  `detection.allow_list` work today (simulated: the same 6 left), but the allow list applies to
  every detector, and an operator's own list replaces a default one as a whole.
- **C. B, plus the strings each request forwards unchanged.** The dialect would list the
  model, tool names, property names and `required` entries, and the engine would drop
  contextual spans and name forms whose key equals one of them. That clears the remaining 6 and
  the 22 parameter-name rejections, but turns a rejection into a leak: a name that only the ML
  layer finds and that is also a property name or a tool name (the shape of slice 21's
  property `Juan Pérez` listed in `required`) would be forwarded in the text as well.
  Rejected: it does not fail closed.

**Recommendation.** B: a fixed list in a core module, applied to contextual detectors only,
with the audit and the ML threshold unchanged, and usage §6.2 corrected to say that a false
positive equal to a field forwarded unchanged rejects the request, with the allow list as the
workaround. Still open after B, each a rejection and never a leak: the model's name in the text
(`You are Claude` with a `claude-*` model; dropping `Claude` is unsafe because it is also a
person's name), tool names mentioned in the text, and English parameter names that the model or
name linking takes for entities. For parameter names, measure adding role nouns (`customer`,
`owner`, `manager`, `contact`, `recipient`, `client`, `vendor`, `team`, `project`) to the common
and generic word lists of name linking before considering renaming property names, which
slice 21 left out of scope.

**Role words cut into [slice 23](slice-23-role-words.md)** (2026-11-27). A second reproduction
through the gateway found the same rejections without the ML layer: a detected name holding a
role word (`User Group Ltd`, `System Integrators Inc.`, `Ana Tool`) makes the word a variant,
propagation replaces it in lower case (`tell the user`), and the audit finds it in a role. So
slice 23 does option B and also puts the six role words on the common word list of name
linking: 92 of 320 rejections with the ML layer become 4, and every request naming such an
organisation or person is forwarded. Still open after it, each a rejection and never a leak:

- **The model's name in the text.** `You are Claude, …` with `claude-sonnet-5-5` and
  `You are built on GPT …` with `gpt-4.1-mini` are rejected on both routes (the 4 left).
  Allow-listing `Claude` or `GPT` clears them; `Claude` then stays unreplaced on its own in any
  text, though `Claude Martin` is still detected.
- **Parameter names.** Measured again with a `<Name> name.` description and the call in the
  history: 19 of 20 English names rejected on both routes (`customer`, `owner`, `status`,
  `country`, `product`, ...; not `language`), none in Spanish. The model takes `Customer name`
  for a person or `Status name` for an organisation, name linking makes the argument key a
  variant, and the property name and `required` entry keep the word. The nine role nouns above
  on the common word list cleared exactly those nine; the other ten (`account`, `category`,
  `channel`, `country`, `department`, `plan`, `priority`, `product`, `region`, `status`) were
  still rejected, so a word list does not generalise. Allow-listing the name clears it
  (measured with `customer` and `status`).
- **Tool names** mentioned in the text (`create_user`, in the first measurement).

**Cut into [slice 24](slice-24-identifiers.md)** (2026-11-28). A third reproduction, 630
requests with the ML layer on both routes, rejected 79: 52 by parameter names, 20 by tool names
in the text, 7 by the model's name. Slice 24 makes the words a request uses as identifiers
(tool and function names, schema property names and `required` entries) never lower-case forms
in that request, drops a contextual span equal to a tool name holding an underscore, and has
the audit compare `model` as a whole value: 79 become 14. Still open after it, each a rejection
and never a leak, with the allow list as the workaround:

- **A property name that the model takes on its own** (`The manager to look up.` with a
  property `manager`): a span, not a form, so identifiers do not change it (8 of the 14).
- **A tool name without an underscore** (`CreateUser`, `searchOrders`; 6 of the 14).
- **A dictionary term that is a role word**, replaced like any other term (slice 23).

## 18. JSON numbers

**Problem** (found while specifying slice 25). JSON numbers are not slots (slice 05): a number
in tool-call arguments, a `tool_use` input, tool input examples or metadata is forwarded as it
is, and the leak audit searches strings and keys only. Measured 2026-11-29 through the gateway
with a mocked upstream: `{"card": 4111111111111111, "phone": 34612345678, "ssn": 219099999}` as
the arguments of a call in the history, or as a `tool_use` input, reaches the provider unchanged
on both routes, while a string IBAN next to them is replaced. Through the gateway the model only
sees placeholders, so it writes them as strings; such numbers come from history that the
client builds itself or from examples and metadata it writes.

**Direction.** Run the rules on the decimal text of each integer, and on a hit either replace
the number with a placeholder string (which changes the value's JSON type, so restoring must
turn it back into a number where the provider's answer uses it) or reject the request with a
reason, which fails closed but rejects identifiers that pass a checksum by chance (a random
16-digit number passes Luhn one time in ten). Extend the audit to numbers either way.

**Cut into [slice 26](slice-26-json-numbers.md)** (2026-11-30). A reproduction through the
gateway, 15 synthetic requests on both routes, found 13 leaking a card or a phone number written
as a JSON number: in tool-call arguments and `tool_use` inputs of the history (flat, nested and
as integral floats such as `612345678.0`), in Anthropic `input_examples`, in the `enum`,
`const`, `default` and `examples` values of tool and output schemas, and in a `seed` equal to a
phone number of the text. Slice 26 reads integers and integral floats in those objects and
schema values as label slots, sends a number holding a detected value as the placeholder string,
and makes the leak audit search every number of the body: 13 become 0. Still open after it:

- Restoring the type: a tool call of the answer gives a number's value back as a string
  (`"612345678"`), also where the request held the number. Doing better needs the mapping to
  record which entities came from numbers, or the tool's schema, and the stream restorers to
  drop the quotes around a placeholder split across chunks.
- Over-replacement, measured on random integers: about four in ten 9- or 10-digit ones are
  valid Spanish or US phone numbers without grouping, and one in ten 13- to 19-digit ones
  (millisecond timestamps, long ids) pass the Luhn check, as the same digits in a string do.
  An issuer-prefix check for cards would be a rule change (§9). Phone numbers have no such
  check: a phone number written as a number has no grouping to require, so leaving those out
  would forward it.
- Floats with a fraction are never read; the audit still searches them.

## 19. A fast local "System One" check for sensitive data (parked)

**Idea** (proposed 2026-12-01). TypeSafe calls
[System One models](https://docs.typesafe.ai/concepts/system-one) a class of models that make
fast, typed decisions for software instead of writing text: a yes/no answer with a probability,
a choice among options or a score, each with a confidence, so that the caller acts on confident
answers and sends uncertain ones to a person or to a slower reasoning model. The idea is an open
model of that kind, run on the gateway's host, that answers quickly whether a text holds
sensitive data.

**TypeSafe's own model, Jev, does not fit.** The pages of its documentation read on 2026-12-01
(the concept, the models page, the guide to building with it and the site index) describe a
hosted API only (`POST /v1/systemone`, about 100 ms for most calls) and state no open weights,
no local deployment, no categories of personal data, no languages and no accuracy figures.
Sending the original texts to it hands them to another third party, which is what the gateway
exists to prevent; sending the pseudonymised texts exposes exactly the residual leaks the check
is meant to catch. Only an open model that runs on the gateway's host can play this role.

**Open models of that kind** (their pages, read 2026-12-01). They answer the same typed
questions, some behind the same `POST /v1/systemone` protocol, but none is trained or evaluated
for detecting personal data:

- [Laya](https://github.com/NandhaKishorM/laya), Apache-2.0, with an English and a multilingual
  checkpoint: about 453 ms per call for the English one on a 28-thread CPU. Without
  fine-tuning its base checkpoints are near chance on typed decisions (0.362 against 0.318 for
  random answers); fine-tuned, 0.766.
- [Kev](https://github.com/jaredpalmer/kev), Apache-2.0: Kev-0.8B targets a 4 GB GPU or an
  Apple Silicon Mac. It can be served on CPU, at no stated speed, and states no languages.
- [LiquidAI d1-3B](https://huggingface.co/LiquidAI/d1-3B): 30 ms per question on an Apple M5
  Pro GPU, not its CPU. Its licence allows free commercial use only to companies with less than
  $10 million of yearly revenue, and it lists none of its 16 languages.
- A comparison of 11 decision models
  ([Respan](https://www.respan.ai/articles/jev-alternatives)) gives Jev 1.13 0.932, Kev-4B
  0.833 and Laya 0.542 on a generic decision benchmark whose description mentions neither
  personal data nor Spanish.

**What is fast already.** The rules play that role for identifiers with a format (emails,
IBANs, cards, phone numbers, national ids): they are deterministic, run in microseconds and are
always on. The question is about free-form entities (persons, organisations, addresses), which
is where small models are weakest. The ML layer that finds those takes about 140 ms for 200
words on an Apple M5 Pro CPU and 1.5 GB of memory, and its cache per text makes resent history
free ([usage §6.2](../usage.md#62-the-ml-detector)). It also gives a yes/no answer with a
probability already: the highest score among its spans. GLiNER2 (`fastino/gliner2-large-v1`,
Apache-2.0, built for CPU, tagged English, French and Spanish) does entity recognition and text
classification in one model, so a yes/no question and the spans could come from one pass; that
is §7.

**Three ways to use it**, judged against the hard rules:

1. *Skip the ML layer when the check says a text is clean.* This saves time on clean texts, but
   every false negative of the check becomes a leak that the ML layer would have stopped: it
   weakens fail-closed for a saving the cache already gives on resent history. Acceptable only if
   the evaluation harness shows the check misses no span that the ML layer finds, per entity
   type and per language, Spanish included.
2. *Check the outbound texts after pseudonymisation (a second opinion).* Ask the check, for each
   text about to be sent, whether it still holds sensitive data, and route on its answer as
   System One models are meant to be used: forward a confident "no", reject a confident "yes"
   with a reason, and send an uncertain text to a slower detector (a "System 2": the ML layer at
   a lower threshold, or a local LLM, §7) that replaces what it finds. This can only reject or
   replace more, never forward more, so it fails closed. It costs latency on every request, and
   its false positives cost requests: §17 shows how quickly they add up (68 of 240 requests
   rejected over role words). The check must take placeholders such as `[PERSON_1]` for clean
   text. It only helps if it catches what the ML layer misses; a model that errs where GLiNER
   errs adds latency and false alarms and nothing else. Calibration holds over many answers,
   not for one, so the thresholds that separate confident from uncertain come from recall
   measured on the corpora, not from the probabilities alone.
3. *Replace or add a span detector.* A yes/no answer gives no spans, and the gateway cannot
   pseudonymise without them. That needs a token classifier, which is §7: OpenAI Privacy Filter
   has about 50M active parameters, see
   [state of the art §4.3](../state-of-the-art.md#43-ml-models-for-free-form-entities).

**Decision (2026-12-01): parked**, and recorded so that the research is not repeated. With the
open models above, use 2 would:

- cost more time than the layer it backs up, or need hardware the gateway does not assume: the
  only CPU figure, 453 ms per call for Laya, is above the ML layer's 140 ms for 200 words, and
  the fast models run on a GPU;
- need training before it is useful: zero-shot, Laya is near chance, and teaching any of them
  personal data needs labelled texts (synthetic only, hard rule 1) and a training pipeline
  outside this repository;
- rest on no evidence for its one job: none is evaluated on personal data or on Spanish.

Reopen it when an open model (Apache-2.0, MIT or similar, with no revenue limit) runs on CPU in
less time than the ML layer, covers Spanish, and, measured on the synthetic corpora and on the
§17 texts after pseudonymisation, catches residual entities that the ML layer misses with fewer
false alarms than §17 found. That measurement needs no slice: Laya and Kev serve the
`POST /v1/systemone` protocol on the local host, so a script outside the repository can send
them the outbound texts. A slice would then add use 2, opt-in, for high-sensitivity
deployments. A check answers per text instead of returning spans, so it is not a `Detector`:
that slice defines a new protocol and updates the architecture.
