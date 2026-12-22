"""Which query strings leave with a pseudonymised request (architecture §7)."""

import re
from typing import Final

# `api-version`: Azure OpenAI. `beta`: older versions of the Anthropic SDKs. The values hold no
# percent escape and no separator, so the gateway and the provider cannot read them differently.
_PARAMETER: Final = re.compile(rb"(?:api-version|beta)=[0-9A-Za-z._-]{1,64}")


def is_forwardable(query: bytes) -> bool:
    """Whether the raw query string is empty or holds nothing but listed parameters, each with a
    value of 1 to 64 ASCII letters, digits, `.`, `-` and `_`."""
    return not query or all(_PARAMETER.fullmatch(part) for part in query.split(b"&"))
