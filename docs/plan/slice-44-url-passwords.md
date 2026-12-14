# Slice 44: a URL password written again after the URL

## Goal

The password of a URL is replaced wherever it appears in a request, in the forms the audit of
2026-12-12 found sent (backlog §9) and one more found while specifying:
- **A user that holds an `@`** (`smtp://ana.vidal@example.org:<pw>@mail:587`, Azure Database for
  PostgreSQL's `postgres://app@myserver:<pw>@…`): the rule now reads the password after it. On
  `main` it was sent in the same text.
- **A password that holds an unescaped `#`, `/` or `?` before a host with a dot**
  (`https://app:Zq7vPx3L#m9Kd@db.example.com/api`): the password and the host are still replaced
  as one value, and the password alone is now an entity, so `Authentication failed for
  password Zq7vPx3L#m9Kd` later in the request is replaced too.
- **A URL with another `@` after its host** (`…@db.example.com/i?to=ana.vidal@example.org`,
  `…@localhost/u/@ana`): the password as a URL parser reads it, up to the last `@` before the
  first `/`, `?` or `#`, is now an entity, and is replaced where it is written again.
- **With `URL` enabled, every value a URL holds**: a URL password, a `?api_key=` value, a US SSN
  in `?ssn=` and the other values the rules or a dictionary find inside a URL are entities
  without an occurrence, so they are replaced where they are written again, and audited.

Before this slice every one of them reached the provider when written again after the URL: 64 of
64 requests of the new probe candidate on `main` (v0.20.0 and later), and with `URL` enabled 64
of 64 plus 16 of its 24 controls. The security review added the second URL of a list, a password
with a `#` before a later `@`, and an address after a port: 88 of 88 on `main` with them.

## Depends on

Slice 43 (merged), and the chore of 2026-12-12 that recorded the audit's findings (#88, merged).
No pull request is open.

## Decisions taken with the maintainer before implementation (2026-12-13)

1. **A user may hold an `@`.** `scheme://user:password@host` reads the user up to the first colon
   after `://`, `@` included, as Python's `urllib.parse` does (it splits the userinfo at the last
   `@` of the authority, and the user from the password at the first colon). Azure Database for
   PostgreSQL writes its user as `app@myserver`, and SMTP and IMAP URLs often hold an email
   address as the user. The cost: in a VCS requirement written with the scp-style colon
   (`git+ssh://git@git.example.org:org/repo.git@v1.0`) `org/repo.git` is replaced as a password; it
   leaks nothing. Rejected: an `@` only when the user is an email address, which leaves Azure's
   user out.
2. **The password as a URL parser reads it is an entity too.** When the run of a URL holds a `/`,
   a `?` or a `#` after the colon and an `@` before it, the rule also reports the text from the
   colon to the last `@` before that `/`, `?` or `#`. It overlaps the password read to the run's
   last `@` (slice 42), which the engine merges with it into one secret (slice 43); both stay
   entities. Rejected: leaving it to a later slice.
3. **With `URL` enabled, every value inside a URL but an ML span or a literal stays an entity.**
   The rule detector no longer drops the rule spans that lie inside a URL (slice 14), and the
   engine records the spans a URL absorbs as entities without an occurrence when they are of a
   higher layer than the rules (a dictionary term) or values of the rules of another type, as it
   does for the spans a secret, an email or an IBAN absorbs (slices 37 and 38). The URL is still
   replaced whole. Rejected: secrets only, which leaves a US SSN of a `?ssn=` query to be sent
   when written again in a text that names no SSN.

## Decisions made while writing this spec

- **A secret of the rules that an absorption merges into a longer span stays an entity.** A
  password holding `#`, `/` or `?` before a host with a dot keeps the email that host forms (slice
  42, after its security review), and the engine merges the two into one secret over both (slice
  38). The password was then no entity of its own. Any secret of the rules an absorption pass
  takes into a longer span is now recorded as an entity without an occurrence, as slice 43 does
  for the secrets a merge takes in. A secret is the one rule value found by its context (its
  place in a URL, its name, its key), so nothing else finds it when it is written again; the
  other rule values are found wherever they are, and are left as they are.
- **An ML span inside a URL is not kept.** The URL beats it in the resolution, so it was never
  replaced on `main`, as slice 37 keeps only the spans of a higher layer and the rule values of
  another type.
- **A literal inside a URL is not kept.** It is part of the URL's surface and is restored byte
  for byte with it (slice 25).
- **S1 is measured outside the probe.** The probe runs the default rules, where `URL` is off. A
  scratch runner (below) builds the same gateway with `URL` added and runs the probe's cases.

## Decisions taken with the maintainer after the security review (2026-12-13)

4. **A user's part after an `@` holds only the characters of a host, and every URL of a run gives
   its own password.** The review found that decision 1 let a user run past a `;`, a `,` or a `|`
   into the scheme of the next URL of a list: in
   `amqp://guest@rabbit1.example.org;amqp://app:<pw>@rabbit2.example.org` the first URL took
   `//app:<pw>` for its password and the scan went on after it, so the second URL's password was
   no entity, and written again it was sent; on `main` it was replaced. Now what follows each `@` of
   a user is letters, digits, `.`, `_`, `%`, `+` and `-`, and every URL of a run, a later one
   included, gives the password a URL parser reads, which ends before the next URL of the run. The
   reading to the run's last `@` is still yielded once per run. This also replaces the second
   password of a list without a user `@` (`amqp://app:<a>@h1;amqp://app:<b>@h2`), which `main` sent
   when written again. Rejected: dropping decision 1.
5. **An `EMAIL` is kept after a password that starts like a port.** In
   `smtp://relay:587,ana.vidal@vidal.example.org`, on `main` too, `587,ana.vidal` was read as a
   password, the email at its `@` was dropped, and `@vidal.example.org` reached the provider. A
   reading that starts with digits and a character other than a letter or a digit may be a port
   followed by the next item of a list: the email is kept, and the engine merges it with the
   reading. The cost: a password such as `2024!Spring` before a host with a dot goes with the host,
   and stays an entity. Rejected: only after `,` and `;`, and documenting it.
6. **A password with a `#`, `/` or `?` before a later `@` is read to its first `@`.** In
   `https://app:Zq7v#m9Kd@db.example.com/i?to=ana.vidal@example.org`, on `main` too, no reading
   ended at the password's own `@`. When no `@` lies before the first `/`, `?` or `#`, the parser
   reading now ends at the first `@` after it. Rejected: documenting it as still sent.

## Found by the security review (2026-12-13, synthetic data)

- **Concern, fixed by decision 4: a user with an `@` ran into the next URL of a list.** Above. The
  same with a port before the `;` (`…@rabbit1.example.org:5672;amqp://…`), with `|`, and with a
  `mailto:` after the `;`, where the address's domain was sent.
- **Concern, fixed by decision 5: an address after a port.** Above.
- **Concern, fixed by decision 6: the usage text claimed more than the code did.** Above.
- **Concern, fixed by decision 4: two URLs with passwords in one run** (on `main` too).
- **Nits, fixed.** The gateway test checks the part of a password after its mark too, the
  renamed rule test pins the surfaces it names, and the VCS example of decision 1 uses
  `git.example.org`.

The review's cases are tests now (`test_each_url_of_a_list_gives_its_own_password`,
`test_a_user_with_an_at_does_not_run_into_the_next_item_of_a_list`,
`test_an_address_after_a_port_and_a_separator_is_kept`,
`test_a_password_with_a_delimiter_before_a_later_at_is_read_to_its_first_at`, and two engine
tests), and the probe candidate gains three forms and two controls (below).

**Leak probe after the review.** `url-password-repeated` now has 11 forms and 5 controls:

| Tree | Leaked | Controls leaked |
|---|---|---|
| `main`, rules | 88 of 88 | 0 of 40 |
| `main`, rules with `URL` | 88 of 88 | 16 of 40 |
| the branch before the review (395779a), rules | 24 of 88 | 16 of 40 |
| the branch, rules | 0 of 88 | 0 of 40 |
| the branch, rules with `URL` | 0 of 88 | 0 of 40 |

**False positives after the review.** The same corpus, read with `main`'s rules and the branch's
on the same files: `SECRET` spans went from 246 to 252 and `EMAIL` spans from 7,314 to 7,315. Six
of the seven new spans are in this repository's docs and tests (the parser readings of the
examples, and the VCS example of decision 1). The one in third-party code is decision 5 at work:
pydantic's docstring example `https://foo.com:123,foo:bar@bar.com/path` keeps the email
`bar@bar.com`, which `main` dropped and whose domain it sent.

**Timing after the review.** 100,000 characters of `a://b:` repeated before an `@`, `a://u@h:`
repeated before an `@`, `a://b:x@` repeated, `a://b:/` and a run of `x@`, and `a://b:x@;a://c:`
repeated: 14 to 43 ms each, four times as long for four times the text.

## Decisions taken with the maintainer after the second security review (2026-12-13)

7. **"Starts like a port" means digits and a character no address's local part holds.** Decision 5
   read `-`, `.`, `+` and `%` as separators too. Those are part of an email's local part, so in
   `postgres://app:2024-Spring@db.example.com/app` the kept email covered the whole password, won
   the resolution, and the password was no entity: written again it was sent, where `main`
   replaced it. Now the character after the digits must be one an address's local part cannot
   hold (`,`, `;`, `|`, `!`, …). Rejected: having the engine keep a secret that a winning email
   covers, which changes the mapping of more texts.
8. **A colon followed by `//` is never the user's.** The part of a user after its `@` holds letters
   of any script, `_`, `.`, `+` and `-`, so a URL joined to the next one without a space
   (`…@h1.example.org和amqp://…`, `…example.org_amqp://…`) still ran into its scheme; so did a list
   item without a user (`redis://cache1.example.org;redis://app:<pw>@…`, on `main` too). That colon
   is always a later scheme's. The cost: a password that starts with `//` is no URL password; it is
   still replaced in its text with the host when the host has a dot. Rejected: host characters in
   ASCII only, which leaves `_`, `.`, `+` and `-` joins.
9. **The email is kept after a user that holds `;`, `,` or `|`.** Such a user may have run from one
   item of a list into the next: in `https://www.example.org;email:ana.vidal@vidal.example.org`, on
   `main` too, `ana.vidal` was read as a password, the email was dropped, and the domain was sent.
   Now the email is kept and merged. Rejected: documenting it.

## Found by the second security review (2026-12-13, synthetic data)

- **Concern, fixed by decision 7: a password of digits and an address character** (regression of
  decision 5). Above.
- **Concern, fixed by decision 8: joins without a space** (regression of decision 1 for `_`, `.`,
  `+`, `-` and letters of other scripts) and **a list item without a user** (on `main` too). Above.
- **Concern, fixed by decision 9: an address after a list item's name** (on `main` too). Above.

Tests: `test_a_user_never_takes_the_scheme_of_the_next_url_for_its_colon`,
`test_a_url_of_a_list_without_a_user_does_not_take_the_next_url`,
`test_a_password_that_starts_with_digits_and_an_address_character_drops_the_email`,
`test_an_address_after_a_user_with_a_list_separator_is_kept`,
`test_a_password_that_starts_with_two_slashes_is_not_a_url_password` (decision 8's cost), three
more cases in the engine's list test, and the address test of the engine with a list item. The
probe candidate gains the forms `list-without-a-user` and `address-after-a-list-separator`, and
the controls `digits-and-a-hyphen-control` and `joined-list-control`.

**Leak probe after the second review.** `url-password-repeated` has 13 forms and 7 controls:

| Tree | Leaked | Controls leaked |
|---|---|---|
| `main`, rules | 104 of 104 | 0 of 56 |
| `main`, rules with `URL` | 96 of 104 | 16 of 56 |
| the branch after the first review (81c2720), rules | 16 of 104 | 16 of 56 |
| the branch, rules | 0 of 104 | 0 of 56 |
| the branch, rules with `URL` | 0 of 104 | 0 of 56 |

With `URL` enabled, `main` replaces `https://www.example.org;email:ana.vidal@vidal.example.org`
whole as a URL, hence 96.

**False positives after the second review.** The same corpus: in third-party code the one new
span is still pydantic's `bar@bar.com` (decision 5); nothing else changed there.

## Decisions taken with the maintainer after the third security review (2026-12-13)

10. **A secret of the rules that the resolution leaves out stays an entity.** Decision 9 opened a
    regression: a `;` is also standard in a user (SMB's `smb://DOMAIN;user:password@server`), so in
    `smb://CORP;ana:<pw>@fs.example.org/share` the kept email covered the password, won the
    resolution, and the password was no entity; `main` replaced it where it was written again. The
    engine now records every secret of the rules that the resolution leaves out as an entity
    without an occurrence, as slice 43 does for the values a secret covers. This closes any case
    where a kept email covers a URL password, so keeping the email costs utility only (the host
    goes with the password), never a leak. No existing test changes. Rejected: a narrower list
    rule only, which still left `smb://corp.example.org;ana:…`.
11. **A user that holds a character a URL's user does not hold is a list's.** The review found
    the address case still open after a word of another script or full-width punctuation written
    without a space (`…www.example.org` + CJK + `:ana.vidal@vidal.example.org`), on `main` too.
    The email is now kept after a user that holds anything but ASCII letters, digits and
    `._~%!$&'()*+=-` (what a URL's user holds unescaped, but `;` and `,`). The cost: SMB's
    `DOMAIN;user` before a host with a dot sends `[EMAIL_1]` where the host stood; the password is
    still an entity (decision 10). Rejected: `;`, `,` and `|` only, with the rest documented.

## Found by the third security review (2026-12-13, synthetic data)

- **Concern, fixed by decision 10: SMB's `DOMAIN;user`** (regression of decision 9). Above.
- **Concern, fixed by decision 11: other separators** (on `main` too). Above.

Tests: `test_a_secret_of_the_rules_that_a_winning_span_covers_stays_an_entity` (engine),
the SMB case of the engine's list test, and the CJK, full-width and SMB cases of
`test_an_address_after_a_user_with_a_list_separator_is_kept`. The probe candidate gains the form
`address-after-a-word-of-another-script` and the control `smb-domain-control`.

**Leak probe after the third review.** `url-password-repeated` has 14 forms and 8 controls: 112 of
112 on `main` (with `URL` enabled 96 of 112 and 16 of 64 controls), 8 of 112 and 8 of 64 controls
on the branch after the second review (8614282, the SMB control), and 0 of 112 and 0 of 64 on the
branch, with `URL` enabled too.

## Found by the fourth security review (2026-12-13, synthetic data)

Both fixes follow the decisions above, so they need no new one.

- **Concern, fixed: decision 10 was quadratic.** The set of spans to leave out was built again
  for each secret, so a pasted environment file of 15,000 `pwd=…;` lines took seconds, and a
  megabyte of them minutes. The set is now built once.
  `test_many_secrets_found_by_their_name_are_resolved_in_linear_time` (60,000 secrets) takes
  1.3 s, and 37 s with the quadratic version.
- **Concern, fixed: a placeholder already in a value became an entity.** A client that keeps
  placeholders in its history (usage §7) sends `postgres://app:[SECRET_1]@db.example.com/app`
  back. The URL password `[SECRET_1]` loses to the literal, decision 10 recorded it as a secret
  of its own, and the audit then found `[SECRET_1]`, the placeholder of the request's real
  secret: every later turn failed with `500 leak_audit_failed`. The same happened through the
  absorption passes (a quoted `password="postgres://app:[SECRET_1]@db/app"`) and, with `URL`
  enabled, through the URL pass. None of the paths this slice adds now keeps a span that
  overlaps a literal. `test_a_placeholder_already_in_a_value_is_no_entity_and_passes_the_audit`
  covers the three.

## Decision taken with the maintainer after the fifth security review (2026-12-13)

12. **Without a `/`, `?` or `#`, the parser reading ends where a host and something else follow.**
    In a CSV row, `postgres://app:<pw>@db.example.com,ana.vidal@example.org` (on `main` too), both
    readings ended at the address's `@`, so the password alone was no entity and was sent when
    written again; usage claimed it was replaced. With no `/`, `?` or `#` before the run's last
    `@`, the parser reading now ends at the first `@` after which a host (letters, digits, `.`,
    `_`, `%`, `-`) and another character follow before the next `@`. A password with an `@` inside
    and only a host after it (`Zq7v@Px3L@db.example.com`) keeps its one reading. Rejected:
    documenting it.

## Found by the fifth security review (2026-12-13, synthetic data)

- Both round-4 fixes hold and the delta opens nothing.
- **Concern, fixed by decision 12:** above.
- **Nit, accepted:** a URL password with a gateway placeholder inside it
  (`postgres://app:Zq7v[SECRET_1]Px3L@db.example.com/app`) is replaced whole in its text, but
  written again it goes out as `Zq7v[LITERAL_1]Px3L`: propagation cannot claim a range that
  overlaps the literal. The same on `main`. Only a model editing an unrestored tool argument
  writes such a value, and then the characters around the placeholder are the model's.
- **Found by the stress run (20,000 examples):** `test_url_password_after_any_user_with_an_at_is_one_secret`
  failed with the password `//`, decision 8's approved cost. Both URL password properties now leave
  out passwords that start with `//` (see "Changed by this slice").

Tests: `test_a_password_before_a_host_and_another_item_is_read_to_its_own_at`,
`test_a_password_with_an_at_before_a_host_alone_has_one_reading`, and the engine's list test with
an address after the host. The probe candidate gains `address-after-the-host`: 120 of 120 on `main`
(104 of 120 and 16 of 64 controls with `URL` enabled), 8 of 120 on 2ec2d6d, and 0 of 120 and 0 of
64 on the branch, with `URL` enabled too.

## Found by the sixth security review (2026-12-13, synthetic data)

- Decision 12 closes the CSV case and opens nothing; no regression against `main`.
- **Concern, fixed within decision 12:** a word of another script joining the host to the next
  address (`<pw>@db.example.com` + CJK + `ana.vidal@example.org`, on `main` too) counted as host
  characters, because `\w` is Unicode. The host characters are ASCII now. The address's domain
  is still sent there: the email rule takes the CJK word into the address, which is outside this
  slice.
- **Nit, documented:** a password with an `@` followed by a character a host does not hold,
  before a later address (`Zq7v@Px3L!m9Kd@db.example.com,ana@…`), gets the reading `Zq7v` only,
  so written again its part after the `@` is sent (on `main` all of it was). Residual risk 1 and
  usage say so.
- **Nit, fixed:** the timing test gains `a://b:` and a run of `x@`, which runs the new loop.

## Found by the mutation check (2026-12-14)

The `mutation-tester` agent could not set up its worktree (the permission system denied
`git switch --detach` and `uv sync` there), so the mutants ran by hand in the main checkout with
`tools/mutants.py`, `-m "not ml"`, over `tests/detectors/test_rules.py`, `tests/test_engine.py`,
`tests/proxy/test_app_url_passwords.py` and `tests/test_leak_probe.py`. Of 35 mutants, 27 were
killed at first. For the survivors:

- `fallback-at-start`, `parsed-at-start` and `authority-no-slash`, `-question`, `-hash` survived:
  decision 12's reading hides most of what the `/`, `?` and `#` cut does. They are killed by
  `test_a_password_that_starts_with_an_at_and_holds_a_delimiter_is_read_to_its_own_at`,
  `test_a_password_with_a_delimiter_before_a_host_and_another_at_is_read_to_its_own_at` and a
  second case of `test_an_empty_password_before_a_later_at_has_no_parser_reading`.
- `last-at-every-url` (the run's reading yielded for every URL) survived: it is a cost, not a
  leak, and the rule detector's timing test does not show it. It is killed by
  `test_many_urls_in_one_run_give_one_long_reading` (engine, 5,000 URLs in one run).
- `url-literal-kept` was equivalent: `free` already leaves the literal out. The redundant check
  is gone, and so is the mutant.
- `literal-merge-keeps-first-end` is equivalent: the literals that overlap are the same
  placeholder found in the text as written and in its decoded form, with the same bounds. The
  merge stays, because `_Bounds` needs disjoint ranges.

Final count: 33 of 34 killed, 1 equivalent.

## Found while specifying (2026-12-13, synthetic data)

**Engine.** On `main`, with the default rules (`RuleDetector` and `Pseudonymizer`, a batch of two
texts: the URL, then `Auth failed for <password>`):
- `smtp://ana.vidal@example.org:<pw>@mail:587` and `postgres://app@myserver:<pw>@localhost…`
  sent the password in the URL itself; with a host with a dot (`@mail.example.com`) the password
  went with the host as an `EMAIL`, and the second text sent it.
- `https://app:Zq7vPx3L#m9Kd@db.example.com/api`, and the same with `/` or `?`, became
  `https://app:[SECRET_1]/api`, and the second text sent the password. Before `@localhost` it
  was replaced in both texts.
- `https://app:<pw>@db.example.com/invite?to=ana.vidal@example.org` and
  `https://app:<pw>@localhost/users/@ana` sent the password in the second text.
- With `URL` enabled, `https://app:<pw>@db.example.com/api`, a `?api_key=` value and the US SSN
  of `?ssn=078051120` were replaced inside `[URL_1]` and sent in the second text.

The prototype (`proto-44`) replaces all of them in both texts.

**Leak probe.** Candidate `url-password-repeated` (new, see "Specification"): 8 forms and 3
controls in the 4 text places and the 4 object places under the key `note`.

| Tree | Leaked | Controls leaked |
|---|---|---|
| `main`, rules | 64 of 64 | 0 of 24 |
| `main`, rules with `URL` | 64 of 64 | 16 of 24 |
| prototype, rules | 0 of 64 | 0 of 24 |
| prototype, rules with `URL` | 0 of 64 | 0 of 24 |

Every other candidate gives the same counts on the prototype as on `main`, and so do
`common-credentials` and `secret-named-in-text` with `URL` enabled (0 of 228 and 0 of 120).

Recipe for the `URL` rows: the probe's own cases, settings and runner (`tools/leak_probe.py`'s
`probe`), with `detection.rules.enabled_types` set to the default types and `URL`. For `main`,
`git archive main src` into a scratch directory and `PYTHONPATH=<scratch>/src`, as the slice
skill says.

**False positives.** Slice 42's recipe: the rule detector with `SECRET` and `EMAIL` read every
`.py`, `.md`, `.rst`, `.txt`, `.pyi`, `.json`, `.yaml`, `.yml`, `.toml` and `.cfg` file under
`docs`, `src`, `tests`, `tools` and `.venv/lib`: 13,233 files and 229 million characters.
`SECRET` spans went from 228 to 230. Both new spans are the parser reading of the example URL
`https://u:pw@host/?to=ana@example.org` in slice 42's file. No span changed in third-party code,
and `EMAIL` spans stayed at 7,264. A user with an `@` gave no new span.

**Properties.** The property tests of `tests/test_engine.py`, `tests/test_resolve.py` and
`tests/test_audit.py`, and those of URL passwords and named secrets in
`tests/detectors/test_rules.py`, at 2,000 examples on the prototype: only the tests listed under
"Changed by this slice" fail.

**Timing.** The prototype's rule detector, with `SECRET` and `EMAIL`, on 100,000 characters of
each of `a://b@` repeated, `a://` and a run of `@`, `a://b@c:` repeated, `a://b:` and a run of
`/@`, `a://b:c@d/` repeated, `a://@a:` repeated and `x://u@h:` and a run of `@#`: 12 to 23 ms
each, the same as `main`, and four times as long for four times the text.

## External facts verified (2026-12-13)

- Python 3.13.14 `urllib.parse.urlsplit` (`_userinfo`, `_hostinfo`, read in the project's
  environment): the userinfo is the part of the
  network location before its last `@`, and the user and the password are split at its first
  colon. So `smtp://ana.vidal@example.org:pw@mail:587` gives the user `ana.vidal@example.org` and
  the password `pw`. The network location ends at the first `/`, `?` or `#` (RFC 3986 §3.2), so
  `https://app:Zq7v#m9@db.example.com/api` gives the network location `app:Zq7v` and the
  fragment `m9@db.example.com/api`.
- RFC 3986 §3.2.1: the userinfo may not hold `@`, `/`, `?` or `#` unescaped; parsers differ on
  what they do when it does, which is why the rule keeps both readings.

## Decisions made while implementing

None changes a decision taken with the maintainer. Recorded for the pull request:

- **The secret kept by an absorption is tested in the engine directly.** The spec listed
  `test_a_secret_glued_to_an_address_stays_an_entity` with an `sk-` token, but such a token is
  found by its prefix wherever it is written again, so the test passed on `main`. It became
  `test_a_secret_of_the_rules_that_an_absorption_lengthens_stays_an_entity`, which feeds the
  engine a secret of the rules and a span that lengthens it, of a higher layer (a dictionary
  term) and of the rules (an address), and checks that the secret alone is replaced where it is
  written again.
- **The URL filter of the rule detector is removed, not kept unused.** `RuleDetector` no longer
  holds whether `URL` is enabled, and `_without_spans_inside_urls` is gone.
- **More tests than listed**: `test_an_empty_password_before_a_later_at_has_no_parser_reading`
  (an `@` right after the colon gives no parser reading), a `?` case in the parser-reading test,
  and the user `a@b@c` in the property.

## Dependencies to add

None.

## Files

- `src/aliasgate/detectors/rules.py`: `_URL_USER` (decision 1), `_scan_url_passwords` (decision
  2), `detect` no longer drops the spans inside a URL (decision 3), `_without_spans_inside_urls`
  removed.
- `src/aliasgate/engine.py`: `_detect` keeps the spans a URL absorbs (decision 3) and the secrets
  of the rules an absorption merges into a longer span ("Decisions made while writing this
  spec").
- `tools/leak_probe.py`: candidate `url-password-repeated`.
- `tests/detectors/test_rules.py`, `tests/test_engine.py`, `tests/proxy/test_app_url_passwords.py`
  (new).
- `docs/architecture.md` (§3.2, §3.3, §10), `docs/threat-model.md` (residual risk 1),
  `docs/usage.md` (§6.1), `docs/plan/backlog.md` (§9), `docs/plan/README.md`, `README.md`,
  `CHANGELOG.md`.

## Specification

### Rules (`detectors/rules.py`)

- `_URL_USER`: the user is a run of characters but whitespace, `:`, `/`, `?`, `#`, `@`, quotes
  and angle brackets, then any number of `@` each followed by letters, digits, `.`, `_`, `%`, `+`
  and `-` (decision 4). It still ends at the first colon after `://`, which is not followed by
  `//` (decision 8).
- `_scan_url_passwords(text)` yields, for the first URL of a run, the text from the colon to the
  run's last `@`, as today, and for every URL of the run the text from the colon to where a URL
  parser ends the password (`_parsed_password_end`), before the next URL of the run: the last `@`
  before the first `/`, `?` or `#`, or, when no `@` lies before it, the first `@` after it
  (decisions 2, 4 and 6). After a URL with a later URL in its run, the scan goes on after its
  colon; otherwise after the run's last `@`. It stays linear: the end of a run and its last `@`
  are found once per run, and the other searches stop at the next URL of the run.
- The email the password forms with the host is dropped as today: an `EMAIL` span whose `@` ends
  a yielded password that holds none of `@`, `/`, `?` and `#`, unless that password starts with
  digits and a character no address's local part holds (decisions 5 and 7), or its user holds a
  character other than ASCII letters, digits and `._~%!$&'()*+=-` (decisions 9 and 11).
- `RuleDetector.detect` returns every span of the enabled rules, those inside a URL included.
  The class docstring loses the exception for URLs.

### Engine (`engine.py`)

In `_detect`:
- the spans that `absorb_overlaps(…, URL)` removes are recorded in `inside`, as entities without
  an occurrence, when they are not literals and are of a higher layer than the rules or values
  of the rules of another type than `URL`;
- every secret of the rules that the resolution leaves out is recorded in `inside` (decision 10);
- none of these paths records a span that overlaps a literal (fourth security review);
- in the passes that absorb into a `SECRET`, an `EMAIL` and an `IBAN` group (slices 37 and 38),
  a secret of the rules that a pass removes, because the group it joins is longer, is recorded
  in `inside` too.

The class docstring says so.

### Leak probe (`tools/leak_probe.py`)

Candidate `url-password-repeated`: text and object places, key `note`. Its forms use the
synthetic password `Zq7vPx3Lm9Kd`, built at run time, and `_again(url, password)`, which writes
the URL, then on the next line `Authentication failed for password <password> (code 28P01)`:
- `user-email`: `SMTP_URL=smtp://ana.vidal@example.org:<pw>@mail:587`;
- `user-at-server`: `postgres://app@myserver:<pw>@db:5432/app`;
- `user-email-dotted-host`: `_again` with `smtp://ana.vidal@example.org:<pw>@mail.example.com:587`;
- `hash`, `slash`, `question`: `_again` with `https://app:Zq7vPx3L<mark>m9Kd@db.example.com/…`
  for `#`, `/` and `?`;
- `at-in-query`: `_again` with `https://app:<pw>@db.example.com/i?to=ana.vidal@example.org`;
- `at-in-path`: `_again` with `https://app:<pw>@localhost/u/@ana`;
- after the security review: `hash-and-a-later-at` (decision 6), `second-url-of-a-list` (decision
  4) and `address-after-a-port` (decision 5, its fragment the address's domain).

Its controls, found on `main` with the default rules: a URL password before `db.example.com`, a
password with a `#` before `localhost`, a `?api_key=` value, and, after the security review, the
password of the second URL of a list after a user with an `@`, with and without a port, each with
`_again`.

### Architecture (`docs/architecture.md`)

- §3.2, the paragraph on URL passwords: the user may hold an `@`; a URL whose run holds a `/`,
  `?` or `#` after an `@` gives the password as a parser reads it too; with `URL` enabled the
  rule detector reports the values inside a URL, and the engine absorbs them.
- §3.3 step 1: the spans a URL group absorbs, but ML spans and literals, are recorded as entities
  without an occurrence; so is a secret of the rules that a secret, email or IBAN group takes
  into a longer span. The sentence "the values the rule detector dropped inside it would be
  forwarded" goes.
- §10: the slice 25 row's reason no longer says the rule detector drops values inside a URL; the
  slice 42 row gains "a user may hold an `@`, and the parser's reading is a secret too (slice
  44)".

### Threat model (`docs/threat-model.md`)

Residual risk 1 is unchanged: none of these cases was listed there (backlog §9 holds them). It
gains nothing new: what is still sent of a URL password stays as it is.

### Documentation

- `docs/usage.md` §6.1, the URL password bullet: a user with an `@`, the password replaced
  wherever it is written again, including one that went with its host; the `URL` type: the values
  inside a URL are replaced where they are written again too.
- `docs/plan/backlog.md` §9: "A URL password repeated in a later text" is marked as cut into
  slice 44.
- `CHANGELOG.md` under `## [Unreleased]`, `### Fixed`: a URL password reached the provider when
  the user held an `@`, and when it was written again after a URL whose password held `#`, `/`
  or `?`, or that held another `@` after its host; with `URL` enabled, every value inside a URL
  did when written again.

## Tests

Synthetic values only. Secret-shaped values are assembled at run time (plan README, "Secrets").

### Changed by this slice

Approved by the maintainer on 2026-12-13 (decision 3, "every value inside a URL"):
- `tests/detectors/test_rules.py::test_rule_spans_inside_a_url_are_dropped_when_url_is_enabled`
  becomes `test_rule_spans_inside_a_url_are_reported_when_url_is_enabled`: each of its five URLs
  gives the `URL` span and the spans the rules find without `URL` (the email and the query's
  token, the password, the `sk-` token, the IP address, the card).
- `tests/detectors/test_rules.py::test_with_url_enabled_only_spans_inside_a_url_are_dropped`
  becomes `test_with_url_enabled_the_spans_are_those_without_it_and_the_urls`: the spans with
  `URL` are those without it and the `URL` spans.
- `tests/test_engine.py::test_a_url_holding_a_dictionary_alias_and_an_email_is_replaced_whole`:
  the text is still `See [URL_1] now`, and the mapping also holds `Globex` (`ORG`) and
  `ana.lopez@example.org` (`EMAIL`), without an occurrence.
- `tests/test_engine.py::test_a_detected_url_keeps_its_encodings_and_restores_byte_for_byte`:
  the mapping also holds `ana.lopez@example.org` (`EMAIL`), decoded from `%40`.

Approved by the maintainer on 2026-12-13 (decision 8, "a colon followed by `//` is never the
user's", whose cost is a password that starts with `//`):
- `tests/detectors/test_rules.py::test_url_password_of_any_characters_is_one_secret` (slice 42)
  leaves out passwords that start with `//`.

Approved by the maintainer on 2026-12-13 (decision 2, "the parser's reading"):
- `tests/detectors/test_rules.py::test_url_password_runs_to_the_last_at_of_its_run_and_keeps_the_address_there`:
  the secrets are the password and the text up to the address's `@`, in that order.

### New tests

`tests/detectors/test_rules.py`

- `test_url_password_after_a_user_with_an_at_is_a_secret`, parametrised: `smtp://` with
  `ana.vidal@example.org` before `mail:587` and before `mail.example.com:587`, `postgres://` with
  `app@myserver` before `localhost:5432/app`, `ftp://` with `deploy@example.org`. The password is
  the one secret, and the user's address is still an `EMAIL`.
- `test_a_user_with_an_at_and_a_port_has_no_password`: `https://ana@example.org:8443/x?to=bob@…`,
  `ssh://deploy@build.example.com:2222/srv/app`, `https://ana@example.org:8443 now`.
- `test_url_password_before_a_later_at_is_also_read_as_a_parser_reads_it`, parametrised: a query
  with an address, a path with `/@ana`, a fragment with an `@`, and a password with an `@`
  (`p@ss`, read whole by both).
- `test_a_password_with_a_delimiter_before_its_only_at_has_one_reading`: `#`, `/` and `?` before
  a host with a dot and before `localhost`.
- `test_a_parser_reading_drops_the_email_it_forms_with_the_host`: `…:<pw>@db.example.com/i?to=…`
  has no `EMAIL` `<pw>@db.example.com`, and keeps the address of the query.
- Property `test_url_password_after_any_user_with_an_at_is_one_secret`: the password property
  of slice 42, with users `ana.vidal@example.org` and `app@myserver`.
- After the security review: `test_each_url_of_a_list_gives_its_own_password`,
  `test_a_user_with_an_at_does_not_run_into_the_next_item_of_a_list`,
  `test_an_address_after_a_port_and_a_separator_is_kept` and
  `test_a_password_with_a_delimiter_before_a_later_at_is_read_to_its_first_at`.
- `test_adversarial_input_is_scanned_in_linear_time` gains the inputs of "Timing".

`tests/test_engine.py`

- `test_a_url_password_with_a_delimiter_is_replaced_where_it_is_written_again`, parametrised
  over `#`, `/` and `?`: the URL gives `[SECRET_1]` over the password and the host, the second
  text `[SECRET_2]`, and both restore.
- `test_a_url_password_before_a_later_at_is_replaced_where_it_is_written_again`: a query with an
  address, and a path with `/@ana`.
- `test_a_url_password_after_a_user_with_an_at_is_replaced_where_it_is_written_again`.
- `test_with_url_enabled_a_value_inside_a_url_is_replaced_where_it_is_written_again`,
  parametrised: a URL password, a `?api_key=` value, the SSN of `?ssn=`.
- `test_with_url_enabled_an_ml_span_inside_a_url_is_no_entity`: a fake detector at the ML
  priority finds a name inside the URL; the mapping holds the URL only.
- `test_a_secret_of_the_rules_that_an_absorption_lengthens_stays_an_entity` (in place of
  `test_a_secret_glued_to_an_address_stays_an_entity`, see "Decisions made while implementing"):
  a secret of the rules lengthened by a dictionary term and by an address.

- After the security review:
  `test_a_password_of_a_url_list_or_with_a_later_at_is_replaced_where_it_is_written_again` and
  `test_an_address_after_a_port_and_a_separator_is_replaced_whole`.

`tests/proxy/test_app_url_passwords.py` (new): the forms of `url-password-repeated` pasted into
the user message and as a tool result, on both routes, and three of them with `URL` enabled. The
upstream body holds no fragment of the password, and an answer that echoes the placeholders gives
the text back.

**Mutation** (`tools/mutants.py`):
- `@` excluded again from the user of `_URL_USER`;
- the parser reading removed; `rfind` replaced by `find` (the first `@`); each of `/`, `?` and
  `#` removed from the characters that end the authority; `parsed > start` as `parsed >= start`;
- the URL filter of the rule detector restored;
- after the security review: the characters after a user's `@` widened back to any; the reading
  of a later URL of the run removed (the scan goes on after the run's last `@`); the reading to
  the run's last `@` yielded for every URL; the first-`@` fallback removed; the port-like check
  of the email removed;
- after the second security review: `(?!//)` removed; the port-like class widened to any
  non-word character; the list-separator check removed;
- after the third security review: the secrets the resolution leaves out not recorded; the plain
  user class narrowed back to `;`, `,` and `|` as the only list characters;
- after the fourth security review: the literal check removed from each new path;
- after the fifth security review: the host-then-other reading removed (`rfind` only without a
  cut); `_HOST_CHARACTERS` accepting any character;
- in the engine, the spans a URL absorbs not recorded; the literal check removed; the layer check
  removed; the rule value check removed; the secret check removed from each absorption pass.

## Acceptance checklist

- [ ] `leak_probe.py url-password-repeated` gives 120 of 120 on `main` and 0 on the branch,
      controls 0; with `URL` enabled (the scratch runner) 104 of 120 and 16 of 64 controls on
      `main`, 0 on the branch.
- [ ] Every other candidate's counts and the six evaluation reports are identical to `main`'s.
- [ ] Only the expectations listed under "Changed by this slice" change.
- [ ] The adversarial inputs run in linear time.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, usage, backlog, plan README, README and CHANGELOG are updated in the same
      pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- A URL password with a space, a quote or an angle bracket inside it, or one that starts with
  digits followed by `/`, `?` or `#` (read as a port): still sent, as residual risk 1 says.
- Replacing a URL's user (slice 42, decision 2).
- The other audit findings of backlog §9-§11: keys read as written (S4), XML elements with
  attributes, letters-only credentials after an `Authorization` scheme (S5), keys inside schema
  values, the query string, a custom tool's grammar and Anthropic `metadata` (S2, S6), and the
  robustness items (R1-R4).
- ML spans inside a URL.
