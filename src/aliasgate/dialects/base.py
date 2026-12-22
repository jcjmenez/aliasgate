"""Building blocks shared by dialects: slots, prepared requests, policy, errors (architecture §6).

Dialects translate one provider's JSON payloads into slots and back. They know nothing about
HTTP and perform no I/O.
"""

import dataclasses
import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any, Final, Literal, Protocol

from aliasgate.dialects.sse import SSEEvent
from aliasgate.engine import restore
from aliasgate.mapping import Mapping

# A content kind is echoed in error messages and may reach logs, so it must be a short
# label, never free text taken from the request.
_KIND: Final = re.compile(r"[a-z][a-z0-9_]{0,39}")
UNKNOWN_KIND: Final = "unknown"


@dataclass(frozen=True, slots=True)
class Policy:
    """How a dialect treats uninspectable content, end-user identifiers and location, and tool
    definitions."""

    unsupported_content: Literal["block", "pass"] = "block"
    strip_user_identifiers: bool = True
    strip_user_location: bool = True
    tool_definitions: bool = True


@dataclass(frozen=True, slots=True)
class ToolRestore:
    """Which tool calls of an answer receive real values in their arguments.

    Every tool gets `default` (True: restore, False: keep the placeholders), and the tools
    named exactly in `exceptions` get the other. A call whose name is not a string restores
    only when nothing restricts restoration.
    """

    default: bool = True
    exceptions: frozenset[str] = frozenset()

    def restores(self, name: object) -> bool:
        """Whether a call to the tool `name` gets real values; for a name that is not a string,
        True only when `default` is True and there are no exceptions."""
        if not isinstance(name, str):
            return self.default and not self.exceptions
        return (name in self.exceptions) != self.default


RESTORE_ALL: Final = ToolRestore()


@dataclass(frozen=True, slots=True)
class Slot:
    """One string inside a payload: `get` reads its current value, `set` replaces it.

    A label is a short value written as structure rather than prose, such as an object key.
    `key` is the key of the object member that holds the value, as the request writes it, also
    for the items of a list that member holds; None for a key and for every other slot.
    """

    get: Callable[[], str]
    set: Callable[[str], None]
    label: bool = False
    key: str | None = None


class PreparedRequest:
    """The ordered slots of one request body, the finalizers that complete writing it, the names
    the body forwards unchanged, and other readings of the strings it forwards unchanged."""

    __slots__ = ("_finalizers", "_identifiers", "_readings", "_slots", "_tool_names")

    def __init__(
        self,
        slots: list[Slot],
        finalizers: list[Callable[[], None]],
        *,
        identifiers: Iterable[str] = (),
        tool_names: Iterable[str] = (),
        readings: Iterable[str] = (),
    ) -> None:
        self._slots = list(slots)
        self._finalizers = list(finalizers)
        self._tool_names = frozenset(tool_names)
        self._identifiers = frozenset(identifiers) | self._tool_names
        self._readings = tuple(readings)

    def identifiers(self) -> frozenset[str]:
        """The names the request forwards unchanged: its tool and function names, and the
        property names and `required` entries of its tool and output schemas."""
        return self._identifiers

    def tool_names(self) -> frozenset[str]:
        """The request's tool and function names, as written."""
        return self._tool_names

    def readings(self) -> tuple[str, ...]:
        """Other readings of strings the request forwards unchanged, for the leak audit."""
        return self._readings

    def texts(self) -> list[str]:
        """The current value of every slot, in slot order."""
        return [slot.get() for slot in self._slots]

    def keys(self) -> dict[int, str]:
        """The key each value slot is stored under, by slot index."""
        return {index: slot.key for index, slot in enumerate(self._slots) if slot.key is not None}

    def labels(self) -> frozenset[int]:
        """The indexes of the label slots, in slot order; contextual detectors skip them."""
        return frozenset(index for index, slot in enumerate(self._slots) if slot.label)

    def apply(self, new_texts: Sequence[str]) -> None:
        """Set every slot in order, then run finalizers. Raise ValueError on length mismatch.

        Nothing is written unless `new_texts` holds exactly one string per slot.
        """
        if isinstance(new_texts, str):
            raise TypeError("new_texts must be a sequence of strings, not a single string")
        if len(new_texts) != len(self._slots):
            raise ValueError(f"expected {len(self._slots)} texts, got {len(new_texts)}")
        if not all(isinstance(text, str) for text in new_texts):
            raise TypeError("new_texts must contain only strings")
        for slot, text in zip(self._slots, new_texts, strict=True):
            slot.set(text)
        for finalize in self._finalizers:
            finalize()


class UnsupportedContentError(Exception):
    """Content the gateway cannot inspect. `kind` is a short label such as "image_url".

    A kind that does not look like a label (lower-case ASCII letters, digits and underscores,
    at most 40 characters) is replaced by "unknown", so the error never carries request text.
    """

    def __init__(self, kind: str) -> None:
        self.kind = kind if _KIND.fullmatch(kind) else UNKNOWN_KIND
        super().__init__(f"unsupported content: {self.kind}")


class MalformedRequestError(Exception):
    """The body does not have the shape this dialect requires. Message has no user text."""


class StreamTransformer(Protocol):
    """Restores one streamed response, event by event, never emitting text it still holds.

    `unresolved` is the running count of placeholders left unrestored in emitted text, and
    `unrestored_tool_calls` the running count of tool calls whose arguments the tool restore
    policy left as received.
    """

    unresolved: int
    unrestored_tool_calls: int

    def feed(self, event: SSEEvent) -> list[SSEEvent]:
        """The events to send in place of `event`, in order."""
        ...

    def end(self) -> list[SSEEvent]:
        """Events carrying any held text; called when the upstream closes without [DONE]."""
        ...


class Dialect(Protocol):
    """Translates one provider API into slots and back; contains no HTTP and does no I/O."""

    name: str

    def prepare_request(self, body: dict[str, Any], policy: Policy) -> PreparedRequest: ...

    def restore_response(
        self, body: dict[str, Any], mapping: Mapping, tools: ToolRestore
    ) -> int: ...

    def stream_transformer(self, mapping: Mapping, tools: ToolRestore) -> StreamTransformer: ...

    def error_body(self, status: int, code: str, message: str) -> dict[str, Any]: ...


def _string_value(value: object) -> str:
    if not isinstance(value, str):
        # The value is not echoed: it is request content.
        raise TypeError(f"slot value is a {type(value).__name__}, not a string")
    return value


def key_slot(obj: dict[str, Any], key: str) -> Slot:
    """A slot on `obj[key]`; reading it raises TypeError if the value is not a string."""

    def set_value(value: str) -> None:
        obj[key] = value

    return Slot(lambda: _string_value(obj[key]), set_value)


def index_slot(arr: list[Any], index: int) -> Slot:
    """A slot on `arr[index]`; reading it raises TypeError if the item is not a string."""

    def set_value(value: str) -> None:
        arr[index] = value

    return Slot(lambda: _string_value(arr[index]), set_value)


def number_text(value: object) -> str | None:
    """The decimal text of an integer, or of a float with an integral value, as a number slot
    reads it; None for any other value, booleans, other floats, NaN and infinities included."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return None


def _number_slot(
    read: Callable[[], Any], write: Callable[[str], None], text: str, key: str | None = None
) -> Slot:
    """A label slot on a number whose text is `text`. Setting that same text leaves the number
    as it is, type included; any other text replaces the number with that string."""

    def get() -> str:
        value = read()
        return value if isinstance(value, str) else text

    def set_value(value: str) -> None:
        if value != text:
            write(value)

    return Slot(get, set_value, label=True, key=key)


def _key_number_slot(obj: dict[str, Any], key: str, text: str) -> Slot:
    return _number_slot(partial(obj.__getitem__, key), partial(obj.__setitem__, key), text)


def _index_number_slot(arr: list[Any], index: int, text: str, key: str | None = None) -> Slot:
    return _number_slot(partial(arr.__getitem__, index), partial(arr.__setitem__, index), text, key)


# A child of a container: its value, a slot on it, and its key.
type _Child = tuple[Any, Callable[[], Slot], str | None]


def _children(container: dict[str, Any] | list[Any]) -> Iterator[_Child]:
    if isinstance(container, dict):
        for key in list(container):
            yield container[key], partial(key_slot, container, key), key
    else:
        for index, item in enumerate(container):
            yield item, partial(index_slot, container, index), None


def _value_slots(container: dict[str, Any] | list[Any]) -> Iterator[tuple[Slot, str | None]]:
    """Every string value as a slot, with the dict key holding it (None for a list item).

    Depth-first, dicts in insertion order, lists in index order. Iterative, so deeply nested
    input cannot exhaust the interpreter stack.
    """
    stack = [_children(container)]
    while stack:
        child = next(stack[-1], None)
        if child is None:
            stack.pop()
            continue
        value, make_slot, key = child
        if isinstance(value, str):
            yield make_slot(), key
        elif isinstance(value, dict | list):
            stack.append(_children(value))


def slots_for_json_strings(container: dict[str, Any] | list[Any]) -> list[Slot]:
    """A slot for every string VALUE reachable in the container, depth-first, dicts in insertion
    order, lists in index order. Keys and numbers are never slots."""
    return [slot for slot, _ in _value_slots(container)]


def slots_for_key_strings(container: dict[str, Any] | list[Any], key: str) -> list[Slot]:
    """A slot for every string stored directly under `key` in any dict reachable from the
    container, in the order of `slots_for_json_strings`. Other strings are never slots."""
    return [slot for slot, holder in _value_slots(container) if holder == key]


def slots_for_string_list(items: list[Any], where: str) -> list[Slot]:
    """A slot per item of `items`, in order. Raises MalformedRequestError naming `where[i]`, and
    nothing of the value, when an item is not a string."""
    for index, item in enumerate(items):
        if not isinstance(item, str):
            raise MalformedRequestError(f"{where}[{index}]: expected a string")
    return [index_slot(items, index) for index in range(len(items))]


class _Keys:
    """The keys of one object: as stored in it, and as its key slots last set them."""

    __slots__ = ("names", "obj", "stored", "where")

    def __init__(self, obj: dict[str, Any], where: str) -> None:
        self.obj = obj
        self.where = where
        self.stored = list(obj)
        self.names = list(self.stored)

    def key_slot(self, index: int) -> Slot:
        def set_name(value: str) -> None:
            self.names[index] = value

        return Slot(lambda: _string_value(self.names[index]), set_name, label=True)

    def value_slot(self, index: int) -> Slot:
        def set_value(value: str) -> None:
            self.obj[self.stored[index]] = value

        return Slot(
            lambda: _string_value(self.obj[self.stored[index]]), set_value, key=self.stored[index]
        )

    def number_slot(self, index: int, text: str) -> Slot:
        def read() -> Any:
            return self.obj[self.stored[index]]

        def write(value: str) -> None:
            self.obj[self.stored[index]] = value

        return _number_slot(read, write, text, self.stored[index])

    def rename(self) -> None:
        """Rename the object's keys in place, in order; never merge two of them."""
        if self.names == self.stored:
            return
        if len(set(self.names)) != len(self.names):
            # Neither key is named: both are request content.
            raise MalformedRequestError(
                f"{self.where}: two keys of one object would become the same"
            )
        values = [self.obj[key] for key in self.stored]
        self.obj.clear()
        self.obj.update(zip(self.names, values, strict=True))
        self.stored = list(self.names)


type _Step = Slot | tuple[dict[str, Any] | list[Any], str | None]


def _object_steps(
    obj: dict[str, Any], finalizers: list[Callable[[], None]], where: str, skip_under: str | None
) -> Iterator[_Step]:
    keys = _Keys(obj, where)
    finalizers.append(keys.rename)
    for index, key in enumerate(keys.stored):
        yield keys.key_slot(index)
        value = obj[key]
        if isinstance(value, str):
            if key != skip_under:
                yield keys.value_slot(index)
        elif (text := number_text(value)) is not None:
            yield keys.number_slot(index, text)
        elif isinstance(value, dict | list):
            yield value, key


def _list_steps(arr: list[Any], holder: str | None) -> Iterator[_Step]:
    """A list's items, each stored under `holder`, the key of the nearest object member."""
    for index, item in enumerate(arr):
        if isinstance(item, str):
            yield dataclasses.replace(index_slot(arr, index), key=holder)
        elif (text := number_text(item)) is not None:
            yield _index_number_slot(arr, index, text, holder)
        elif isinstance(item, dict | list):
            yield item, holder


def slots_for_keys_and_strings(
    container: dict[str, Any] | list[Any],
    finalizers: list[Callable[[], None]],
    where: str,
    *,
    skip_under: str | None = None,
) -> list[Slot]:
    """A slot for every key, every string value and every number reachable in the container,
    each key right before its value, depth-first, dicts in insertion order, lists in index
    order.

    Key slots are labels. So are number slots: an integer, or a float with an integral value,
    read as `number_text` gives it, and written back only when its text changes, then as a
    string. A string stored directly under the key `skip_under` is not a slot, but its key is,
    and so is a number stored there. Every value and number slot of an object member carries
    the member's key, and so does every item of a list that member holds, through nested lists;
    an object inside a list starts over with its own members; key slots and the items of a list
    no member holds carry none. For every object reached, a step that renames its keys in
    place, keeping their order, is appended to `finalizers`; it raises MalformedRequestError
    naming `where`, and no key, when two keys of the object would become the same, and then
    changes nothing in that object. Iterative, so deeply nested input cannot exhaust the
    interpreter stack.
    """

    def steps(value: dict[str, Any] | list[Any], holder: str | None) -> Iterator[_Step]:
        if isinstance(value, dict):
            return _object_steps(value, finalizers, where, skip_under)
        return _list_steps(value, holder)

    slots: list[Slot] = []
    stack = [steps(container, None)]
    while stack:
        step = next(stack[-1], None)
        if step is None:
            stack.pop()
        elif isinstance(step, Slot):
            slots.append(step)
        else:
            stack.append(steps(*step))
    return slots


_SCHEMA_TEXTS: Final = frozenset({"title", "$comment"})
_SCHEMA_VALUES: Final = frozenset({"enum", "const", "default", "examples"})
_SCHEMA_MAPS: Final = frozenset(
    {"properties", "patternProperties", "$defs", "definitions", "dependentSchemas"}
)
_SCHEMA_OBJECTS: Final = frozenset(
    {
        "items",
        "additionalItems",
        "additionalProperties",
        "unevaluatedItems",
        "unevaluatedProperties",
        "contains",
        "propertyNames",
        "not",
        "if",
        "then",
        "else",
    }
)
_SCHEMA_ARRAYS: Final = frozenset({"items", "prefixItems", "allOf", "anyOf", "oneOf"})


def _label(slot: Slot) -> Slot:
    return dataclasses.replace(slot, label=True)


def _subschemas(key: str, value: object) -> Iterator[dict[str, Any]]:
    """The subschemas a schema keyword holds: none unless the keyword holds subschemas."""
    if key in _SCHEMA_MAPS and isinstance(value, dict):
        yield from (item for item in value.values() if isinstance(item, dict))
    elif key in _SCHEMA_OBJECTS and isinstance(value, dict):
        yield value
    elif key in _SCHEMA_ARRAYS and isinstance(value, list):
        yield from (item for item in value if isinstance(item, dict))


def _walk_schema[T](
    schema: dict[str, Any], steps: Callable[[dict[str, Any]], Iterator[T | dict[str, Any]]]
) -> Iterator[T]:
    """What `steps` yields for each schema object, depth-first; the objects it yields are
    walked as subschemas. Iterative, so deeply nested input cannot exhaust the stack."""
    stack = [steps(schema)]
    while stack:
        step = next(stack[-1], None)
        if step is None:
            stack.pop()
        elif isinstance(step, dict):
            stack.append(steps(step))
        else:
            yield step


def _schema_steps(
    schema: dict[str, Any], finalizers: list[Callable[[], None]], where: str
) -> Iterator[Slot | dict[str, Any]]:
    """The slots of one schema object's own keywords, and its subschemas, in key order."""
    for key in list(schema):
        value = schema[key]
        if key in _SCHEMA_TEXTS:
            if isinstance(value, str):
                yield key_slot(schema, key)
        elif key in _SCHEMA_VALUES:
            if isinstance(value, str):
                yield _label(key_slot(schema, key))
            elif (text := number_text(value)) is not None:
                yield _key_number_slot(schema, key, text)
            elif isinstance(value, dict | list):
                # A string under `description` is already a slot as a tool description; its key
                # and a number there are not.
                yield from map(
                    _label,
                    slots_for_keys_and_strings(value, finalizers, where, skip_under="description"),
                )
        else:
            yield from _subschemas(key, value)


def _name_steps(schema: dict[str, Any]) -> Iterator[str | dict[str, Any]]:
    """The property names and `required` entries of one schema object, and its subschemas, in
    key order."""
    for key in list(schema):
        value = schema[key]
        if key == "properties" and isinstance(value, dict):
            yield from (name for name in value if isinstance(name, str))
        elif key == "required" and isinstance(value, list):
            yield from (item for item in value if isinstance(item, str))
        yield from _subschemas(key, value)


def schema_names(schema: object) -> Iterator[str]:
    """Every key of a `properties` object and every string of a `required` list in the schema,
    in every subschema that `slots_for_schema_values` follows, depth-first, each schema object
    in key order.

    Never reads inside `enum`, `const`, `default` or `examples`. A schema that is not an object
    gives no name and raises nothing.
    """
    if isinstance(schema, dict):
        yield from _walk_schema(schema, _name_steps)


def slots_for_schema_values(
    schema: object, finalizers: list[Callable[[], None]], where: str
) -> list[Slot]:
    """The slots of one JSON Schema: `title` and `$comment` strings as text slots, and the
    strings and numbers of `enum`, `const`, `default` and `examples` as label slots,
    depth-first, each schema object in key order.

    An object or an array under one of those four keywords gives the slots of
    `slots_for_keys_and_strings`, all of them labels: the keys of its objects too, renamed by
    the steps appended to `finalizers`, which name the position `where`; and each value with
    the key of the member that holds it. A string stored directly under `description` in there
    is no slot. Numbers are read as `number_text` gives them and written back only when their
    text changes, then as a string.

    Only the keywords that hold subschemas are followed, so a property named like a keyword is
    a schema. The keys of a schema, structural keywords (`type`, `pattern`, `required`,
    `$ref`...), booleans, nulls, floats with a fraction, and a `title` or `$comment` that is not
    a string are never slots. A schema or subschema that is not an object gives no slot and
    raises nothing. Iterative, so deeply nested input cannot exhaust the interpreter stack.
    """
    if not isinstance(schema, dict):
        return []
    return list(_walk_schema(schema, partial(_schema_steps, finalizers=finalizers, where=where)))


def restore_all_strings(value: Any, mapping: Mapping) -> Any:
    """Return a copy of a JSON value with `restore` applied to every string value and every
    key, keeping the key order.

    Keys are never merged: a key is left as it is when its restored form is already a key of
    the same object, or the restored form of an earlier key.
    """
    if isinstance(value, str):
        return restore(value, mapping)
    if isinstance(value, dict):
        restored: dict[Any, Any] = {}
        for key, item in value.items():
            new_key = restore(key, mapping) if isinstance(key, str) else key
            if new_key != key and (new_key in value or new_key in restored):
                new_key = key
            restored[new_key] = restore_all_strings(item, mapping)
        return restored
    if isinstance(value, list):
        return [restore_all_strings(item, mapping) for item in value]
    return value
