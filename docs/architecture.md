# Architecture

This document is the technical contract for the implementation. The slice files in
[plan/](plan/README.md) refer to sections here by number. When a slice file and this document
disagree, this document wins and the slice file must be fixed.

The reasons behind the decisions are in [state-of-the-art.md](state-of-the-art.md).

## 1. Overview

```text
                 ┌──────────────────────────── aliasgate ────────────────────────────┐
 client          │                                                                    │      provider
 ──────  HTTP ──▶│ proxy ─▶ dialect.extract ─▶ engine.pseudonymize ─▶ audit ─▶ httpx ─┼────▶ ────────
                 │                                   │ mapping (memory only)          │
 ◀───── HTTP ────│ proxy ◀─ dialect.restore  ◀───────┘◀───────────────────────────────┼◀────
                 └────────────────────────────────────────────────────────────────────┘
```

Three layers, with dependencies pointing only downwards:

| Layer | Package | Knows about | Must not know about |
|---|---|---|---|
| Core | `aliasgate.types`, `placeholders`, `dashes`, `invisible`, `forms`, `mapping`, `names`, `orgs`, `common_words`, `terms`, `escapes`, `resolve`, `engine`, `stream`, `audit`, `detectors.*` | Strings and spans (`audit` walks any JSON value, without knowing its shape) | Provider JSON shapes, HTTP |
| Dialects | `aliasgate.dialects.*` | The JSON shape of one provider API | HTTP, sockets |
| Proxy | `aliasgate.proxy.*`, `config`, `cli`, `metrics`, `factory` | HTTP, configuration, wiring | Detection internals |
| Evaluation | `aliasgate.eval.*` | The core, plus configuration and wiring (`config`, `factory`) to build the engine as the gateway does | HTTP, dialects |

The core has no third-party dependency except `phonenumbers` (and the optional ML extra). This
keeps it usable as a library and as a plugin for other gateways.

## 2. Vocabulary

| Term | Meaning |
|---|---|
| **Entity type** | Upper-case label matching `[A-Z][A-Z_]*` (letters and underscores, no digits). Built-in: `PERSON`, `ORG`, `ADDRESS`, `EMAIL`, `PHONE`, `IBAN`, `CREDIT_CARD`, `NATIONAL_ID`, `TAX_ID`, `IP_ADDRESS`, `URL`, `SECRET`, `LITERAL`. Users may add their own. |
| **Span** | A detected range in one text: `start`, `end` (Python slice offsets), `entity_type`, `score` (0–1), `source` (detector name), `priority` (integer), and an optional `link`. |
| **Surface** | The exact substring a span covers. |
| **Key** | The normalised surface used to decide that two surfaces are the same entity (section 4.2). |
| **Link** | An opaque id a detector puts on spans whose different surfaces name one entity, such as a dictionary term and its aliases (`dictionary:7`). It never contains text. |
| **Family** | The entities that share a type and a number: an entity and its variants. A link group is one family. |
| **Variant** | An entity of a family after the first, marked by a letter from `B` to `Z` in its placeholder (`[ORG_1_B]`). |
| **Name token** | A word of a `PERSON` surface that can name the person on its own: not a title, a particle or an initial (§4.3). `Don` is a name token only before exactly one other name token. |
| **Name part** | A part of a hyphenated name token that is itself long enough and not a title or a particle (`anne` and `marie` of `anne-marie`). |
| **Person** | A `PERSON` entity whose surface has at least two name tokens, or one name token together with a title or an initial, or one name token with at least two name parts. |
| **Common word** | A key in `common_words.COMMON_WORDS`: a word whose lower-case use is common in English or Spanish text. |
| **Role word** | A key in `common_words.ROLE_WORDS`: a message role of the supported APIs (`system`, `developer`, `user`, `assistant`, `tool`, `function`). Every role word is also a common word. |
| **Identifier** | A name a request forwards unchanged, as its dialect reports it (§6): a tool or function name, or a property name or `required` entry of a tool or output schema (slice 24). |
| **Organisation** | An `ORG` entity, whichever detector or dictionary found it. |
| **Legal form** | A word of an `ORG` surface whose key, with every `.` removed, is in `orgs.LEGAL_FORMS` (`ltd`, `sl`, `inc`). |
| **Generic word** | A key in `orgs.GENERIC_WORDS`: a word that says what an organisation does or is (`logistics`, `grupo`). |
| **Distinctive word** | A word of an `ORG` surface that is not a legal form, a connector, a generic word or a common word, and is at least `min_propagation_length` long. |
| **Bare name** | An organisation's surface from its first to its last content word, as written: its name without the legal form. |
| **Placeholder** | The replacement text, `[TYPE_N]` or `[TYPE_N_V]`, with `N` starting at 1 per type and `V` the variant letter. |
| **Mapping** | The per-request table placeholder ↔ canonical surface. |
| **Slot** | One string inside a JSON payload that the gateway processes, with a way to read and write it. |

## 3. Detection

### 3.1 Detector interface

```python
class Detector(Protocol):
    name: str
    def detect(self, text: str) -> list[Span]: ...
```

A detector may also implement an optional protocol, to read the key a text is stored under
(§4.1, §6):

```python
@runtime_checkable
class KeyedDetector(Detector, Protocol):
    def detect_keyed(self, text: str, key: str) -> list[Span]: ...
```

`detect_keyed` returns the spans of `detect` and those the key makes certain. Only the rules
implement it (§3.2); the dictionary, literal and ML detectors and the detection cache do not.

Another optional protocol gives the values that `detect` leaves out because they overlap one it
gives (slice 50). Only the dictionary implements it:

```python
@runtime_checkable
class CrossingDetector(Detector, Protocol):
    def detect_crossing(self, text: str) -> list[Span]: ...
```

`detect` finds the longest term at each position and goes on after it. `detect_crossing` returns the
terms that start inside one of those and end after it (`María López` in `Ana María López`, after
`Ana María`), at each position the longest. A term inside another is in neither.

Detectors are synchronous, pure and stateless with respect to the text (the same input gives the
same output). They may be slow (the ML one is), so the proxy runs detection in a worker thread.
A detector that fails raises; it never returns a partial result silently.

```python
@dataclass(frozen=True, slots=True)
class Span:
    start: int
    end: int
    entity_type: str
    score: float
    source: str
    priority: int
    link: str | None = None
```

`link` groups the spans of different surfaces that name one entity (section 4.2). It is chosen
by the detector: the detector's name, a colon and a decimal number, as in `dictionary:7`. It must
match `[a-z][a-z0-9_]*:[0-9]{1,9}`, or construction raises `ValueError` without repeating the
value, so a link cannot carry text. Only the dictionary sets links, and only for entries with
aliases. Rule, ML and literal spans have none. The detection cache stores spans with their link.

### 3.2 Layers and priorities

| Priority | Layer | Module | Source of truth |
|---|---|---|---|
| 100 | Placeholder literals | `detectors/literal.py` | Text that already looks like a placeholder (section 4.4) |
| 80 | Company dictionary | `detectors/dictionary.py` | User-provided terms and their aliases |
| 60 | Rules | `detectors/rules.py` | Regex plus checksum or library validation |
| 40 | ML | `detectors/gliner.py` | Local NER model, optional extra |
| 20 | Propagation | inside `engine.py` | Values already detected elsewhere in the same request, and the name tokens of detected persons (§4.3) |

The rules read every Unicode space separator (category `Zs`: the no-break space U+00A0, the
narrow no-break space U+202F, the thin space U+2009 and 13 others) as a space, one character for
one, so that an IBAN, a card or a phone number whose groups such a space separates is found with
the offsets of the text, and restores as written (slice 29).

Every rule reads the Unicode hyphens (`dashes.HYPHENS`: the hyphen U+2010, the non-breaking
hyphen U+2011, the full-width hyphen-minus U+FF0D and 11 others) as `-`, and the rules for
numbers (IBAN, card, DNI, NIE, CIF, the SSN with and without hyphens, and phone numbers) read the
dashes (`dashes.DASHES`: the figure dash U+2012, the en dash U+2013, the em dash U+2014, the minus
sign U+2212 and 8 others) as `-` too, one character for one. Between digit groups a dash is a
separator; next to an address or a key in prose it is punctuation, so the email and secret rules
leave it outside the value (`our team—support@example.com—for`). An IBAN may also have a hyphen
before every group, but not an optional one before some: that would read the first groups of a
UUID as an IBAN whenever they pass the checksum. A hyphen next to a card or an SSN makes it part
of a longer number only when a digit stands on its other side, so `SSN-078-05-1120` and
`Visa-4111111111111111` are found and `1-078-05-1120` is not (slice 30). The rules for numbers
but phone numbers also read a text that holds a dash with each dash as a space, and report a
value found in either reading once: a dash between two numbers separates them, so
`612 345 678–4111 1111 1111 1111` gives the card, while a hyphen keeps the rule above (slice 32).

A `_` ends an email address, since no domain holds one, so an address is found between the `_` of
Markdown's emphasis and before the rest of a file's name (`ana.vidal@example.org_2024.mbox`), and
another address may start right after it (`a@example.org_b@example.org` is two). A `_` that opens an
emphasis before an address (`_without_marks`, below) is no part of it; one that opens none is, since
`_ana@example.org` is a valid address. An IPv6 address has the boundaries of a word (§4.3 step 3,
`terms.WORD_START` and `terms.WORD_END`) (slice 49).

An IBAN of one of the 89 countries of the SWIFT IBAN Registry (`checksums.IBAN_LENGTHS`) is valid
only at that country's length, and an IBAN of any other two letters at 15 to 34 characters, the
range of all IBANs, which keeps the IBAN-like numbers some countries use outside the registry. The
letters and digits glued after the last group belong to the candidate, which is cut at its
country's length when the registry gives one: `ES91 2100 0418 4502 0005 1332hola` gives the IBAN,
and a word written after an IBAN that passes the mod-97 check with it (one word in 97 does,
`… 1332 gracias`) is no longer taken with it (slice 38).

The rules for numbers also read a text that holds a `+` between two ASCII letters or digits with
each such `+` as a space, one character for one, and report a value found in either reading
once, so a value copied out of a form or a URL is found in prose and in log lines too
(`Wire it to ES91+2100+0418+4502+0005+1332`, `card=4111+1111+1111+1111`, `dni=12345678+Z`,
slice 36). They read it with the dashes read either way, so a dash still separates two numbers
(`612 345 678–4111+1111+1111+1111`). Phone numbers read only a `+` between two digits, and keep
a number found so only when it starts with a plus sign (`tel=+34+612+345+678`): sums such as
`612+345+678` would often read as national phone numbers. A US SSN written so is the form
without hyphens (`SSN 078+05+1120`), found only as the paragraph below says. The decoded form
(§4.6) keeps such a `+`, so the surface keeps it.

Nine digits without hyphens (`078051120`, `078 05 1120`) are a US SSN only in a text that names
an SSN keyword (`SSN`, `SSNs`, `SS#`, `social security`), anywhere in that text (slice 25), or,
through `detect_keyed`, in a value whose key names an SSN (slice 35): the key holds such a
keyword, or its words, split at punctuation and where the case changes, hold `ssn`, `ssns`, or
`social` followed by `security` (`ssn`, `customer_ssn`, `customerSSN`, `socialSecurityNumber`,
`Social Security Number`). A key of a taxpayer number (`tin`, `tax_id`) names none. A key
names an SSN, and a secret (below), when it does as written or decoded as §4.6 reads a text,
its escapes decoded, its invisible characters removed and its characters written in another
form read as ASCII (slice 46): `ｓｓｎ`, `s\u00adsn`, `%73sn` and `customer%5Fssn` name an
SSN. Both readings count, since removing an invisible character can join two words:
`ssn\u200bnumber` names one as written, and `ssnnumber` none.

The password of a URL (`scheme://user:password@host`, any scheme, the user possibly empty) is a
`SECRET` from the colon after the user to the last `@` of the run of characters that holds the URL,
which ends at whitespace, a quote or an angle bracket (slice 42). The user runs to the first colon
after `://` and may hold an `@` (`smtp://ana.vidal@example.org:…`, Azure's `app@myserver`), as
Python's `urllib.parse` reads it, when what follows each `@` has only the characters of a host
(letters, digits, `.`, `_`, `%`, `+`, `-`), so that it never runs into the next item of a list
(`amqp://guest@h1.example.org;amqp://…`); and a colon followed by `//` is the scheme of the next URL
of a list, never the user's (slice 44). A `#`, `&`, `/` or `@` written
unescaped stays inside it; a URL with another `@` after its host has everything up to that `@`
replaced, once per run. Every URL of the run, a later one included (`amqp://app:<pw1>@h1;amqp://
app:<pw2>@h2`), also gives the password as a URL parser reads it, which ends before the next URL
of the run: at the last `@` before the first `/`, `?` or `#`, or, when no `@` lies before that, at
the first `@` after it; without a `/`, `?` or `#`, at the first `@` that a host and another
character follow before the next `@` (`<pw>@db.example.com,ana.vidal@example.org`), or else at the
last `@` (slice 44). The engine merges these readings with the longer one (§3.3), and
each stays an entity, so a password is replaced where it is written again; digits followed by `/`,
`?` or `#` after the colon are a port and a path, not a password.
The scan finds a run's end and its last `@` once per run, and its other searches stop at the next
URL of the run, so it is linear. A password and the host
after it have the shape of an email address, and that `@` is no mailbox's: when `SECRET` is enabled,
the rules drop an `EMAIL` span whose `@` ends a URL password that holds none of `@`, `/`, `?` and
`#`, that does not start with digits and a character no address's local part holds, and whose
user holds only what a URL's user holds unescaped (ASCII letters, digits and `._~%!$&'()*+=-`),
so the host stays. Such a start may be a port and what follows it in a list
(`smtp://relay:587,ana.vidal@vidal.example.org`), and such a user may have run from one item of a
list, or of a text without spaces, into the next
(`https://www.example.org;email:ana.vidal@vidal.example.org`): the email is kept and merged as
below (slice 44). An email so kept may cover the whole password (`smb://CORP;ana:<pw>@fs.example.org`)
and win over it; the engine keeps the password as an entity then (§3.3). A password that holds one of them may have run past the URL's host to a
later `@`, which may be an address's (`…@db/app,owner=ana.vidal@example.org`): the email is kept,
and the engine merges it with the password (§3.3, slice 38), so a host with a dot goes with such a
password even when no address follows. With `SECRET` disabled the email is reported as before, and
the password goes with the host. A password is a detected value like any other, so propagation
replaces it wherever it appears, a word or a default one included. The credentials after `Bearer`
(16 characters or more) and after `Basic` (base64 of `user:password`) are found with the word before
them, and only the credentials are the span: a rule may take one group of its pattern as the value.

A value is also a `SECRET` by the name it is written under (slice 43). A name names a secret
(`names_secret`) when its words, split as a key's above and joined, end in `password`, `passwd`,
`passphrase` or `secret`; in `key` after `api`, `access`, `secret`, `private`, `signing`,
`encryption` or `master`; in `token` after `access`, `refresh`, `auth`, `api`, `bearer`,
`session`, `id`, `oauth`, `bot` or `user`; or in `authorization`; or are `pwd` or `token`; and
when it is written in capitals and ends in `_TOKEN`. So `DB_PASSWORD`, `client_secret`,
`x-api-key`, `access_token` and `GITHUB_TOKEN` name one, and `max_tokens`, `unk_token` and
`public_key` do not. In a text, the rules read a field: such a name, then `=` or `:`, then a value
between quotes on one line (a backslash escapes, a doubled quote stands for itself), between the
braces of an ODBC value (followed by `;`, a line break or the end; in code, followed by anything
but a letter, a digit or `_`, when the braces hold no format field such as `{name!r}`, no
whitespace, bracket or parenthesis, and a value that would count unquoted; for each closing
brace only the values of the field that finds it and of the last opening brace before it are
read, which keeps the scan linear), or unquoted up to whitespace or punctuation; a quote or a
brace never closed is read as unquoted after it. In XML (slice 45), an element whose local
name names a secret, whatever its attributes and namespace prefix (`<wsse:Password Type="…">`),
or whose `key` or `name` attribute names one (`<add key="DbPassword" value="…"/>`,
`<property name="password">…</property>`, also with a prefix: `android:name`, but not XAML's
`x:Name`, which names a control; an unprefixed `Name` is read), gives its `value`
attribute, or else its content up to the end tag: text up to the next `<`, or one CDATA section;
the content of a `param` or `typeparam` of several words is a documentation comment's
description and is not read. Under an `Authorization` name such a value gives its credentials,
as below. An unquoted value counts
only when it holds a digit or a symbol: letters,
`_`, `-` and `.` alone, a number, or a name that is called or indexed read as code, data or prose
(`token: str`, `token = self.get_token()`, `'token': 3291`). Through `detect_keyed`, a value whose
key names a secret is one whole, whatever its shape, read under each reading of the key that
names a secret (slice 46): under `Ａｕｔｈｏｒｉｚａｔｉｏｎ` the credentials after the scheme word,
and under a key whose two readings name two secrets, the secrets of both. After an
`Authorization` name only the
credentials after the scheme word are the secret, so a `Bearer` credential there has no minimum
length, and credentials of letters only count quoted and under a key, and unquoted from 16
letters (slice 45); a first word followed by nothing is the credential itself, and a first word
that holds a digit, or is 16 letters or more, is one too unless it is `SCRAM-SHA-1`,
`SCRAM-SHA-256`, `AWS4-HMAC-SHA256` or Azure's `SharedAccessSignature`. A value of up to 15
letters alone, or one of those schemes, is a scheme word: IANA's longest scheme of letters only,
`PrivateToken`, has 12. In both, a
placeholder (`${VAR}`, `<password>`, `***`, `hf_...`, `null`, one character repeated), a value
that is itself the name of a secret (exactly `password` or `api key`, or written as a name, in
words of letters joined by `_`, `-` or spaces or in capitals and digits joined by `_`:
`my-secret`, `GITHUB_TOKEN`) or repeats its name (`{"password": "password"}`, which would
otherwise fail the audit on a schema property of that name), and a path under `pwd` (the shell's
working directory) are not secrets. One word that only ends in such a name
(`mysecretpassword`, `ADMINPASSWORD`), and words with digits not written in capitals joined by
`_` (`Summer2024-Secret`), are passwords. Any other value is a secret too, replaced wherever it
appears, and a request that also holds it where nothing is replaced (`{"password": "user"}` with
`"role": "user"`) fails the audit.

The fields of a text are read twice (slice 49): as written, and without Markdown's marks of emphasis
and code (`_without_marks`), so that `**Password:** …`, `**Password**: …` and `` `password`: `…` `` are
fields. A mark is a run of one to three `*`, `_` or backquotes that opens and closes on one line: it
opens before anything but whitespace and not after a letter or a digit, and closes the last same run
left open, after anything but whitespace and not before a letter or a digit. A `*` or a `_` right
after `=` or `:` opens nothing, since there it is a character of the value (`Password=*a1*;`) or masks
it (`password=***`), and the marks between two backquotes are characters. The marks are read as
spaces, one character for one, which keeps the offsets. The second reading also takes the names of a
key in two words (`API key`, and `access`, `secret`, `private`, `signing`, `encryption` or `master`
before `key`), and a value that starts where a pair of backquotes does and holds no whitespace runs to
its end (`` `G7#k&2m,Qx` ``), unless it reads as code. It adds only the values that lie in none of the
first reading, and no unquoted word of letters of any script (`**Password:** Contraseña de acceso`), so
no field found as written is lost. An unquoted value between marks is the value inside them
(`Password: **…**`), when that one alone counts, without the punctuation that ends a sentence there; one between quotes or braces, in XML or under a key
counts as written.

Phone numbers are read with the matcher of `phonenumbers`, in the regions of `phone_regions`:
grouped as the region writes them, or valid and written with an international prefix. A match
starts at its first sign or digit: the rules leave out the space the matcher keeps after a slash
and the opening brackets it keeps but the number does not close, so `(612 345 678)` becomes
`([PHONE_1])` while `(415) 555-0123` keeps its bracket (slice 32). The
matcher takes a run of digit groups joined by spaces and punctuation for one candidate and, when
the candidate is not a phone number, tries only its space-free pieces, so a phone number written
with spaces next to another number (`+34 612 345 678 4111 1111 1111 1111`, `Pedido 4521
612 345 678`) would be lost. Every run that the matcher does not report whole is therefore also
searched window by window (slice 32): at each digit group, the longest window of whole groups
with at most 20 digits, with the plus signs and opening brackets written right before it, that
the matcher finds whole as a phone number with the same rules; the search goes on after it. A
window is first checked with `phonenumbers.parse` and `is_valid_number`, and before that by its
digit count against the lengths a national number of the region can be written with, so most
windows never reach the matcher. A long number grouped in threes may hold such a window
(`13.712.345.678` gives `712.345.678`). The card rule accepts one candidate in ten (the Luhn
check), so one that starts inside the phone number before a card may end inside the card; the
card that starts inside it and goes on after it is reported too, and the engine merges them
(§3.3).

An **allow list** (terms never to pseudonymise, for example the deploying company's own name) is
applied after detection: any span whose key equals an allow-list key is dropped.

A span of a contextual detector (§4.1, the ML layer) whose key is a **role word** is dropped
too. The role words (`common_words.ROLE_WORDS`) are the message roles of the supported APIs:
`system`, `developer`, `user`, `assistant`, `tool` and `function`. The model takes them for
names (`Creates a user.`), and the leak audit (§8) then finds them in the message roles, which
are never slots, and rejects the request. Only a span that is exactly a role word is dropped:
`the user` and `User Group Ltd` are kept. The dictionary and the rules are not filtered (slice
23).

So is a span of a contextual detector whose key is the key of one of the request's tool names
(§6) written with an underscore (`create_user`). The model takes such names for persons too
(`Call create_user first.`), and the audit then finds them in the tool definitions and calls,
which are never slots. A person's name never holds an underscore. Only a span that is exactly
such a name is dropped; `the create_user tool` is kept, a tool name without an underscore
(`CreateUser`) is not filtered, and neither are the dictionary and the rules (slice 24).

The **ML layer** (`detectors/gliner.py`) cuts long texts into overlapping windows
(`detectors/chunking.py`). A window holds at most `window_words` words as the model counts them
(a run of word characters, or one punctuation mark), because GLiNER silently drops every word
after its input limit. A window longer than the model accepts is an error, not a truncation,
and the factory runs one whole window at start-up to prove the configured size fits. Results
from overlapping windows are deduplicated; overlapping spans are left to the resolver.

The ML layer needs the text around a value, so it runs on text slots only, never on label slots
(§6): the keys of data objects are short field names, and the model takes many of them
(`owner`, `company`, `customer_email`) for entities. The literal, dictionary and rule layers run
on every slot, and propagation and name linking reach label slots too (§4.1).

### 3.3 Overlap resolution (`resolve.py`)

Input: all spans for one text. Output: a list of non-overlapping spans sorted by `start`.

1. Drop spans where `start >= end`.
   Then, in the engine (`absorb_overlaps`, slice 25), each group of spans that overlap one
   another, directly or through other spans, and that holds a `URL` span becomes one `URL` span
   from the group's first start to its last end. It takes the score, source and priority of
   the group's first `URL` span in the order of step 2, and that span's link only when that
   span covers the whole group. Other groups are unchanged. With `URL` enabled, a dictionary
   term inside a URL, or a value that starts inside it and goes on after it, would otherwise
   make the URL lose, and the values inside it would be forwarded. The spans such a group
   absorbed are recorded as entities without an occurrence (§4.3 step 2) when they are of a
   higher layer than the rules, literals excepted, or values of the rules (slice 44): a URL
   password, a `?api_key=` value or the SSN of `?ssn=` is found by its context, which a text that
   writes it again may lack, and would be sent there. A literal is part of the URL's surface, and
   an ML span loses to the URL anyway. The rule detector reports the values inside a URL like
   any other since slice 44 (it dropped them since slice 14).
   Then (slice 37), with `only_when_cut`, each group that holds a `SECRET`, then an `EMAIL`,
   then an `IBAN` span, and whose first span in the order of step 2 has a higher priority than
   one of the group's spans of that type and does not cover the whole group, becomes one span of
   that type over the group, built as a URL group. These values hold words: a dictionary term
   inside an address, a key or an IBAN (`juan.perez@acme.example.com` with `ACME`,
   `GB82 WEST …` with `West`) would otherwise win, and the rest of the value would be forwarded.
   A group the value wins anyway, a group of rule spans only, and a group whose winner covers it
   (an address the operator lists as a person, or as an alias of one) are unchanged. The spans
   of a higher layer than the rules that such a group absorbed are still recorded as entities,
   without an occurrence (§4.3 step 2), so the audit and propagation search for them as on `main`.
   So is a `SECRET` of the rules that this pass or the next one takes into a longer group (slice
   44): a URL password holding a `#`, `/` or `?` merged with the email its host forms
   (`https://app:Zq7v#m9Kd@db.example.com/api`) would otherwise be no entity, and a text that
   writes the password again would send it.
   Then too (slice 38), a `SECRET` or an `EMAIL` group whose first span in the order of step 2 is
   of the layer of its spans of that type becomes such a span when a span of that layer has
   another type and the first span does not cover the spans of that layer: a card, an IBAN, a
   phone number or an identifier glued to an address or a key (`ana@example.org.4111 1111 1111
   1111`, an `sk-` token glued to an IBAN by `_`) would otherwise win, and the rest of the address
   or the key would be forwarded, or lose, and the rest of the number would be. Spans of a lower
   layer neither make nor stop such a cut. The rule spans of another type than the value that
   such a group absorbed, and every span of it that the resolution would have replaced without
   these two passes (a name the ML layer found in the part of an address that a number beat, or
   the address's own reading that beat a card), are recorded as entities without an occurrence
   too, so the audit and propagation lose nothing they searched for before; so is a rule span of
   another type that a group cut by a higher layer absorbs. An `IBAN` group gets no such pass:
   the numbers that cut an IBAN are merged with it below, and an address or a key glued to it is
   absorbed by these passes.
   After the resolution of step 3 (slice 43), the spans that a `SECRET` it accepts covers, other
   than the secret's own value, and that their own resolution without the secret would accept,
   are recorded as entities without an occurrence too. A value found by its name or its key is a
   secret whole, so it wins over a name or an address inside it
   (`{"secret": "Ana Ruiz has the vault code"}`); without that, the name would be neither
   propagated, into a key the ML layer does not read for instance, nor audited. Before that
   resolution, the `SECRET` spans of the rules that overlap one another become one, as the
   numbers below do: a value found by its name that a URL password in it runs past
   (`password=postgres://app:Zq7v;Px3L@db/app`) would otherwise lose the part of the shorter.
   Every secret of the rules inside an accepted secret, such as those a merge took in, stays an
   entity too, even where they overlap, so the URL password is still replaced wherever else it
   appears. So does every secret of the rules that the resolution leaves out, such as a URL
   password that an address it forms with the host wins over (slice 44): a secret is found by its
   context, which a text that writes it again may lack.
   After that (`merge_overlaps`, slice 32), each group of rule spans (priority 60) of type
   `PHONE`, `CREDIT_CARD`, `IBAN`, `NATIONAL_ID` or `TAX_ID` that overlap one another becomes one
   span over the group, with the type, score, source and priority of its first span in the order
   of step 2. Only one of two overlapping values could win step 3, and the other would be sent in
   part: a card candidate that straddles a phone number and the card after it, a phone number of
   variable length whose longest window takes the first group of a card, or a phone number that
   the matcher reads misaligned (`678–100234` in `612 345 678–100234`). Spans of other rules
   and of other layers join no group.
2. Sort by `priority` descending, then `score` descending, then length descending, then `start`
   ascending, then `entity_type` ascending, then `source` ascending, then `link` ascending, no
   link first (the last three keys only make the order total, so the result does not depend on
   the order of the input).
3. Walk the sorted list; accept a span if it does not overlap any accepted span. Two spans
   overlap when `a.start < b.end and b.start < a.end`.
4. Return accepted spans sorted by `start`.

Apart from URL groups, the secret, email and IBAN groups a higher layer cuts, the secret and email
groups a value of the rules of another type cuts, and overlapping rule spans of numbers or
secrets, there is no merging and no trimming. A lower-priority span that
partially overlaps a higher-priority one is discarded entirely.

**Joined values** (`join_cut`, slice 50). What such a span has outside the accepted ones would be
sent: `[ORG_1] Ruiz` for the person `Quintanova Ruiz` with the term `Quintanova`,
`[PROJECT_1] 1111 1111 1111` for a card after the term `Lote 4111`. A span that was not accepted, or that
crosses a value of its own detector (§3.1), is **cut** when a letter or a digit of its decoded text lies
outside the accepted spans. For a `PERSON` or an `ORG`, whole words that name nobody do not count:
`names.TITLES` and `names.PARTICLES` for a person, `orgs.LEGAL_FORMS` and `orgs.CONNECTORS` for an
organisation, so `Don Ruiz` with the term `Ruiz`, and `Quintanova S.L.`, keep the placeholder of the
term. Each group of cut spans and the accepted spans they overlap, directly or through one another,
becomes one span over the group: the first in the order of step 2 of those that cover it, or else
the first of the group, without its link, over the whole of it. A `LITERAL` comes last: a placeholder
in the text is part of the value that crosses it. The members of the group become entities without
an occurrence (§4.3 step 2), unless they overlap a literal (slice 44).

This gives a second result of step 1 for the text, next to the one above, which it does not change.
A batch with a cut value is read with each of the two (§4.8).

## 4. Pseudonymisation engine (`engine.py`)

### 4.1 Batch contract

The engine receives **all** the texts of one request as an ordered list and returns the
pseudonymised texts in the same order plus the mapping:

```python
class Pseudonymizer:
    def __init__(self, detectors: Sequence[Detector], *, allow_list: Iterable[str] = (),
                 propagate: bool = True, min_propagation_length: int = 3,
                 person_tokens: bool = False, org_tokens: bool = False,
                 contextual: Sequence[Detector] = ()) -> None: ...
    def pseudonymize(self, texts: Sequence[str], *, labels: Collection[int] = (),
                     identifiers: Collection[str] = (),
                     tool_names: Collection[str] = (),
                     keys: abc.Mapping[int, str] = {}) -> PseudonymizedBatch: ...  # immutable
    def analyze(self, texts: Sequence[str], *, labels: Collection[int] = (),
                identifiers: Collection[str] = (),
                tool_names: Collection[str] = (),
                keys: abc.Mapping[int, str] = {}) -> list[list[Span]]: ...  # spans, not replaced
    @property
    def detectors(self) -> tuple[Detector, ...]: ...   # run order: literal, detectors, contextual

@dataclass(frozen=True, slots=True)
class PseudonymizedBatch:
    texts: tuple[str, ...]
    mapping: Mapping
    stats: BatchStats

@dataclass(frozen=True, slots=True)
class BatchStats:                       # for metrics: counts and timings, never text
    entities_by_type_and_source: Mapping[tuple[str, str], int]  # replaced occurrences
    detector_seconds: Mapping[str, float]                        # by detector name
```

`entities_by_type_and_source` counts every replaced occurrence by its entity's type and the
detector that found it, `"propagation"` for propagated ones.

`analyze` returns, for each text, the spans `pseudonymize` replaces, sorted by `start`, without
replacing them, as ranges of the text as given, also for a value found in its decoded form.
Each span keeps its detector's score, source and priority but carries the type of the entity it
is replaced as (that of the entity's first occurrence); propagated spans have source
`"propagation"`. Both methods are views of one private analysis (detection, placeholder
assignment, propagation), so they cannot disagree. The evaluation harness uses `analyze`. The mapping and its entities
cannot be pickled or copied, and their state cannot be read (security invariant 3).

Processing the request as one batch is what makes consistency and determinism possible: the
numbering depends only on the content and order of the texts. Every text is analysed in two
forms, as written and with its escapes and encodings decoded (§4.6); a text without them is
analysed once, as before.

`contextual` detectors need the text around a value; today that is the ML detector, which the
factory passes there. They run after `detectors`, on every text whose index is not in `labels`.
The literal detector and `detectors` run on every text. `labels` are the indexes of the label
slots of the request (§6); an index outside the texts raises `ValueError`, whose message holds
no text. Everything after detection treats every text alike: the allow list, overlap
resolution, placeholder assignment, name linking and propagation. So a value detected in a text
slot is replaced in a label slot too, and an email or a dictionary term that appears only in a
label is still found. With no labels, or no contextual detector, the output is the one the
engine gave before labels existed, except that a contextual detector never reports a role word
on its own, nor a tool name written with an underscore (§3.2). `identifiers` and `tool_names`
are the names the request forwards unchanged, as its dialect reports them (§6): tool names
filter the contextual spans of §3.2, and identifiers are never lower-case forms of a name
(§4.3, step 2b). With none, the output is the one the engine gives without them. `analyze`
takes the same keywords. The evaluation harness, `aliasgate demo` and `aliasgate check` pass no
labels, identifiers or tool names.

`keys` gives, by index, the key each text is stored under, as the dialect reports it (§6): the
key of the object member that holds a value of tool-call arguments, a tool input, input examples
or metadata. For a text with a key, every detector that implements `KeyedDetector` (§3.1) runs
`detect_keyed(text, key)` on both forms of the text (§4.6), with the key as the request writes
it, which the rules read as written and decoded (§3.2, slice 46), and every other detector runs
`detect`; so the rules find a bare SSN in a value whose key names an SSN, and a secret in a value
whose key names a secret (§3.2), and propagation replaces them wherever else the request holds
them. An index outside the texts raises `ValueError`,
whose message holds no text. With no keys, the output is the one the engine gave before keys
existed. The evaluation harness, `aliasgate demo` and `aliasgate check` pass no keys.

`person_tokens` turns on the linking of person names, and `org_tokens` that of organisation
names (§4.3, steps 2a and 2b). Both keywords default to off, so library callers keep the output
they had; `detection.person_tokens` and `detection.org_tokens` default to on, and the gateway,
`aliasgate check`, `aliasgate demo` and the evaluation harness build the engine from the
configuration.

### 4.2 Keys

```python
def normalize_key(surface: str) -> str:
    # Invisible characters removed, every hyphen and dash read as "-", other forms of digits
    # and letters read as ASCII, then NFKC, then casefold, then collapse every whitespace run to
    # one space, then strip.
```

Two surfaces with the same key are the same entity and share one placeholder. The entity type
and the canonical surface are those of the **first** occurrence in batch order. Consequence: if
"ACME" and "Acme" both occur, both become `[ORG_1]` and both are restored as the first form
seen. This loss of case variation is accepted and documented. The same holds for hyphens
and dashes: `078-05-1120` and `078–05–1120` are one entity (slice 30), as NFKC already makes a
value written with a no-break space and with a space one entity. And for invisible characters:
`López` and `Ló\u00adpez` (with a soft hyphen) are one entity, restored as the form seen first
(slice 31). And for other forms of digits and letters: `٤١١١ ١١١١ ١١١١ ١١١١` (Arabic-Indic
digits) and `4111 1111 1111 1111`, `ＡＣＭＥ` (full-width) and `ACME`, are one entity, restored
as the form seen first (slice 33).

**Families and link groups.** Surfaces with different keys can name one entity: a dictionary
term and its aliases, or a person's or an organisation's full name and its shorter forms. Each
such surface is still its own entity, with its own key, canonical surface and placeholder, but
they form a family: they share a type and a number and are told apart by a variant letter. The spans of a term and
its aliases carry the same link, and the mapping records the family of each `(link,
entity_type)` group. The engine puts the shorter forms of a person's or an organisation's
name in its family with `variant_of` (§4.3):

```python
@dataclass(frozen=True, slots=True)
class Entity:
    key: str = field(repr=False)
    entity_type: str
    surface: str = field(repr=False)
    placeholder: str
    variant: str | None = None  # None for the first entity of a family
    capitalised: bool = False   # propagated and audited only where it starts upper-case

class Mapping:
    def assign(self, entity_type: str, surface: str, *, key: str | None = None,
               link: str | None = None, variant_of: Entity | None = None,
               capitalised: bool = False) -> Entity: ...
    def lookup(self, entity_type: str, number: int,
               variant: str | None = None) -> str | None: ...
```

`assign` decides in this order:

1. **Known key.** The key already has an entity: return it unchanged, whatever `link`,
   `variant_of`, `capitalised` and `entity_type` are. The entity does not join another family.
2. **Variant of.** `variant_of` is given: the new entity joins the family of that entity, with
   its number and the family's next unused letter of `B` to `Z`. When the family has used all
   25 letters, the new entity gets the next number and no letter. `variant_of` together with a
   `link`, with another `entity_type`, or naming an entity that is not in this mapping, raises
   `ValueError`, whose message repeats no value.
3. **No link.** Create an entity with the next number for the type and no variant.
4. **New group.** The group `(link, entity_type)` has no entity yet: create an entity with the
   next number and no variant, and record the number for the group.
5. **Known group.** The group's family has used fewer than 25 letters: create an entity with the
   group's number and the family's next unused letter of `B` to `Z`.
6. **Full group.** The family has used all 25 letters: create an entity with the next number and
   no variant, outside the group. Nothing leaks; the surface is only not linked.

Letters are counted per family, by type and number, so a dictionary term, its aliases and its
person's name tokens share one set of 25 letters. `capitalised` is stored on the new entity and
never changes; `repr` shows only the type, the placeholder and the variant. A link never joins
entities of different types. `lookup` without a variant returns the surface
of the entity that has no letter, and with a variant the surface of that variant; both return
None when the placeholder is not in the mapping. `entities()` and `len()` include variants,
because every placeholder is one entity. Link ids are kept only as keys of the mapping's group
table and appear in no repr.

### 4.3 Algorithm

Given `texts[0..n)`:

1. **Detect.** For each text, run every detector, on the text and on its decoded form (§4.6),
   concatenate the spans, drop allow-listed spans and the role-word and tool-name spans of
   contextual detectors (section 3.2), absorb URL groups, then the secret, email and IBAN groups
   that a higher layer cuts and the secret and email groups that a value of the rules of another
   type cuts, keeping the spans those absorbed of a higher layer, or of the rules and of another
   type, and those the resolution would have replaced without the second, for step 2, and resolve
   overlaps (section 3.3). A value that this cuts gives the text a second result, for the reading of
   §4.8.
2. **Collect entities and assign placeholders.** Walk the texts in order and the resolved spans
   by `start`. For each span compute the key; the first time a key is seen, record the entity
   `(key, entity_type, surface)` and assign it `[TYPE_N]`, where `N` is the next unused number
   for that type, or, for a span with a link, the placeholder the link's group gives it
   (section 4.2). A span's surface is the decoded form of its range (§4.6). Numbers and variant
   letters therefore follow the order of first
   **detection** or, for a span that a secret, an email or an IBAN absorbed (§3.3, slices 37
   and 38),
   which is walked where it starts among the text's spans and recorded but is not an occurrence,
   of that absorption, or, for a name token, name part, distinctive word or bare name that nobody
   detected, the order of its first occurrence on its own once its person or organisation exists
   (step 2b). Propagation (step 3) never influences them.
   `LITERAL` spans keep their exact key and ignore links.

   With `person_tokens`, this step runs text by text as 2a and 2b. Name tokens come from
   `names.name_tokens(surface, min_length=min_propagation_length)`: split the surface on
   whitespace, strip the characters of a Unicode punctuation category from both ends of each
   word (an inner apostrophe or hyphen stays), take `normalize_key`, and drop the word if its
   key is empty, a title (`names.TITLES`: `mr`, `ms`, `dr`, `sr`, `sra`, `dña`, `don` and
   others), a particle (`names.PARTICLES`: `de`, `del`, `la`, `van`, `von`, `and` and others),
   an initial (one letter), or shorter than `min_length`. One exception: a word whose key is
   `don`, without a final `.` and starting with an upper-case or title-case letter, is a name
   token when the other words of the surface give exactly one name token (`Don Draper` gives
   `don` and `draper`, `Don Juan Pérez` gives `juan` and `pérez`). The **name parts** of a
   token (`names.name_parts`) are its parts between `-`, U+2010 or U+2011 whose key is at least
   `min_length` long and is not a title or a particle (`María-José` gives `maría` and `josé`).

   A **person** is a `PERSON` entity for which `names.is_person` holds: at least two name
   tokens, one name token together with a title or an initial (`Dr. Smith`, `J. Smith`,
   `Sr. Pérez`), or one name token with at least two name parts (`Anne-Marie`). A particle alone
   does not make a person (`El cliente`). Whether a detector or a dictionary found it does not
   matter. The **forms** of a person are every contiguous run of its name tokens (a hyphenated
   token is one word of a run) and every name part of each token, as a form of one word. A
   token or part whose key is on the allow list is never a form; the allow list never decides
   whether an entity is a person. The persons of a family are its entities that are persons.

   - **2a. Linking a detected span.** A span is assigned as a variant (`variant_of` the first
     entity of the family, in order of assignment) when its type is `PERSON`, it has no link,
     its key has no entity yet, its name tokens are not empty, and they are one of the forms of
     at least one person that exists at that point of the walk, all such persons belonging to
     one family. Equal sequences count, so `Dr. Alice Johnson` links to `Alice Johnson`;
     `Juan García` does not link to `Juan Pérez García`, and `José Romero` does not link to
     `María-José Romero`, because a part is not a word of a run. Any other span is assigned as
     above, and a dictionary span with a link keeps its group.
   - **2b. Words nobody detected** (only with propagation on). After the walk of text `i`, the
     candidates are the keys of the one-word forms (name tokens and name parts) of every person
     that exists, except keys that already have an entity of any type. `word` is the token or
     part as written, without its end punctuation, in the first person that has it. A
     candidate is **lower-case eligible** when its key is not a common word
     (`common_words.COMMON_WORDS`, a fixed list of 639 English and Spanish keys such as `and`,
     `para`, `brown` and `rubio`, the six role words of §3.2 included), its key is not the key
     of an identifier of the batch, as written or without the `_` at its edges (slices 24 and 49:
     `canal` of `Ana Canal` with a property `canal` or `_canal`),
     and `word` starts with an upper-case or title-case letter. A candidate occurs on its own
     at a match of `build_term_pattern(word)` in one of the texts `0..i`, or in its decoded form
     (§4.6), whose `normalize_key` equals the candidate, that overlaps no span resolved for that
     text in step 1, and that starts with an upper-case or title-case letter (`str.isupper` or
     `str.istitle` of its first character), unless the candidate is lower-case eligible, which
     occurs on its own in any case. The candidates that occur on their own are assigned in the
     order of their first such occurrence (text index, then start, then key), with the surface
     of that occurrence and `capitalised=False` when lower-case eligible, `capitalised=True`
     otherwise: as a variant of the family when the persons of exactly one family have the
     form, otherwise with a number of their own. The others stay pending. Each candidate
     searches each text at most once: a new candidate searches texts `0..i`, a pending one only
     each new text, so the work is proportional to candidates × texts. So `thanks larry` after
     `Larry Thompson` gives `[PERSON_1_B]`, restored as `larry`, while `the brown box` after
     `Rose Brown` stays, and a name that a detector returns in lower case gives no lower-case
     replacement.

   With `org_tokens`, steps 2a and 2b also link the shorter forms of organisation names; with
   `person_tokens` off, only these apply. The words of an `ORG` surface come from
   `orgs.org_words(surface, min_length=min_propagation_length)`: split the surface on
   whitespace, strip the punctuation from both ends of each word (`names.unpunctuated`, as for
   name tokens), take `normalize_key`, and give each word the kind of the first rule that
   applies: an empty key is other; a key that, with every `.` removed, is in `orgs.LEGAL_FORMS`
   (34 keys such as `ltd`, `inc`, `gmbh`, `sl`, `sa`, `scoop`) is a **legal form**, so `S.L.`,
   `S.L` and `SL` are one; a key in `orgs.CONNECTORS` (`names.PARTICLES` and `of`, `the`, `for`,
   `und`, `et`) or shorter than `min_length` is other; a key in `orgs.GENERIC_WORDS` (210 English
   and Spanish keys such as `logistics`, `consulting`, `grupo`, `transportes`) is a **generic
   word**; a key in `COMMON_WORDS` is a common word; any other key is a **distinctive word**.
   Distinctive, generic and common words are the **content words**, except allow-listed ones.
   The **bare name** (`orgs.bare_name`) is the surface from its first to its last content word,
   as written, without the punctuation at the outer ends of those two words, when there are at
   least two (`Brightwater Logistics` of `Brightwater Logistics Ltd`).

   An **organisation** is any `ORG` entity. Its **forms** are every contiguous run of at least
   two of its content words, each of its distinctive words as a form of one word, and, in step
   2b only, its bare name when that key differs from the organisation's and is not on the allow
   list. A single generic or common word is never a form, so `Logistics costs rose` and `Stone`
   after `Stone Logistics Ltd` stay as written.

   - **2a for `ORG` spans.** As for persons, and only towards organisations: an unlinked `ORG`
     span with a new key whose content words are not empty and are one of the forms of the
     organisations of exactly one family is assigned as a variant of that family. So a detected
     `Brightwater`, `Brightwater Logistics` or `Brightwater Logistics Limited` after
     `Brightwater Logistics Ltd` is a variant, a detected `Logistics` gets a number of its own,
     and `Pacific Logistics` does not link to `Pacific Marine Ltd`. A `PERSON` span never links
     to an organisation, nor an `ORG` span to a person: detector types never change.
   - **2b for organisations.** The organisation candidates are the keys of the distinctive words
     and bare names of every organisation that exists, except keys that already have an entity
     of any type and keys that are a one-word form of a person that exists. Their written form
     is the distinctive word as written, without its end punctuation, in the first organisation
     that has it, or the bare name. A distinctive word is lower-case eligible when its written
     form starts with an upper-case or title-case letter and its key is not the key of an
     identifier of the batch (a common word is never distinctive; an identifier stays a
     distinctive word, so its capitalised form is still a form); a bare name never is. They occur on their own as person candidates do, and are kept apart
     from them. All candidates of both kinds that occur on their own are assigned in one order
     (text index, start, key). An organisation candidate is dropped when a person that exists
     has its key as a one-word form (**persons first**: `Vidal` next to `Lucía Vidal` and
     `Vidal Logistics` is the person's); otherwise it is assigned with type `ORG`, the surface
     of its first occurrence on its own and `capitalised=False` when lower-case eligible,
     `capitalised=True` otherwise: as a variant of the family when the organisations of exactly
     one family have it as a distinctive word or bare name, otherwise with a number of its own.
     So `Brightwater Logistics` alone after `Brightwater Logistics Ltd` creates `[ORG_1_B]` for
     `Brightwater` and `[ORG_1_C]` for the bare name, at the same start (the word's key sorts
     first), and propagation, longest surface first, gives the range to `[ORG_1_C]`.

   Step 2b depends only on the spans resolved in step 1 and on the texts, never on what
   propagation claims, so append stability holds: a person that a later text names never
   changes an organisation variant assigned earlier. A name token's entity may exist without a
   replaced occurrence, when its only occurrence on its own lies inside a longer value that
   propagation replaces first; it is still audited and counted.
3. **Propagate** (if enabled). For each recorded entity whose key length is at least
   `min_propagation_length`, build a pattern from its canonical surface with
   `build_term_pattern` (`terms.py`): split the surface on whitespace, `re.escape` each token
   but write `-` and every hyphen and dash in it as one character class of all of them
   (`dashes.ANY_HYPHEN`, slice 30), ignore its invisible characters (slice 31) and read its
   characters written in another form as ASCII (slice 33; the decoded form, which is searched
   too, holds neither), join with `(?:\s+|\+)`, any whitespace run or one `+` as forms write a
   space (slice 36), wrap in `terms.TERM_START` and `terms.TERM_END`, compile with `re.IGNORECASE`,
   after a lookahead for the first character of the term, which only saves time. A whole term
   touches no letter or digit, nor a run of one to three `_` with a letter or a digit beyond it, so
   `Quintanova` does not match in `cliente_quintanova_id` and matches in `_Quintanova_`, Markdown's
   emphasis, and in `____Quintanova____`, a line filled in (slice 49). It is not followed by `'t` or
   `’t` that ends a word either,
   so `Don` does not match in `Don't` and `Can` not in `can't`, while `Don's` and `Don.` still
   match. The
   dictionary and both searches of the leak audit (§8) use the same two boundaries and the same
   hyphen class. Search every text and its decoded form
   (§4.6), and also, when a `_` touches a detected value, the text with its detected values masked: a
   term that a `_` joins to one (`12345678Z_Quintanova`) is a word on its own once that one is
   replaced (slice 49). Beside a propagated value too, in up to eight passes, since each finds only
   the last value of a chain (`Zq7v!_Zq7v!`); the audit refuses what a longer chain leaves. Each match that
   does not overlap an already resolved span is added as a span with `source="propagation"`,
   `priority=20`, `score=1.0`, the entity's type, and a direct reference to the entity (do not
   re-derive the key from the matched text). Process entities longest canonical surface
   first, so "Juan Pérez García" wins over "Juan Pérez" where both match, and skip a match that
   overlaps a propagation span accepted earlier. An entity with `capitalised`
   keeps only the matches that start with an upper-case or title-case letter, so `la mesa`
   stays next to `Pedro Mesa`. A lower-case eligible name word has `capitalised=False` and is
   propagated in every case, like any other entity. A match that is skipped and would be sent in part
   is joined with what cuts it once every reading is done (§4.8).
4. **Replace.** For each text, replace spans from the last to the first so offsets stay valid.

Determinism requirements, each covered by a property test:

- Calling `pseudonymize` twice with the same texts and the same detectors returns identical
  output.
- **Append stability.** For batches `A` and `A + B`, every entity in the mapping of `A` has the
  same placeholder, variant, canonical surface and `capitalised` flag in the mapping of `A + B`. With propagation disabled,
  the pseudonymised texts of `A` are also identical. (With propagation enabled, a text of `A`
  can change only by having more values replaced, when `B` reveals an entity that `A` contained
  undetected, or a person whose name tokens it held on their own.) This keeps provider prompt
  caches valid across the turns of a conversation. §4.7 and §4.8 say when a text of `B` can change
  a number of `A`.

### 4.4 Placeholder literals

If the input already contains text that looks like a placeholder (a user pastes `[PERSON_1]`),
restoration would wrongly replace it. `LiteralDetector` reports every match of the tolerant
placeholder pattern (section 5.2) as a span of type `LITERAL` with priority 100. It is then
pseudonymised like anything else (`[PERSON_1]` in the input becomes `[LITERAL_1]`, restored to
the original text afterwards). `LiteralDetector` is always enabled and cannot be configured off.

`LITERAL` entities are **exact**: their key is the surface itself, without normalisation
(`[PERSON_1]` and `[person_1]` in the input are two different literals), so they always restore
byte for byte. They are never propagated, never allow-listed, and skipped by the leak audit.

### 4.5 Detection cache

Conversations resend their whole history on every turn. `CachedDetector` (`detectors/cache.py`)
wraps an expensive detector with a bounded, thread-safe LRU cache keyed by
`sha256(fingerprint + text)`, where the fingerprint identifies the detector configuration. The
cache stores spans, never text, and lives in process memory only.

### 4.6 Text written with escapes or encodings

A tool result is often a JSON document serialised into one string, and Python's `json.dumps`
writes `é` as `\u00e9` and a line break as `\n` by default. A tool that fetches a web page
returns HTML, where `é` is often `&eacute;` or `&#233;` and `@` is `&#64;`, and links carry
their query strings percent-encoded (`?email=ana.lopez%40example.org`). Read as plain
characters, such a text hides its values: `Jos\u00e9 P\u00e9rez` and `Jos&eacute; P&eacute;rez`
do not match `José Pérez`, the `n` of a `\n` written right before a value breaks its word
boundary (`IBAN:\nES91 …`), and an email with escaped letters is found only from inside its last
escape on. The provider's model reads all of these without effort. So the engine reads every
text in two forms (`escapes.py`, slices 28, 29 and 31; §4.7 adds a third):

```python
MAX_LEVELS: Final = 8

@dataclass(frozen=True, slots=True)
class Decoded:
    text: str                                        # the decoded form; repr hides it
    unescaped: bool = False                          # for the reading of §4.7
    @property
    def changed(self) -> bool: ...                   # whether anything decoded
    def original(self, start: int, end: int) -> tuple[int, int]: ...
    def inside_escape(self, position: int) -> bool: ...
    def touches_removed(self, position: int) -> bool: ...

def decode(
    text: str, *, json_only: bool = False, surface: bool = False, unescaped: bool = False
) -> Decoded: ...
def decodings(text: str) -> tuple[Decoded, ...]: ... # decode(text), then the form of §4.7
```

- **The decoded form.** One level, read left to right, replaces by its character:
  - each JSON string escape (`\"`, `\\`, `\/`, `\b`, `\f`, `\n`, `\r`, `\t`, `\uXXXX`, a
    surrogate pair as one character);
  - each percent escape: the bytes of a valid UTF-8 sequence (`%C3%A9`) as one character, any
    other byte as Windows-1252 (`%E9`, as legacy forms write `é`);
  - each HTML character reference: numeric (`&#233;`, `&#xE9;`, with or without `;`, read as
    Windows-1252 from 0x80 to 0x9F as HTML reads them) and named (`&eacute;`, from the HTML5
    list, only with its `;`);
  - in a level that holds a percent escape, each `+` between two letters or digits (or before a
    percent escape), which forms write for a space (`?who=Jos%C3%A9+P%C3%A9rez`); in a level that
    holds none, each such `+` inside a URL query, from a `?` to the first whitespace, `#`, quote,
    `<` or `>` (`?iban=ES91+2100+…`, also in a relative URL, a request line or a hash route), or
    inside a form body, two or more `key=value` pairs joined by `&` at the start of a token
    (`iban=ES91+2100+…&amount=10`), since that is where forms write a space as `+` (slice 34).
    Elsewhere a `+` stays: in prose, code, base64 and PEM blocks, and in the `key=value` pairs
    separated by spaces that logs write (`user=ana+billing@mail.example.com`). The rules for
    numbers still read a `+` between two letters or digits there as a space, and the term
    patterns one `+` between words, on their own (§3.2, §4.3 step 3, slice 36), so such a value
    keeps its `+` in its surface;
  - each run of invisible characters, by nothing (slice 31): Unicode's default ignorable code
    points (`invisible.RANGES`, 4,174 code points in 17 ranges), the soft hyphen that
    hyphenation inserts, the zero-width space that pages put inside long strings, the zero-width
    joiners, the direction marks and isolates that chat apps put around phone numbers, the word
    joiner, the byte order mark, the variation selectors, the Hangul fillers and the tag
    characters. The provider's model reads `Ló\u00adpez` or `4111 11\u200b11 1111 1111` as if
    they were not there. Escaped (`&shy;`, `\u200b`, `%E2%80%8B`), one level decodes them and
    the next removes them. Removing one can join the pieces of an escape it stood inside
    (`%` + U+00AD + `40` decodes to `@`), as a reader who does not see it reads them.
  - each character written in another form, by its ASCII form (slice 33, `forms.FOLDS`, 1,445
    characters): the decimal digits of other scripts (`forms.DIGIT_ZEROS`, 67 runs of ten:
    Arabic-Indic `٤١١١`, Persian, Devanagari, Bengali, Thai and the others, the full-width and
    mathematical digits among them), the full-width forms U+FF01 to U+FF5E that Chinese,
    Japanese and Korean input methods type (`１２３４５６７８Ｚ`, `info＠example.org`), their
    punctuation included, the mathematical letters and digits that social networks use for bold
    or monospace text (`𝐀𝐧𝐚`), the letterlike symbols whose compatibility form is one ASCII
    letter (`ℤ`, the Kelvin sign) and the Latin ligatures that text copied from a PDF carries
    (`ﬁ` by `fi`, two or three letters). The checksums accept ASCII only and the provider's
    model reads these forms as the value. Escaped (`&#65300;`), one level decodes the escape and
    the next reads the character. Superscripts, circled numbers, Roman numerals, `º`, `…` and
    letters of other scripts that look Latin stay as written.

  It leaves everything else as written: a backslash before any other character (§4.7 removes
  some), an incomplete
  `\u`, a trailing backslash, and a lone surrogate, which a JSON string cannot carry alone and
  Python cannot encode; a `%` without two hexadecimal digits and a byte Windows-1252 does not
  define; a named reference without its `;` (`?a=1&copy=2` stays a query string), unknown, or
  of two characters; a numeric reference to 0, a surrogate or beyond U+10FFFF; a `+` elsewhere
  (`+34 612 345 678`, base64, `C++`, prose). A document inside a string field of another document
  needs a second level (`\\u00e9`, `%2540`, `&amp;#64;`), so levels repeat while one decodes
  anything, at most `MAX_LEVELS` (8), the kinds mixed (`%5Cu00e9`): `\u005c` decodes to a
  backslash, so a chain of `u005c` adds a level every five characters, and without a cap
  decoding would cost the square of the text's length. Each character of the decoded form
  comes from one range of the text (`original`), composed across levels; a removed run is
  inside the range of a value that spans it and outside the range of a value next to it. A
  text without `\`, `%`, `&`, invisible characters and characters written in another form, or
  with nothing they start that decodes, is its own decoded form, and nothing below changes for
  it. With `json_only`, a level decodes JSON escapes only; with `surface`, it keeps the invisible
  characters and the characters written in another form (the form a span's surface takes).
- **Detection** (step 1). Every detector the text gets runs on both forms; the spans of the
  decoded form are moved to the ranges they came from. A span of the text as written that
  starts or ends strictly inside a decoded escape sequence, and that a moved span overlaps, is
  dropped: it read the escape as characters (`nana.ruiz@example.com` for
  `\nana.ruiz@example.com`). So is one that starts or ends at either end of a removed run of
  invisible characters (`touches_removed`): it read a boundary nobody sees, as the card
  `0 4111 1111 1111 1111` that starts after the soft hyphen of
  `SSN: 078-05-112\u00ad0 4111 1111 1111 1111` and would beat the SSN of the decoded form
  (slice 31). A character written in another form is one character, so no span of the text as
  written starts strictly inside it (slice 33). Then allow list, contextual filter, URL
  absorption and overlap resolution run on all spans together. Detecting on the decoded form only would lose what a
  backslash in a path or in code hides (`C:\Users\bob`, where `\b` decodes to a backspace).
- **Surfaces** (step 2). A span's surface is the decoded form of its range, decoded on its own
  with its invisible characters and its characters written in another form kept, and its key is
  made from that, so a value written plainly
  and with escapes is one entity, and the answer restores `José Pérez`. Keys and term patterns
  ignore invisible characters, so a value written with and without them is one entity too, and it
  restores as written, as the form seen first: in Persian, Indic scripts and Japanese names these
  characters are part of the word (slice 31). Keys and term patterns read characters written in
  another form as ASCII, so a card in Arabic-Indic digits and in ASCII is one entity, which
  restores as written, as the form seen first: whoever writes Arabic-Indic or Devanagari digits
  gets them back (slice 33). A `LITERAL` keeps its range as written, so that it
  restores byte for byte: a placeholder written with escapes, encodings, invisible characters or
  full-width forms (`[PERSON\u005f1]`, `%5BPERSON_1%5D`, `[PERSON\u200b_1]`,
  `［ＰＥＲＳＯＮ＿１］`), found in the decoded form, becomes
  `[LITERAL_1]` and restores as written. A `URL` keeps its percent escapes and character
  references, which are part of what it means (`a%2Fb` is not `a/b`), and gets only its JSON
  escapes decoded. A `+` read as a space in its text's context stays a `+` in a range that holds
  no percent escape (`Ana+Ruiz` in `?who=Ana+Ruiz&m=a%40example.org`): such a value is replaced
  and restores as written, with a placeholder of its own.
- **Name linking and propagation** (steps 2b and 3) search both forms; a match of the decoded
  form is moved to its range, and its case and key are read on its decoded surface. The decoded
  form they search is that of the text with its detected values blanked out, as the provider
  reads it once they are replaced: in `José Pérez&#74;os&eacute; Pérez` the second occurrence,
  glued to the first once decoded, has no word boundary in either form, and would become
  readable after the first is replaced (slice 29). Blanking only adds boundaries, so nothing
  found without it is lost. Propagation then blanks the occurrences it added too and searches
  that decoded form again, until a pass finds nothing new: an occurrence it adds ends at a
  boundary of the text as written that the decoded form may lack (`bob%41lice`), and the value
  glued after it would be readable once it is replaced (slice 39). A text without a decoded form
  is searched once, as before, unless a `_` stands beside a replaced value (§4.3 step 3).
- **Replacement** (step 4) replaces the range of the text as written, escape sequences
  included, with the placeholder, which needs no escape inside any JSON string.
- **Cost.** Detection runs twice on a text that decodes, the ML layer included: a JSON
  document, an HTML page, a text with percent-encoded links, a text with digits of another
  script, a Chinese or Japanese text with full-width punctuation, a text with a ligature, a text
  with an invisible character
  (an emoji written with the variation selector U+FE0F is one). The detection cache keeps the
  decoded form under its own key. Decoding is linear in the text's length per level, and a text
  without `\`, `%`, `&`, invisible characters and characters written in another form costs five
  searches.

### 4.7 Text written with backslashes

Markdown writes a backslash before punctuation that it should not read as a mark
(`vidal\_ortiz@example.org`, `078\-05\-1120`), as regular expressions and LaTeX do, and a shell before
a space (`/home/Ana\ María\ López`). The provider's model reads the value as if the backslash were not
there. `decode(text, unescaped=True)` decodes as §4.6 says, and each level also reads a backslash
before one of the 32 ASCII punctuation characters or a space (U+0020) as that character (slice 48).
Before anything else (a letter, a digit, a line break, a character that is not ASCII) it stays, also
when the character is written encoded: in `\&ntilde;` and `\%C3%B1` the reference and the percent
escape decode first, and leave a backslash before a letter.

Removing a backslash can join a value to what follows it, or make a placeholder, a longer address or
a dictionary term that covers part of another value: in `\nQuintanova\_x` the word stands alone only
once the line break is decoded and while the backslash is there. So this form never takes part in
the reading of §4.6. A batch in which no text has such a form is processed as if it did not exist.
Otherwise `_analyze` reads the batch twice (steps 1 to 3 of §4.3) and unites the results
(`_unite`):

- **As it is.** Each text in the two forms of §4.6, with a mapping of its own: exactly the result of a
  batch without this section.
- **Without its backslashes.** Steps 1 to 3 again on the batch as it would be written without them,
  its occurrences moved to the ranges they came from. A text that is the same there keeps what was
  detected in it. The keys of the texts are read without theirs, and the allow list also holds each
  entry without them.
- **The union.** Occurrences of the two readings that overlap become one over the range of them
  all: the one that covers it, or a new value of the type of the first in the order of the layers. A
  placeholder that only the second reading gives (`[Tel\ 1]`) is left out where it overlaps anything.
  Every entity of either reading is an entity of the one mapping, searched for by the audit, whether
  or not it occurs.
- **Surfaces.** A value written with backslashes is two entities: the value without them, which its
  occurrences get and restore, and the value as written, which is only searched for, because
  another text may bound it with a backslash that no form removes (`see Zq7v\_Px3L\_old`). A value that
  really holds such a backslash is restored without it. When the second reading does not take the
  value without them for one, it is an entity as written only, and restores so: in
  `token: user\_id` only the backslash hides from the rules that `user_id` is a name, and as an entity
  it would refuse every request with a tool property `user_id`. A value that a text writes in another
  way than this reading reads it, a `URL` with percent escapes or a name with a `+` for its space
  (`?who=Ana+Ruiz\-Vidal`), is an entity of its own and restores as that text writes it (§4.6).
- **Numbers.** Entities are numbered text by text, those of the reading as it is first, with the
  numbers and variant letters they have there, so a text added at the end changes no number of the
  others. The exception is a value that the union builds around an occurrence that propagation
  found: it is numbered after them all. The numbers a provider sees may skip some (threat model,
  risk 7), and the count in `x-aliasgate-entities` includes every entity.
- **A last search.** Every entity is searched for once more in each text that has any form, as written
  and in every form, as the audit reads it, with the occurrences blanked, until a pass finds nothing new: an entity of one reading may be
  written where only the other reads it.

So by construction every range replaced and every request refused without this section is with it.
The property `test_reading_without_backslashes_loses_nothing_the_other_forms_replace_or_refuse`
checks it. The cost is that of a second batch, the ML layer included for the texts that have the
form (cached under their own key); the grammar of a custom tool keeps its own reading (§6).

### 4.8 Values that another one cuts

A detected value that loses part of itself to another (§3.3, "Joined values"), or a known value whose
match overlaps a replaced range, was sent in part. Joining the two inside the algorithm of §4.3 loses
other values: a joined range, a name linked to it or its placeholder number changes what name linking
and propagation find after it. So, as in §4.7, nothing in §4.3 changes, and what this section adds is
united with its result (slice 50):

1. **A second reading.** When step 1 cuts a value in some text, the batch is read again (`_read`, steps 2
   and 3), with the joined values in the texts that have them, and nothing is detected again. The words
   of a joined person or organisation are linked like those of any other when a detector gave the
   whole of it (`Quintanova Ruiz`); a value built from two that cross names nobody (`Ana Vidal 4, Madrid`),
   nor does one around a text shaped like a placeholder. The result of §4.3, or of §4.7 for a batch with
   backslashes, is finished first, its last search included. Then `_unite` puts it together with the new
   readings (two for a batch with backslashes), as one more reading that comes first. A joined name
   that a new reading links to one the mapping already has shares its number (`linked`).
2. **Known values** (`_join_known`). In each text, every match of an entity, as written and in each form,
   that would be sent in part next to the final occurrences is joined with those it overlaps, by the
   rule of the union: with the password `Zq7v:Px3L` known from another text, `Zq7v:Px3L.x@example.org` is one
   value, and an address known from another text wins over the dictionary term inside it. A match that
   starts or ends inside an escape is left alone (§4.6). An entity is searched for only in a text that
   holds all its words and does not replace one of them whole, so most texts cost no search.
3. **A last search** (`_search_again`), when the first two joined anything: every entity in every text that
   has a form, as in §4.7, and in those where a `_` stands beside an occurrence, in up to eight passes.
4. **Numbers** (`_in_order`), when anything was joined. An entity belongs to the text whose walk creates
   it, and a value joined later to the last text that gives one of its parts. Entities are numbered in
   the order of those texts, so a text added at the end changes no number, unless a value of it crosses
   one of an earlier text, or is the joined value itself, which then belongs to the added text. In a
   batch with backslashes, the values that §4.7 numbers after all the others move to their own texts
   as soon as something is joined, so an added text that joins its own values can change them too.

By construction every range replaced and every request refused without this section is with it; the
property `test_joining_values_loses_nothing_that_is_replaced_or_refused_without_it` checks it. A batch in
which nothing is cut is processed as if this section did not exist. One with a cut value costs a second
pass of name linking and propagation, never of the detectors.

## 5. Placeholders and restoration

### 5.1 Canonical format (`placeholders.py`)

`[TYPE_N]`: an opening square bracket, the entity type, an underscore, a positive decimal number
without leading zeros, a closing square bracket. A variant (section 4.2) adds an underscore and
one upper-case letter from `B` to `Z` before the closing bracket: `[ORG_1_B]`. ASCII only.
Maximum length is bounded: `MAX_PLACEHOLDER_LENGTH = 64`; entity types longer than 40
characters are rejected at configuration time. The longest placeholder with a number of nine
digits and a variant has 54 characters.

```python
VARIANT_LETTERS = "BCDEFGHIJKLMNOPQRSTUVWXYZ"
def format_placeholder(entity_type: str, number: int, variant: str | None = None) -> str: ...
def parse_match(match: re.Match[str]) -> tuple[str, int, str | None]: ...  # type, number, variant
```

### 5.2 Tolerant pattern

Models sometimes alter placeholders slightly. Restoration accepts these variants:

| Variant | Example |
|---|---|
| Letter case | `[person_1]` |
| A space instead of the last underscore | `[PERSON 1]` |
| Up to two spaces or tabs inside the brackets | `[ PERSON_1 ]` |
| Markdown-escaped underscores | `[CREDIT\_CARD\_1]` |
| Markdown-escaped brackets, **both** of them | `\[PERSON_1\]` |
| The same forms for the variant letter | `[org_1 b]`, `[ORG\_1\_B]` |

```python
_BODY = (
    r"[ \t]{0,2}([A-Za-z](?:\\?_|[A-Za-z]){0,39}?)(?:\\?_| )(\d{1,9})"
    r"(?:(?:\\?_| )([A-Za-z]))?[ \t]{0,2}"
)
TOLERANT = re.compile(rf"\\\[{_BODY}\\\]|\[{_BODY}\]")
MAX_TOLERANT_LENGTH = 128   # no match of TOLERANT can be longer than this
```

The pattern has two alternatives (escaped brackets, plain brackets), so the type, number and
variant are in groups 1–3 or 4–6. The variant is optional and accepts an underscore, a
Markdown-escaped underscore or one space before it, and either case. It accepts every letter,
`A` included: `[ORG_1_A]` is then found and counted as unresolved, where an unmatched form would
pass unseen. Every match of the pattern without a variant is still a match, at the same offsets.
The pattern also finds bracketed text that ends in a separator and one letter after a number,
such as `[Step 1 a]`; in a request that text becomes a `LITERAL` like any other
placeholder-shaped text. The longest match is 101 characters. A backslash before the opening bracket is consumed only when the closing
bracket is escaped too. This matters: the input `\Alice` becomes `\[PERSON_1]`, and restoring it
must give back `\Alice`, not `Alice`. Every quantifier is bounded so that a match can never
exceed `MAX_TOLERANT_LENGTH`; the stream restorer relies on that bound.

A match is restored only if `(type, number, variant)` exists in the mapping, where the type is
the matched text with backslashes removed and upper-cased, and the variant is upper-cased. Any
other match, an unknown variant of a known number such as `[ORG_1_F]` included, is left exactly
as it is and counted as an *unresolved placeholder* (a metric, section 8).

This pattern and the hold-back algorithm of §5.4 were prototyped and checked with 200,000 random
chunked inputs before this document was written, and the any-chunking property was run again
with 20,000 examples when the variant was added (slice 13). Do not "simplify" either without
re-running the property test.

### 5.3 `restore`

```python
def restore(text: str, mapping: Mapping, *, json_escape: bool = False) -> str: ...
```

Replaces every resolvable tolerant match with the canonical surface. With `json_escape=True` the
surface is inserted as `json.dumps(surface, ensure_ascii=False)[1:-1]`; this mode is for text
that is itself the inside of a JSON document (tool-call arguments).

Round-trip property: for any texts, restoring the pseudonymised texts yields the original texts,
except that case and whitespace variants of the same entity are rendered as its canonical
surface. Each surface of a link group is its own entity, so a dictionary term and its aliases
are each restored as written.

### 5.4 Streaming (`stream.py`)

```python
class StreamRestorer:
    def __init__(self, mapping: Mapping, *, json_escape: bool = False) -> None: ...
    def feed(self, chunk: str) -> str: ...   # text that is safe to emit now (may be "")
    def flush(self) -> str: ...              # remaining text at end of stream
```

Algorithm for `feed`:

1. Append `chunk` to the internal buffer.
2. Find `i`, the index of the last `[` in the buffer such that no `]` occurs after it. If there
   is none, the hold position is the end of the buffer.
3. If `i` exists and `len(buffer) - i <= MAX_TOLERANT_LENGTH`, the hold position is `i`, or
   `i - 1` when the character before it is a backslash. If the tail is longer than the maximum,
   it cannot be a placeholder: the hold position is the end of the buffer.
4. If the hold position is the end of the buffer and the buffer ends with a backslash, the hold
   position moves back by one (it may be the start of `\[`).
5. Emit `restore(buffer[:hold])` and keep `buffer[hold:]`.

`flush` returns `restore(buffer)` and empties the buffer. `unresolved` counts the tolerant
matches left unrestored in the text emitted so far.

Required property (tested with Hypothesis): for every text and every way of cutting it into
chunks, the concatenation of all `feed` results plus `flush` equals `restore(text)`.

## 6. Dialects

A dialect translates one provider API into slots and back. It contains no HTTP.

```python
class Dialect(Protocol):
    name: str
    def prepare_request(self, body: dict[str, Any], policy: Policy) -> PreparedRequest: ...
    def restore_response(self, body: dict[str, Any], mapping: Mapping,
                         tools: ToolRestore) -> int: ...   # tool calls left as received
    def stream_transformer(self, mapping: Mapping, tools: ToolRestore) -> StreamTransformer: ...
    def error_body(self, status: int, code: str, message: str) -> dict[str, Any]: ...
```

`prepare_request` walks the request body in a fixed, documented order and returns a
`PreparedRequest`: the ordered slots plus finalisers (for example, renaming the keys of an
object, or re-serialising tool-call arguments that were parsed from a JSON string). It raises `UnsupportedContentError` when it meets
content the gateway cannot inspect and the policy is `block`. It also removes end-user
identifiers when the policy says so and, under every policy, the citations and audio
transcripts of earlier answers (§6.1). The proxy calls the engine with `prepared.texts()` and
writes the results back with `prepared.apply(new_texts)`, which sets every slot and then runs
the finalisers.

```python
@dataclass(frozen=True, slots=True)  # frozen: a value changes through `set`, never a field
class Slot:
    get: Callable[[], str]
    set: Callable[[str], None]
    label: bool = False        # a short value written as structure rather than prose
    key: str | None = None     # the key of the object member that holds the value

class PreparedRequest:
    def __init__(self, slots: list[Slot], finalizers: list[Callable[[], None]], *,
                 identifiers: Iterable[str] = (), tool_names: Iterable[str] = (),
                 readings: Iterable[str] = ()) -> None: ...
    def texts(self) -> list[str]: ...
    def labels(self) -> frozenset[int]: ...   # indexes of the label slots
    def keys(self) -> dict[int, str]: ...     # the key of each slot that has one, by index
    def identifiers(self) -> frozenset[str]: ...  # names forwarded unchanged, tool names included
    def tool_names(self) -> frozenset[str]: ...   # tool and function names, as written
    def readings(self) -> tuple[str, ...]: ...    # other readings of forwarded strings (audit)
    def apply(self, new_texts: Sequence[str]) -> None: ...
```

A value slot inside an object carries the **key** of the member that holds it, as the request
writes it, before keys are renamed; so does each item of a list that member holds, through nested
lists, while an object inside a list starts over with its own members. Only the walk of keys and
values (`base.slots_for_keys_and_strings`) sets it, so the slots with a key are the values and
numbers of tool-call arguments (OpenAI), tool inputs and input examples (Anthropic), metadata, and
the objects inside a schema value (slice 47); key slots, message texts, tool results, descriptions
and a value directly under a schema keyword have none: the name of the schema property that holds
an `enum` or a `default` is not its key. The proxy passes `prepared.keys()` to the engine (§4.1).

A prepared request also reports its **identifiers**: the names the body forwards unchanged.
They are its tool and function names (definitions, calls in the history, the tool choice) and
the property names and `required` entries of its tool and output schemas
(`base.schema_names`, which follows the subschema keywords of the schema walk of §6.1). Each
dialect reads them from fixed fields, listed in its module docstring, whatever
`policy.tool_definitions` says, and ignores values that are not strings. They are not slots and
change no slot; the engine uses them so that a request naming its own tools and parameters is
not rejected by the audit (§3.2, §4.3 step 2b). A name a dialect does not report keeps the
behaviour it had before (slice 24), which fails closed.

A **label slot** holds a short value written as structure rather than prose: the key of a data
object, a number, or a schema value. Contextual detectors (the ML layer) do not run on it
(§4.1). The keys of data objects (tool-call arguments, tool inputs, input examples, `metadata`
and the objects inside a schema value) are label slots, and their objects are renamed in place by
a finaliser that keeps the key order. The strings and numbers under `enum`, `const`, `default` and
`examples` of tool and output schemas are label slots too; no other key of a schema is a slot. When
two keys of one object would become the same text (`ACME` and `Acme` both `[ORG_1]`), `apply`
raises `MalformedRequestError` naming the object's position and no key, because merging them would
lose a value.

A slot can also **refuse a change** (slice 47). A placeholder cannot stand in the grammar of an
OpenAI custom tool: in a regular expression `[EMAIL_1]` is a set of characters. So the grammar
gives a label slot that reads it as written, and another that reads it without its regular
expression escapes (`\.` as `.`, `\s` as a space) when that is another text; setting either to a
different text raises `MalformedRequestError` naming the position, and the request is refused. So
is a text shaped like a placeholder (`[A_1]`), which the engine replaces by a `LITERAL` (§4.4),
unless it comes back the same. The prepared request also reports the unescaped **readings**,
whatever `policy.tool_definitions` says, and the leak audit searches them like the body (§8): a
value that only the audit finds, or that the policy leaves unread, is refused there with its
escapes as it is without them.

A **number slot** is the label slot of a JSON number inside a data object (tool-call arguments,
tool inputs, input examples, Anthropic `metadata`) or a schema value (`enum`, `const`, `default`,
`examples`). An
integer, or a float with an integral value, is read as the integer's decimal text
(`base.number_text`: `612345678.0` reads as `612345678`). The slot writes the number back only
when its text changes, and then as a string, so a number holding a detected value leaves as the
placeholder string (`"[PHONE_1]"`) and every other number leaves as written, type included.
Floats with a fraction, NaN, infinities and booleans are never slots (slice 26). Restoration
does not change: a placeholder the model writes in a tool call comes back as a string.

Slot order is part of the contract, because placeholder numbering follows it. The order is
always: system content first, then messages in array order, and inside a message its name and
then its parts in array order, then tool definitions, their input examples, output schemas,
schema values and custom tool grammars (so adding a tool does not renumber the conversation), then
the request's stop sequences, metadata and prompt cache key last. Schema values come after every
description, so the slots of a request without them are unchanged. Inside tool-call arguments,
tool inputs, input examples, metadata and the objects of a schema value, each key comes right
before its value (a string, a number or a nested object), depth-first, keys in insertion order. A
key or a number that holds no detected value numbers nothing, so the numbering of a request changes
only when a key or a number holds a detected value.

The **tool restore policy** decides which tool calls of an answer receive real values in their
arguments (slice 27). It comes from `policy.tool_arguments` and is passed to every
`restore_response` and `stream_transformer` call; the argument is required, so no caller
restores every call by forgetting it.

```python
@dataclass(frozen=True, slots=True)
class ToolRestore:
    default: bool = True                      # True: restore; False: keep placeholders
    exceptions: frozenset[str] = frozenset()  # exact tool names that get the other
    def restores(self, name: object) -> bool: ...
```

A call to the tool `name` restores when `(name in exceptions) != default`. A call whose name is
missing or not a string restores only when nothing restricts restoration (`default` True, no
exceptions), so under any other policy it keeps its placeholders, which never leaks. A call the
policy does not restore reaches the client exactly as the provider sent it: OpenAI
`function.arguments`, `custom.input` and the legacy `function_call.arguments`, Anthropic
`tool_use` `input`. The text, refusals, the audio transcript, the `stop_sequence` and the other
calls are restored as usual. In an OpenAI stream a call is decided once, at its first non-empty
argument text, with the concatenation of the `name` strings its deltas carried until then (a
delta's name is read before its arguments); a name arriving later is ignored, and an undecided
call's empty fragments pass unchanged. In an Anthropic stream the name comes in
`content_block_start`. An unrestored call gets no `StreamRestorer`, so nothing of it is held
and its events pass as received. `restore_response` returns the number of calls it left as
received, and a stream transformer exposes the running number as `unrestored_tool_calls`; the
proxy logs it. The client sends such placeholders back in the next request, where they become
`LITERAL` entities (§4.4): the gateway keeps no state to recognise them.

### 6.1 What is processed

| Content | Request (pseudonymise) | Response (restore) |
|---|---|---|
| System prompt and message text | yes | yes |
| Tool results | yes | n/a |
| Tool-call arguments (OpenAI `arguments`, Anthropic `tool_use` input) | yes: parse the JSON, process every key, string value and number (keys and numbers as label slots, §6), serialise with `json.dumps(obj, ensure_ascii=False, separators=(",", ":"))`; if parsing fails treat the raw string as text | for a call the tool restore policy restores (§6): `restore(..., json_escape=True)` on the raw JSON string, or plain `restore` on every key and string value when the API delivers a parsed object, never merging two keys; a number replaced in the request comes back as a string; a call it does not restore is passed through with its placeholders |
| Message names (OpenAI `messages[].name`, except for the `function` role, where it names the function) | yes | n/a |
| Tool definitions | with policy `tool_definitions` (default on): the strings under a `description` key, and in each tool's schema (OpenAI `function.parameters` and legacy `functions[].parameters`, Anthropic `input_schema`) the `title` and `$comment` strings, and as label slots the strings and numbers under `enum`, `const`, `default` and `examples`, with the keys of the objects in there (slice 47), following only the keywords that hold subschemas; names, property names and every other keyword are never changed | n/a (a placeholder the model emits from an `enum` or an example is restored with the tool call or the text holding it) |
| Grammars of custom tools (OpenAI `tools[].custom.format.grammar.definition`) | with policy `tool_definitions`: read as written and without regular expression escapes, never changed; a detected value makes the request malformed (§6) | n/a |
| Tool input examples (Anthropic `input_examples`) and output schemas (OpenAI `response_format`, Anthropic `output_config`) | with policy `tool_definitions`: every key, string and number of the examples (keys and numbers as label slots, pseudonymised); in the output schemas, the strings under a `description` key, the `title` and `$comment` strings, and as label slots the strings and numbers under `enum`, `const`, `default` and `examples`, with the keys of the objects in there | n/a |
| Stop sequences (OpenAI `stop`, Anthropic `stop_sequences`) | yes | yes: Anthropic `stop_sequence`, in the response and in the stream's `message_delta` |
| `metadata` (OpenAI, Anthropic) and OpenAI `prompt_cache_key` | yes: each metadata key (a label slot, pseudonymised) and its value; Anthropic's also numbers and nested objects, and a `metadata` that is not an object is a malformed request (slice 47) | n/a |
| Other keys (schema property names, `$defs` names, keywords, message fields, provider options), and numbers outside the objects above (`max_tokens`, `seed`) | never changed; a detected value in one makes the leak audit reject the request (§8) | n/a |
| Model reasoning with provider signatures (Anthropic `thinking`, `redacted_thinking`) | passed through unchanged | passed through unchanged (the user sees placeholders in reasoning; changing it would break the signature on the next turn) |
| Images, audio, documents, files | rejected by default (policy `unsupported_content: block`); `pass` forwards them unchanged | n/a |
| End-user identifiers (`user`, `safety_identifier`, `metadata.user_id`) | removed by default (policy `strip_user_identifiers`); without it, forwarded as they are, and so is a string under a `user_id` key at any depth of Anthropic `metadata` | n/a |
| End-user location (`user_location` of OpenAI `web_search_options` and of Anthropic tools) | removed by default (policy `strip_user_location`) | n/a |
| Citations and audio transcripts of earlier answers (OpenAI `messages[].annotations` and the `transcript` of `messages[].audio`, the `citations` of the Anthropic `text` blocks the dialect walks) | removed, under every policy (slice 41): an `audio` object keeps only its `id`, and an `audio` that is neither an object nor null, or whose `id` is not a string, is a malformed request | citations untouched: they point into the provider's sources (web pages, documents `pass` forwarded unchanged); the audio transcript restored (above) |
| Log probabilities, usage, ids | untouched | untouched |

### 6.2 Supported endpoints in v1

| Route | Dialect | Upstream default |
|---|---|---|
| `POST /v1/chat/completions` | `openai_chat` | `https://api.openai.com` |
| `POST /v1/messages` | `anthropic_messages` | `https://api.anthropic.com` |
| `POST /v1/messages/count_tokens` | `anthropic_messages` (request side only) | same |

`count_tokens` is request side only: its body is pseudonymised like a message request, a
`stream` field in it is not honoured, and a successful answer, which holds only token counts, is
returned unchanged. Its error answers are restored like those of any other route.

Any other path returns 404 unless it is listed in `passthrough_paths` as
`"<upstream> <METHOD> <path>"`, for example `"anthropic GET /v1/models"`, which forwards it
unchanged to that upstream. A method and path may appear in only one entry, so that the path
alone names the upstream. The path is made of non-empty segments of letters, digits and
`-._~!$&'()*+,;=:@`, with no `.` or `..` segment: requests match on their decoded path and are
forwarded with the entry's path, and only a path that needs no escaping is the same text in both. Unknown endpoints are never forwarded by default, because an endpoint
the gateway does not understand cannot be pseudonymised.

Errors the gateway answers itself use the error shape of the route's dialect; a passthrough
entry uses the dialect of its upstream. A request that matches no route gets the Anthropic shape
when it carries an `anthropic-version` or `x-api-key` header, and the OpenAI shape otherwise.

The route path is appended to the upstream's `base_url`, which may end in a base path (§7). The
routes the client sees do not change: with `base_url: https://<resource>.openai.azure.com/openai`,
`POST /v1/chat/completions` is forwarded to
`https://<resource>.openai.azure.com/openai/v1/chat/completions`. Likewise Claude in Microsoft
Foundry serves the Messages API under `/anthropic/v1/`, so its `base_url` is
`https://<resource>.services.ai.azure.com/anthropic`.

## 7. Proxy

- Starlette application, `httpx.AsyncClient` for the upstream, `uvicorn` to serve.
- The gateway holds no provider credentials by default. It forwards the client's request
  headers that are on an allow list, unchanged and in order (`proxy/headers.py`, slice 40):
  `authorization`, `x-api-key`, `api-key`, `content-type`, `accept`, `user-agent`,
  `idempotency-key`, `x-client-request-id`, the names starting with `anthropic-`, `openai-` or
  `x-stainless-`, and the names in `upstreams.forward_headers`. Letter case is ignored. Every
  other request header is left out, so the headers an authenticating proxy in front of the
  gateway adds under its own names (cookies, user names and emails, client addresses, access
  tokens) never reach the provider. The filter reads names only: a value the proxy writes into
  a forwarded name, such as its own token in `Authorization`, is forwarded (threat model,
  residual risk 10). The request log line counts the headers left out (`dropped_headers`).
  The upstream client the gateway builds keeps no cookies, so a cookie a provider sets on one
  answer is never sent with a later request, another user's included. Transport headers are
  never forwarded, whatever the configuration says: hop-by-hop headers, the headers named in
  `connection`, `host` and `content-length`, and `accept-encoding`, because httpx negotiates its
  own. Response headers are returned as received, except hop-by-hop headers, `content-length`
  and `content-encoding`.
- Request flow: check the query string → parse JSON → `prepare_request` → engine (in a worker
  thread, with `labels=prepared.labels()`, `identifiers=prepared.identifiers()` and
  `tool_names=prepared.tool_names()`) → write slots → leak audit (in a worker thread, §8, with
  `model` compared whole) → forward →
  restore (whole body, or stream transformer, under the tool restore policy, §6) → respond. The
  request log line counts the tool calls the policy left as received (`unrestored_tool_calls`). A `MalformedRequestError` from
  `apply`, two keys of one object that would become the same or a detected value in a grammar, gives
  400 `malformed_request` like one from `prepare_request`; any other exception while pseudonymising
  gives 500 `pseudonymization_failed`. Nothing is forwarded in either case.
- **Query string** (`proxy/query.py`, slice 47). On the routes the gateway pseudonymises, a query
  string is forwarded, as written, only when each of its parts between `&` is `api-version`
  (Azure OpenAI) or `beta` (older Anthropic SDKs), `=`, and 1 to 64 ASCII letters, digits, `.`,
  `-` or `_`. Any other gives 400 `unsupported_query` before the body is read, with a message
  that names no parameter, and nothing is forwarded. Neither the engine nor the leak audit reads
  the value of a listed parameter (threat model, residual risk 9). A passthrough route forwards
  its query string unchanged: the operator lists it as carrying no customer data.
- **Upstream URL.** A request for path `P` is forwarded to `{base_url}{P}`, followed by the
  client's query string, checked as above. `base_url` may end in a base path, for providers that
  serve the API below a prefix (Azure OpenAI serves it only under `/openai/v1/`). Configuration
  validation makes plain concatenation exact, so that `{base_url}{P}` is the URL httpx sends: no
  query, fragment, credentials, whitespace or trailing slash; path segments non-empty, in RFC 3986
  path characters, with `%XX` escapes sent as written; no `.` or `..` segment, plain or
  percent-encoded, because httpx or the upstream would resolve it. The full rules are in
  [plan/slice-04-config-and-dictionary.md](plan/slice-04-config-and-dictionary.md).
- Upstream error responses (status ≥ 400) are passed through with `restore` applied to string
  values and keys of the JSON body, because providers sometimes echo request content in error
  messages. Unresolved placeholders are counted in keys as well as in string values. An error
  sent inside a stream (an OpenAI chunk holding `error`, an Anthropic `error` event) is restored
  the same way, without counting; text a stream restorer holds stays held until the stream
  ends.
- **Fail closed.** Any exception between parsing and forwarding results in an error response in
  the dialect's error shape and nothing is forwarded. Any exception while restoring a
  non-streamed response results in a 502; the un-restored body is never returned as if it were
  correct. A failure in the middle of a stream ends the stream: the client sees it truncated,
  and text the stream restorer still holds is never sent.
- **Streams are always closed.** However a streamed response ends (completion, a failure, the
  client going away, or the request task being cancelled), the upstream response is closed, so
  the provider stops generating, and the request is logged once, when the stream ends.

### 7.1 Logging rule

No log line, metric label, exception message or trace attribute may contain request or response
text, a surface, or a mapping. Logs carry counts, entity types, durations, status codes and
request ids. This rule has a test: a request with known synthetic values is sent through the
proxy with DEBUG logging and the captured log output must not contain any of the values.

Third-party loggers are part of the rule. `aliasgate serve` disables uvicorn's access log,
which would print every path and query string, and keeps the `httpx` and `httpcore` loggers at
WARNING or above, because they log upstream URLs (with the client's query string) and headers.
Exceptions are logged by class name only, and the JSON formatter never renders a traceback.

## 8. Safety checks (`audit.py`) and metrics (`metrics.py`)

| Check | When | On failure |
|---|---|---|
| **Outbound leak audit**: for every non-`LITERAL` entity in the mapping whose key length is ≥ `min_propagation_length`, no **string value, no key and no number anywhere in the outbound body** (not only the slots; a number as `json.dumps` writes it, never a boolean), nor a decoded form of one that holds escapes, encodings, invisible characters, characters written in another form or backslashes before punctuation or a space (§4.6, §4.7), which holds no invisible character and reads those characters as ASCII, contains it, either by the propagation pattern of §4.3 step 3 (whole-term boundaries, case-insensitive) or by its key, with the same boundaries, in the NFKC-normalised, case-folded string; a `capitalised` entity only by a match of the pattern that starts with an upper-case or title-case letter. The string value of the top-level `model` is compared as a whole value instead: it holds an entity only when its key equals the entity's key | after the slots are written, before forwarding | reject with 500 `leak_audit_failed`, nothing is forwarded, metric `aliasgate_leak_audit_failures_total` |
| **Unresolved placeholders**: tolerant matches in the response not present in the mapping | after restoring | pass through unchanged, metric `aliasgate_unresolved_placeholders_total` |

The audit searches both ways because the two notions of "the same value" differ. The term
pattern uses simple case folding, so it misses variants that share the entity's key: `STRASSE`
for `Straße`, a decomposed `é`, full-width letters. Propagation misses them too, so the audit
rejects such a request instead of forwarding it. The pattern also matches some values whose
keys differ, such as `İvan` for `Ivan`, and those are reported as well. A combined alternation
of all entities decides in one pass per string whether anything leaked; each entity is
searched on its own only to count a failure. The audit is on by default (`policy.leak_audit`).

The audit also searches the readings the dialect reports (`audit_outbound(..., readings=
prepared.readings())`, slice 47): the grammars of custom tools without their regular expression
escapes, some of which no decoded form reads (`\s`, a backslash before a character that is not ASCII).

The top-level `model` is compared as a whole value (`audit_outbound(..., whole_fields=
("model",))`, slice 24). The model id is the same whatever the text says, so a detected word
inside it (`claude` in `claude-sonnet-5-5` when the text says `You are Claude`, or the account's
organisation in a fine-tuned id) tells the provider nothing about the text, and searching it
only rejected such requests. A `model` equal to a detected value (`"model": "Juan Pérez"`) is
still rejected. A `model` that is not a string, and a `model` key anywhere else, are searched as
every other value; the key `model` itself is searched like every key.

A `capitalised` entity (a common word that is a person's name word nobody detected, §4.3 step
2b) is found only by its term pattern, at a match that starts with an upper-case or title-case
letter, as propagation replaces it. Its key is not searched in the folded text, which would
report the lower-case common word that the gateway leaves in place on purpose (`la mesa`). So a
decomposed accent or full-width letters in such a word are not caught; these words were not
entities at all before person name linking. A lower-case eligible name word (`capitalised=False`)
is audited like any entity, both ways. The term alternation may include capitalised entities as
a pre-filter; the key alternation leaves them out, and the per-entity check decides. Both
searches use the whole-term boundaries of §4.3 step 3, so `Don't` is not reported for an
entity `Don`.

Metrics live in a registry per application and are served at `GET /metrics` when
`metrics.enabled` (the default), on the gateway's port. Every label value is chosen by the
gateway: routes (`unknown` for an unrouted request), status classes, outcomes, error codes,
detector names and entity types from the configuration. None is taken from a request.

| Metric | Type | Labels |
|---|---|---|
| `aliasgate_requests_total` | counter | `route`, `status_class`, `outcome` |
| `aliasgate_entities_total` | counter | `entity_type`, `source` |
| `aliasgate_unresolved_placeholders_total` | counter | `route` |
| `aliasgate_leak_audit_failures_total` | counter | `route`, `entity_type` |
| `aliasgate_rejections_total` | counter | `route`, `code` |
| `aliasgate_detection_seconds` | histogram | `detector` |
| `aliasgate_request_overhead_seconds` | histogram | `route`, `phase` (`pseudonymize`, `restore`) |
| `aliasgate_detection_cache_total` | counter | `result` (`hit`, `miss`); only with a cached detector |

`outcome` is `ok`, `rejected` (the gateway refused the request: invalid input, policy, the
leak audit), `upstream_error` (the provider answered an error, failed or timed out) or
`gateway_error` (the gateway failed). `rejections_total` counts every error response the
gateway produced itself, by its error code. Every response carries `x-aliasgate-entities`,
the number of entities in the request's mapping, which is the number of distinct placeholders,
variants included (0 when nothing was pseudonymised).

## 9. Configuration

One YAML file plus environment overrides (`ALIASGATE_` prefix, `__` for nesting), validated with
pydantic. Invalid configuration stops the process at start-up. Sections merge key by key, the
environment winning over the file; any other value, lists and mappings such as `ml.labels`
included, is replaced as a whole. The complete schema is specified
in [plan/slice-04-config-and-dictionary.md](plan/slice-04-config-and-dictionary.md). Upstream
base URLs may carry a base path (§7).

## 10. Decisions and rejected alternatives

| Decision | Rejected alternative | Reason |
|---|---|---|
| Per-request in-memory mapping | Persistent vault | Nothing reversible at rest; chat APIs resend history. Vault only needed for stateful APIs (backlog). |
| Numbered placeholders by first appearance | HMAC-derived ids | Shorter, readable for the model, no key to manage. HMAC ids become useful with a vault (backlog). |
| Typed placeholders | Realistic surrogates | Safe, auditable reversal. Surrogates opt-in later. |
| ASCII `[TYPE_N]` | `<TYPE_N>`, `{{TYPE_N}}`, `⟦TYPE_N⟧` | Angle brackets are stripped by HTML renderers, braces collide with templates, non-ASCII brackets tokenise badly and get normalised by models. |
| Variant placeholders for linked surfaces (`[ORG_1]`, `[ORG_1_B]`), letters by first appearance | One placeholder per entity, restored as its first surface; `[ORG_1B]`; one fixed letter per alias | Each surface restores to itself, so the round trip stays lossless and tool arguments keep the user's wording. `[ORG_1B]` reads as another number. Fixed letters would reveal how many aliases the dictionary holds and break the first-appearance rule. |
| Shorter forms of a detected person's name become variants of that person, replaced only where they start with an upper-case letter | Case-insensitive matching, or no replacement | Case-insensitive matching turns common words that are also names into placeholders (`la mesa` next to `Pedro Mesa`), and no replacement forwards the shorter forms (`Ms. Johnson`, `Sr. Pérez`). |
| Lower-case shorter forms are replaced too, unless the word is on a fixed list of common words (slice 17) | Capitalised forms only, every case, or a list of closed-class words only | Capitalised forms only forwards `thanks larry`; every case replaces `and` and `the brown box`; closed-class words only replaces `el repartidor rubio`. A gap in the list over-replaces and never leaks. |
| The distinctive words of an organisation's name and the name without its legal form become variants; legal forms, connectors, generic words and common words never stand for it alone (slice 19) | Every word, the first distinctive word only, or common words where capitalised | Every word replaces `Logistics` everywhere; the first word only forwards `Ledesma` of `Albarrán y Ledesma S.A.`; capitalised common words replace sentence starts. A gap in the generic list over-replaces and never leaks. |
| Contextual detectors never report a role word on its own, and the role words are common words (slice 23) | The audit skipping protocol words; dropping the role-word spans only; dropping every string the request forwards unchanged | The audit is the last check before forwarding and stays exact. Dropping spans only leaves names that hold a role word (`User Group Ltd`), whose variant `user` the audit finds in a role. Dropping the model, tool and property names would forward a name that only the ML layer finds when it is also such a name. |
| A request's identifiers are never lower-case forms of a name, contextual detectors never report a tool name written with an underscore, and the audit compares `model` as a whole value (slice 24) | Renaming property names and `required` entries; dropping every span equal to an identifier (backlog §17, option C); dropping any tool name; a contextual detector never reporting a word of the model's name; leaving each word to the allow list | Anthropic refuses schema property keys outside `^[a-zA-Z0-9_.-]{1,64}$`, so a property cannot become a placeholder. Each kept rule forwards only words the request already sends unchanged: a lower-case identifier word, a tool name that no person's name can be, a model id that does not depend on the text. Dropping spans equal to identifiers would forward a name found only by the ML layer that is also a property name; any tool name would forward a tool called like a person; skipping the model's name would forward a person called Claude. |
| A URL absorbs every span that overlaps it, of any detector, directly or through other spans (slice 25); the spans it absorbs, but literals and ML spans, stay entities without an occurrence (slice 44) | Bringing back the spans inside a URL that loses an overlap; merging every partial overlap of every type; keeping only the secrets inside a URL | With `URL` enabled the operator asked for URLs to be replaced, and a URL that loses forwards the values inside it. A value found by its context inside a URL (a password, a `?api_key=` value, the SSN of `?ssn=`) was sent when written again: 64 of 64 requests of the probe and 16 of its 24 controls with `URL` enabled, none after slice 44; the secrets alone left the SSN out. Bringing them back still forwards the rest of the URL, and part of a value the URL beats (`612 345 678` after `/call/+34`). Merging everything would change the ML and dictionary results in every text. |
| A number holding a detected value in tool-call arguments, tool inputs, input examples and schema values becomes the placeholder string; integers and integral floats are read; the audit searches every number of the body (slice 26) | Rejecting such requests; reading floats with a fraction; restoring the number's type in the answer | Rejecting would block every later turn of a conversation whose history holds an id the rules take for a phone number or a card (about four in ten random 9- or 10-digit integers, one in ten 13- to 19-digit ones). The digits after a decimal point pass the Luhn check one time in ten, so reading them would replace vector and coordinate values. Restoring the type needs per-entity provenance in the mapping and quote handling in the stream restorers, and string values come back as strings today. |
| A per-tool restore policy: a default (`restore` or `placeholders`) and exact-name exceptions; a call the policy does not restore keeps its placeholders (slice 27) | A deny list only; glob patterns for tool names; rejecting the answer or dropping the call | An allow list makes a tool added later start protected; a pattern can cover tools nobody meant; placeholders already keep the values from the tool without ending the conversation, while a dropped call leaves the model waiting for a result. |
| Every text is read as written and with its JSON escapes decoded, up to eight levels; a value found in either form is replaced in the text as written and gets the decoded surface; the audit searches decoded forms too (slice 28) | The decoded form only; one level; decoding only texts that parse as JSON; restoring the form as written | The decoded form only loses what a backslash in a path or in code hides (`C:\Users\bob`); nested documents need more than one level, and the cap keeps a chain of `\u005c` from costing the square of its length; a document cut into a string (a truncated tool result, JSON inside prose) does not parse; the decoded surface makes the plain and the escaped value one entity. |
| Percent escapes and HTML character references are decoded with JSON escapes, in the same decoded form and levels; a `+` is a space only in a percent-encoded level; the rules read every Unicode space as a space; a `URL` keeps its encodings in its surface (slice 29) | A decoded form per encoding; quoted-printable and base64; `+` as a space everywhere, or in any text with an `=`; the surface as written | One form costs one more detection, not three, and decodes mixed nesting (`%5Cu00e9`); `=XX` and base64 would give a second form to most code and long words; a `+` outside a percent-encoded text is usually a `+` (phone numbers, `C++`), and base64 secrets and PEM blocks hold both `+` and `=`; a URL's escapes are part of what it means (`a%2Fb` is not `a/b`), while for any other value the decoded surface makes the plain and the encoded value one entity. |
| Every rule reads the Unicode hyphens as `-` and the rules for numbers the dashes too; an IBAN has a hyphen before every group or none; a hyphen stops a card or an SSN only next to a digit; terms, propagation and the audit match any hyphen or dash where the surface has one; keys read every hyphen and dash as `-` (slice 30) | Every rule reading the dashes; the rules only; one entity per form; an optional hyphen before each IBAN group; today's card and SSN lookarounds | A dash glued to a word is punctuation in prose (`team—support@example.com—for`) but a separator between digit groups; the dictionary is the operator's own list and propagation and the audit must find what detection finds; the same value written two ways should be one entity; the optional form took one UUID in 200 for an IBAN; with the old lookarounds, reading a dash as `-` would have lost `Visa–4111111111111111`. |
| Every default ignorable code point of Unicode is removed in the decoded form; surfaces keep them, so a value restores as written; keys and term patterns ignore them (slice 31) | All of them but the variation selectors and U+200D, which emoji use; the six characters of backlog §16; surfaces and restored values without them | They are Unicode's own list of what renders as nothing, and a value must not get through because of a character nobody sees: the reproduction forwarded 668 of 736 requests, the prototype 16; the emoji exception would leave a value with one of them inside, and the six would leave the direction marks that chat apps put around phone numbers; the gateway should hand back what it was given, and in Persian, Indic scripts and Japanese names these characters spell the word. Cost: a text with one, an emoji included, runs every detector twice. |
| A phone number is searched window by window in every run of digit groups that the matcher does not report whole; the rules for numbers also read each dash as a space; overlapping rule spans of numbers become one span (slice 32) | Not searching a run written as one number with thousands separators; reading the hyphen as a space too; keeping the overlap resolution for them | The matcher drops a phone number that shares a candidate with other digits: the reproduction forwarded it in 2,096 of 5,152 requests, the prototype in none; an amount that loses nine digits to a placeholder is a utility cost, a phone number sent is a leak; a hyphen joins the parts of one code (slice 30) while a dash between two numbers separates them; only one of two overlapping values can win the resolution, so the other is sent in part. Cost: numbers of ten digits or more grouped in threes often hold a valid Spanish number (2,238 of 4,000 random amounts); a text made of digit groups takes up to about 1.5 s more per 40,000 characters. |
| The 670 decimal digits of other scripts, the full-width forms, the mathematical letters and digits, the letterlike letters and the Latin ligatures are read as ASCII in the decoded form, the full-width punctuation in every text; surfaces keep them, so a value restores as written; keys and term patterns read them as ASCII (slice 33) | The digits only; every character whose NFKC form differs; the full-width punctuation only in a text that holds a letter or a digit of the table or `＠`; one entity per form; surfaces read as ASCII | The provider's model reads these forms as the value, and the checksums and patterns of the rules read ASCII only: the reproduction forwarded 288 of 372 requests, the prototype none; the digits alone would leave 80 (identity numbers with a full-width or mathematical letter, names, an email with `＠`, a ligature); the table holds the forms people type and paste and nothing that reads differently once folded (`1º`, `…`); punctuation read only next to a letter would leave a term written with full-width dots; the gateway should hand back what it was given. Cost: a text with one, a Chinese or Japanese text with full-width punctuation included, runs every detector twice. |
| A `+` between two letters or digits is also a space inside a URL query or a form body, whatever the level holds; such a value keeps its `+` in its surface and a placeholder of its own (slice 34) | The value of any `key=`; only after a `?`; every `+` between two letters or digits; one entity for the `+` form and the plain one | That is where form encoding defines `+` as a space: the reproduction forwarded 320 of 320 requests, the prototype the 32 written in prose; the `key=value` pairs of logs hold `+` that are not spaces (`user=ana+billing@…`); a form body without `?` is common in logs (64 left by the query alone); base64 secrets and PEM blocks hold `+`, and reading them as spaces would restore a key broken; a URL in the answer must keep its `+`, which one entity would lose when the plain form came first. Cost: a text whose query or form body holds such a `+` runs every detector twice. |
| The dialect reports the key of each value inside an object, and the rules read a US SSN without hyphens in a value whose key names an SSN: the key holds an SSN keyword, or its words hold `ssn`, `ssns` or `social security` (slice 35) | A request-wide keyword; also the keys of a taxpayer number (`tin`, `tax_id`); only exact keys; any key above the value | The key is the context a reader sees: the reproduction forwarded 574 of 574 requests, with or without ML, the prototype only the 42 in tool schemas, which stay; a request-wide keyword would turn every nine-digit number of an agent with an `ssn` property into an SSN; a TIN is also an EIN, and an ITIN fails the SSN check; exact keys miss `customer_ssn` and `socialSecurityNumber`; a key above the value would take every number under an object named like an SSN. |
| The rules for numbers also read a `+` between two letters or digits as a space, phone numbers only between two digits and in a number that starts with a plus sign; term patterns (dictionary, propagation, audit) accept a `+` between words; the decoded form, surfaces and keys do not change (slice 36) | The decoded form; every phone number; no phone number; only the value of a `key=`; the `+` read as a hyphen for the SSN; the dictionary alone | The reproduction forwarded 48 of 48 requests (40 with ML), the prototype none; a `+` read in the decoded form changes surfaces and would break a PEM key; sums of three or four three-digit groups often read as phone numbers (635 and 1,119 of 2,000), while check digits keep sums out of the other rules but one card in ten; an SSN read with hyphens would take 89% of sums grouped 3-2-4; the audit must find what detection finds. Cost: the rules for numbers run once more on a text with such a `+`, twice more on one that also holds a dash, the phone search once more on a text with one between two digits. |
| An email, a secret or an IBAN that a span of a higher layer cuts absorbs it, the cut judged against the lowest-ranked span of the type, and the absorbed span stays an entity without an occurrence; a span that covers the whole value wins (slice 37) | The email and the secret alone; every rule type; always absorbing, as a URL does; comparing with the first span of the type; dropping the absorbed span | The reproduction forwarded 40 of 40 requests, with or without ML, the prototype none: a dictionary term inside an address or a key won and the rest was sent; these are the rule values that hold words (`GB82 WEST …` too); a term that covers the value forwards nothing and keeps the operator's type and alias variant; the other rule values hold no word, and their overlaps with each other are merged since slice 32; a term typed as the value (`EMAIL`) inside it would win against the first span of the type; on `main` the term was an entity, so the audit rejected a request that sent it alone in a field it does not read. |
| An IBAN of one of the 89 registry countries has its country's length and is cut at it whatever letters or digits are glued after it, an IBAN of any other code keeps the range of 15 to 34 characters; a secret or an email absorbs a value of the rules of another type that cuts it or that it cuts, and the absorbed value, and every span the resolution would have replaced without that, stays an entity without an occurrence (slice 38) | Rejecting the codes outside the registry; adding the lengths of the 22 countries that use IBAN-like numbers outside it; finding a glued IBAN only within the 35 characters the pattern read before; absorbing only when the email or the secret loses; an `IBAN` pass of its own | One word in 97 after an IBAN passes the mod-97 check, so the IBAN took it, and the rest of an address, a key or a name after it was sent; with the country's length alone an IBAN glued to a word was never found, and with the old window not when the word was long (`… 1332Beneficiario`). Rejecting other codes would send those account numbers whole, and their lengths come from a less authoritative list. The leak probe forwarded 48 of 48 and 72 of 72 requests on `main`, none on the prototype, with false positives on random tokens as on `main`; six of the nine glued forms are those where the email or the token wins. On `main` the IBAN that won was an entity, so the audit rejected it alone in a field it does not read, and with the ML layer so was a name inside the address that a number beat (decided after the security review). The numbers that cut an IBAN are merged with it since slice 32. |
| Propagation blanks its own occurrences in the decoded form of a text and searches it again until a pass finds nothing new; texts without a decoded form are searched once (slice 39) | One extra pass; widening a propagated occurrence to the end of its decoded word | The blanked form held the detected values only, so a value glued once decoded to an occurrence only propagation found (`bob%41lice`, `López%51uintanova` with `López` a variant) was readable after the replacement; the leak audit rejected such requests (32 of 32 in the leak probe). No search found a text needing more than one productive pass, but the fixed point costs one confirming pass and needs no proof; widening would replace text that is no value. |
| Citations and audio transcripts of earlier answers are removed from requests, under every policy (slice 41) | Pseudonymising their strings; rejecting them as uninspectable content; forwarding them | The engine never read them, so a value only there was sent (56 of 56 citation requests and 4 of 4 transcript requests in the reproductions) and a value also in the text made the audit reject the request (56 of 56, 4 of 4). OpenAI's request shape has no `annotations` and holds only `id` in `audio` (so the audio's `data`, which the gateway cannot read and an application could fill with speech of its own, goes too), and a placeholder makes no valid `url`; a pseudonymised `cited_text` could disagree with a document `pass` forwards unchanged; rejecting them would answer 422 to every conversation with web search. Removing an optional field cannot make a request invalid. Cost: the model no longer sees which source an earlier answer cited. |
| Python | Go or Rust | The detection ecosystem (GLiNER, Presidio, transformers) is Python. Detection dominates latency, not the proxy. |
| Starlette + httpx | LiteLLM plugin only | Independent correctness; adapter possible later. |
| Reject unknown endpoints and uninspectable content | Forward unchanged | Fail closed is the only safe default for this product. |
| The upstream client keeps no cookies (slice 40) | httpx's cookie persistence, the default of a client | One client serves every user, so a cookie a provider set on one user's answer (a CDN cookie) went with every later request, and the provider could link users with separate keys. |
| Forward only the request headers on an allow list, plus the names the configuration adds (slice 40) | Forwarding every header but the hop-by-hop ones; a list of headers to block | The gateway runs behind an authenticating proxy, which adds the user's cookie, email, name, address and access token to every request: all 18 such headers tried reached both providers. A block list leaks the headers of every proxy nobody listed. |
| A URL's password is a `SECRET` up to the last `@` of its run, and the `EMAIL` it forms with the host is dropped (slice 42); the user may hold an `@` followed by a host's characters, every URL of a run also gives the password a URL parser reads, and the email is kept after a port-like start (slice 44) | A URL parser's userinfo, which ends at the first `/`, `?` or `#`; the email rule alone; an `@` in the user only when it is an email address; any characters after a user's `@` | People paste a failing connection URL to ask why it fails, often with a `#` or `/` written unescaped in the password, which a parser would cut. The email rule missed every host without a dot (`localhost`, a container's name) and took the host with the password. A user with an `@` (an SMTP address, Azure's `app@myserver`) left the password in the text, and a URL with another `@` after its host left the password alone unfound: both were sent (slice 44's probe), and no third-party file gained a span. |
| A value is a `SECRET` by the name of its field in a text or by its key: the names of passwords, secrets, the listed keys and tokens, `pwd`, `Authorization` and capitals ending in `_TOKEN`; an unquoted value only with a digit or a symbol; never a placeholder or the exact name of a secret; the values a secret covers stay entities (slice 43); in XML, an element named so, whatever its attributes, prefix or CDATA, or by a `key` or `name` attribute, but a documentation `param`; after an `Authorization` name, letters count quoted and under a key, and from 16 letters unquoted or alone (slice 45) | Every value after a name; any `*_key` or `*token`; `pass`, `auth`, `credentials` and Spanish names; a value that names a secret is one too; in XML, the element without attributes only; after a scheme word, letters unquoted at any length, or never; a word of letters alone always a scheme word | The reproduction forwarded 120 of 120 named and 714 of 714 keyed requests, the prototype none. In code, an unquoted value after `password:` or `token =` is a type, a docstring or a variable: 354 spans in third-party code, 21 with the filter, and propagation would replace `str` or `The` everywhere. Any `*_key` added 59 spans and any `*token` 101, the special tokens of tokenizers (`unk_token="[UNK]"`). A tool whose schema names a property `password` would fail the audit whenever a call sent the word as the value. The audit of 2026-12-12 found `<password type="string">`, WS-Security's prefixed element and `Token <letters>` sent, the last against slice 43's spec: 176 of 176 requests of slice 45's probe, 8 after it (unquoted, under 16 letters). Sixteen is slice 42's minimum for `Bearer`; prose after a scheme word (`Bearer tokens are sent`) stays. On vendor XML files the `name` forms added 24 spans, all .NET documentation comments (`<param name="token">The token…</param>`), none once a `param` of several words is left out; Struts 2's one-word `<param name="password">` is read. Azure's `SharedAccessSignature` is the one known scheme word of 16 letters or more. |
| A key names an SSN or a secret when it does as written or decoded as a text is read (§4.6); a secret is read under every reading that names one; `names_ssn`, `names_secret` and the scans of names in a text stay as written (slice 46) | The decoded key only; the key as written only; a secret read under the decoded key only when it names one; `names_ssn` and `names_secret` reading both forms; NFKC as well; reading each distinct key once per request | The provider's model reads `ｓｓｎ` or `api%5Fkey` as the key: the reproduction forwarded 480 of 480 SSNs and 378 of 504 secrets under keys in eight forms, the prototype none. The decoded key alone loses `ssn\u200bnumber`, whose words join once the invisible character goes. The predicates also read the field names of a text, which is already read decoded. NFKC would read keys and texts differently. Reading each key once changes the `KeyedDetector` contract, and the cost it saves, a long key times the values under it, was there before (backlog §11). Of about 10 million keys of third-party JSON files, none names an SSN or a secret decoded and not as written. Read under the decoded key only, a key whose two readings name two secrets sent values `main` replaced (the security review: `password` followed by `Authorization` in full-width letters). |
| The query string of a pseudonymised route holds listed parameters only, and any other is refused with 400; a detected value in a custom tool's grammar is refused with 400; Anthropic `metadata` and the keys of the objects inside a schema value are read as data (slice 47) | A setting that adds parameters; leaving unknown parameters out, as headers are; auditing the decoded query; replacing a value in a grammar, or leaving it to the audit; removing every `metadata` key but `user_id`; reading the schema property's name as the key of its values | A value only in one of these four was sent with HTTP 200: 59 of 59 requests of slice 47's probe, none after it. The values of an added parameter would be sent unread. A header is added by a proxy the client does not see, so it is left out; a query parameter is written by the client, which can act on the error. A placeholder in a regular expression is a set of characters, so the grammar would silently accept something else. 489 third-party JSON schemas gain no detection from their keys; 1 of 7 third-party Lark grammars is refused, for a terminal `TOKEN: /…/` read as a secret. A `default` under a property named `token` is often a word (`none`, `auto`), so reading the property's name needs its own measure. |
| A batch with a backslash before ASCII punctuation or a space is read twice, as it is and without those backslashes, and the two results are united: every range either replaces is replaced and every entity of either is searched for; a value restores without its backslashes (slice 48) | Removing them in the one decoded form; a third form whose spans join those of the other two before or after the overlaps are resolved; patterns of propagation and the audit that accept backslashes; punctuation only; the surface as written | The probe forwarded 112 of 120 requests, none after it. Every other design sent values that were replaced before. In one decoded form, `\nQuintanova\_x` has no whole word. With a third form resolved together or joined after resolving, a term, a placeholder, a longer address or a model's shorter span of the third form cut a value that detection or propagation had replaced, or took its entity away: two security reviews found such cases by reading, where a fuzz of 140,000 texts had not. Patterns that accept backslashes took exponential time on a run of them. Two whole readings lose nothing by construction. A shell's `Ana\ María` is the same mechanism. A surface with its backslashes would make a tool write to `vidal\_ortiz@example.org`. |
| A run of one to three `_` bounds a word unless a letter or a digit stands beyond it, and a longer one always does; a `_` ends an email address; the fields of a text are read again without Markdown's marks, which only adds values; a text where a `_` touches a detected value is searched with the detected values masked (slice 49) | `_` never a character of a word; marks asked for on both sides; removing the marks in the decoded form of §4.6, or a second reading of the batch as §4.7; an unquoted value with its marks | The probe forwarded 104 of 104 requests with emphasis and 104 of 104 with a marked password, none after it. A placeholder inside an identifier breaks code, and a tool named so could not be sent. `_Ana María López and Juan_` has a mark on one side of each name. Marks are in most texts a model writes, so a second reading of the batch, the ML layer included, would cost most requests twice. A secret `**x**` was not found where `x` is written alone, and gave a tool call the stars. In `12345678Z_Quintanova` the name is a word on its own once the number is replaced, and the audit would refuse the request. |
| A detected or known value that another one cuts is joined with it into one value over both, typed as the one that covers the whole or else as the first in the order of the layers; every member stays an entity; a rest of titles, particles, legal forms or connectors is no cut; the algorithm of §4.3 does not change, and a second reading with the joined values is united with its result (slice 50) | The rest as an entity of its own; always the type of the highest layer; one more absorbing pass per pair of types; joining inside detection, name linking and propagation; numbering the joined values after the whole batch | The probe forwarded 48 of 48 requests, none after it. Slices 32, 37, 38 and 43 each closed a pair of types, and every new layer or term brought another. A rest as an entity makes entities of pieces (`Server`, `1111 1111 1111`) that propagation replaces all over the request and the audit refuses requests for. The first version joined inside the algorithm: its security review found four kinds of value that were replaced or refused before and were then sent, and that of the second, one more, joined before the result of §4.7 was finished. With the ML layer 16 of 2,040 corpus examples change: two names that were sent, and 14 where the model takes a word before the value with it. |
| A base path in `base_url`, followed by the request path unchanged | Rewriting paths per route, or one upstream URL per endpoint | One prefix covers the known case (Azure OpenAI's `/openai`), and `{base_url}{path}` can be checked at start-up. Per-route rewriting would be a second routing table to get wrong. |
