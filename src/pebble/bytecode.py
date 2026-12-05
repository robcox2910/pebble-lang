"""Bytecode representation for the Pebble compiler.

The compiler translates an AST into a flat sequence of :class:`Instruction`
objects, each carrying an :class:`OpCode` and an optional operand.

:class:`CodeObject` holds the instruction sequence and constant pool for one
compilation unit (the main program or a single function).

:class:`CompiledProgram` is the final output — one *main* ``CodeObject`` plus a
dictionary of function ``CodeObject``s.
"""

import math
from dataclasses import dataclass, field
from enum import StrEnum

from pebble.ast_nodes import TypeAnnotation
from pebble.tokens import SourceLocation


class OpCode(StrEnum):
    """Bytecode operation codes for the Pebble VM.

    Each opcode maps to a single stack-machine instruction.
    """

    # -- Constants & variables ------------------------------------------------
    LOAD_CONST = "LOAD_CONST"
    STORE_NAME = "STORE_NAME"
    LOAD_NAME = "LOAD_NAME"
    # Inside a function: read or reassign a top-level (global) variable.
    LOAD_GLOBAL = "LOAD_GLOBAL"
    STORE_GLOBAL = "STORE_GLOBAL"

    # -- Arithmetic -----------------------------------------------------------
    ADD = "ADD"
    SUBTRACT = "SUBTRACT"
    MULTIPLY = "MULTIPLY"
    POWER = "POWER"
    DIVIDE = "DIVIDE"
    FLOOR_DIVIDE = "FLOOR_DIVIDE"
    MODULO = "MODULO"

    # -- Bitwise --------------------------------------------------------------
    BIT_AND = "BIT_AND"
    BIT_OR = "BIT_OR"
    BIT_XOR = "BIT_XOR"
    BIT_NOT = "BIT_NOT"
    LEFT_SHIFT = "LEFT_SHIFT"
    RIGHT_SHIFT = "RIGHT_SHIFT"

    # -- Unary ----------------------------------------------------------------
    NEGATE = "NEGATE"
    NOT = "NOT"

    # -- Comparison -----------------------------------------------------------
    EQUAL = "EQUAL"
    NOT_EQUAL = "NOT_EQUAL"
    LESS_THAN = "LESS_THAN"
    LESS_EQUAL = "LESS_EQUAL"
    GREATER_THAN = "GREATER_THAN"
    GREATER_EQUAL = "GREATER_EQUAL"

    # -- Logical --------------------------------------------------------------
    AND = "AND"
    OR = "OR"

    # -- Control flow ---------------------------------------------------------
    JUMP = "JUMP"
    JUMP_IF_FALSE = "JUMP_IF_FALSE"
    # Short-circuit jumps: peek at the top value; jump (leaving it) when the
    # condition matches, otherwise pop it and fall through.
    JUMP_IF_FALSE_OR_POP = "JUMP_IF_FALSE_OR_POP"
    JUMP_IF_TRUE_OR_POP = "JUMP_IF_TRUE_OR_POP"
    SETUP_TRY = "SETUP_TRY"
    POP_TRY = "POP_TRY"
    THROW = "THROW"

    # -- Stack ----------------------------------------------------------------
    POP = "POP"

    # -- Functions ------------------------------------------------------------
    CALL = "CALL"
    CALL_METHOD = "CALL_METHOD"
    CALL_INSTANCE_METHOD = "CALL_INSTANCE_METHOD"
    RETURN = "RETURN"

    # -- Closures -------------------------------------------------------------
    MAKE_CLOSURE = "MAKE_CLOSURE"
    LOAD_CELL = "LOAD_CELL"
    STORE_CELL = "STORE_CELL"

    # -- Generators / iteration -----------------------------------------------
    YIELD = "YIELD"
    AWAIT = "AWAIT"
    GET_ITER = "GET_ITER"
    FOR_ITER = "FOR_ITER"

    # -- Strings --------------------------------------------------------------
    BUILD_STRING = "BUILD_STRING"

    # -- Lists ----------------------------------------------------------------
    BUILD_LIST = "BUILD_LIST"
    LIST_APPEND = "LIST_APPEND"
    BUILD_DICT = "BUILD_DICT"
    INDEX_GET = "INDEX_GET"
    INDEX_SET = "INDEX_SET"
    SLICE_GET = "SLICE_GET"

    # -- Structs --------------------------------------------------------------
    GET_FIELD = "GET_FIELD"
    SET_FIELD = "SET_FIELD"

    # -- Enums ----------------------------------------------------------------
    LOAD_ENUM_VARIANT = "LOAD_ENUM_VARIANT"

    # -- Unpacking ------------------------------------------------------------
    UNPACK_SEQUENCE = "UNPACK_SEQUENCE"

    # -- I/O ------------------------------------------------------------------
    PRINT = "PRINT"

    # -- Type checking --------------------------------------------------------
    CHECK_TYPE = "CHECK_TYPE"

    # -- Modules --------------------------------------------------------------
    # Set up an imported file (run its top-level code) the first time.
    IMPORT_MODULE = "IMPORT_MODULE"
    # Push one of an imported file's top-level variables.
    LOAD_MODULE_VARIABLE = "LOAD_MODULE_VARIABLE"

    # -- Program --------------------------------------------------------------
    HALT = "HALT"


def module_variable_operand(module: str, name: str) -> str:
    """Return the operand of a ``LOAD_MODULE_VARIABLE`` for *name* in *module*.

    It reads like ``/path/to/lib.pbl:rate``. A variable's name never has a
    colon in it, so :func:`split_module_variable_operand` can always find
    where the path stops, even on Windows, where paths can contain one.
    """
    return f"{module}:{name}"


def split_module_variable_operand(operand: str) -> tuple[str, str]:
    """Return the ``(module, name)`` pair that :func:`module_variable_operand` joined."""
    module, _, name = operand.rpartition(":")
    return module, name


@dataclass(frozen=True)
class Instruction:
    """A single bytecode instruction.

    Attributes:
        opcode: The operation to perform.
        operand: Optional argument — a constant-pool index (int), variable or
            function name (str), or jump target (int).
        location: Source location this instruction was compiled from, used for
            runtime error reporting.

    """

    opcode: OpCode
    operand: int | str | None = None
    location: SourceLocation | None = None


@dataclass
class CodeObject:
    """Instruction sequence and constant pool for one compilation unit.

    Use :meth:`add_constant` to populate the constant pool — it deduplicates
    by both value *and* type so that ``0`` (int) and ``False`` (bool) remain
    distinct entries.

    Attributes:
        name: Human-readable label (``"<main>"`` or the function name).
        instructions: Mutable list built up during compilation.
        constants: Deduplicated pool of literal values.
        parameters: Ordered list of parameter names for function code objects.
        module: Which file this code came from: ``""`` for the program being
            run, or the path of an imported module. ``LOAD_GLOBAL`` and
            ``STORE_GLOBAL`` use it to find the right top-level variables.

    """

    name: str
    instructions: list[Instruction] = field(default_factory=lambda: [])
    constants: list[int | float | str | bool | None] = field(default_factory=lambda: [])
    parameters: list[str] = field(default_factory=lambda: [])
    cell_variables: list[str] = field(default_factory=lambda: [])
    free_variables: list[str] = field(default_factory=lambda: [])
    param_types: list[TypeAnnotation | None] = field(default_factory=lambda: [])
    return_type: TypeAnnotation | None = None
    is_generator: bool = False
    is_async: bool = False
    module: str = ""

    _constant_index: dict[tuple[type, int | float | str | bool | None, float], int] = field(
        default_factory=lambda: {},
        repr=False,
    )

    def add_constant(self, value: int | float | str | bool | None) -> int:
        """Add *value* to the constant pool and return its index.

        Duplicate entries (same value, type *and* sign) are reused.  The
        sign keeps ``0.0`` and ``-0.0`` apart: Python says they are equal,
        but they print differently.  A cache dictionary keeps lookups O(1)
        instead of scanning the pool.
        """
        sign = math.copysign(1.0, value) if isinstance(value, float) else 1.0
        key = (type(value), value, sign)
        if key in self._constant_index:
            return self._constant_index[key]
        idx = len(self.constants)
        self.constants.append(value)
        self._constant_index[key] = idx
        return idx


@dataclass(frozen=True)
class ModuleImport:
    """What one ``import`` of a ``.pbl`` file needs to do when it runs.

    The resolver works this out for each import statement and the
    compiler turns it into instructions.

    Attributes:
        module: The imported file's path (the ``module`` of its code).
        variables: The file's top-level variables to copy into the
            importer, in order.

    """

    module: str
    variables: tuple[str, ...] = ()


@dataclass(frozen=True)
class CompiledProgram:
    """Final compiler output: a main code object plus per-function code objects.

    Attributes:
        main: The top-level instruction sequence.
        functions: Map of function name to its ``CodeObject``.
        modules: The top-level code of every imported file, by the file's
            path, run by ``IMPORT_MODULE`` the first time the file is
            imported.

    """

    main: CodeObject
    functions: dict[str, CodeObject]
    structs: dict[str, list[str]] = field(default_factory=lambda: {})
    struct_field_types: dict[str, dict[str, str]] = field(default_factory=lambda: {})  # serialised
    class_methods: dict[str, list[str]] = field(default_factory=lambda: {})
    enums: dict[str, list[str]] = field(default_factory=lambda: {})
    class_parents: dict[str, str] = field(default_factory=lambda: {})
    modules: dict[str, CodeObject] = field(default_factory=lambda: {})
