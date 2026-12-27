# Threat model

## What is protected

Personal data of customers and end users, and confidential business identifiers (customer names,
project codenames, account numbers, credentials) contained in prompts, conversation history and
tool results.

## From whom

| Actor | In scope | Protection |
|---|---|---|
| The LLM provider (storage, logs, staff, training, breach on their side) | yes | It receives placeholders instead of values. |
| Network observers between gateway and provider | yes | TLS, plus the above. |
| Readers of gateway logs and metrics | yes | Logs never contain text, values or mappings (architecture §7.1). |
| Someone who steals the gateway's disk | yes | Nothing reversible is stored (architecture §4, decision D5). |
| The user of the gateway | no | The user legitimately sees the real data. |
| An attacker with code execution on the gateway host while it is serving | no | They can read process memory. Protect the host like any system that handles the raw data. |

## Residual risks

These are known and not fully solved. A deployment must accept or mitigate each one.

1. **Missed detections.** A name, company or address that no layer recognises is sent as is. The
   rules recognise only the formats listed in [usage §6.1](usage.md#61-entity-types): an
   identifier written another way, or of another country, is a missed detection too.
   Mitigations: the company dictionary for known terms, a recall-oriented ML threshold,
   propagation, person and organisation name linking, and measuring recall on your own data with
   the [evaluation harness](evaluation.md). Person name linking replaces the shorter forms of a
   detected name, in lower case too unless the word is a common word, so these are still sent as
   written: a common word that is also a name, or a message role, written in lower case
   (`gracias rubio`, `tool` for `Ana Tool`); a word that is also one of the request's own
   identifiers (a tool name, a schema property name or `required` entry), written in lower case
   (`canal` for `Ana Canal` with a property `canal`, or `_canal` since slice 49), a word the request
   already sends unchanged in its schema; words shorter than `min_propagation_length`;
   nicknames and diminutives (`Bob` for `Robert`); decomposed or full-width forms of a common
   word, which the leak audit does not catch either; the words of a detected name that is
   written in lower case; and the words of a name detected only with `+` between them
   (`Ruiz` after `Juan+Ruiz+Gil`). Organisation name linking replaces the distinctive words of a
   detected organisation and its name without the legal form, so these are still sent as written: a
   distinctive word that is a common word or a message role (`Stone` for `Stone Logistics Ltd`,
   `User` for `User Group Ltd`), or, in lower case, one of the request's identifiers (`status` for
   `Status Logistics Ltd` with a property `status`); acronyms (`GHS` for `Global Harbour Shipping`);
   the parts of a hyphenated organisation name (`Yang` of `Yang-Clark Ltd`); words shorter than
   `min_propagation_length`; and, in lower case, the words of an organisation that a detector
   returns in lower case. The ML layer does not read label slots, the keys of tool-call
   arguments, tool inputs, input examples and metadata, the `enum`, `const`, `default` and
   `examples` of tool and output schemas with the keys of the objects in them, and the grammars of
   custom tools: a name that only that layer would find, written only there, is sent as written. A
   name the ML layer finds in the text is
   still replaced in a key by propagation, and dictionary terms and rule-detected values are
   found in keys too. A value written with JSON string escapes, percent escapes or HTML
   character references inside a text (a tool result written by `json.dumps`,
   `Jos\u00e9 P\u00e9rez`, an IBAN right after a `\n`, a web page's `Jos&eacute; P&eacute;rez`,
   a link's `?email=ana.lopez%40example.org`) is found, since every text is also read with
   them decoded, and so is an IBAN, a card or a phone number whose groups a Unicode space
   separates, and a number or a dictionary term written with a Unicode hyphen or dash
   (`078–05–1120`, `Ana‑María López`). So is a value with a backslash before its ASCII punctuation or
   its spaces, as Markdown, regular expressions and shells write it (`078\-05\-1120`,
   `ana.vidal\@example\.org`, `Ana\ María\ López`, slice 48). Still sent as written are other
   encodings (base64, quoted-printable, escapes that JSON does not define such as `\x41`,
   `\U0001F600` or `\N{...}`), a dictionary term with marks of emphasis between its words
   (`**Ana** María López`; around it, they are read since slice 49), one inside an identifier
   (`cliente_quintanova_id`), one that a `_` joins to a value of the rules when the request holds the
   term nowhere else (`12345678Z_Ana María López.pdf`), the rest of a longer name or address of the
   ML layer that a dictionary term or a secret cuts (`Quintanova Ruiz` with the term `Quintanova`,
   `master_key: 4B Calle Mayor`; since slice 49 between marks too, `_Quintanova Ruiz_`,
   `**Master key:** 4B Calle Mayor`), the part of
   an email address before a `%2B` in a URL query (`?to=ana.vidal%2Bcrm%40example.org`), a US phone
   number in parentheses right after a text shaped like a placeholder
   (`[EMAIL_1] (415) 555-2671`), the end of an IP address that a card number before it reaches into
   (`4111 1111 1111 1111 192.0.2.44`), a named reference written without its `;`, a phone number written with `+` for
   its spaces outside a URL query, a form body or a percent-encoded text that does not start with
   a plus sign, national or after an exit code (`tel=612+345+678`, `tel=0034+612+345+678`), a US
   SSN written so in a text that names no keyword and not under a key that names one
   (`Datos: 078+05+1120`), the part of an email before a dash inside it
   (`ana–lopez@example.org`; a hyphen is read), the rest of a card or a phone number that a
   dictionary term with digits cuts (`Lote 4111` in `Lote 4111 1111 1111 1111`), an IBAN with a
   letter or a digit glued before it (`IBANES91…`, or a second IBAN glued to a first), the rest
   of a value that an IBAN of a country outside the SWIFT IBAN Registry takes the start of, about
   one time in 97, since only the registry gives a country's length (`ZZ…` followed by a word that
   passes the mod-97 check with it), and a value nested or encoded more than eight levels deep. A value with invisible characters
   inside it (a soft hyphen, a zero-width space, a direction mark, a byte order mark, a variation
   selector) is found, since every text is also read without them; still sent as written are a
   dictionary term with an invisible character in place of the space between its words
   (`Ana\u00adMaría\u00adLópez`, read as the words written together) unless the ML layer finds
   it, and a value written in
   Unicode tag characters alone, which some models read as the ASCII they mirror. A value
   written with digits of another script (Arabic-Indic, Persian, Devanagari, Bengali, Thai), in
   full-width or mathematical letters and digits, or with a Latin ligature is found, since every
   text is also read with them as ASCII; still sent as written are values written with
   superscript or circled digits and values written with letters of other scripts that look
   Latin (a Cyrillic `а` in an address). A phone number
   next to another number, joined by spaces, `) ` or a dash (`+34 612 345 678 4111 1111 1111
   1111`), is found, and a dash separates a card or an SSN from a number next to it; still sent
   as written are a card or an SSN joined to another number by a hyphen
   (`612 345 678-4111 1111 1111 1111`, read as part of a longer number), and one written with
   dashes inside and joined to another number by a dash (`078–05–1120–5`). A US SSN without
   hyphens is found in a text that names an SSN keyword and as the value of an object key that
   names one (`{"ssn": "078051120"}` in tool-call arguments or in an example of a tool schema), also
   when the key is written with an escape, an invisible character or letters in another form
   (`{"ｓｓｎ": …}`, `customer%5Fssn`, slice 46); still sent as written is one anywhere else, such as
   under a key that names no SSN, under one written with superscript or circled letters or with
   letters of another script that look Latin, or directly in the `examples`, `default`, `enum` or
   `const` of a schema property, whatever the property's name (`"ssn": {"default": …}`).
   Keys and tokens are found by their prefix, a URL's password by its place in the URL, `Bearer`
   and `Basic` credentials after the word (slice 42), and a password, a key or a token by the name
   it is written under, in a text (`Password=…;`, `DB_PASSWORD=…`, `"password": "…"`,
   `Authorization: Token …`) or as the value of an object key (slice 43), the key read as
   written and decoded (`api%5Fkey`, `ｐａｓｓｗｏｒｄ`, slice 46); still sent as written are
   a value in a table, in the cell after its name or under a column it names (`| Password | … |`), one
   separated from its name by HTML's marks (`<b>Password:</b> …`; Markdown's are read since slice 49),
   by a line break or by a note (`Password (admin): …`), one between backquotes that is letters only
   (`` password: `postgres` ``), and of one that holds a space the words after the first, and the
   first too when it is letters only (`` password: `correct horse 9` ``),
   an unquoted value of letters only (`DB_PASSWORD=postgres`) or a number after such a name, a
   value after a space (`--password value`, `the password is …`) or a YAML or INI passphrase
   without quotes, the part of an unquoted value after a `&`, a `,` or a bracket, a value that is
   itself the name of a secret (`password: password`, `token: GITHUB_TOKEN`, `secret: my-secret`,
   so also a passphrase of letter words that ends in one, `violet harbor secret`, and capitals
   joined by `_`, `ACME_2024_PASSWORD`; `Summer2024-Secret` and `ADMINPASSWORD` are replaced), a
   name outside the list (`pass`,
   `auth`, `credentials`, `githubToken`, `password1`, Spanish names), Ruby's `=>` and Go's `:=`,
   a value directly in a schema property (`"password": {"default": …}`), `Bearer` credentials
   shorter than 16 characters without an `Authorization` name, credentials of fewer than 16 letters
   unquoted in a text after an `Authorization` scheme word (`Authorization: Token AbCdEfGh`; quoted,
   under a key or of 16 letters or more they are replaced since slice 45), and a value of letters
   with `_`, `-` or `.` there, a password in XML that the rules do not read (a nested `<value>`
   element, a name and a value in sibling elements: a property list's
   `<key>Password</key><string>…</string>`, Hadoop's `<name>…</name><value>…</value>`, `web.xml`'s
   `<param-name>` and `<param-value>`; text mixed with a CDATA section or several sections, a
   comment inside the element, an attribute value holding `>`, curly, doubled or missing quotes
   around an attribute value, an element with an empty or placeholder `value` attribute and a
   content, an end tag in another case than its start tag, a `<param>` of several words, the content
   of an element named only by XAML's `x:Name`), an `Authorization` value whose first
   word holds a digit and is no known scheme, followed by 15 letters or fewer
   (`OAuth2 AbCdEfGh`; the first word is replaced), and the credential of an `Authorization`
   value with a line break after its scheme word, written again elsewhere (the value is
   replaced whole where it stands), `Basic` credentials holding a control character or written in a charset other
   than UTF-8 and Windows-1252 (a password in Shift_JIS or GBK), a URL password with a space, a
   quote or an angle bracket inside it or one that starts with digits followed by `/`, `?` or `#`
   (read as a port: `postgres://app:2024#Spring@localhost/app`), one that starts with `//` (read as
   the scheme of another URL; replaced in its text only with the host it forms an address with),
   one after a user whose part after
   an `@` holds other characters than a host's (`smtp://ana@ex(ample):…`), a URL password that holds
   an `@` and then a `#`, `/` or `?` in a URL with another `@` after its host, or an `@` and then
   a character a host does not hold before a later address, where it is written again elsewhere
   (`https://app:Zq7v@Px3L#m9Kd@db.example.com/?to=ana@…`,
   `postgres://app:Zq7v@Px3L!m9Kd@db.example.com,ana@…`: its part after the first `@` is sent), a
   GitLab personal access token with
   a custom prefix, and the keys of providers whose keys have no known prefix.
2. **Identification by context.** Job titles, rare events, small-town references or combinations
   of facts can identify a person without any detectable entity. No mitigation in the gateway.
3. **Content the gateway cannot read.** Images, audio and file attachments are rejected by
   default. Setting `unsupported_content: pass` forwards them unprotected.
4. **Restoration into tool calls.** When the model calls a tool, the gateway restores real
   values into the arguments, because the client-side tool needs them. A malicious document in
   the prompt (prompt injection) could make the model call a tool that sends data elsewhere, for
   example a URL fetcher. The gateway does not create this risk, but restoring makes the real
   values available to it. Mitigation: restrict the tools the application exposes, and keep
   real values out of the tools that do not need them with `policy.tool_arguments`, whose calls
   then reach the client with placeholders. Where the tool set changes often, prefer
   `default: placeholders` with the tools that need real values as exceptions, so that a new
   tool starts protected. A tool that does get real values can still send them elsewhere.
5. **Provider-side tools.** Tools executed by the provider (hosted web search, code execution)
   only ever see placeholders, so they cannot use the real values. This is safe but reduces
   usefulness.
6. **Utility loss.** Tasks that depend on the real value (guessing gender from a name,
   arithmetic on a masked number, facts about a real company) degrade or fail. Amounts and dates
   are not pseudonymised by default for this reason. A wrong link misleads the model about who
   did what: a second person named by a word of an earlier one's name (another `Alice`) gets the
   earlier person's variant. One-word names, name parts and `Don` add such links: `Mr. Smith`
   after `Dr. Smith`, the `Marie` of another person after `Anne-Marie`, and `Don` before
   another name after the Spanish `Don Juan`, which reads as a first name and a surname.
   Organisation names add two more: in a later message, another organisation that shares a
   distinctive word with an earlier one gets the earlier one's variant, and a word shared by a
   person and an organisation goes to the person. That is a utility loss, not a leak.
7. **Linkability within a request.** The provider can see that `[PERSON_1]` is the same person
   throughout a conversation, and that the placeholders of a dictionary term and its aliases
   are names of one entity (`[ORG_1_B]` is another name of `[ORG_1]`). It also sees which
   placeholders are shorter forms of one person's or organisation's name (`[PERSON_1_B]` for
   `Johnson` next to `[PERSON_1]` for `Alice Johnson`, `[ORG_1_B]` for `Brightwater` next to
   `[ORG_1]` for `Brightwater Logistics Ltd`). That is intended, since the model needs it.
   Which aliases a dictionary holds is not revealed: letters follow the order of appearance in
   the request. Numbers follow it too, so a dictionary term that an email address, a secret or
   an IBAN absorbed takes a number the provider never sees (`[EMAIL_1] and [ORG_2], then
   [ORG_1]`): it can tell that `[ORG_1]` stood inside `[EMAIL_1]`. So does a number that an
   address or a key glued to it absorbed, and a span inside it that was replaced before
   (`ana@example.org.4111 1111 1111 1111, then 5500 0000 0000 0004` gives
   `[EMAIL_1], then [CREDIT_CARD_2]`, and `…, then bob@example.org` gives `[EMAIL_1], then
   [EMAIL_3]`, for the reading `ana@example.org.4111`). So does what is found in a value
   written with backslashes, read with them (`_ortiz@example.org` in `vidal\_ortiz@example.org`) and as
   written (slice 48).
8. **Unresolved or altered placeholders.** A model may invent `[PERSON_9]` or mangle a
   placeholder beyond the tolerant pattern. The user then sees a placeholder. This is a visible
   failure, not a leak; it is counted in metrics.
9. **Fields forwarded unchanged.** The gateway pseudonymises the request fields that carry
   text for the model, message names, stop sequences and `metadata` included, the keys of the
   objects that hold data (tool-call arguments, tool inputs, input examples, metadata and the
   objects inside a schema value), the numbers of those objects, and the schema values of tool and
   output schemas (`title`, `$comment`, `enum`, `const`, `default`, `examples`, numbers included).
   Some fields are sent as they are ([usage](usage.md#fields-forwarded-unchanged)): tool and
   function names, property names, ids, the keys of objects that are not data, and numbers outside
   the objects that hold data. A value
   detected elsewhere in the request that also appears in one of them,
   as a value, a key or a number, written plainly, with `+` for its spaces, with another hyphen
   or dash, with invisible characters inside it, in another form of its digits or letters, with
   JSON escapes, percent escapes, HTML character references or backslashes before its punctuation
   or spaces, makes the leak audit reject the
   request, but a value detected only with `+` for its spaces does not, written plainly there
   (`card=4111+1111+1111+1111` in the text, `4111 1111 1111 1111` in a field sent as it is); a
   value that appears only there is sent unchanged. The audit compares `model` as a whole value,
   so a detected word inside the model id (`claude` in `claude-sonnet-5-5`) is sent; the id does
   not depend on the text. A tool name written with an underscore that only the ML layer finds in
   the text is sent as written there too, since the ML layer never reports it; that leaks only a
   tool named like someone's user name (`juan_perez`), which the tool definitions already send
   unchanged. The end user's approximate location is removed by default
   (`policy.strip_user_location`), and the citations and audio of earlier answers always are:
   OpenAI `annotations` and every key of `audio` but its `id`, and the `citations` of the
   Anthropic text blocks the dialect walks. Under `unsupported_content: pass`, a `document` or
   `search_result` block is forwarded whole, the citations of its inner text blocks included.
   The values of the request headers the gateway forwards (architecture §7) pass neither the
   engine nor the leak audit: a customer value an application puts in `x-client-request-id`,
   `idempotency-key` or a header named in `upstreams.forward_headers` is sent as written. Neither
   do the values of the two query parameters it forwards, `api-version` and `beta` (invariant 8):
   up to 64 letters, digits, `.`, `-` and `_`, which hold no email address but do hold a word, a
   card or an SSN (`beta=quintanova`, `beta=078-05-1120`), and a key. The grammar of an OpenAI
   custom tool is never changed: a request whose grammar holds a detected value is refused, but
   under `policy.tool_definitions: false` only when the value is detected elsewhere in the
   request, and a value the grammar builds from pieces
   (`4{1}1{3}`, `[.]` or `\x2E` for a dot, `"ana" "@"`) is not detected and is sent.
10. **A front proxy writing into a forwarded header.** The gateway tells request headers apart
    by name. The headers an authenticating proxy adds under its own names (the session cookie,
    the user's name, email and address, `X-Forwarded-Access-Token`) are not forwarded, but a
    value the proxy writes into a forwarded name is: its own token in `Authorization` reaches
    the provider, next to an Anthropic client's `x-api-key`. A provider key and a user's token
    cannot be told apart by name, so the deployment must not configure the proxy that way
    ([deployment](deployment.md)).

## Security invariants

Every change must preserve these. Each has at least one automated test once its slice is done.

1. No request is forwarded unless every slot went through the engine without error.
2. After pseudonymisation, no detected surface is present in any processed slot (leak audit).
3. The mapping is never written to disk, logged, or sent upstream.
4. Logs and metrics never contain request text, response text or surfaces.
5. Unknown endpoints and uninspectable content are rejected by default.
6. Restoration only replaces placeholders that exist in the mapping of the same request.
7. Of the client's request headers, only those on the allow list or named in
   `upstreams.forward_headers` are forwarded upstream, and the gateway sends no cookie of its
   own (architecture §7).
8. On a route the gateway pseudonymises, a request whose query string holds anything but the
   listed parameters is not forwarded (architecture §7).

## Reporting

See [SECURITY.md](../SECURITY.md).
