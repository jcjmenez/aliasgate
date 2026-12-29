# Using aliasgate

This guide takes you from nothing to a restored answer, then explains how to tune detection,
what changes for your users, and every error the gateway can return. Read the
[threat model](threat-model.md) before you rely on the gateway, and
[deployment.md](deployment.md) before you run it for other people.

## 1. Install

The gateway needs Python 3.12 or later, or Docker.

```bash
pip install aliasgate
```

With [uv](https://docs.astral.sh/uv/), as a command on your `PATH`:

```bash
uv tool install aliasgate
```

The ML detector (a local GLiNER model for names, organisations and addresses) is an optional
extra. It installs PyTorch and needs about 1.5 GB of memory per process (section 6.2):

```bash
pip install 'aliasgate[ml]'
```

Or run the image. `:0.21.0` has rules and dictionaries; `:0.21.0-ml` also has the ML model, baked
into the image so that the container needs no access to Hugging Face:

```bash
docker pull ghcr.io/jcjmenez/aliasgate:0.21.0
```

Check the installation:

```bash
aliasgate version
```

## 2. Configure

Start from [examples/aliasgate.example.yaml](../examples/aliasgate.example.yaml): it lists every
key with its default value and a comment. Every key is optional. An empty file is a valid
configuration (rules only, no dictionary, no ML, OpenAI and Anthropic upstreams, port 8080 on
loopback). Unknown keys are errors, so a typo stops the gateway instead of being ignored.

A small configuration for a company that wants its customers' names protected:

```yaml
detection:
  dictionary:
    files: [customers.yaml]     # relative to this file
  allow_list: ["Example Bank"]  # your own company name: never replaced
```

Any value can be overridden with an environment variable: the prefix `ALIASGATE_`, then the
keys joined by `__`, lists and mappings written as JSON. The environment wins over the file.
Sections merge key by key; any other value is replaced as a whole.

```bash
ALIASGATE_LISTEN__PORT=9000
ALIASGATE_DETECTION__ALLOW_LIST='["Example Bank"]'
```

Do not commit a real configuration or dictionary: they name real customers. The repository's
`.gitignore` already ignores `aliasgate.yaml` and `dictionary*.yaml`.

## 3. Check and serve

`aliasgate check` validates the configuration and the dictionaries, builds the detectors
(loading the model when ML is enabled) and prints a summary:

```console
$ aliasgate check --config examples/aliasgate.example.yaml
configuration: examples/aliasgate.example.yaml is valid
detectors: literal, dictionary, rules
dictionary: 3 terms in 1 file
entity types: CREDIT_CARD, EMAIL, IBAN, IP_ADDRESS, NATIONAL_ID, ORG, PHONE, PROJECT, SECRET, TAX_ID
ml: off
upstreams:
  openai: https://api.openai.com
  anthropic: https://api.anthropic.com
passthrough: none
listen: 127.0.0.1 port 8080
policy: unsupported_content=block, strip_user_identifiers=on, strip_user_location=on, tool_definitions=on, leak_audit=on, tool_arguments=restore
propagation: on
person tokens: on
org tokens: on
metrics: on
```

On a problem it prints one line per problem and exits with code 2. Lines name the field, the
file and the entry, never the value, so they are safe to paste into a ticket:

```console
$ aliasgate check --config broken.yaml
error: listen.port: Input should be less than or equal to 65535
error: dictionary file /etc/aliasgate/customers.yaml, entry 7: missing 'type'
```

`aliasgate serve` runs the gateway until you stop it:

```bash
aliasgate serve --config examples/aliasgate.example.yaml
```

`--host` and `--port` override `listen.host` and `listen.port`. On any address that is not a
loopback address, the command prints a warning: the gateway does not authenticate its clients,
so it must sit behind a trusted network boundary ([deployment.md](deployment.md)). The
`aliasgate` command is the same as `python -m aliasgate`.

With Docker, mount a directory holding `aliasgate.yaml` (and the dictionaries it names) at
`/etc/aliasgate`; nothing is baked into the image. The container listens on `0.0.0.0`, which
prints the warning above; publish the port on loopback unless the network in front of it is
trusted:

```bash
docker run --rm -p 127.0.0.1:8080:8080 -v "$PWD/aliasgate:/etc/aliasgate:ro" ghcr.io/jcjmenez/aliasgate:0.21.0
```

Arguments after the image name replace the default command, for example
`check --config /etc/aliasgate/aliasgate.yaml`. The container runs as an unprivileged user and
works with a read-only file system; [examples/docker-compose.yaml](../examples/docker-compose.yaml)
runs the example configuration that way.

| Command | Does |
|---|---|
| `aliasgate serve --config PATH [--host HOST] [--port PORT]` | Serves the gateway. |
| `aliasgate check --config PATH` | Validates the configuration and dictionaries and prints a summary. |
| `aliasgate demo --config PATH [--show-mapping]` | Pseudonymises standard input (section 5). |
| `aliasgate version` | Prints the version. |

Exit codes: 0 on success, 2 for invalid arguments or an invalid configuration, dictionary or
ML setup, 1 for anything else. An unexpected failure is reported by its exception class only,
because its message could hold text.

## 4. Point your clients at the gateway

The gateway speaks the providers' own APIs, so clients keep working unchanged apart from their
base URL. It holds no provider credentials: the client sends its usual key, and the gateway
forwards it with the provider's other headers as it received them. Other request headers are not
forwarded (section 4.4).

| Route | Forwarded to |
|---|---|
| `POST /v1/chat/completions` | `upstreams.openai`, OpenAI Chat Completions, streaming included |
| `POST /v1/messages` | `upstreams.anthropic`, Anthropic Messages, streaming included |
| `POST /v1/messages/count_tokens` | `upstreams.anthropic`; the request is pseudonymised, the token count returned as it is |
| `GET /healthz` | answered by the gateway: `{"status": "ok"}` |
| `GET /metrics` | answered by the gateway, when `metrics.enabled` (section 10) |

Every other path is rejected with `404 unknown_endpoint`, unless it is a passthrough entry
(section 4.3). An endpoint the gateway does not understand cannot be pseudonymised, so it is
never forwarded by default.

OpenAI SDK (Python):

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:8080/v1")  # the key still comes from OPENAI_API_KEY
```

Anthropic SDK (Python):

```python
import anthropic

client = anthropic.Anthropic(base_url="http://localhost:8080")  # key from ANTHROPIC_API_KEY
```

Both SDKs, and many tools built on them, also read the base URL from the environment:

```bash
export OPENAI_BASE_URL=http://localhost:8080/v1
export ANTHROPIC_BASE_URL=http://localhost:8080
```

Two runnable examples send a synthetic prompt, whole and then streamed, and print the restored
answers and the number of entities the gateway replaced (the `x-aliasgate-entities` header):

```bash
OPENAI_MODEL=gpt-4.1 uv run --with openai python examples/openai_client.py
```

```bash
uv run --with anthropic python examples/anthropic_client.py
```

With the example configuration, the provider receives `[EMAIL_1]`, `[ORG_1]` and `[IBAN_1]`
instead of the email, the company from the example dictionary and the IBAN, and the scripts
print the real values.

### 4.1 Azure OpenAI

Azure OpenAI serves the OpenAI-compatible API under `/openai/v1/`. `upstreams.*.base_url` may
end in a base path, and the request path is appended to it unchanged, so the base path is
`/openai`:

```yaml
upstreams:
  openai:
    base_url: https://YOUR-RESOURCE.openai.azure.com/openai
```

Clients still point at the gateway as for OpenAI (`base_url="http://localhost:8080/v1"`), send
the resource key, which the gateway forwards unchanged, and use the deployment name as `model`.
Both ways of sending the key work: the `api-key` header, and `Authorization: Bearer <key>`,
which is what the plain OpenAI SDK sends (checked on 2026-11-20).

What does not work:

- A `base_url` ending in `/v1`: requests would go to `/v1/v1/...`.
- A query string in `base_url`: the configuration rejects it. The client sends its own: on the
  routes above the gateway forwards `api-version` and `beta` (which older Anthropic SDKs add),
  each with a value of up to 64 letters, digits, `.`, `-` and `_`, and answers any other query
  string with `400 unsupported_query`, because nothing in it is pseudonymised. A passthrough
  endpoint (`GET /v1/models?limit=20`) keeps its query string.
- Azure's older paths, `/openai/deployments/{name}/chat/completions?api-version=...`, which the
  `AzureOpenAI` client class uses: they are not gateway routes. Use the plain `OpenAI` client.

### 4.2 Claude in Microsoft Foundry

Foundry serves the Messages API under `/anthropic/v1/`:

```yaml
upstreams:
  anthropic:
    base_url: https://YOUR-RESOURCE.services.ai.azure.com/anthropic
```

Clients send the Foundry key in `x-api-key` (what the Anthropic SDK does with `api_key`) and the
deployment name as `model`. `count_tokens` works on Foundry; the Models API does not exist there
(checked on 2026-11-18).

### 4.3 Passthrough entries

An endpoint that carries no customer data, such as a model list, can be forwarded unchanged:

```yaml
upstreams:
  passthrough_paths: ["anthropic GET /v1/models"]
```

An entry is `"<upstream> <METHOD> <path>"`: upstream `openai` or `anthropic`, method `GET`,
`POST` or `DELETE`, and a path of non-empty segments of letters, digits and
`-._~!$&'()*+,;=:@`, with no `%` escapes, query, trailing slash, or `.` and `..` segments. A
method and path may appear in only one entry, so that the path names exactly one upstream; both
providers serve `GET /v1/models`, so only one of them can be passed through. A passthrough
request and its answer are **not pseudonymised**: never list an endpoint that carries
customer data. The gateway answers errors on a passthrough route in its upstream's error shape.

### 4.4 Headers

The gateway forwards these request headers, in any letter case, unchanged and in order:
`authorization`, `x-api-key`, `api-key`, `content-type`, `accept`, `user-agent`,
`idempotency-key`, `x-client-request-id`, and every name starting with `anthropic-`, `openai-`
or `x-stainless-`. Those are the headers the providers read and their SDKs send. Every other
request header is left out. That includes the ones an authenticating proxy in front of the
gateway adds under its own names: the session cookie, the user's name and email, the client's
address and `X-Forwarded-Access-Token`. The gateway reads names only, so a value the proxy
writes into a forwarded name, such as its own token in `Authorization`, is forwarded: configure
the proxy not to ([deployment](deployment.md)). The request log line counts the headers left
out (`dropped_headers`, section 10), never their names.

To forward another header, such as a tracing id or a header set with
`ANTHROPIC_CUSTOM_HEADERS`, list its exact name:

```yaml
upstreams:
  forward_headers: [x-trace-id]
```

A name listed there reaches the provider with every request. Never list a header that carries
who the user is. Hop-by-hop headers, `host`, `content-length` and `accept-encoding` are never
forwarded, and the configuration refuses them. The gateway keeps no cookie a provider sets,
so none is sent with a later request. Response headers are returned to the client without the
hop-by-hop headers, `content-length` and `content-encoding`; a streamed answer gets its own
`content-type` and `cache-control`.

## 5. Dictionaries and the allow list

Rules find values with a fixed shape. Names of customers, projects and codenames need a
dictionary:

```yaml
# customers.yaml
terms:
  - term: Globex S.L.
    type: ORG
    aliases: [Globex, Globex Group]   # optional: other names of the same entry
  - term: Project Falcon
    type: PROJECT      # your own entity types are allowed: upper case, [A-Z_], 40 characters
  - term: "Yes Bank"   # quote terms YAML would read as something else (yes, no, numbers)
    type: ORG
```

A term matches as a whole term, ignoring case, with any whitespace or one `+` between its words
(`Ana+María+López`) and any hyphen or dash where it has one: `Ana-María López` also matches
`Ana‑María López` and `Ana–María López`. A text that writes a term with invisible characters
inside it (`Ló\u00adpez`, with a soft hyphen) matches too, and a term's own invisible characters
are ignored. So does a text that writes it in full-width or mathematical letters, with a Latin
ligature (`Oﬁcina` for `Oficina`) or with digits of another script, and a term's own such
characters are read as ASCII. A term also matches between the `_` of Markdown's emphasis
(`_Ana María López_`) or on a line to fill in (`____Ana María López____`), but not inside an identifier:
`cliente_quintanova_id` stays as written. An alias that differs from its term only in case, whitespace,
hyphens, dashes, invisible characters or such forms is an error, since the term already matches
it. Where
several terms match at one position, the longest wins; a dictionary match also beats a rule or
the ML model on the same text. Two terms that share a word (`Ana María` and `María López` in
`Ana María López`), and a term that covers only a part of a longer value (`Quintanova` in
`Quintanova Ruiz`, a person for the ML model, or `Lote 4111` in `Lote 4111 1111 1111 1111`), are replaced
with it as one value, of the type of the one that covers the whole or, when none does, of the term.
The term keeps its own placeholder where it stands alone, and also where the rest is only a title or
a legal form (`Don [PERSON_1]`, `[ORG_1] S.L.`). A term inside an email address, a secret or an IBAN does not cut
it: the whole value is replaced as an email, a secret or an IBAN (`juan.perez@acme.example.com`
becomes `[EMAIL_1]` with `ACME` in the dictionary), and the term is still looked for elsewhere in
the request; a term that is the whole address keeps its own type. In the same way an email
address or a secret glued to a card, an IBAN, a phone number or an identifier, without a space
between them, is replaced whole with it as the address or the secret
(`ana@example.org.4111 1111 1111 1111` becomes `[EMAIL_1]`), and the number is still looked for
elsewhere in the request. The same term
with two types, in one file or across files, is an error. List several files under
`detection.dictionary.files`; relative paths are resolved against the configuration file's
directory.

**Aliases** are other names of one entry, matched exactly like its term. The term and its
aliases share one number, and each name gets its own placeholder: the first name seen in a
request is `[ORG_1]`, and the next ones `[ORG_1_B]`, `[ORG_1_C]` and so on, in the order they
appear. The model can tell that `[ORG_1]` and `[ORG_1_B]` are one organisation, and each
placeholder is restored as the name it replaced:

```console
$ echo "Globex S.L. signed. Globex pays in May." | aliasgate demo --config aliasgate.yaml
[ORG_1] signed. [ORG_1_B] pays in May.
entity type  entities  occurrences
ORG                 2            2
```

An entry may have up to 25 aliases. These stop the start-up, and the message names entry
positions, never the names: an empty alias, an alias that repeats its term or another alias of
the entry, more than 25 aliases, and a term or alias that also belongs to another entry
(`terms 3 and 7 share a term or alias`). An entry listed twice with the same term and type is
ignored, as before, but only when neither copy has aliases.

The **allow list** holds terms that are never replaced, typically your own company's and
products' names, which the ML model or a dictionary would otherwise replace. A detected value is
dropped when it is the same as an allow-list entry after normalisation (invisible characters
removed, every hyphen and dash read as `-`, other forms of digits and letters read as ASCII,
Unicode NFKC, case folding, whitespace collapsed). It must be the whole value:
allowing `ACME` does not keep `ACME Corporation`.

Try both on sample text with `aliasgate demo`, which reads standard input and prints the
pseudonymised text, with counts by entity type on standard error:

```console
$ echo "Ask Globex S.L. about Project Falcon, mail juan.perez@example.com" | aliasgate demo --config aliasgate.yaml
Ask [ORG_1] about [PROJECT_1], mail [EMAIL_1]
entity type  entities  occurrences
EMAIL               1            1
ORG                 1            1
PROJECT             1            1
```

`--show-mapping` also prints each placeholder and the value it replaced. That is the only place
where aliasgate prints detected values: use it on your own terminal, never in CI logs or shared
sessions. `demo` never runs inside `serve`.

## 6. Tuning detection

Detection runs in layers, and where two results overlap, the higher layer wins: placeholder
literals already in the text, then dictionaries, then rules, then ML, then propagation. Measure
the effect of a change with the [evaluation harness](evaluation.md) on samples of your own data.

Every text is also read with its escapes and encodings decoded, because tool results and
pasted documents are often written by a program. Python's `json.dumps` writes `José Pérez` as
`Jos\u00e9 P\u00e9rez` and a line break as `\n`, which would otherwise hide a dictionary term,
break the word boundary of an IBAN written right after `\n`, or cut an email in two. A web page
writes it as `Jos&eacute; P&eacute;rez` or `Jos&#233; P&#233;rez`, and a link as
`?who=Jos%C3%A9%20P%C3%A9rez`, or `?who=Jos%C3%A9+P%C3%A9rez` as forms write a space. The
decoded form decodes JSON escapes, percent escapes (UTF-8, or Windows-1252 for bytes that are
not) and HTML character references (numeric ones, and named ones written with their `;`), and
reads a `+` between two letters or digits as a space in a text that holds a percent escape and
inside a URL query or a form body (`?iban=ES91+2100+…`, `who=Juan+Ruiz+Gil&lang=es`); such a value
is replaced and restores with its `+`, with a placeholder of its own. A
value found in any form is replaced whole, escapes included (`{"customer": "[PERSON_1]"}`,
`?who=[PERSON_1]`), and a document nested inside another, or encoded twice, is decoded up to
eight levels. A text without `\`, `%` or `&` is read once, as before. Base64, quoted-printable
(`=C3=A9`), escapes JSON does not define before a letter or a digit (`\x41`) and a named reference
without its `;` are read as written. Elsewhere, in prose, code or the `key=value` pairs of a log line, the rules for
numbers still read a `+` between two letters or digits as a space
(`Wire it to ES91+2100+…`, `card=4111+1111+1111+1111`), a phone number only when it starts with
a plus sign (`tel=+34+612+345+678`), and dictionary terms accept one between their words; such a
value restores with its `+`, with a placeholder of its own. An email address and a private key
keep their `+` (`ana+billing@mail.example.com` is one address). A phone
number written with `+` that does not start with a plus sign, national or after an exit code
(`612+345+678`, `0034+612+345+678`), is read as written, since a sum could be one.

A text that holds a backslash before ASCII punctuation or a space is also read without it, as
Markdown converters, regular expressions and shells write it: `vidal\_ortiz@example.org`,
`078\-05\-1120`, `\(415\) 555\-2671` and `/home/Ana\ María\ López` are the values without
backslashes, and are replaced backslashes included.

### 6.1 Entity types

`detection.rules.enabled_types` selects the rules. The defaults are `EMAIL`, `PHONE`, `IBAN`,
`CREDIT_CARD`, `NATIONAL_ID` (Spanish DNI and NIE, US SSN), `TAX_ID` (Spanish CIF),
`IP_ADDRESS` and `SECRET` (keys and tokens with a known prefix: `sk-`, GitHub, AWS, Slack,
Stripe, Google, Hugging Face and GitLab; JSON Web Tokens; PEM private keys; the password of a
URL; the credentials of `Bearer` and `Basic` authorization; and a password, key or token under a
name that names it). `URL` exists
and is off by default, because URLs are often needed as they are. With `URL` enabled, a URL is
replaced whole, and the values the rules or a dictionary find inside it are replaced where they
are written again elsewhere in the request (a URL's password, a `?api_key=` value, the SSN of a
`?ssn=` query). Card, IBAN and identity
numbers are checked with their checksums, phone numbers with `phonenumbers`; numbers without an
international prefix are read in the regions of `detection.rules.phone_regions` (`ES` and `US`
by default). Amounts and dates are not replaced: the model needs them, and they rarely
identify anyone on their own. The exception is an amount whose digits, or some of its digit
groups in a row, form a valid phone number of a configured region (`961 234 567`, or
`13.712.345.678`, which becomes `13.[PHONE_1]`).

The forms each rule recognises:

- **DNI, NIE and CIF** with or without a hyphen, a space or a `+` before the control letter, a
  CIF also after its first letter, and with the digits grouped by dots: `12.345.678-Z`,
  `X-1.234.567-L`, `B-58.818.501`, `12345678+Z`.
- **IBAN** with or without spaces between its groups, or with a hyphen before every group
  (`ES91-2100-0418-4502-0005-1332`), or a `+` for each space (`ES91+2100+0418+4502+0005+1332`),
  in any letter case. An IBAN of one of the 89 countries of the SWIFT IBAN Registry has that
  country's length (24 for `ES`, 22 for `DE` and `GB`), and is found at that length also when
  letters or digits are glued after it (`ES91 2100 0418 4502 0005 1332hola` gives
  `[IBAN_1]hola`); an IBAN of any other two letters has 15 to 34 characters.
- **Card and US SSN** also right after a word and a hyphen, or followed by one
  (`SSN-078-05-1120`, `Visa-4111111111111111`); a hyphen with a digit on its other side makes
  them part of a longer number (`1-078-05-1120`). A card also with a `+` for each space
  (`4111+1111+1111+1111`), and an SSN so next to its keyword (`SSN 078+05+1120`), as the form
  without hyphens below.
- **US SSN** with hyphens (`078-05-1120`) anywhere. Without hyphens (`078051120`,
  `078 05 1120`) in a text that names one of the keywords `SSN`, `SSNs`, `SS#` or
  `social security`, in any case, anywhere in that text, before or after the number: a table
  whose header says `SSN`, or a keyword on the line before, is enough. JSON keys such as
  `"ssn":` count when the JSON is part of the text. Every plausible nine-digit number of such a
  text is replaced, so an order number or a Spanish mobile written without spaces in it
  becomes `NATIONAL_ID`. Without hyphens also as the value of an object key that names an SSN
  in tool-call arguments, tool inputs, input examples, metadata and the objects inside a schema's
  `examples`, `default`, `enum` and `const` (`{"ssn": "078051120"}`,
  `{"customer": {"socialSecurityNumber": 219099999}}`, `{"ssns": ["078051120"]}`): the key holds
  one of the keywords, or its words, split at punctuation and where the case changes, hold
  `ssn`, `ssns` or `social security` (`customer_ssn`, `customerSSN`, `ssnNumber`,
  `Social Security Number`). Still read as written: a bare number under any other key (`tin`,
  `tax_id`, `order_id`), under an object named like an SSN (`{"ssn": {"value": "078051120"}}`),
  and directly in the `examples`, `default`, `enum` and `const` of a schema property, whatever the
  property's name (`"ssn": {"default": "078051120"}`).
- **Email** with letters of any script (`josé@example.com`, `juan@bücher.example`) and with an
  apostrophe inside the local part (`o'connor@example.com`). In scripts written without
  spaces, the replaced span can include the words next to the address. A `_` after the address ends
  it: `_ana.vidal@example.org_` and `ana.vidal@example.org_2024.mbox` keep what is around the address.
- **PEM private keys** from the BEGIN line to the END line, or, when the END line is missing,
  to the end of its base64: each following line made only of base64 characters, and the base64
  written on the BEGIN line itself, joined with spaces, tabs or nothing. On one line, the key
  runs while each piece follows a full line of 64 characters, so the word after the key is kept
  unless its last piece has 64 characters or more. The line breaks may be JSON escapes (`\n`).
- **Keys of common providers**: Stripe secret, restricted and organisation keys, live and test
  (`sk_live_…`, `rk_test_…`, `sk_org_live_…`), and webhook signing secrets (`whsec_…`), with 20
  letters and digits or more; Google API keys (`AIza` and 35 or more letters, digits, `-` or
  `_`); Hugging Face tokens (`hf_…`, `hf_oauth_…`, 20 or more); every token prefix of GitLab's
  table (`glpat-`, `gldt-`, `glrt-`, `gloas-` and the others, 20 or more, with the dots of a
  routable token) and the value of the `_gitlab_session` cookie. A key glued to more letters is
  replaced with them. Publishable Stripe keys (`pk_…`) are not secrets, and a GitLab personal
  access token with a custom prefix is not found.
- **The password of a URL**, in any scheme (`postgres://app:<password>@localhost:5432/app`,
  `redis://:<password>@cache:6379/0`, `smtp://ana.vidal@example.org:<password>@mail:587`, a user
  that holds an `@` included): only the password is replaced, and the scheme, the user, the
  host and the path stay. It runs to the last `@` before a space, a quote or an angle bracket, so a
  `#`, `&`, `/` or `@` written unescaped stays inside it, and a URL that also holds an `@` after its
  host (`?to=ana@example.org`) has everything up to that `@` replaced, and the password itself is
  still replaced where it is written again, unless it holds an `@` itself followed by a `#`, `/`,
  `?` or another character a host does not hold. Each URL of a list written without spaces
  (`amqp://app:<password>@h1;amqp://app:<other>@h2`) has its own password replaced. A port and a path after a
  host (`http://localhost:3000/@alice`) are not a password. A password and the host after it are not
  taken for an email address, as they were before slice 42, unless the password holds an `@`, a `/`,
  a `?` or a `#`: then a host with a dot, and an address the URL holds after its host, are replaced
  with the password as one value, and the password alone is replaced where it is written again
  (`Authentication failed for password …`). After a port, an address that follows a `,`, a `;` or
  another separator (`smtp://relay:587,ana.vidal@example.org`) is replaced whole, and so is one
  after an item of a list or a word written without a space
  (`https://www.example.org;email:ana.vidal@example.org`). After a user that holds such a
  character, the SMB form `smb://DOMAIN;user:<password>@fs.example.org` included, the password is
  replaced with the host. A password is a secret even when it is a word or a default
  (`postgres`, `password`): like any detected value it is replaced wherever it appears in the
  request, and a request that also holds it where the gateway does not replace values, such as a
  schema property named `password`, fails with `500 leak_audit_failed`. Still sent as written: a
  password with a space, a quote or an angle bracket inside it, and one that starts with digits
  followed by `/`, `?` or `#`, which is read as a port (`postgres://app:2024#Spring@…`).
- **Authorization credentials**: what follows `Bearer`, in any case, when it has 16 characters or
  more (`Authorization: Bearer <token>`, `"Authorization": "Bearer <token>"`, or the value `Bearer
  <token>` alone), and what follows `Basic` when it decodes from base64 to `user:password`, read as
  UTF-8 or Windows-1252. The word stays, and a word written twice (`Bearer Bearer <token>`) still
  gives the credentials. Still sent as written: a shorter bearer token without an `Authorization`
  name before it (see the next item).
- **A password, a key or a token under a name that names it** (slice 43). The names: those whose
  words end in `password`, `passwd`, `passphrase` or `secret`; `api_key`, `access_key`,
  `secret_key`, `private_key`, `signing_key`, `encryption_key` and `master_key`; `token`,
  `access_token`, `refresh_token`, `auth_token`, `api_token`, `bearer_token`, `session_token`,
  `id_token`, `oauth_token`, `bot_token` and `user_token`; `pwd`; `authorization`; and a name in
  capitals that ends in `_TOKEN` (`GITHUB_TOKEN`), in any case and writing (`DB_PASSWORD`,
  `adminPassword`, `x-api-key`, `clientSecret`). In a text, the value after such a name and `=` or
  `:` is replaced: a connection string (`Password=…;`, `Pwd={…};`), an environment file
  (`DB_PASSWORD=…`), YAML, INI, a JSON text (`"password": "…"`), a header (`X-API-Key: …`), a query
  (`?api_key=…`), an option (`--password=…`), code (`password="…"`) and XML: an element so
  named, with or without attributes, a namespace prefix or a CDATA section
  (`<password>…</password>`, `<wsse:Password Type="…">…</wsse:Password>`,
  `<password><![CDATA[…]]></password>`), and an element whose `key` or `name` attribute names one
  (`<add key="DbPassword" value="…"/>`, `<property name="password" value="…"/>`,
  `<entry key="db.password">…</entry>`, also with a prefix: `android:name`; not XAML's
  `x:Name`, which names a control, though an unprefixed `Name` is read), but not the
  description of a documentation comment (`/// <param name="password">The password to
  use.</param>`, a `<param>` of several words). An unquoted value counts only when
  it holds a digit or a symbol, so
  `token: str` or `password: The password to use` in code and documentation stay. As the value of
  an object key that names one, in tool-call arguments, tool inputs, input examples, metadata and
  the objects inside a schema value, the whole value is replaced (`{"client_secret": "…"}`). The
  name stays; after `Authorization` only the credentials after the scheme word are replaced
  (`Authorization: Token <token>`, also a short `Bearer` one), letters only included when quoted or
  under a key, and from 16 letters unquoted in a text; fewer letters, and a number, unquoted in a
  text are sent. A first word with a digit and no scheme before it is replaced too (`Authorization:
  <credential> user=app`), and so is a word of 16 letters or more, but a scheme word such as Azure's
  `SharedAccessSignature`. A connection string written in code or in Markdown is read too
  (`"…;PWD={Zq7v;Px3L}"`, `` `…;Pwd={…}` ``), but not a format field (`f"token: {token_name}"`); one
  whose variable holds a digit (`f"token={tok1}"`) is replaced. Not replaced: a placeholder
  (`${DB_PASSWORD}`, `<password>`, `***`, `hf_...`, `null`), a value that is itself the name of a
  secret (`{"password": "password"}`, `"GITHUB_TOKEN"`, `"my-secret"`, so a tool whose schema has
  such a property does not fail the audit; `mysecretpassword`, `ADMINPASSWORD` and
  `Summer2024-Secret` are replaced), and a path under `pwd`. More than the secret is sometimes
  replaced: a first word with a digit after `Authorization` in prose (`OAuth2`), a name of 16
  letters or more after it in code (`headers: { Authorization: authorizationHeader }`), a variable
  in braces before `;` in code (`f"PWD={db_pass};"`), and a label under a name that names a secret,
  as in Android's `<string name="forgot_password">Forgot password?</string>`, an HTML
  `<button name="show_password">Show</button>` or a JSON translation file. A
  word that is a password is replaced wherever it appears (`{"password": "admin"}` replaces every
  `admin`), and when the request also holds it where the gateway does not replace values, such as
  a role or a type (`{"password": "user"}` with `"role": "user"`), it fails with
  `500 leak_audit_failed`, and so does every later request that sends that tool call again. So does
  a tool whose example gives a type as the password, as generated examples do
  (`"examples": [{"username": "string", "password": "string"}]` next to `"type": "string"`): write
  `"password": "<password>"`, `"***"` or `"password"` there.
  In Markdown, the marks of emphasis and code around the name or the value are not in the way
  (`**Password:** …`, `**Password**: …`, `` `DB_PASSWORD`: `…` ``), and stay as written; a value between
  backquotes is replaced up to the last one. A key named in two words is read too (`API key: …`,
  `Secret key: …`, also `access`, `private`, `signing`, `encryption` or `master` before `key`).
  Still sent as written: an unquoted value of letters only (`DB_PASSWORD=postgres`) or a number, also
  between backquotes, a value between backquotes that holds a space, but its first word when that one
  counts, a value in a table
  (`| Password | … |`) or after HTML's marks (`<b>Password:</b> …`),
  the part of an unquoted value after a `&`, a `,`, a quote, a bracket or a parenthesis, an
  unquoted value right before a `(` (`password=Zq7vPx3L(2024)`), a value after a space
  (`--password value`, `the password is …`), a passphrase without quotes in YAML or INI, other
  names (`pass`, `auth`, `credentials`, `githubToken`, `password1`, `MYSQL_PWD`, Spanish names),
  Ruby's `=>` and Go's `:=`, and a value directly in the `examples`, `default`, `enum` or `const`
  of a schema property, whatever the property's name.
- **URL**, when enabled, is replaced whole, together with everything that overlaps it: an
  email, a token or credentials inside it, a dictionary term inside it, and a value that starts
  inside it and goes on after it, such as a card or a phone number written with spaces after
  the last `/`.
- **Phone numbers** also next to other numbers, before or after them, joined by spaces, `) ` or
  a dash: `+34 612 345 678 4111 1111 1111 1111`, `(+34 612 345 678) 12345678Z`,
  `Pedido 4521 612 345 678`, `612 345 678–100234`. Where several phone numbers could start at
  the same digit group, the longest is replaced, so a number of a country whose numbers vary in
  length can take the digits that follow it (`+49 30 123456 7 2`). With a `+` for each space
  only when the number starts with a plus sign (`tel=+34+612+345+678`), since a sum such as
  `612+345+678` would often read as a phone number; so not after an exit code
  (`0034+612+345+678`).

Wherever a rule accepts a space between groups (IBAN, card, phone number, DNI, NIE, CIF, SSN), it
accepts any Unicode space too: a no-break space (U+00A0), a narrow no-break space (U+202F), a
thin space (U+2009), as documents copied from the web or from PDF write them.

Wherever a rule for numbers accepts a hyphen (IBAN, card, phone number, DNI, NIE, CIF, SSN), it
accepts any Unicode hyphen or dash too: the hyphen (U+2010), the non-breaking hyphen (U+2011)
that word processors insert, the figure dash (U+2012), the en dash (U+2013), the minus sign
(U+2212), the full-width hyphen-minus (U+FF0D) and the others of Unicode's dash punctuation. An
email accepts the Unicode hyphens but not the dashes, so an em dash glued to an address in prose
stays outside it; an address written with a dash inside (`ana–lopez@example.org`) is replaced
from the character after the dash. A soft hyphen (U+00AD) is not read as a hyphen. A dash
between a card or an SSN and another number separates them, so the card of
`612 345 678–4111 1111 1111 1111` is replaced; a hyphen makes them part of a longer number
(`612 345 678-4111 1111 1111 1111` and `2024-4111111111111111` hold no card).

When the rules find two values that overlap, such as a phone number and a card candidate that
starts inside it and ends inside the card after it (one candidate in ten passes the Luhn
check), they are replaced by one placeholder, of the type that would have won the overlap (a
card, an IBAN or an identity number before a phone number): `+43 1 234 5678 4111 1111 1111 1111`
becomes `[CREDIT_CARD_1]`, so no digit of either is sent.

Every value is also found with invisible characters inside it: the soft hyphen (U+00AD) that
hyphenation inserts, the zero-width space (U+200B) that pages put inside long strings, the
zero-width joiners, the word joiner (U+2060), the byte order mark (U+FEFF), the direction marks
and isolates that chat apps put around phone numbers, the variation selectors, and the other
default ignorable code points of Unicode, also when a page or a document writes them escaped
(`&shy;`, `&#8203;`, `\u200b`). Each text is read without them, as the provider's model reads it, so
`4111 11\u200b11 1111 1111` is a card. An invisible character in place of a space reads as no
space: `Ana\u00adMaría\u00adLópez` is the words written together, which a dictionary term
`Ana María López` does not match.

Every value is also found written with other forms of its digits and letters: the digits of
other scripts (Arabic-Indic `٤١١١ ١١١١ ١١١١ ١١١١`, Persian, Devanagari, Bengali, Thai and the
others), the full-width forms that Chinese, Japanese and Korean input methods type
(`１２３４５６７８Ｚ`, `info＠example.org`), the mathematical letters and digits that social
networks use for bold or monospace text (`𝟒𝟏𝟏𝟏 𝟏𝟏𝟏𝟏 𝟏𝟏𝟏𝟏 𝟏𝟏𝟏𝟏`), and the Latin ligatures of
text copied from a PDF (`ﬁona.ﬂores@example.org`), also when a page writes them escaped
(`&#65300;`). Each text is read with them as ASCII, as the provider's model reads it.
So is the key of an object in tool-call arguments, tool inputs, input examples, metadata and
schema values: a key written with an escape, an invisible character or letters in another form
(`{"ｓｓｎ": "078051120"}`, `{"api%5Fkey": "…"}`, `customer&#95;ssn`) names an SSN or a
secret as the key written plainly does.
Superscripts (`²`), circled numbers (`①`), Roman numerals, `º` and letters of other scripts that
look Latin (a Cyrillic `а`) are read as written.

### 6.2 The ML detector

Names, organisations and addresses that no dictionary lists need the ML detector. It needs the
`ml` extra (or the `-ml` image) and `detection.ml.enabled: true`; enabled without the extra, the
gateway refuses to start and names the install command.

- **Model.** `urchade/gliner_multi_pii-v1`, licensed Apache-2.0, trained for English, French,
  German, Spanish, Portuguese and Italian. Its base encoder, `microsoft/mdeberta-v3-base`, is
  MIT-licensed. Other GLiNER models work if they accept the configured labels.
- **Pinning.** `model` and `revision` (a commit of the model repository) are set together; the
  default revision is pinned. Loading the model also fetches the tokenizer of
  `microsoft/mdeberta-v3-base` at its default branch, which the pin does not cover. The `-ml`
  image downloads both at build time and runs with `HF_HUB_OFFLINE=1`, so what it loads cannot
  change after the build. For a model in a local directory, set `model` to the directory and
  `revision: null`.
- **Downloads.** Outside the image, the model (about 1.2 GB) is downloaded from Hugging Face at
  the first start and cached in `~/.cache/huggingface`. Set `HF_HUB_OFFLINE=1` once it is
  cached.
- **`threshold`** (0.4) is the score from which a model result counts. It is low on purpose: a
  missed name is a leak, an extra one only costs utility. The model over-predicts; it may take a
  phrase such as "the meeting with the client" for a person.
- **Extra detections that reject a request.** An extra detection that equals a string the
  gateway forwards unchanged makes the leak audit (section 9) reject the request with
  `leak_audit_failed`, because the audit finds the replaced word there. Several cases never do:
  - the message roles (`system`, `developer`, `user`, `assistant`, `tool`, `function`) are never
    reported on their own, so `Creates a user.` is forwarded as written;
  - a tool name written with an underscore (`create_user`) is never reported on its own, so
    `Call create_user first.` is forwarded as written;
  - a parameter is not replaced in lower case through name linking: when the model takes
    `Customer name.` for a person, the description becomes `[PERSON_1].` but the parameter
    `customer` keeps its name (section 6.3);
  - the model's name in the text (`You are Claude` with a `claude-*` model) is replaced, and the
    audit no longer finds it inside `model`, which it compares as a whole value.

  What can still cause it: a property name that the model takes on its own (a parameter
  `manager` described as `The manager to look up.`), a tool name without an underscore
  (`CreateUser`, `searchOrders`), and a dictionary term that is a role word, which is replaced
  like any other term. A `_` at the edge of a property name does not hide the word: the company
  `Meta` in the text refuses a tool with a property `_meta`, as it does one with `meta`. Put the word
  on the allow list (`manager`, `CreateUser`); it is then
  never replaced anywhere, which costs nothing for a tool or property name.
- **`labels`** maps model labels to entity types (`person: PERSON`, `organization: ORG`,
  `address: ADDRESS`). `ALIASGATE_DETECTION__ML__LABELS` replaces the file's labels; it does not
  merge with them.
- **`window_words`** (250) and **`overlap_words`** (50). Long texts are cut into overlapping
  windows. Both count words as the model does: a run of letters and digits, or one punctuation
  mark, so a CSV line has many more words than it seems. The model reads at most 384 words per
  window; the gateway refuses a window it would truncate, and runs one full window at start-up,
  so a `window_words` the model cannot take stops the gateway before it serves a request.
- **`cache_entries`** (4096). Conversations resend their history, so results are cached per
  text, in memory only, holding spans and no text. 0 disables the cache.
- **Texts with escapes are read more than once.** A text that holds JSON escapes, percent escapes or
  HTML character references, such as pasted code, a JSON document with line breaks, an HTML
  page or a text with percent-encoded links, is read as written and decoded (section 6), so the
  model runs twice on it, and once more when it also holds backslashes before punctuation or
  spaces. The cache serves every form when the history is resent.

Measured on an Apple M5 Pro CPU: about 1.5 GB of resident memory per process, about 7 s to
start with the model cached, and about 140 ms for 200 words. One inference runs at a time per
process.

### 6.3 Propagation and person names

With `detection.propagate` (on by default), every value detected once is also replaced
everywhere else in the same request, ignoring case and whitespace, when it is at least
`min_propagation_length` (3) characters long. This catches a name the model found in one message
and missed in the next. Keep it on. If short values cause replacements you do not want, raise
`min_propagation_length` instead.

With propagation off, a value detected in one place and missed in another stays in the outbound
body, and the leak audit (section 9) rejects the request with `leak_audit_failed`.

With `detection.person_tokens` (on by default), the shorter forms of a detected person's name
are protected too. Once a full name such as `Alice Johnson` or `Juan Pérez García` is detected
(by the dictionary or by the ML layer), each word of it that stands alone elsewhere in the
request is replaced as a variant of that person: `Johnson`, `Ms. Johnson`, `Alice` and
`Sr. Pérez` become `[PERSON_1_B]`, `[PERSON_1_C]` and so on, and each is restored as written.
A run of the name's words (`Juan Pérez`) that a detector found also becomes a variant instead
of getting a number of its own.

- It needs a detected name of a person: at least two words that are not a title (`Ms.`,
  `Sr.`, `Dña.`), a particle (`de`, `del`, `van`, `and`) or an initial (`J.`), or one such word
  with a title or an initial (`Dr. Smith`, `J. R. Smith`, `Sr. Pérez`), or one hyphenated word
  (`Anne-Marie`). The words must be at least `min_propagation_length` characters long. A
  particle is not enough: a detected `El cliente` is not a person.
- Each part of a hyphenated name is a shorter form too: `Anne`, `Marie` and `Fowler` after
  `Anne-Marie Fowler`, `Lorca` after `Federico García-Lorca`.
- `Don` is the English first name when the rest of the name has exactly one word (`Don Draper`),
  and the Spanish title otherwise (`Don Juan Pérez`). `Don't` is never replaced for it.
- Lower-case shorter forms are replaced too (`thanks larry` after `Larry Thompson`), unless the
  word is a common English or Spanish word on a fixed list of 639 words, which holds
  closed-class words (`and`, `para`, `con`), common words that are also names (`brown`,
  `mesa`, `rubio`, `rosa`) and the message roles (`user`, `tool`). A word on the list is
  replaced only where it starts with an upper-case letter, so `la mesa` stays as written next
  to `Pedro Mesa`, and so do `it will` next to `Will Stone` and `the tool` next to `Ana Tool`.
  A name that a detector returns in lower case gives no lower-case replacement.
- The names a request uses as identifiers (its tool and function names, and the property names
  and `required` entries of its tool and output schemas) are treated like the words on that
  list, in that request only, with or without a `_` at their edges: with a property `canal` or
  `_canal`, `el canal` stays as written next to
  `Ana Canal`, while `Canal ya lo sabe.` is still replaced. The same holds for organisations:
  with a property `status`, `report the status` stays as written next to
  `Status Logistics Ltd`.
- A word that two persons of the request share (`Smith` for `Bob Smith` and `Alice Smith`) gets
  a number of its own instead of either person's.
- Words nobody detected are replaced by the propagation step, so with `propagate: false` only
  the shorter forms a detector found are linked, and the others stay in the outbound body.
- Words on the allow list are never replaced. They do not decide whether a detected name is a
  person: with `jordan` allowed, `Michael` after `Michael Jordan` is still replaced.

Set `detection.person_tokens: false` (or `ALIASGATE_DETECTION__PERSON_TOKENS=false`) to turn it
off: shorter forms are then replaced only where a detector finds them, with a number of their
own.

With `detection.org_tokens` (on by default), the shorter forms of a detected organisation's name
are protected in the same way. Once a full name such as `Brightwater Logistics Ltd` or
`Transportes Ventisquero S.L.` is detected, each distinctive word of it that stands alone
elsewhere in the request (`Brightwater`, `Ventisquero`, `Ledesma` after
`Albarrán y Ledesma S.A.`) and the name without its legal form (`Brightwater Logistics`,
`Transportes Ventisquero`) are replaced as variants of that organisation (`[ORG_1_B]`,
`[ORG_1_C]`), and each is restored as written. A shorter form that a detector found (a
distinctive word, or a run of the name's words) also becomes a variant instead of getting a
number of its own.

- It needs a detected organisation: any `ORG` value, found by the dictionary or by the ML
  layer.
- A distinctive word is a word of the name that is not a legal form (`Ltd`, `Inc.`, `GmbH`,
  `S.L.`, `S.A.`, compared without their dots, 34 in all), a connector (`and`, `y`, `of`, `the`,
  `de` and the other particles above), a generic word (`Logistics`, `Consulting`, `Grupo`,
  `Transportes`, from a fixed list of 210 English and Spanish words) or a common word (the list
  above), and that is at least `min_propagation_length` characters long. So
  `Logistics costs rose` stays as written, and so does `Stone` after `Stone Logistics Ltd`. A
  generic word missing from the list counts as distinctive, so it is replaced on its own, in
  lower case too (`widgets` after `Acme Widgets Ltd`): that over-replaces and never leaks.
- A distinctive word is replaced in lower case too (`thanks, brightwater`) when the
  organisation's name writes it with an upper-case letter. The name without its legal form is
  replaced only where it starts with an upper-case letter.
- A distinctive word that two organisations of the request share (`Brightwater` for
  `Brightwater Logistics Ltd` and `Brightwater Analytics LLC`) gets a number of its own, and a
  word that a person and an organisation share goes to the person (`Vidal` next to
  `Lucía Vidal` and `Vidal Logistics`).
- As for persons, words nobody detected need `propagate: true`, and allow-listed words and names
  are never replaced. Acronyms (`GHS`) and the parts of a hyphenated name (`Yang` of
  `Yang-Clark Ltd`) are not forms.

Set `detection.org_tokens: false` (or `ALIASGATE_DETECTION__ORG_TOKENS=false`) to turn it off.

## 7. What your users will notice

- **Placeholders in reasoning.** Anthropic `thinking` and `redacted_thinking` blocks are signed
  by the provider and passed back unchanged, so the model's reasoning shows `[PERSON_1]`, not
  the name. Changing them would break the signature on the next turn.
- **Unresolved placeholders.** A model may invent `[PERSON_9]` or alter a placeholder beyond
  what restoration tolerates (case, a space for the last underscore, a few spaces inside the
  brackets, Markdown escapes). The user then sees the placeholder. That is a visible failure,
  not a leak, and it is counted (`aliasgate_unresolved_placeholders_total`).
- **Case variants merge.** `ACME` and `Acme` in one request are one entity, restored as the
  form seen first. So are hyphen variants: `078-05-1120` and `078–05–1120`, or `Ana-María` and
  `Ana‑María`, a value written with and without invisible characters: `López` and
  `Ló\u00adpez`, and a value written in another form of its digits or letters and plainly:
  `٤١١١ ١١١١ ١١١١ ١١١١` and `4111 1111 1111 1111`.
- **Invisible characters come back as written.** A value with invisible characters inside it is
  replaced over its whole range, and the answer restores it with them, as the form seen first.
- **Other forms come back as written.** A value written with digits of another script, in
  full-width or mathematical letters or with a ligature comes back in that form, as the form
  seen first: whoever writes Arabic-Indic digits gets them back.
- **Escaped values come back decoded.** A value that a tool result wrote with JSON escapes,
  percent escapes or character references (`Jos\u00e9 P\u00e9rez`, `ana.lopez%40example.org`,
  `Jos&eacute; P&eacute;rez`) is restored in the answer as the characters they stand for
  (`José Pérez`, `ana.lopez@example.org`), and it is the same entity as the plain value
  elsewhere in the request. It is not encoded again where the model writes it into a link or an
  HTML page: `?who=[PERSON_1]` comes back as `?who=José Pérez`. A detected `URL` comes back
  as written, its percent escapes and references included, without backslashes.
- **Backslashes before punctuation do not come back.** `vidal\_ortiz@example.org` in a Markdown
  document is restored as `vidal_ortiz@example.org`, which a tool can use as an address. A tool that
  edits the document by its exact text does not find the escaped text, and a password that really
  holds a backslash before a punctuation character or a space comes back without it. Only a value
  that is none without its backslashes (`token: user\_id`) comes back as written.
- **Aliases are linked.** A dictionary term and its aliases reach the model as one number with
  variant letters (`[ORG_1]`, `[ORG_1_B]`), and each is restored as written. A model may write
  the placeholder of another variant, such as `[ORG_1]` where the user wrote `Globex`; the user
  then reads that variant's name. Bracketed text that looks like a placeholder with a letter,
  such as `[Step 1 a]`, is replaced as a `LITERAL` and restored exactly, like `[PERSON_1]` in a
  user's text.
- **Shorter forms of a name are linked.** With `person_tokens` on (section 6.3), `Johnson` and
  `Alice` after `Alice Johnson` reach the model as `[PERSON_1_B]` and `[PERSON_1_C]`, and each is
  restored as written. Some effects to expect:
  - a capitalised word that equals a word of a detected name is replaced too, for example at
    the start of a sentence (`Will you check it?` next to `Will Stone`);
  - lower-case shorter forms are replaced unless the word is a common word, and a common word
    that is also a name (`rubio`, `brown`) is left as written in lower case; a lower-case
    form seen first restores in lower case (`thanks larry … Larry said` comes back as
    `larry said`);
  - in a later message, a different person who shares a word with an earlier one (another
    `Alice`) gets the earlier person's variant, because earlier placeholders never change;
  - a word shared by a person and an organisation goes to the person: `Vidal` next to
    `Lucía Vidal` and `Vidal Logistics` is the person's variant, also where it names the
    organisation.
- **Shorter forms of an organisation are linked.** With `org_tokens` on (section 6.3),
  `Brightwater` and `Brightwater Logistics` after `Brightwater Logistics Ltd` reach the model as
  `[ORG_1_B]` and `[ORG_1_C]`, and each is restored as written. Some effects to expect:
  - a capitalised distinctive word elsewhere is replaced too, for example at the start of a
    sentence, and a generic word missing from the list counts as distinctive;
  - a distinctive word that is also a common word (`Stone` for `Stone Logistics Ltd`) is left as
    written, and so is a message role (`User` for `User Group Ltd`);
  - in a later message, another organisation that shares a distinctive word with an earlier one
    gets the earlier one's variant for that word.
- **Tasks that degrade.** Anything that depends on the real value: guessing gender or origin
  from a name, arithmetic on a masked number, facts about a real company, provider-side tools
  such as hosted web search, which only see placeholders. Models sometimes comment on the
  placeholders ("unfilled template placeholders"), and the user then reads that sentence with
  the real values restored into it.
- **Rejected attachments.** Images, audio, documents and files cannot be inspected, so
  `policy.unsupported_content: block` (the default) rejects them with `422 unsupported_content`.
  `pass` forwards them unprotected.
- **Real values in tool calls.** Tool-call arguments are restored, because your tools need the
  real values. A prompt injection could make the model call a tool that sends them elsewhere
  ([threat model](threat-model.md), risk 4). Expose only tools you trust, and keep real values
  out of the tools that do not need them with `policy.tool_arguments`: every tool gets
  `default`, and the tools named in `exceptions` get the other.

  ```yaml
  policy:
    tool_arguments:            # deny list: every tool but fetch_url gets real values
      default: restore
      exceptions: [fetch_url]
  ```

  ```yaml
  policy:
    tool_arguments:            # allow list: only lookup_customer gets real values
      default: placeholders
      exceptions: [lookup_customer]
  ```

  With an allow list, a tool you add later starts protected. A tool that does not restore
  receives its arguments as the model wrote them, such as `https://example.org/?q=[EMAIL_1]`,
  and must cope with placeholders; the text of the answer and the other calls are restored as
  usual. Names match exactly, case included, so list MCP tools (`mcp__crm__search`) one by
  one. A call that carries no name keeps its placeholders under any setting other than the
  default. When your client sends such a call back in the history, its placeholders reach the
  model as `[LITERAL_1]`, since the gateway keeps nothing between requests: the model no longer
  sees which value the argument held. The request log line counts these calls
  (`unrestored_tool_calls`).
- **Preserved thinking.** Current Claude models reject a replayed thinking block when anything
  before it changed. Earlier turns are pseudonymised identically on every turn, with four
  exceptions, each of which changes an earlier message on the next turn: propagation, when a
  later turn reveals an entity an earlier text contained undetected (this includes a later
  turn that names a person whose surname or first name an earlier message held alone); a
  placeholder variant the
  model wrote (`[person_1]`), which is restored and then sent again as `[PERSON_1]`; an
  unresolved placeholder in an assistant message (`[PERSON_9]`), which is sent again as
  `[LITERAL_1]`; and the placeholders of a tool call that `policy.tool_arguments` did not
  restore (section 7), which are sent again as `[LITERAL_1]`. The provider then rejects the
  thinking blocks after the change.

### Fields forwarded unchanged

The gateway pseudonymises message text, system prompts, tool results and tool-call arguments,
their numbers included. It also pseudonymises the participant name of an OpenAI message
(`messages[].name`), the stop sequences (OpenAI `stop`, Anthropic `stop_sequences`), the keys
and values of `metadata`, and OpenAI `prompt_cache_key`. With `policy.tool_definitions` (on by
default) it pseudonymises the `description` values of tool definitions and of output schemas
(OpenAI `response_format`, Anthropic `output_config`), the schema values of both (`title`,
`$comment`, `enum`, `const`, `default` and `examples`, numbers included), and every key, string
and number of an Anthropic tool's `input_examples`. When an Anthropic answer stops at a stop
sequence, the `stop_sequence` it repeats is restored.

Schema values are read like keys (below): `enum`, `const`, `default` and `examples` values are
replaced when the dictionary or the rules detect them, or when the same value is detected
elsewhere in the request, but the ML layer does not read them. `title` and `$comment` are prose,
like `description`, and every layer reads them. A model constrained to an `enum` then emits the
placeholder, such as `[PERSON_1]`, and the answer comes back with the real value, as every tool
call does. Two `enum` values that differ only in case (`ACME`, `Acme`) become one placeholder,
and both come back as the first form. A schema that holds no detected value is forwarded as
written.

With `policy.tool_definitions`, the grammar of an OpenAI custom tool
(`tools[].custom.format.grammar.definition`) is read by the dictionary and the rules, with and
without the escapes of a regular expression (`ana\.vidal@example\.org`), but never changed: a
placeholder would mean something else in a grammar. When it holds a detected value, or a value
detected elsewhere in the request, the request is rejected with `400 malformed_request`; a value
that only the leak audit finds there, or one detected elsewhere while `tool_definitions` is off,
gives `500 leak_audit_failed`. A rule or terminal named like a secret can be taken for one (`TOKEN:
/\w+/`, `password: WORD+`): give it another name. A value the grammar builds from pieces (`[.]` for
a dot, `"ana" "@"`) is not found.

The keys of tool-call arguments (OpenAI `arguments`, Anthropic `tool_use` inputs), of input
examples, of `metadata` and of the objects inside an `enum`, `const`, `default` or `examples` value
are pseudonymised like their values, so a map such as
`{"Juan Pérez": "accepted"}` leaves as `{"[PERSON_1]": "accepted"}` and comes back restored.
Keys are read by the dictionary and the rules, and reached by propagation and name linking, but
not by the ML layer, which takes ordinary field names such as `owner` or `company` for names. So
a name in a key is replaced when it is also written in the text or in the dictionary, and an
email or a rule-detected value in a key is always replaced. Keys keep their order. A key that
holds no detected value is forwarded as written.

Numbers in tool-call arguments, tool inputs, input examples, Anthropic `metadata` and schema
values are read like keys: an integer, or a float with an integral value (`612345678.0` reads as
`612345678`). A number holding a detected value leaves as the placeholder string, so `{"customer":
612345678}` becomes `{"customer": "[PHONE_1]"}`, and a tool call of the answer gives the value back
as a string (`"612345678"`), also where your request held the number. Floats with a fraction and
every other number are forwarded as written. The rules read a number as they read the same digits in
a string, so about four in ten random 9- or 10-digit ids are taken for phone numbers, and one in
ten 13- to 19-digit numbers (millisecond timestamps, long ids) for cards, which pass the Luhn
check by chance: such an id reaches the model as a placeholder and comes back as a string. A
provider that checks a schema or the history against `"type": "integer"` may then reject the
request.

These fields are forwarded as they are:

- tool and function names, parameter names (schema property names) and `$defs` names; a
  word of a detected name that is also one of these names is replaced in the text only where it
  is capitalised (section 6.3);
- every schema keyword other than those above, such as `type`, `pattern`, `format`, `required`
  and `$ref`;
- the keys of every other object: message fields, schema keywords, provider options; when a key of
  an object in an example repeats a property name that holds a detected value, the key is replaced
  and the property name is not, so the leak audit rejects the request;
- numbers outside the objects above, such as `max_tokens` or `seed`;
- the `name` of a message with the `function` role, which names the function;
- ids such as `tool_call_id`, `container` or `user_profile_id`;
- under `strip_user_location: false`, the end user's location;
- under `strip_user_identifiers: false`, the end-user identifiers, and any string under a `user_id`
  key of Anthropic `metadata`, also in a nested object;
- under `unsupported_content: pass`, image, audio and file parts;
- the values of the query parameters `api-version` and `beta` (section 4.1), which can hold a word
  or a number such as a card. Unlike the fields above, the leak audit does not read them; any other
  query string is rejected.

End-user identifiers (`user`, `safety_identifier`, Anthropic `metadata.user_id`) are removed by
default (`policy.strip_user_identifiers`). So is the end user's approximate location given to
hosted web search (`user_location` in OpenAI `web_search_options` and in Anthropic's web search
tools), with `policy.strip_user_location`; search results are then not localised.
`web_search_options` itself is kept, since it turns web search on. A `metadata` that is not an
object is rejected with `400 malformed_request`.

The citations and audio of earlier answers are removed whatever the policy: OpenAI
`annotations` (the `url_citation` of web search) on any message, every key of a message's
`audio` but its `id` (the transcript, the audio `data`, `expires_at`), and the `citations` of
Anthropic `text` blocks in `system`, in messages and in tool results. A client that sends an
answer back as it received it sends them too, and the engine does not read them. The text they
belong to is pseudonymised as usual; the model no longer sees which source an earlier answer
cited. The audio `id` stays, so the provider still finds the earlier audio; an `audio` that is
neither an object nor null, or whose `id` is not a string, is rejected with
`400 malformed_request`. An answer's own citations reach your client as the provider sent
them, and its audio transcript is restored. A `document` or `search_result` block keeps its
`citations` switch; under `unsupported_content: pass` the whole block is forwarded unchanged.

A detected value inside any forwarded field of the body, in any key or in any number, makes the
leak audit reject the request (it does not read the query string, see above), with one exception:
`model` is compared as a whole value, so `claude` inside
`claude-sonnet-5-5` does not count (the model id is the same whatever the text says), while a
`model` equal to a detected value does. A value detected only written with `+` for its spaces is
not found written plainly there (section 9).

A placeholder can be longer than what it replaces (`Ana` becomes `[PERSON_1]`), so a metadata
value close to OpenAI's 512-character limit may go over it, and the provider then rejects the
request.

## 8. Error codes

Errors the gateway answers itself use the error shape of the route's API. OpenAI:
`{"error": {"message": ..., "type": "aliasgate_error", "param": null, "code": "<code>"}}`.
Anthropic: `{"type": "error", "error": {"type": ..., "message": "... (<code>)"}}`. A request to
an unknown path gets the Anthropic shape when it carries an `anthropic-version` or `x-api-key`
header. Errors answered by the provider are passed through, with placeholders restored in their
messages. Every response, errors included, carries `x-aliasgate-request-id`, which the log line
of the request also holds.

| Code | Status | Outcome | Cause | Remedy |
|---|---|---|---|---|
| `invalid_json` | 400 | `rejected` | The body is not a JSON object encoded as UTF-8 (this includes a lone surrogate escape). | Send a JSON object. |
| `malformed_request` | 400 | `rejected` | The body lacks the shape the API requires; the message names the field. Also: two keys of one object, in tool-call arguments, tool inputs, input examples, metadata or a schema value, would become the same placeholder (`ACME` and `Acme` are both `[ORG_1]`); the message names the object's position, never the keys. Also: the grammar of a custom tool holds a detected value, which cannot be replaced there (section 7). | Fix the request; the provider would reject it too. For a key collision, write the value one way in the keys of that object. For a grammar, take the value out, or rename a terminal that reads as the name of a secret. |
| `unsupported_query` | 400 | `rejected` | The query string of a pseudonymised route holds something other than `api-version` or `beta` with a plain value (section 4.1). The message names no parameter. | Leave the parameter out, or send it in the body or a header if the API takes it there. |
| `unknown_endpoint` | 404 | `rejected` | The method and path are neither a route nor a passthrough entry. `GET /metrics` answers this when metrics are off. | Use a supported route (section 4), or add a passthrough entry for an endpoint without customer data. |
| `request_too_large` | 413 | `rejected` | The body is larger than `listen.max_request_bytes` (10 MiB). | Raise the limit, or send less. |
| `unsupported_content` | 422 | `rejected` | Content the gateway cannot inspect (image, audio, document, file, an unknown block type) under `policy.unsupported_content: block`; the message names the kind. | Remove it, or set `pass` knowing it is forwarded unprotected. |
| `leak_audit_failed` | 500 | `rejected` | A detected value was still somewhere in the outbound body. Typical causes: a field or key forwarded unchanged (tool names, a schema property name holding a detected value, such as a property called `Juan Pérez` when the text names him, a number equal to a detected value in a field forwarded unchanged, such as a `seed` equal to a phone number of the text, or a `model` equal to a detected value); with the ML layer, an extra detection equal to such a string (a property name the model takes on its own, a tool name without an underscore, section 6.2); `propagate: false`; a variant with the same key that propagation does not replace (`STRASSE` for `Straße`, decomposed accents, full-width letters). | Move the value out of that field, turn propagation on, or write the value consistently. Put an extra detection on the allow list. `policy.leak_audit: false` turns the audit off, which removes the last check before data leaves. |
| `pseudonymization_failed` | 500 | `gateway_error` | A detector raised; the log line names it. | Check the `request failed` log line (`detector`); for the ML detector, its installation and memory. |
| `internal_error` | 500 | `gateway_error` | An unexpected failure in the gateway, the leak audit itself included. Nothing was forwarded. | Look up the log lines by request id, and report the exception class. |
| `restoration_failed` | 502 | `gateway_error` | The provider's answer could not be restored; it is never returned un-restored. | Look up the log lines by request id, and report the exception class. |
| `upstream_unreachable` | 502 | `upstream_error` | The provider could not be reached (DNS, connection, TLS). | Check `upstreams.*.base_url` and the egress path. |
| `upstream_timeout` | 504 | `upstream_error` | The provider did not answer within `upstreams.timeout_seconds` (600). | Raise the timeout, or stream long answers. |

A streamed answer that fails after it started cannot change its status: the stream ends early,
and text the gateway still held back is never sent.

## 9. Safety checks

Before forwarding, the **leak audit** searches every string value, every key and every number of
the outbound body, not only the fields the gateway pseudonymised, for every detected value of
at least `min_propagation_length` characters: as a whole term ignoring case, and after Unicode
NFKC normalisation and case folding. A word of a person's name that nobody detected (section 6.3)
and that is a common word is searched only where it starts with an upper-case letter, as it is
replaced, so `la mesa` next to `Pedro Mesa` is not reported. Any other word of a person's name
is searched in every case. A term is never found in front of `'t` that ends a word, so `Don't`
is not reported for `Don`. Each string that holds JSON escapes, percent escapes or HTML
character references is also searched with them decoded, so `mar\u00eda@example.com`,
`mar%C3%ADa%40example.com` or `mar&iacute;a&#64;example.com` in a field the gateway forwards
unchanged is found for `maría@example.com`, and so is `maría@example\.com`, as the `pattern` of a
schema writes it. A value written with another hyphen or dash is
found too (`Ana–María López` for `Ana-María López`), and so is one with invisible characters
inside it (`Ana María Ló\u200bpez`) or written in another form of its digits or letters
(`𝐀𝐧𝐚 𝐌𝐚𝐫í𝐚 𝐋ó𝐩𝐞𝐳`, `٤١١١ ١١١١ ١١١١ ١١١١`), and so is one written with `+` for its spaces
(`4111+1111+1111+1111`). A value detected only written with `+` is not found written plainly:
`card=4111+1111+1111+1111` in a message and `4111 1111 1111 1111` in a field the gateway forwards
unchanged sends the second. If one is found, the request is rejected with `leak_audit_failed` and
nothing is sent. It is on by default (`policy.leak_audit`).

After restoring, placeholders in the answer that are not in the request's mapping are left as
they are and counted as unresolved.

## 10. Logs, headers and metrics

**Logs.** The gateway writes JSON lines to standard error, one per request when it ends:
`request_id`, `route`, `status`, `duration_ms`, `slots` (strings processed), `entities` (unique
entities by type), `unresolved_placeholders`, `unrestored_tool_calls` (tool calls left with
their placeholders, section 7) and `dropped_headers` (request headers not forwarded, section
4.4; 0 when nothing was forwarded). Failures add a `request failed` line with the `stage` and the
exception class, and a leak a `leak audit failed` line with counts and types.
Logs never contain request or response text, detected values or mappings. Uvicorn's access log
is off, and the `httpx` and `httpcore` loggers stay at `WARNING`, because they would log the
forwarded query string and headers: lowering them breaks the logging rule.
`logging.level: DEBUG` adds no text either.

**Headers.** Every response carries `x-aliasgate-request-id` and `x-aliasgate-entities`, the
number of entities in the request's mapping (0 when nothing was replaced). That is the number of
distinct placeholders: a term and its alias in one request count as 2.

**Metrics.** Prometheus metrics are served at `GET /metrics` on the gateway's own port when
`metrics.enabled` (the default). Label values are chosen by the gateway (routes such as
`POST /v1/messages`, `unknown` for an unrouted request, status classes, outcomes, error codes,
detector names, entity types from the configuration); none is taken from a request. Do not
expose `/metrics` outside your network.

| Metric | Type | Labels |
|---|---|---|
| `aliasgate_requests_total` | counter | `route`, `status_class`, `outcome` |
| `aliasgate_entities_total` | counter | `entity_type`, `source` (detector name, or `propagation`) |
| `aliasgate_unresolved_placeholders_total` | counter | `route` |
| `aliasgate_leak_audit_failures_total` | counter | `route`, `entity_type` |
| `aliasgate_rejections_total` | counter | `route`, `code` |
| `aliasgate_detection_seconds` | histogram | `detector` |
| `aliasgate_request_overhead_seconds` | histogram | `route`, `phase` (`pseudonymize`, `restore`) |
| `aliasgate_detection_cache_total` | counter | `result` (`hit`, `miss`); only with the ML detector's cache |

`outcome` is one of:

- `ok`;
- `rejected`, the gateway refused the request: `invalid_json`, `malformed_request`,
  `unknown_endpoint`, `request_too_large`, `unsupported_content`, `leak_audit_failed`;
- `upstream_error`, the provider failed: `upstream_unreachable`, `upstream_timeout`, any error
  status the provider answered, and a stream that broke while reading from the provider;
- `gateway_error`, the gateway failed: `pseudonymization_failed`, `internal_error`,
  `restoration_failed`, and a stream that failed while restoring or sending.

A client that goes away during a stream counts as `ok`. `aliasgate_rejections_total` counts
every error response the gateway produced, by its code.

Suggested alerts: any increase of `aliasgate_leak_audit_failures_total`; a rise of
`aliasgate_rejections_total` by `code`; a rising `aliasgate_unresolved_placeholders_total`,
which shows that a model has started altering placeholders.

Do not set `PROMETHEUS_MULTIPROC_DIR` unless metric files on disk are acceptable to you: with it,
the Prometheus client writes metric values (counts, never text) to files in that directory.
