"""Built-in functions for the Pebble language.

Provide a registry of built-in functions that the VM dispatches to at
runtime.  Each builtin takes a list of :data:`Value` arguments and returns
a single :data:`Value`.

The :data:`BUILTINS` dict maps function names to ``(arity, handler)`` pairs.
:data:`BUILTIN_ARITIES` includes *all* builtins (runtime **and** compile-time
like ``print`` and ``range``) so the analyzer can validate calls from a
single source of truth.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass, field

from pebble.bytecode import CodeObject
from pebble.errors import PebbleRuntimeError


@dataclass(frozen=True)
class EnumVariant:
    """Runtime representation of an enum variant like ``Color.Red``.

    Attributes:
        enum_name: The name of the enum (e.g. ``"Color"``).
        variant_name: The name of the variant (e.g. ``"Red"``).

    """

    enum_name: str
    variant_name: str


type Value = (
    int
    | float
    | str
    | bool
    | None
    | list[Value]
    | dict[str, Value]
    | Closure
    | StructInstance
    | EnumVariant
    | SequenceIterator
    | GeneratorObject
    | CoroutineObject
    | SleepMarker
)


# -- Closure types ------------------------------------------------------------


@dataclass
class Cell:
    """Mutable container for a captured variable.

    Enclosing and inner functions share the same ``Cell`` object so that
    mutations in either scope are visible to both.
    """

    value: Value


@dataclass(frozen=True)
class Closure:
    """A function bundled with its captured variable cells.

    Attributes:
        code: The compiled :class:`CodeObject` for the function body.
        cells: Captured :class:`Cell` references, one per free variable.

    """

    code: CodeObject
    cells: list[Cell]


# -- Struct instances ----------------------------------------------------------


@dataclass
class StructInstance:
    """Runtime representation of a struct value.

    Attributes:
        type_name: The name of the struct type (e.g. ``"Point"``).
        fields: Ordered mapping from field name to current value.

    """

    type_name: str
    fields: dict[str, Value]


@dataclass
class SequenceIterator:
    """Iterator over a list or string, advancing one element at a time.

    Attributes:
        items: The list or string being iterated.
        index: Current position in the sequence.

    """

    items: list[Value] | str
    index: int = 0


@dataclass
class GeneratorObject:
    """Suspended generator coroutine created from a function containing ``yield``.

    Attributes:
        code: The compiled function body.
        ip: Instruction pointer for resumption.
        variables: Snapshot of local variables at the yield point.
        cells: Snapshot of closure cells at the yield point.
        exhausted: Whether the generator has returned.

    """

    code: CodeObject
    ip: int
    variables: dict[str, Value]
    cells: dict[str, Cell]
    exhausted: bool = False


@dataclass
class CoroutineObject:
    """Suspended async coroutine created from an ``async fn`` call.

    Attributes:
        code: The compiled function body.
        ip: Instruction pointer for resumption.
        variables: Snapshot of local variables at the await point.
        cells: Snapshot of closure cells at the await point.
        state: One of ``"pending"``, ``"completed"``, or ``"failed"``.
        result: The return value once completed.
        error: Error message if failed.
        awaiter: The coroutine waiting on this one's result.
        awaited_value: The value that was awaited (set by AWAIT opcode).
        saved_stack: Values this coroutine had on the operand stack when it
            paused (for example the ``1`` in ``1 + await f()``).
        saved_handlers: This coroutine's open ``try`` blocks when it paused,
            as ``(handler_ip, stack_offset)`` pairs.
        stack_base: Operand-stack size when this coroutine last resumed.
        pending_error: An error to throw into this coroutine when it resumes.
        has_pending_error: Whether ``pending_error`` is set (``null`` can be thrown).

    """

    code: CodeObject
    ip: int
    variables: dict[str, Value]
    cells: dict[str, Cell]
    state: str = "pending"
    result: Value = None
    error: str | None = None
    awaiter: CoroutineObject | None = None
    awaited_value: Value = None
    saved_stack: list[Value] = field(default_factory=lambda: [])
    saved_handlers: list[tuple[int, int]] = field(default_factory=lambda: [])
    stack_base: int = 0
    pending_error: Value = None
    has_pending_error: bool = False


@dataclass(frozen=True)
class SleepMarker:
    """Marker value produced by ``sleep(n)`` for the event loop to interpret."""

    ticks: int


# -- Value formatting ----------------------------------------------------------

# Python refuses to write out a whole number of more than 4,300 digits.
NUMBER_TOO_LONG = "Number is too long to turn into text (more than 4,300 digits)"
# A whole number bigger than about 1.8e308, the biggest float there is.
TOO_BIG_FOR_A_FLOAT = "Number is too large to turn into a float"
# The most bits a whole number may have: about 300,000 digits.
MAX_INT_BITS = 1_000_000
NUMBER_TOO_LARGE = f"Number is too large (more than {MAX_INT_BITS:,} bits)"


def _format_scalar(value: Value) -> str | None:
    """Format scalar types (null, bool, numbers, strings).

    Return ``None`` if *value* is not a scalar.
    """
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        try:
            return str(value)
        except ValueError:  # a whole number of more than 4,300 digits
            raise PebbleRuntimeError(NUMBER_TOO_LONG, line=0, column=0) from None
    if isinstance(value, str):
        return value
    return None


def _format_collection(value: Value) -> str | None:
    """Format compound types (dict, list, enum, struct).

    Return ``None`` if *value* is not a compound type.
    """
    if isinstance(value, dict):
        pairs = ", ".join(f"{k}: {format_value(v)}" for k, v in value.items())
        return f"{{{pairs}}}"
    if isinstance(value, list):
        items = ", ".join(format_value(v) for v in value)
        return f"[{items}]"
    if isinstance(value, EnumVariant):
        return f"{value.enum_name}.{value.variant_name}"
    if isinstance(value, StructInstance):
        fields = ", ".join(f"{k}={format_value(v)}" for k, v in value.fields.items())
        return f"{value.type_name}({fields})"
    return None


def _format_internal(value: Value) -> str:
    """Format internal VM types (closures, generators, coroutines, iterators)."""
    if isinstance(value, Closure):
        return f"<fn {value.code.name}>"
    if isinstance(value, GeneratorObject):
        return f"<generator {value.code.name}>"
    if isinstance(value, CoroutineObject):
        return f"<coroutine {value.code.name}>"
    if isinstance(value, SequenceIterator):
        return "<iterator>"
    return str(value)  # pragma: no cover


def format_value(value: Value) -> str:
    """Format *value* for Pebble-native output.

    Raises:
        PebbleRuntimeError: If *value* is, or holds, a whole number too long
            to write out (``NUMBER_TOO_LONG``).

    """
    scalar = _format_scalar(value)
    if scalar is not None:
        return scalar
    collection = _format_collection(value)
    if collection is not None:
        return collection
    return _format_internal(value)


def to_float(value: float) -> float:
    """Return *value* as a float, or raise a Pebble error if it's too big to be one.

    Raises:
        PebbleRuntimeError: ``TOO_BIG_FOR_A_FLOAT``, for a whole number
            bigger than about 1.8e308.

    """
    try:
        return float(value)
    except OverflowError:
        raise PebbleRuntimeError(TOO_BIG_FOR_A_FLOAT, line=0, column=0) from None


# -- Whole-number size limit --------------------------------------------------
#
# A whole number may have at most MAX_INT_BITS bits. ``*``, ``**`` and ``<<``
# work out how big their answer will be *before* making it, so a sum like
# ``2 ** 10 ** 9`` is refused at once instead of eating all the memory. The
# bounds below never refuse an answer that would actually fit.


def _too_large() -> PebbleRuntimeError:
    """Return the error for a whole number past the limit."""
    return PebbleRuntimeError(NUMBER_TOO_LARGE, line=0, column=0)


def check_int_size[T: Value](value: T) -> T:
    """Return *value*, or raise if it's a whole number of more than ``MAX_INT_BITS`` bits.

    Raises:
        PebbleRuntimeError: ``NUMBER_TOO_LARGE``.

    """
    if isinstance(value, int) and value.bit_length() > MAX_INT_BITS:
        raise _too_large()
    return value


def int_multiply(left: int, right: int) -> int:
    """Return ``left * right``, refusing an answer past the limit before working it out.

    The answer has the two bit lengths added up, or one fewer, so only a
    sum more than one past the limit is refused straight away.

    Raises:
        PebbleRuntimeError: ``NUMBER_TOO_LARGE``.

    """
    if left.bit_length() + right.bit_length() - 1 > MAX_INT_BITS:
        raise _too_large()
    return check_int_size(left * right)


def int_power(base: int, exponent: int) -> int:
    """Return ``base ** exponent`` for an exponent of 0 or more, within the limit.

    0, 1 and -1 stay small whatever the exponent, so they are answered
    straight away. Any other base has at least ``b - 1`` bits' worth of
    value, where ``b`` is its bit length, so the answer has more than
    ``(b - 1) * exponent`` bits: past the limit, it is refused before it
    is worked out. Otherwise the answer has at most ``b * exponent`` bits,
    under twice the limit, and is checked exactly once made.

    Raises:
        PebbleRuntimeError: ``NUMBER_TOO_LARGE``.

    """
    if exponent == 0:
        return 1
    if base in {0, 1}:
        return base
    if base == -1:
        return -1 if exponent % 2 else 1
    if (base.bit_length() - 1) * exponent >= MAX_INT_BITS:
        raise _too_large()
    return check_int_size(base**exponent)


def int_left_shift(value: int, shift: int) -> int:
    """Return ``value << shift`` for a shift of 0 or more, within the limit.

    Shifting adds exactly *shift* bits to any number but 0.

    Raises:
        PebbleRuntimeError: ``NUMBER_TOO_LARGE``.

    """
    if value and value.bit_length() + shift > MAX_INT_BITS:
        raise _too_large()
    return value << shift


# -- Builtin handlers ---------------------------------------------------------


def _builtin_int(args: list[Value]) -> Value:
    """Convert a string, float, or integer to an integer."""
    arg = args[0]
    if isinstance(arg, int) and not isinstance(arg, bool):
        return arg
    if isinstance(arg, float):
        if not math.isfinite(arg):  # inf and nan aren't any whole number
            msg = f"Cannot convert {arg} to int"
            raise PebbleRuntimeError(msg, line=0, column=0)
        return int(arg)
    if isinstance(arg, str):
        try:
            return int(arg)
        except ValueError:
            msg = f"Cannot convert '{arg}' to int"
            raise PebbleRuntimeError(msg, line=0, column=0) from None
    type_name = type(arg).__name__
    msg = f"Cannot convert {type_name} to int"
    raise PebbleRuntimeError(msg, line=0, column=0)


def _builtin_float(args: list[Value]) -> Value:
    """Convert a string, integer, or float to a float."""
    arg = args[0]
    if isinstance(arg, float):
        return arg
    if isinstance(arg, int) and not isinstance(arg, bool):
        return to_float(arg)
    if isinstance(arg, str):
        try:
            return float(arg)
        except ValueError:
            msg = f"Cannot convert '{arg}' to float"
            raise PebbleRuntimeError(msg, line=0, column=0) from None
    type_name = type(arg).__name__
    msg = f"Cannot convert {type_name} to float"
    raise PebbleRuntimeError(msg, line=0, column=0)


_TYPE_NAMES: dict[type, str] = {
    type(None): "null",
    bool: "bool",
    float: "float",
    int: "int",
    str: "str",
    dict: "dict",
    list: "list",
    Closure: "fn",
    GeneratorObject: "generator",
    CoroutineObject: "coroutine",
    SequenceIterator: "iterator",
}


def _builtin_type(args: list[Value]) -> Value:
    """Return the type name of a value as a string."""
    arg = args[0]
    type_name = _TYPE_NAMES.get(type(arg))
    if type_name is not None:
        return type_name
    if isinstance(arg, EnumVariant):
        return arg.enum_name
    if isinstance(arg, StructInstance):
        return arg.type_name
    return "unknown"  # pragma: no cover


def _builtin_len(args: list[Value]) -> Value:
    """Return the length of a list or string."""
    arg = args[0]
    if isinstance(arg, list | str | dict):
        return len(arg)
    type_name = type(arg).__name__
    msg = f"len() not supported for {type_name}"
    raise PebbleRuntimeError(msg, line=0, column=0)


def _builtin_push(args: list[Value]) -> Value:
    """Append a value to a list, mutating it. Return the list."""
    target = args[0]
    if not isinstance(target, list):
        type_name = type(target).__name__
        msg = f"push() requires a list, got {type_name}"
        raise PebbleRuntimeError(msg, line=0, column=0)
    target.append(args[1])
    return target


def _builtin_pop(args: list[Value]) -> Value:
    """Remove and return the last element of a list."""
    target = args[0]
    if not isinstance(target, list):
        type_name = type(target).__name__
        msg = f"pop() requires a list, got {type_name}"
        raise PebbleRuntimeError(msg, line=0, column=0)
    if not target:
        msg = "Cannot pop from an empty list"
        raise PebbleRuntimeError(msg, line=0, column=0)
    return target.pop()


def _builtin_keys(args: list[Value]) -> Value:
    """Return the keys of a dictionary as a list."""
    arg = args[0]
    if not isinstance(arg, dict):
        type_name = type(arg).__name__
        msg = f"keys() requires a dict, got {type_name}"
        raise PebbleRuntimeError(msg, line=0, column=0)
    return list(arg.keys())


def _builtin_values(args: list[Value]) -> Value:
    """Return the values of a dictionary as a list."""
    arg = args[0]
    if not isinstance(arg, dict):
        type_name = type(arg).__name__
        msg = f"values() requires a dict, got {type_name}"
        raise PebbleRuntimeError(msg, line=0, column=0)
    return list(arg.values())


# -- Registry ------------------------------------------------------------------

type BuiltinHandler = Callable[[list[Value]], Value]

BUILTINS: dict[str, tuple[int, BuiltinHandler]] = {
    "int": (1, _builtin_int),
    "float": (1, _builtin_float),
    "type": (1, _builtin_type),
    "len": (1, _builtin_len),
    "push": (2, _builtin_push),
    "pop": (1, _builtin_pop),
    "keys": (1, _builtin_keys),
    "values": (1, _builtin_values),
}
"""Map of runtime builtin names to ``(arity, handler)`` pairs."""

# Compile-time builtins have no runtime handler — the compiler handles them.
_PRINT_ARITY = 1
_RANGE_ARITIES: tuple[int, ...] = (1, 2, 3)

_MAP_ARITY = 2
_FILTER_ARITY = 2
_REDUCE_ARITY = 3

type Arity = int | tuple[int, ...]
"""Arity of a built-in function: a single count or a tuple of accepted counts."""

_STR_ARITY = 1

BUILTIN_ARITIES: dict[str, Arity] = {
    **{name: arity for name, (arity, _) in BUILTINS.items()},
    "str": _STR_ARITY,
    "print": _PRINT_ARITY,
    "range": _RANGE_ARITIES,
    "map": _MAP_ARITY,
    "filter": _FILTER_ARITY,
    "reduce": _REDUCE_ARITY,
    "next": 1,
    "async_run": 1,
    "spawn": 1,
    "sleep": 1,
}
"""Map of ALL builtin names (runtime + compile-time) to arity."""


METHOD_NONE = "$METHOD_NONE"
"""Sentinel value used to pad variable-arity method calls."""

SLICE_NONE = "$SLICE_NONE"
"""Sentinel value representing an omitted slice component."""


# -- Method arities (for analyzer validation) ---------------------------------

METHOD_ARITIES: dict[str, Arity] = {
    # String methods (user-visible arg count, excluding target)
    "upper": 0,
    "lower": 0,
    "strip": 0,
    "split": (0, 1),
    "replace": 2,
    "contains": 1,
    "starts_with": 1,
    "ends_with": 1,
    "find": 1,
    "count": 1,
    "join": 1,
    "repeat": 1,
    # List methods
    "push": 1,
    "pop": 0,
    "reverse": 0,
    "sort": 0,
}
"""Map of method names to their user-visible argument count (excluding target)."""


# -- Method handler type -------------------------------------------------------

type MethodHandler = Callable[[Value, list[Value]], Value]
"""Handle a method call: take (target, filtered_args), return result."""


def _require_str_arg(arg: Value, method_name: str) -> str:
    """Validate that *arg* is a string, raising if not."""
    if not isinstance(arg, str):
        type_name = type(arg).__name__
        msg = f"{method_name}() argument must be a string, got {type_name}"
        raise PebbleRuntimeError(msg, line=0, column=0)
    return arg


def _require_str_target(target: Value, method_name: str) -> str:
    """Narrow *target* to ``str`` or raise a runtime error."""
    if not isinstance(target, str):
        type_name = type(target).__name__
        msg = f"{method_name}() requires a string target, got {type_name}"
        raise PebbleRuntimeError(msg, line=0, column=0)
    return target


def _require_list_target(target: Value, method_name: str) -> list[Value]:
    """Narrow *target* to ``list`` or raise a runtime error."""
    if not isinstance(target, list):
        type_name = type(target).__name__
        msg = f"{method_name}() requires a list target, got {type_name}"
        raise PebbleRuntimeError(msg, line=0, column=0)
    return target


# -- String method handlers ----------------------------------------------------


def _method_upper(target: Value, _args: list[Value]) -> Value:
    """Convert a string to uppercase."""
    s = _require_str_target(target, "upper")
    return s.upper()


def _method_lower(target: Value, _args: list[Value]) -> Value:
    """Convert a string to lowercase."""
    s = _require_str_target(target, "lower")
    return s.lower()


def _method_strip(target: Value, _args: list[Value]) -> Value:
    """Remove leading and trailing whitespace."""
    s = _require_str_target(target, "strip")
    return s.strip()


def _method_split(target: Value, args: list[Value]) -> Value:
    """Split a string into a list of substrings."""
    s = _require_str_target(target, "split")
    if not args:
        result: list[Value] = list(s.split())
        return result
    sep = args[0]
    if not isinstance(sep, str):
        type_name = type(sep).__name__
        msg = f"split() separator must be a string, got {type_name}"
        raise PebbleRuntimeError(msg, line=0, column=0)
    if sep == "":
        msg = "split() separator cannot be empty"
        raise PebbleRuntimeError(msg, line=0, column=0)
    parts: list[Value] = list(s.split(sep))
    return parts


def _method_replace(target: Value, args: list[Value]) -> Value:
    """Replace all occurrences of a substring."""
    s = _require_str_target(target, "replace")
    old, new = args[0], args[1]
    if not isinstance(old, str) or not isinstance(new, str):
        msg = "replace() arguments must be strings"
        raise PebbleRuntimeError(msg, line=0, column=0)
    return s.replace(old, new)


def _method_str_contains(target: Value, args: list[Value]) -> Value:
    """Check if a string contains a substring."""
    s = _require_str_target(target, "contains")
    sub = _require_str_arg(args[0], "contains")
    return sub in s


def _method_starts_with(target: Value, args: list[Value]) -> Value:
    """Check if a string starts with a prefix."""
    s = _require_str_target(target, "starts_with")
    prefix = _require_str_arg(args[0], "starts_with")
    return s.startswith(prefix)


def _method_ends_with(target: Value, args: list[Value]) -> Value:
    """Check if a string ends with a suffix."""
    s = _require_str_target(target, "ends_with")
    suffix = _require_str_arg(args[0], "ends_with")
    return s.endswith(suffix)


def _method_find(target: Value, args: list[Value]) -> Value:
    """Find the index of a substring, or -1 if not found."""
    s = _require_str_target(target, "find")
    sub = _require_str_arg(args[0], "find")
    return s.find(sub)


def _method_count(target: Value, args: list[Value]) -> Value:
    """Count non-overlapping occurrences of a substring."""
    s = _require_str_target(target, "count")
    sub = _require_str_arg(args[0], "count")
    return s.count(sub)


def _method_join(target: Value, args: list[Value]) -> Value:
    """Join a list of strings with the target as separator."""
    s = _require_str_target(target, "join")
    items = args[0]
    if not isinstance(items, list):
        type_name = type(items).__name__
        msg = f"join() argument must be a list, got {type_name}"
        raise PebbleRuntimeError(msg, line=0, column=0)
    parts: list[str] = []
    for item in items:
        if not isinstance(item, str):
            type_name = type(item).__name__
            msg = f"join() list must contain strings, got {type_name}"
            raise PebbleRuntimeError(msg, line=0, column=0)
        parts.append(item)
    return s.join(parts)


def _method_repeat(target: Value, args: list[Value]) -> Value:
    """Repeat a string n times."""
    s = _require_str_target(target, "repeat")
    n = args[0]
    if not isinstance(n, int) or isinstance(n, bool):
        type_name = type(n).__name__
        msg = f"repeat() argument must be an integer, got {type_name}"
        raise PebbleRuntimeError(msg, line=0, column=0)
    if n < 0:
        msg = "repeat() count must not be negative"
        raise PebbleRuntimeError(msg, line=0, column=0)
    return s * n


_VOID: Value = None
"""Return value for list-mutating methods (push, reverse, sort)."""


# -- List method handlers ------------------------------------------------------


def _method_list_push(target: Value, args: list[Value]) -> Value:
    """Append a value to the list. Return null."""
    lst = _require_list_target(target, "push")
    lst.append(args[0])
    return _VOID


def _method_list_pop(target: Value, _args: list[Value]) -> Value:
    """Remove and return the last element."""
    lst = _require_list_target(target, "pop")
    if not lst:
        msg = "Cannot pop from an empty list"
        raise PebbleRuntimeError(msg, line=0, column=0)
    return lst.pop()


def _method_list_contains(target: Value, args: list[Value]) -> Value:
    """Check if a list contains a value."""
    lst = _require_list_target(target, "contains")
    return args[0] in lst


def _method_list_reverse(target: Value, _args: list[Value]) -> Value:
    """Reverse the list in place."""
    lst = _require_list_target(target, "reverse")
    lst.reverse()
    return _VOID


def _method_list_sort(target: Value, _args: list[Value]) -> Value:
    """Sort the list in place."""
    lst = _require_list_target(target, "sort")
    # Check for mixed types — only allow homogeneous int or string lists
    if lst:
        first_type = type(lst[0])
        for item in lst[1:]:
            if type(item) is not first_type:
                msg = "sort() requires all elements to be the same type"
                raise PebbleRuntimeError(msg, line=0, column=0)
    lst.sort()  # type: ignore[type-var]
    return _VOID


# -- Method registries ---------------------------------------------------------

STRING_METHODS: dict[str, tuple[int, MethodHandler]] = {
    "upper": (0, _method_upper),
    "lower": (0, _method_lower),
    "strip": (0, _method_strip),
    "split": (1, _method_split),
    "replace": (2, _method_replace),
    "contains": (1, _method_str_contains),
    "starts_with": (1, _method_starts_with),
    "ends_with": (1, _method_ends_with),
    "find": (1, _method_find),
    "count": (1, _method_count),
    "join": (1, _method_join),
    "repeat": (1, _method_repeat),
}
"""Map of string method names to ``(max_arity, handler)`` pairs."""

LIST_METHODS: dict[str, tuple[int, MethodHandler]] = {
    "push": (1, _method_list_push),
    "pop": (0, _method_list_pop),
    "contains": (1, _method_list_contains),
    "reverse": (0, _method_list_reverse),
    "sort": (0, _method_list_sort),
}
"""Map of list method names to ``(max_arity, handler)`` pairs."""
