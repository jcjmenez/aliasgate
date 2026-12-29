# Changelog

All notable changes to this project are documented in this file. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project follows
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). Before 1.0.0, a minor version may
change the configuration or the command line.

## [Unreleased]

### Fixed

- A US SSN without hyphens, or a password, key or token, under an object key that names it
  reached the provider when the key was written with an escape (`api%5Fkey`, `&#115;sn`), an
  invisible character, or full-width or bold letters (`{"ｓｓｎ": "078051120"}`): the key is
  now read as a text is read, as written and decoded (slice 46).
- Three fields of a request reached the provider unread (slice 47). The keys of an object inside
  the `examples`, `default`, `enum` or `const` of a tool or output schema
  (`"examples": [{"ana.vidal@example.org": "approved"}]`) are now replaced and restored like the
  keys of a tool call, and an SSN without hyphens or a password under such a key that names it is
  replaced. Anthropic `metadata` other than `user_id` is replaced, keys and values, as OpenAI's
  is. A value in the grammar of an OpenAI custom tool, also with the escapes of a regular
  expression, no longer leaves (see Changed).
- A value written with a backslash before its punctuation or its spaces reached the provider, whole
  or in part: `vidal\_ortiz@example.org`, `078\-05\-1120` or `\(415\) 555\-2671`, as Markdown
  converters and regular expressions write them, and `/home/Ana\ María\ López`, as a shell does. Every
  text, every object key and every string the leak audit checks is now also read without those
  backslashes (slice 48).
- A dictionary term, an email or an IPv6 address between the `_` of Markdown's emphasis reached the
  provider (`_Ana María López_`, `__ana.vidal@example.org__`), and so did an email address before a `_`
  in the name of a file (`ana.vidal@example.org_2024.mbox`). A term inside an identifier
  (`cliente_quintanova_id`) stays as written (slice 49).
- A password, key or token reached the provider when Markdown's marks stood between its name and the
  value (`**Password:** …`, `**Password**: …`, `` `password`: `…` ``), or when a key's name was two words
  (`API key: …`, `Secret key: …`) (slice 49).
- A password written between marks (`Password: **…**`) was replaced with its stars, so the same
  password alone elsewhere was sent, and a tool call that used it got the stars. The marks now stay in
  the text (slice 49).
- A value that another one cuts was sent in part, and is now replaced whole with it (slice 50): a name
  or an address that the ML layer finds around a dictionary term or a secret (`Quintanova Ruiz` with the
  term `Quintanova`, `master_key: 4B Calle Mayor, Madrid`), a card or a phone number that starts inside a
  term (`Lote 4111 1111 1111 1111`), the second of two terms that share a word (`Ana María López`), an IP
  address after a card number, a phone number after a text shaped like a placeholder, and a value known
  from another text where a detected one starts or ends inside it (`Zq7v:Px3L.x@example.org` with the
  password `Zq7v:Px3L`). Each of them is still replaced wherever else it is written alone.

### Changed

- On `/v1/chat/completions`, `/v1/messages` and `/v1/messages/count_tokens`, only the query
  parameters `api-version` and `beta` are forwarded, each with a value of up to 64 letters, digits,
  `.`, `-` and `_`. Any other query string, which reached the provider unread
  (`?user=ana.vidal@example.org`), is rejected with the new error `400 unsupported_query`.
  Passthrough endpoints keep their query string (slice 47).
- A request whose custom tool grammar holds a detected value is rejected with
  `400 malformed_request`, because a placeholder would mean something else in a grammar. A rule or
  terminal named like a secret can be taken for one (`TOKEN: /\w+/`, `password: WORD+`); give it
  another name (slice 47).
- An Anthropic `metadata` that is not an object is rejected with `400 malformed_request`
  (slice 47).
- A tool or output schema with an example such as `{"username": "string", "password": "string"}`
  is rejected with `500 leak_audit_failed`, as an Anthropic `input_examples` entry already was: the
  value under `password` is a secret, and the schema holds the same word as a type. Write
  `<password>`, `***` or `password` as the example's value (slice 47).
- A detected value written with a backslash before its punctuation or its spaces is restored without
  it: `vidal\_ortiz@example.org` comes back as `vidal_ortiz@example.org`. A password that really holds
  such a backslash comes back without it too. Only a value that is none without its backslashes
  (`token: user\_id`) comes back as written (slice 48).
- A request with such backslashes is read twice, by the ML layer too, and its placeholders may skip
  numbers (`[EMAIL_1]`, then `[EMAIL_4]`) (slice 48).
- A dictionary term inside a longer name or address of the ML layer no longer keeps its own
  placeholder there: `Quintanova Ruiz` is sent as `[PERSON_1]` instead of `[ORG_1] Ruiz`, unless the rest
  is a title, a particle, a legal form or a connector (`Don [PERSON_1]`, `[ORG_1] S.L.`). Where the model
  takes a word too many, that word goes with the value (slice 50).

## [0.21.0] - 2026-12-16

Passwords where they used to be missed. The password of a URL is replaced when its user holds an
`@`, wherever it is written again in the request and in every URL of a list written without
spaces; an email address written after a URL's port or a list item is replaced whole; with the
`URL` rule on, the values inside a URL are replaced where they are written again; a password in
XML is replaced when its element has attributes, a namespace prefix or a CDATA section, or when
a `key` or `name` attribute names it; and credentials of letters only after an `Authorization`
name are replaced.

### Fixed

- The password of a URL reached the provider in three cases: when the user held an `@`
  (`smtp://ana.vidal@example.org:<password>@mail:587`, or Azure's `app@myserver`), and, written
  again later in the request (`Authentication failed for password <password>`), when the
  password held an unescaped `#`, `/` or `?` before a host with a dot, or when the URL held
  another `@` after its host (`…/invite?to=ana.vidal@example.org`), and the password of the
  second URL of a list written without spaces (`amqp://app:<a>@h1;amqp://app:<b>@h2`). It is
  now replaced in each.
- An email address written after a URL's port and a separator
  (`smtp://relay:587,ana.vidal@vidal.example.org`), or after the item of a list or a word of
  another script written without a space
  (`https://www.example.org;email:ana.vidal@vidal.example.org`), had its domain sent to the
  provider. It is now replaced whole.
- With the `URL` rule enabled, the values inside a URL (a password, a `?api_key=` value, the SSN
  of `?ssn=`) were replaced with the URL but reached the provider when written again elsewhere
  in the request. They are now replaced there too, and the leak audit searches for them.
- A password in XML reached the provider when its element had attributes, a namespace prefix or
  a CDATA section (`<password type="string">…</password>`,
  `<wsse:Password Type="…">…</wsse:Password>`, `<password><![CDATA[…]]></password>`), or was
  named by a `key` or `name` attribute (`<add key="DbPassword" value="…"/>`,
  `<property name="password">…</property>`, Android's `android:name`). It is now replaced, and
  the name stays; under an `Authorization` name only the credentials are.
- Credentials of letters only after an `Authorization` name reached the provider
  (`{"Authorization": "Token AbCdEfGhIjKlMnOpQrSt"}`, also quoted in a text). They are now
  replaced after a scheme word quoted and under a key at any length, and unquoted in a text from
  16 letters; without a scheme word, from 16 letters. The scheme word stays.

## [0.20.0] - 2026-12-12

Credentials, and what travels with the text. A password, a key or a token is replaced when its
format or the name it is written under says what it is, and the password of a URL is replaced
whatever its host; the provider no longer receives the headers an authenticating proxy adds, nor
the cookies it set on earlier requests; and the citations and audio transcripts of earlier
answers are removed from every request. A secret that is a common word is replaced wherever it
appears, and only the providers' own request headers are forwarded (see Changed).

### Fixed

- The gateway forwarded to the provider every request header except the hop-by-hop ones,
  including the ones an authenticating proxy in front of it adds. The deployment guide asks for
  such a proxy, so the provider received the user's session cookie, name and email address,
  client address and access token with every request (`Cookie`, `X-Forwarded-For`,
  `X-Forwarded-Email`, `X-Forwarded-Access-Token`, `Cf-Access-Authenticated-User-Email`,
  `Referer` and others: 18 of 18 tried). They are no longer forwarded.
- The gateway's upstream client kept the cookies a provider set, such as a CDN cookie, and sent
  them with every later request to that provider, whoever made it, so the provider could link
  users with separate keys. It now keeps no cookie.
- A client that sends an earlier answer back as it received it also sends that answer's
  citations and audio transcript: OpenAI `annotations` and `audio.transcript`, and the
  `citations` of Anthropic text blocks. The gateway did not read them, so a value found only
  there reached the provider (for example `ana.vidal-ortiz@example.org` in a citation's title,
  or in a transcript the gateway had restored to real values), and a value also found in the
  text made the request fail with `500 leak_audit_failed`. They are now removed before the
  request is pseudonymised; a message's `audio` keeps only its `id`.
- An Anthropic stream that ended in an `error` event passed it on with its placeholders; it is now
  restored, as an OpenAI stream's error already was.
- The password of a URL reached the provider when the host had no dot
  (`postgres://app:<password>@localhost:5432/app`, a container's name such as `db`) or when the
  password held a `#`, `&` or `!`, which cut it. With a dotted host it was replaced only by
  accident, as part of an email address, together with the host. Only the password is now
  replaced, as a `SECRET`, and the scheme, the user and the host stay, with two exceptions: a
  password that holds an `@`, a `/`, a `?` or a `#` is replaced together with a host that has a
  dot and with an address the URL holds after its host, and a password is replaced wherever it
  appears, as any detected value (`postgres://postgres:postgres@…` replaces every `postgres`).
- A password, a key or a token reached the provider when only the name it was written under said
  what it was: `Password=…;` or `Pwd={…};` in a connection string, `DB_PASSWORD=…` in an
  environment file, `password: …` in YAML, `"password": "…"` in a JSON text, `X-API-Key: …`,
  `Authorization: Token …`, `?api_key=…` in a query, `--password=…`, an OAuth answer's
  `access_token`, and `{"client_secret": "…"}` or `{"apiKey": "…"}` in tool-call arguments, tool
  inputs, input examples and metadata. The value is now replaced as a `SECRET` and the name stays.
  A placeholder (`${DB_PASSWORD}`, `<password>`, `***`) and a value that is itself the name of a
  secret (`{"password": "password"}`, `"GITHUB_TOKEN"`, `"my-secret"`) are not replaced, and in
  code an unquoted value of letters only, such as a type or a variable (`token: str`), is not
  either. A name or an address inside
  such a value is still replaced wherever else it appears.

### Changed

- The password of a URL is a secret even when it is a word or a default (`postgres`,
  `password`), and like any detected value it is replaced wherever it appears in the request. A
  request that also holds it where the gateway does not replace values, such as a tool schema
  property named `password`, now fails with `500 leak_audit_failed`.
- Only the request headers that the providers and their SDKs use are forwarded:
  `authorization`, `x-api-key`, `api-key`, `content-type`, `accept`, `user-agent`,
  `idempotency-key`, `x-client-request-id`, and the names starting with `anthropic-`, `openai-`
  or `x-stainless-`. Every other request header is left out. A client that relies on another
  header needs `upstreams.forward_headers`.
- The citations and audio transcripts of earlier answers are removed from every request,
  whatever the policy, and a message's `audio` keeps only its `id`. The model no longer sees
  which source an earlier answer cited; the text of the answer is forwarded pseudonymised, as
  before.
- An OpenAI message whose `audio` is neither an object nor null, or whose `audio.id` is not a
  string, is rejected with `400 malformed_request`; the provider rejects it too.
- After an `Authorization` name, `Bearer` credentials shorter than 16 characters are replaced too,
  and in a URL query the value of `token=`, `api_key=` or another name of a secret is replaced
  (`https://example.com/reset?token=abc123`). A word under such a name is replaced wherever it
  appears in the request (`{"password": "admin"}` replaces every `admin`); when the request also
  holds it where the gateway does not replace values, such as a role or a type
  (`{"password": "user"}` with `"role": "user"`), it fails with `500 leak_audit_failed`.

### Added

- `upstreams.forward_headers`: exact header names to forward besides the provider's own, for
  example `[x-trace-id]`. Hop-by-hop headers, `host`, `content-length` and `accept-encoding` are
  refused.
- The request log line counts the request headers left out, as `dropped_headers`, never their
  names or values.
- More `SECRET` formats: Stripe secret, restricted and organisation keys and webhook signing
  secrets (`sk_live_…`, `rk_test_…`, `whsec_…`), Google API keys (`AIza…`), Hugging Face tokens
  (`hf_…`), every GitLab token prefix (`glpat-…`, `gldt-…` and the others) and the
  `_gitlab_session` cookie. The credentials after `Bearer` (16 characters or more) and after
  `Basic` (base64 of `user:password`) are replaced too, in a header line, a JSON text or alone;
  the word `Bearer` or `Basic` stays.

## [0.19.0] - 2026-12-10

Values glued to their neighbours. An IBAN is found at its country's length, whatever word is
written after it; an email address or a secret glued to a card, an IBAN, a phone number or a
Spanish identifier is replaced whole; and a value glued through an escape to a value found only
as the repeat of another is replaced, so the request is forwarded instead of rejected.

### Fixed

- An IBAN took the word written after it when the two passed the mod-97 check together, which
  one word in 97 does, and the rest of the value after it was forwarded:
  `ES91 2100 0418 4502 0005 1332 gracias@example.org` was sent as `[IBAN_1]@example.org`, a
  longer address won and the IBAN was sent whole, and with the ML layer the rest of a name was
  sent. An IBAN glued to a word (`… 1332hola`, `ES9121000418450200051332Ref`) was forwarded. An
  IBAN of one of the 89 countries of the SWIFT IBAN Registry now has that country's length and is
  found at it whatever is glued after it; an IBAN of any other two letters keeps the range of 15
  to 34 characters.
- An email address or a secret glued to a card, an IBAN, a phone number or a Spanish identifier,
  without a space, was forwarded in part: `ana@example.org.ES91 2100 0418 4502 0005 1332` was
  sent as `ana@example.org.[IBAN_1]`, `ana@example.org.4111 1111 1111 1111` as
  `[EMAIL_1] 1111 1111 1111`, and an `sk-` token glued to an IBAN by `_` sent the IBAN's digits.
  Both are now replaced whole as the address or the secret, and the number is still looked for
  elsewhere in the request.
- A value glued, through a percent escape, a character reference or a JSON escape, to an
  occurrence of another value that only propagation finds was readable once that occurrence was
  replaced: in `alice%42ob Bob Alice`, with `Alice` and `Bob` detected, the lower-case `alice` was
  replaced and `%42ob` reads `Bob` decoded. The leak audit caught it and the request was rejected;
  the value is now replaced and the request forwarded.

## [0.18.0] - 2026-12-08

Values that their surroundings used to hide. A US SSN without hyphens as the value of a key that
names it (`{"ssn": "078051120"}`), a value written with `+` for its spaces in prose or a log
line (`card=4111+1111+1111+1111`, `Ana+María+López`), and an email address, a private key or an
IBAN with a dictionary term inside it are found and replaced whole.

### Fixed

- A US SSN without hyphens as the value of an object key that names it was forwarded: tool-call
  arguments `{"ssn": "078051120"}`, a tool input `{"customer": {"socialSecurityNumber":
  219099999}}`, input examples and metadata, also in a list under such a key
  (`{"ssns": ["078 05 1120"]}`). A key names an SSN when it holds `SSN`, `SSNs`, `SS#` or
  `social security`, or when its words do (`customer_ssn`, `customerSSN`, `ssnNumber`,
  `Social Security Number`). The same number elsewhere in the request gets the same placeholder.
- A value written with `+` for its spaces in prose, in the `key=value` pairs of a log line or in
  code was forwarded: `Wire it to ES91+2100+0418+4502+0005+1332 today.`,
  `level=info card=4111+1111+1111+1111 status=ok`, `dni=12345678+Z`, `tel=+34+612+345+678`,
  `SSN 078+05+1120 on file.`, `Ask Ana+María+López`. The rules for IBANs, cards, Spanish
  identifiers and US SSNs now also read a `+` between two letters or digits as a space, phone
  numbers only when the number starts with a plus sign, and dictionary terms accept a `+` between
  their words; such a value is replaced, restores with its `+` and has a placeholder of its own.
  The leak audit finds these forms too. A phone number written so that does not start with a plus
  sign (`612+345+678`, `0034+612+345+678`) is still read as written, since a sum could be one.
- An email address, a private key or token, or an IBAN with a dictionary term inside it was
  forwarded but the term: with `ACME` in the dictionary, `juan.perez@acme.example.com` was sent as
  `juan.perez@[ORG_1].example.com`, a private key whose base64 held `+ACME/` was sent but that
  word, and `GB82 WEST 1234 5698 7654 32` with `West` was sent but `WEST`. Such a value is now
  replaced whole, as the value; a term that is the whole address keeps its own type.

## [0.17.0] - 2026-12-06

Values written the way programs and keyboards write them. A card, an IBAN, a DNI, an SSN, an
email or a dictionary term written with the digits of another script, with full-width forms,
with mathematical letters or with a Latin ligature, and a value written with `+` for its spaces
in a URL query or a form body, is found, replaced whole and restored as written. A text with
such characters is read twice (see Changed).

### Fixed

- A value written with other forms of its digits or letters was forwarded: a card, an IBAN, a
  DNI or an SSN written with the digits of another script (Arabic-Indic `٤١١١ ١١١١ ١١١١ ١١١١`,
  Persian, Devanagari, Bengali, Thai), with full-width forms (`１２３４５６７８Ｚ`) or with
  mathematical bold or monospace digits, also with one such digit alone and also escaped
  (`&#65300;`); an email with a full-width `＠` (`info＠example.org`); a dictionary term written
  in full-width or mathematical letters (`𝐀𝐧𝐚 𝐌𝐚𝐫í𝐚 𝐋ó𝐩𝐞𝐳`) or with a Latin ligature from a PDF
  (`Oﬁcina`). Only the phone number was found. Every text is now also read with the 670 decimal
  digits of other scripts, the full-width forms, the mathematical letters and digits, the
  letterlike letters and the Latin ligatures as ASCII, and a value found there is replaced over
  its whole range and restored as written.
- The leak audit reads strings with those forms as ASCII too, so such a value in a field
  forwarded unchanged rejects the request.
- A value written with `+` for its spaces in a URL query or a form body that holds no percent
  escape was forwarded: `https://example.com/pay?iban=ES91+2100+0418+4502+0005+1332`,
  `GET /search?who=Juan+Ruiz+Gil`, `card=4111+1111+1111+1111&amount=10`, as forms, tracking links
  and logs write them. A `+` between two letters or digits is now also read as a space inside a
  URL query or a form body; such a value is replaced, restores with its `+` and has a placeholder
  of its own. A `+` in prose, code, base64 or the `key=value` pairs of a log line is read as
  written. The leak audit reads them the same way.

### Changed

- A value written in another form of its digits or letters and plainly in one request
  (`٤١١١ ١١١١ ١١١١ ١١١١` and `4111 1111 1111 1111`) is one entity with one placeholder,
  restored as the form seen first. A dictionary alias that differs from its term only in the
  digits of another script is now an error at start-up; the term matches it anyway.
- A text with such a character, a Chinese or Japanese text with full-width punctuation
  included, is read by every detector twice, as a text with escapes already was.

## [0.16.0] - 2026-12-05

Values hidden by what is around them. A value with an invisible character inside it, or a phone
number written next to another number, is found and replaced whole, and a card or an SSN joined
to another number by a dash is found again. Large amounts grouped in threes may now lose nine
digits to a phone number placeholder (see Changed).

### Fixed

- A value with an invisible character inside it was forwarded: a soft hyphen that hyphenation
  inserted (`Ló\u00adpez`), a zero-width space that a page put inside a long string
  (`4111 11\u200b11 1111 1111`, `ana.lo\u200bpez@example.org`), a word joiner, a byte order
  mark, a direction mark or isolate that a chat app added, a zero-width joiner or a variation
  selector, also written as `&shy;`, `&#8203;`, `\u200b` or `%E2%80%8B`. Every text is now also
  read without Unicode's default ignorable code points, and a value found there is replaced over
  its whole range and restored as written.
- The leak audit reads strings without invisible characters too, so such a value in a field
  forwarded unchanged rejects the request.
- A phone number next to another number was forwarded when it was written with spaces inside:
  `+34 612 345 678 4111 1111 1111 1111` became `+34 612 345 678 [CREDIT_CARD_1]`, and
  `Pedido 4521 612 345 678` or `(+34 612 345 678) 12345678Z` sent the phone number, after or
  before the other number, joined by spaces, `) ` or a dash. Every run of digit groups that the
  phone number matcher does not read whole is now searched for the longest phone number at each
  group.
- A card or an SSN joined to another number by a dash (`612 345 678–4111 1111 1111 1111`) was
  forwarded, since 0.15.0 reads a dash as a hyphen. The rules for numbers also read each dash as
  a space; a hyphen still makes them part of a longer number.
- Two values whose rule spans overlapped could be sent in part: a card candidate that passes the
  Luhn check by chance across a phone number and the card after it beat both
  (`+43 1 234 5678 4111 1111 1111 1111` sent `+43 1` and the card's last digits). Overlapping
  rule spans of numbers are now replaced by one placeholder, and a card that starts inside a
  card candidate is found too.

### Changed

- A value written with and without invisible characters in one request (`López` and
  `Ló\u00adpez`) is one entity with one placeholder, restored as the form seen first: keys and
  term patterns ignore invisible characters. A dictionary alias that differs from its term only
  in them is now an error at start-up; the term matches it anyway.
- A text with an invisible character, an emoji written with the variation selector U+FE0F
  included, is read by every detector twice, as a text with escapes already was.
- A number of ten digits or more grouped in threes, such as a large amount written with spaces
  or dots, often holds nine digits that form a valid Spanish phone number, which are now
  replaced (`13.712.345.678` becomes `13.[PHONE_1]`). Texts made of many digit groups take longer
  to read (about 1.5 s more per 40,000 characters in the worst case).
- Two values that overlap, such as a phone number and the card after it when a card candidate
  straddles them, get one placeholder of the type that wins the overlap.
- A phone number in brackets is replaced inside them: `Tel (612 345 678) ok` becomes
  `Tel ([PHONE_1]) ok` instead of `Tel [PHONE_1]) ok`; a bracket the number closes, as in
  `(415) 555-0123`, stays in it.

## [0.15.0] - 2026-12-04

Other ways of writing a value. A value written with percent-encoding or HTML character
references, with Unicode spaces between its groups, or with Unicode hyphens or dashes, as web
pages, PDFs and word processors write them, is found and replaced whole, and the leak audit
reads those forms too.

### Fixed

- A value written with percent-encoding or HTML character references was forwarded: an email
  in a link (`?email=ana.lopez%40example.org`), a name in a form value
  (`?who=Jos%C3%A9+P%C3%A9rez`), a dictionary term, an IBAN or a phone number in a web page
  that a tool returned (`Jos&eacute; P&eacute;rez`, `&#64;`, `&nbsp;` between groups), also
  when encoded twice. Every text is now also read with percent escapes and character references
  decoded, together with JSON escapes, and a `+` between letters or digits is read as a space in
  a text that holds a percent escape. Such a value is replaced whole and restored decoded.
- An IBAN, a card or a phone number whose groups are separated by a no-break space, a narrow
  no-break space or a thin space was forwarded, even unencoded: the rules now read every
  Unicode space as a space.
- The leak audit decodes percent escapes and character references too, so such a value in a
  field forwarded unchanged rejects the request.
- A placeholder written with percent escapes or character references (`%5BPERSON_1%5D`) is
  replaced as a literal instead of being forwarded.
- A value glued to a second occurrence written with escapes (`José Pérez\u004aos\u00e9 Pérez`, since
  0.14.0, and the same with percent escapes or references) had the first replaced and the rest
  of the second forwarded: decoded, the two occurrences touch and neither had a word boundary.
  Name linking and propagation now search the decoded form with the detected values blanked
  out, as the provider reads it.
- A US SSN, a card, a DNI, NIE or CIF, or an IBAN whose groups are joined by a Unicode hyphen or
  a dash (`078–05–1120`, `4111‑1111‑1111‑1111`, `12345678‑Z`), as PDFs and word processors write
  them, was forwarded, and so was a phone number written with U+FE63. The rules for numbers now
  read every hyphen and dash as `-`, and every rule reads the Unicode hyphens as `-`, so an email
  with a non-breaking hyphen is found whole.
- An IBAN written with a hyphen between its groups (`ES91-2100-0418-4502-0005-1332`) was
  forwarded; it is found when every group has one.
- A card or an SSN right after a word and a hyphen, or followed by one (`SSN-078-05-1120`,
  `Visa-4111111111111111`), was forwarded: the rules took it for part of a longer number. A
  hyphen now does that only with a digit on its other side.
- A dictionary term with a hyphen written with another hyphen or dash (`Ana‑María López` for
  `Ana-María López`) was forwarded. Terms, propagation and the leak audit now match any hyphen or
  dash where the surface has one.

### Changed

- A value written with different hyphens or dashes in one request (`078-05-1120` and
  `078–05–1120`) is one entity with one placeholder, restored as the form seen first: keys read
  every hyphen and dash as `-`. A dictionary alias that differs from its term only in its hyphens
  or dashes is now an error at start-up, as one that differs only in case already was; the term
  matches it anyway.
- Digit groups after a word and a hyphen (`Ref-1234-56-7890-1234`) are replaced as a card when
  they pass the Luhn check, as the same groups after a space already were.

## [0.14.0] - 2026-12-03

JSON escapes. A value written with JSON string escapes inside a text (`\uXXXX`, or a `\n`
written as two characters) is found and replaced whole, and the leak audit searches every
string with its escapes decoded too.

### Fixed

- A value written with JSON string escapes inside a text was forwarded whole or in part: a
  dictionary term or an email written with `\uXXXX` (`Jos\u00e9 P\u00e9rez`, as Python's
  `json.dumps` writes tool results by default), and an IBAN, an identity number or a name right
  after a `\n` or `\t` written as two characters. Every text is now also read with its escapes
  decoded, up to eight levels for nested documents; a value found in either form is replaced
  whole, escapes included, and restored in the answer as the characters they stand for.
- The leak audit searches each string with its JSON escapes decoded too, so such a value in a
  field forwarded unchanged rejects the request.
- A placeholder written with escapes (`[PERSON\u005f1]`) is replaced as a literal, like one
  written plainly, instead of being forwarded.

## [0.13.0] - 2026-12-01

Per-tool restore policy. `policy.tool_arguments` chooses which tool calls of an answer get
real values in their arguments; the others reach the client with their placeholders.

### Added

- `policy.tool_arguments` keeps real values out of the arguments of chosen tools: every tool
  gets `default` (`restore`, the default, or `placeholders`), and the tools named exactly in
  `exceptions` get the other. A call that does not restore reaches the client with its
  placeholders; the text and the other calls are restored as before. With `placeholders` and
  the tools that need real values as exceptions, a tool added later starts protected.
- The request log line counts the tool calls left with their placeholders
  (`unrestored_tool_calls`), and `aliasgate check` prints the tool argument policy.

## [0.12.0] - 2026-12-01

JSON numbers. An integer, or a float with an integral value, that holds a detected value in
tool-call arguments, a `tool_use` input, Anthropic `input_examples` or schema values is sent as
its placeholder string, and the leak audit searches every number of the body.

### Changed

- A number holding a detected value in tool-call arguments, a `tool_use` input, Anthropic
  `input_examples` or the `enum`, `const`, `default` and `examples` values of a schema is sent
  as the placeholder string (`{"customer": "[PHONE_1]"}`), and a tool call of the answer gives
  the value back as a string. Integers and floats with an integral value are read; other
  numbers are sent as written.
- The leak audit searches every number of the body, so a number equal to a detected value in a
  field forwarded unchanged (a `seed` equal to a phone number of the text) rejects the request
  with `leak_audit_failed`.

### Fixed

- A card or a phone number written as a JSON number in tool-call arguments, a `tool_use` input,
  Anthropic `input_examples` or the `enum`, `const`, `default` and `examples` values of a schema
  was sent unchanged.

## [0.11.0] - 2026-11-30

Rule leftovers that 0.10.0 forwarded in part. A URL is replaced together with every value that
overlaps it, a nine-digit SSN without hyphens is replaced anywhere in a text that names an SSN
keyword, and a PEM private key without END line is replaced whole when its base64 follows the
BEGIN line on the same line.

### Changed

- With `URL` enabled, a URL is replaced together with every span that overlaps it, whatever
  found it: a dictionary term inside it, and a value that starts inside it and goes on after it
  (a card or a phone number written with spaces after the last `/`), become part of `[URL_1]`.
- In a text that names an SSN keyword (`SSN`, `SSNs`, `SS#`, `social security`), every
  plausible nine-digit number without hyphens is replaced as `NATIONAL_ID`, wherever the keyword
  is, so another nine-digit number of that text (an order number, a Spanish mobile written
  without spaces) is replaced too.

### Fixed

- With `URL` enabled, a URL holding a dictionary term, or overlapped in part by another value,
  was sent with every other value inside it, an email included
  (`https://crm.example.com/[ORG_1]/contacts?email=...`), or with the part of a phone number
  after it.
- A US SSN without hyphens was sent when its keyword was not right before it on the same line,
  as in a table whose header says `SSN` or with the keyword on the line before.
- A PEM private key without END line whose base64 followed its BEGIN line on the same line
  (joined with spaces, tabs or nothing) was sent whole, only its BEGIN line replaced.

## [0.10.0] - 2026-11-29

A request's own names, which 0.9.0 could take for personal data. Tool and function names,
schema property names and `required` entries are never lower-case names for persons or
organisations, the leak audit reads the top-level `model` as a whole value, and the ML layer
never reports a tool name written with an underscore on its own, so a parameter description,
the model's name or a tool name in the text no longer makes the leak audit reject the request.

### Changed

- A word a request uses as an identifier (a tool or function name, or a property name or
  `required` entry of a tool or output schema) is replaced through name linking only where it
  is capitalised, as a common word is: with a property `canal`, `el canal` stays as written next
  to `Ana Canal`, and `Canal` on its own is still replaced.
- The leak audit compares the top-level `model` as a whole value: a detected word inside it
  (`claude` in `claude-sonnet-5-5`) no longer counts, and a `model` equal to a detected value
  is still rejected.
- The ML layer never reports a tool name of the request written with an underscore
  (`create_user`) on its own.

### Fixed

- With the ML layer on, requests were rejected with `leak_audit_failed` when the model took a
  parameter description (`Customer name.` for a parameter `customer` called in the history), the
  model's name (`You are Claude` with a `claude-*` model) or a tool name in the text
  (`Call create_user first.`) for a name.
- A detected name holding a word that is also a property name (`Status Logistics Ltd` with a
  property `status`) caused every request using that word in lower case to be rejected with
  `leak_audit_failed`, with or without the ML layer.

## [0.9.0] - 2026-11-28

Message roles, which 0.8.0 could take for names. The six role words (`system`, `developer`,
`user`, `assistant`, `tool`, `function`) are never reported or linked on their own, so a tool
described as `Creates a user.` with the ML layer on, or a detected name such as
`User Group Ltd`, no longer makes the leak audit reject the request.

### Changed

- The six message roles (`system`, `developer`, `user`, `assistant`, `tool`, `function`) are
  common words for name linking: a role word in a person's name stands for the person only
  where it is capitalised (`Tool` after `Ana Tool`), and never stands alone for an organisation
  (`User` of `User Group Ltd`). The list has 639 words.

### Fixed

- With the ML layer on, a request was rejected with `leak_audit_failed` when the model took a
  message role in the text for a name, as in a tool described as `Creates a user.`: the audit
  found the word in `"role": "user"`. The ML layer no longer reports a role word on its own.
- A detected name holding a role word (`User Group Ltd`, `Ana Tool`) made every request that
  used that word in lower case rejected with `leak_audit_failed`, with or without the ML layer.

## [0.8.0] - 2026-11-27

Object keys and schema values, which 0.7.0 forwarded without reading. The keys of tool-call
arguments, tool input examples and metadata, and the `enum`, `const`, `default`, `examples`,
`title` and `$comment` values of tool and output schemas are pseudonymised, and the leak audit
searches every key.

### Changed

- The keys of tool-call arguments (OpenAI `arguments`, Anthropic `tool_use` inputs), Anthropic
  tool `input_examples` and OpenAI `metadata` are pseudonymised, each key numbered right before
  its value. This renumbers requests whose keys hold detected values; a request whose keys hold
  none is forwarded as before.
- The ML layer does not read these keys: it took ordinary field names (`owner`, `company`) for
  names. The dictionary and the rules read them, and propagation and name linking reach them,
  so a name detected in the text is replaced in a key too.
- Two keys of one object that would become the same placeholder (`ACME` and `Acme`) are
  rejected with 400 `malformed_request`, naming the object's position and no key.
- The `enum`, `const`, `default`, `examples`, `title` and `$comment` values of tool and output
  schemas are pseudonymised under `policy.tool_definitions`, which renumbers requests whose
  schemas hold detected values. `enum`, `const`, `default` and `examples` are read like keys
  (not by the ML layer); a model constrained to an `enum` emits the placeholder and the answer
  restores it. A request whose schemas hold no detected value is forwarded as before.

### Fixed

- A detected value in a key left the gateway unchanged, because the leak audit did not check
  keys: `{"Juan Pérez": "accepted"}` as an OpenAI `metadata` or Anthropic `tool_use` input or
  `input_examples` key. The audit now searches every key, so a detected value in a key the
  gateway does not change (a schema property name) rejects the request with
  `leak_audit_failed`.
- Non-streamed Anthropic answers returned placeholders in `tool_use` input keys to the client.
  They are restored now, as streamed answers and OpenAI answers already were.
- A schema value holding a value detected elsewhere made the leak audit reject the request,
  including every Anthropic tool whose `input_examples` repeat an `enum` value; and a value
  that appeared only in a schema was forwarded unchanged.

## [0.7.0] - 2026-11-24

Request fields that 0.6.0 forwarded without reading. Message names, metadata values, stop
sequences, the cache key and output schema descriptions are pseudonymised, and the end user's
location is no longer given to hosted web search unless `policy.strip_user_location` is off.

### Added

- `policy.strip_user_location` (`ALIASGATE_POLICY__STRIP_USER_LOCATION`, on by default) removes
  the end user's approximate location given to hosted web search: `user_location` in OpenAI
  `web_search_options` and in Anthropic's web search tools. `aliasgate check` prints
  `strip_user_location=on` or `off`.

### Changed

- The end user's location is no longer forwarded by default, so hosted web search is not
  localised; `web_search_options` is kept.
- A message `name` that holds a detected value is numbered before the message's content, and
  the new slots of stop sequences, metadata values and the cache key after the tool
  definitions, which changes the numbering of such requests. A request without these fields,
  or whose fields hold no detected value, is pseudonymised as before.

### Fixed

- Request fields that carry text were forwarded unchanged when a value appeared only there,
  and made the leak audit reject the whole request when a value detected elsewhere appeared
  there too (a stop sequence naming a person in the conversation): OpenAI `messages[].name`,
  `metadata` values, `prompt_cache_key` and `stop`, Anthropic `stop_sequences`, the
  descriptions of output schemas (OpenAI `response_format`, Anthropic `output_config`) and the
  strings of Anthropic tool `input_examples`. They are pseudonymised now, and the
  `stop_sequence` an Anthropic answer repeats is restored.

## [0.6.0] - 2026-11-24

Shorter forms of an organisation's name. The name without its legal form and each distinctive
word on its own, which 0.5.0 forwarded unchanged, are replaced as variants of the organisation.

### Added

- An organisation mentions corpus for the evaluation harness (`tests/eval/corpus/orgs.*.jsonl`,
  180 examples per language in 9 categories, written by `tools/generate_org_corpus.py`, with a
  dictionary of its full names loaded by `orgs.yaml`): full names with their legal form, the
  name without it, distinctive words alone and in lower case, two organisations with the same
  generic word, a generic word on its own, and a distinctive word that is also a common word.
  Its baseline in `docs/evaluation.md` shows that when a dictionary finds an organisation's full
  name, every shorter form of it is still forwarded unchanged.

### Changed

- A shorter form of an organisation's name that a detector found (`Brightwater` or
  `Brightwater Logistics` after `Brightwater Logistics Ltd`) is now a variant of the full name
  (`[ORG_1_B]`) instead of getting a number of its own, which changes the numbering.
  `detection.org_tokens: false` (`ALIASGATE_DETECTION__ORG_TOKENS=false`) turns organisation
  name linking off, and `aliasgate check` prints `org tokens: on` or `off`.

### Fixed

- The shorter forms of a detected organisation's name were forwarded unchanged: each
  distinctive word standing alone (`Brightwater`, `Ventisquero`, `Ledesma` after
  `Albarrán y Ledesma S.A.`, in lower case too) and the name without its legal form
  (`Brightwater Logistics`). Legal forms, connectors, generic words (`Logistics`, `Grupo`) and
  common words (`Stone`) never stand for an organisation on their own, and a word shared with a
  person goes to the person.

## [0.5.0] - 2026-11-23

More forms of a person's name. Lower-case, one-word, hyphenated and `Don` forms that 0.4.0
forwarded unchanged are replaced as variants of the person, and `Don't` no longer matches the
term `Don`.

### Added

- Three categories in the person corpus (`single`, `hyphen`, `don`, 60 examples per language
  appended after the existing ones, which are unchanged): a surname after a title or an
  initial, one part of a hyphenated name, and the English first name `Don` next to `Don't`
  and the Spanish title.

### Changed

- `Don't`, `can't` and `won't` no longer match the terms `Don`, `Can` and `Won` in
  propagation, the dictionary and the leak audit: a whole term is never followed by `'t` or
  `’t` that ends a word. `and` is no longer a name word.

### Fixed

- With person name linking on, these shorter forms of a detected name were forwarded
  unchanged: a lower-case shorter form (`thanks larry`), unless the word is on a fixed list of
  633 common English and Spanish words; the surname after a title or an initial (`Holloway`
  after `Mr. J. R. Holloway`, `Pérez` after `Sr. Pérez`); one part of a hyphenated name
  (`Anne` for `Anne-Marie Fowler`); and the English first name `Don` (`Don` and `Draper` after
  `Don Draper`). They are now replaced as variants of the person.

## [0.4.0] - 2026-11-22

Person name linking. The shorter forms of a detected person's name, which 0.3.0 forwarded
unchanged, are replaced as variants of that person, which changes the numbering.

### Added

- Link scores in the evaluation harness. Gold spans may name their entity with an optional
  `entity` id. The harness then counts, per type, pairs of mentions of one entity that share a
  placeholder number (`link_recall`) and pairs of mentions of two entities that share one
  (wrong merges, in `link_precision`). The variant letter is ignored. The table gains a linking
  table, JSON gains `linking`, `wrong_merge_pairs` and `wrong_merges`, and
  `--show-wrong-merges N` lists wrong merges by example id and offsets. Entity ids are never
  printed.
- A synthetic person corpus (`tests/eval/corpus/persons.*.jsonl`, 280 examples per language in
  14 categories) with full names and the shorter forms people use, its generator
  `tools/generate_person_corpus.py`, and a dictionary of its full names for CI. Its baseline
  shows that every shorter form of a detected full name (a first name, a surname, a title with
  a surname) is forwarded unchanged today.

### Changed

- A shorter form of a person's name that a detector found (`Pérez` or `Juan Pérez` after
  `Juan Pérez García`) is now a variant of the full name (`[PERSON_1_B]`) instead of getting a
  number of its own, which changes the numbering. `detection.person_tokens: false` turns person
  name linking off.

### Fixed

- Shorter forms of a detected person's name, such as a first name, a surname or a title with a
  surname (`Alice`, `Johnson`, `Ms. Johnson`, `Sr. Pérez` after `Alice Johnson` or
  `Juan Pérez García`), were forwarded unchanged. They are now replaced as variants of the
  person where they start with an upper-case letter (`detection.person_tokens`, on by default).
  On the person corpus with a dictionary of full names, the leak rate fell from 0.3625 to
  0.0425 in English and from 0.2735 to 0.0339 in Spanish.

## [0.3.0] - 2026-11-21

Rule coverage gaps. The rules find identifiers that 0.2.0 forwarded unchanged, and with `URL`
enabled a URL is replaced whole.

### Changed

- A US SSN whose nine digits also form a valid Spanish number (`782-77-8477`) is replaced as
  `NATIONAL_ID`, not `PHONE`: the SSN rule's score is now 0.95, above the phone score.
- With `URL` enabled, a URL is replaced whole even when an email, a token, credentials or
  another rule value lies inside it. Until now the inner value was replaced and the rest of the
  URL was forwarded.

### Fixed

Values that the rules missed and forwarded unchanged:

- Spanish DNI, NIE and CIF with the digits grouped by dots (`12.345.678-Z`, `X-1.234.567-L`,
  `B-58.818.501`), and a CIF with a hyphen or a space after its letter (`B-58818501`).
- Email addresses with letters outside ASCII (`josé@example.com`, `juan@bücher.example`) or an
  apostrophe in the local part (`o'connor@example.com`, of which only `connor@example.com` was
  replaced).
- A US SSN without hyphens (`078051120`, `078 05 1120`) right after the keyword `SSN`, `SSNs`,
  `SS#` or `social security`.
- A PEM private key pasted without its END line, now replaced up to its last base64 line.

## [0.2.0] - 2026-11-21

Dictionary aliases. A dictionary without aliases gives the same placeholders and answers as
0.1.0.

### Added

- Dictionary aliases: an entry may list other names under `aliases`. The term and its aliases
  share one entity number and get variant placeholders in order of appearance (`[ORG_1]`,
  `[ORG_1_B]`, ...), each restored as written. Without aliases, the output is unchanged.
  Restoration also accepts the variant forms (`[org_1 b]`, `[ORG\_1\_B]`).
- Library: `Span.link`, `Entity.variant`, the `link` argument of `Mapping.assign`, the `variant`
  arguments of `Mapping.lookup` and `format_placeholder`, and `Term.aliases`.

### Changed

- Library: `parse_match` returns `(type, number, variant)` instead of `(type, number)`.

## [0.1.0] - 2026-11-20

First release. Alpha: the gateway works end to end and its safety properties are tested, but
it has not run in production yet. Read the threat model before relying on it.

### Added

- Gateway for OpenAI Chat Completions (`POST /v1/chat/completions`) and Anthropic Messages
  (`POST /v1/messages`, `POST /v1/messages/count_tokens`), whole and streamed, with tool calls.
  Upstreams may have a base path, for Azure OpenAI and Claude in Microsoft Foundry.
- Detection in layers: placeholder literals already in the text, company dictionaries, rules
  with checksum validation (email, phone, IBAN, card, Spanish DNI/NIE and US SSN, Spanish CIF,
  IP address, secrets, optional URL), an optional local GLiNER model (`ml` extra), an allow
  list, and propagation of detected values to their other occurrences.
- Typed, numbered placeholders (`[TYPE_N]`), deterministic per request and stable when a
  conversation grows; restoration that tolerates common model alterations, including
  placeholders split across streamed chunks.
- Fail-closed policy: unknown endpoints and uninspectable content (images, audio, files) are
  rejected by default, end-user identifiers are removed, and a leak audit rejects any request
  whose outbound body still holds a detected value.
- Prometheus metrics, JSON logs without text, and the `x-aliasgate-request-id` and
  `x-aliasgate-entities` response headers.
- `aliasgate` command: `serve`, `check`, `demo` and `version`.
- Evaluation harness, `python -m aliasgate.eval`, with synthetic English and Spanish corpora
  and a recall gate in CI.
- Docker images `ghcr.io/jcjmenez/aliasgate:0.1.0` and `:0.1.0-ml` (model baked in, runs
  offline), non-root, with no configuration inside.
- Documentation: usage, deployment, architecture, threat model, evaluation.

[Unreleased]: https://github.com/jcjmenez/aliasgate/compare/v0.21.0...HEAD
[0.21.0]: https://github.com/jcjmenez/aliasgate/compare/v0.20.0...v0.21.0
[0.20.0]: https://github.com/jcjmenez/aliasgate/compare/v0.19.0...v0.20.0
[0.19.0]: https://github.com/jcjmenez/aliasgate/compare/v0.18.0...v0.19.0
[0.18.0]: https://github.com/jcjmenez/aliasgate/compare/v0.17.0...v0.18.0
[0.17.0]: https://github.com/jcjmenez/aliasgate/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/jcjmenez/aliasgate/compare/v0.15.0...v0.16.0
[0.15.0]: https://github.com/jcjmenez/aliasgate/compare/v0.14.0...v0.15.0
[0.14.0]: https://github.com/jcjmenez/aliasgate/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/jcjmenez/aliasgate/compare/v0.12.0...v0.13.0
[0.12.0]: https://github.com/jcjmenez/aliasgate/compare/v0.11.0...v0.12.0
[0.11.0]: https://github.com/jcjmenez/aliasgate/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/jcjmenez/aliasgate/compare/v0.9.0...v0.10.0
[0.9.0]: https://github.com/jcjmenez/aliasgate/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/jcjmenez/aliasgate/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/jcjmenez/aliasgate/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/jcjmenez/aliasgate/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/jcjmenez/aliasgate/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/jcjmenez/aliasgate/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/jcjmenez/aliasgate/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/jcjmenez/aliasgate/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/jcjmenez/aliasgate/releases/tag/v0.1.0
