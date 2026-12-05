"""Bytecode compiler for the Pebble language.

Walk a validated AST and emit stack-based bytecode instructions. The compiler
produces a :class:`CompiledProgram` containing a *main* :class:`CodeObject`
(the top-level program) and a dictionary of per-function ``CodeObject``s.

The semantic analyzer is assumed to have already validated the program, so the
compiler does not duplicate error checking.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field

from pebble.ast_nodes import (
    ArrayLiteral,
    Assignment,
    AsyncFunctionDef,
    AwaitExpression,
    BinaryOp,
    BooleanLiteral,
    BreakStatement,
    CapturePattern,
    ClassDef,
    ConstAssignment,
    ContinueStatement,
    DictLiteral,
    EnumDef,
    EnumPattern,
    Expression,
    FieldAccess,
    FieldAssignment,
    FloatLiteral,
    ForLoop,
    FromImportStatement,
    FunctionCall,
    FunctionDef,
    FunctionExpression,
    Identifier,
    IfStatement,
    ImportStatement,
    IndexAccess,
    IndexAssignment,
    IntegerLiteral,
    ListComprehension,
    LiteralPattern,
    MatchCase,
    MatchStatement,
    MethodCall,
    NullLiteral,
    OrPattern,
    Parameter,
    PrintStatement,
    Program,
    Reassignment,
    ReturnStatement,
    SliceAccess,
    Statement,
    StringInterpolation,
    StringLiteral,
    StructDef,
    SuperMethodCall,
    ThrowStatement,
    TryCatch,
    TypeAnnotation,
    UnaryOp,
    UnpackAssignment,
    UnpackConstAssignment,
    UnpackReassignment,
    WhileLoop,
    WildcardPattern,
    YieldStatement,
    else_if_chain,
)
from pebble.builtins import METHOD_ARITIES, METHOD_NONE, SLICE_NONE
from pebble.bytecode import (
    CodeObject,
    CompiledProgram,
    Instruction,
    ModuleImport,
    OpCode,
    module_variable_operand,
)
from pebble.tokens import SourceLocation

# -- Operator mapping ---------------------------------------------------------

_BINARY_OPS: dict[str, OpCode] = {
    "+": OpCode.ADD,
    "-": OpCode.SUBTRACT,
    "*": OpCode.MULTIPLY,
    "**": OpCode.POWER,
    "/": OpCode.DIVIDE,
    "//": OpCode.FLOOR_DIVIDE,
    "%": OpCode.MODULO,
    "==": OpCode.EQUAL,
    "!=": OpCode.NOT_EQUAL,
    "<": OpCode.LESS_THAN,
    "<=": OpCode.LESS_EQUAL,
    ">": OpCode.GREATER_THAN,
    ">=": OpCode.GREATER_EQUAL,
    "and": OpCode.AND,
    "or": OpCode.OR,
    "&": OpCode.BIT_AND,
    "|": OpCode.BIT_OR,
    "^": OpCode.BIT_XOR,
    "<<": OpCode.LEFT_SHIFT,
    ">>": OpCode.RIGHT_SHIFT,
}

_UNARY_OPS: dict[str, OpCode] = {
    "-": OpCode.NEGATE,
    "not": OpCode.NOT,
    "~": OpCode.BIT_NOT,
}

# Maximum number of args for a "simple" range (no step parameter).
_MAX_SIMPLE_RANGE_ARGS = 2
_TWO_ARG_RANGE = 2


@dataclass
class _LoopContext:
    """Track pending break/continue jump patches for the current loop."""

    break_patches: list[int] = field(default_factory=lambda: [])
    continue_patches: list[int] = field(default_factory=lambda: [])
    try_stack_len_at_entry: int = 0


@dataclass
class _TryContext:
    """Track finally handling for one enclosing ``try`` block.

    Think of a ``finally`` block as the "clean up after yourself" rule at a
    campsite — it must run whether you leave calmly, in a hurry (``return``),
    or because a bear showed up (an exception). This context lets ``return``,
    ``break``, and ``continue`` remember to run those clean-up steps on the way
    out.

    Attributes:
        finally_body: Statements to run on every exit path (or ``None``).
        handler_active: True while a ``SETUP_TRY`` handler is installed for
            this block and must be removed with ``POP_TRY`` on an early exit.

    """

    finally_body: list[Statement] | None = None
    handler_active: bool = False


@dataclass
class _CompilerSnapshot:
    """Snapshot of compiler state before entering a function body."""

    current: CodeObject
    loop_var_counter: int
    match_var_counter: int
    comp_var_counter: int
    iter_var_counter: int
    loop_contexts: list[_LoopContext]
    try_stack: list[_TryContext]


# Opcodes whose operand is an instruction index to jump to.
_JUMP_OPCODES: frozenset[OpCode] = frozenset(
    {
        OpCode.JUMP,
        OpCode.JUMP_IF_FALSE,
        OpCode.JUMP_IF_FALSE_OR_POP,
        OpCode.JUMP_IF_TRUE_OR_POP,
        OpCode.FOR_ITER,
        OpCode.SETUP_TRY,
    }
)


class Compiler:
    """Compile a validated AST into stack-based bytecode.

    Usage::

        program = SemanticAnalyzer().analyze(Parser(tokens).parse())
        compiled = Compiler().compile(program)

    """

    def __init__(
        self,
        *,
        cell_vars: dict[str, set[str]] | None = None,
        free_vars: dict[str, set[str]] | None = None,
        global_vars: dict[str, set[str]] | None = None,
        enums: dict[str, list[str]] | None = None,
        class_parents: dict[str, str] | None = None,
        structs: dict[str, list[str]] | None = None,
        class_methods: dict[str, list[str]] | None = None,
        functions: dict[str, CodeObject] | None = None,
        variable_arity_functions: dict[str, int] | None = None,
    ) -> None:
        """Create a compiler with an empty main CodeObject.

        *global_vars* maps each function to the top-level variables it
        uses (from the analyzer), so they compile to ``LOAD_GLOBAL`` and
        ``STORE_GLOBAL``.
        """
        self._main = CodeObject(name="<main>")
        self._functions: dict[str, CodeObject] = dict(functions) if functions else {}
        self._current = self._main
        self._loop_var_counter = 0
        self._match_var_counter = 0
        self._comp_var_counter = 0
        self._iter_var_counter = 0
        self._loop_contexts: list[_LoopContext] = []
        self._try_stack: list[_TryContext] = []
        self._structs: dict[str, list[str]] = dict(structs) if structs else {}
        self._struct_field_types: dict[str, dict[str, str]] = {}
        self._class_methods: dict[str, list[str]] = dict(class_methods) if class_methods else {}
        self._class_parents: dict[str, str] = dict(class_parents) if class_parents else {}
        self._enums: dict[str, list[str]] = dict(enums) if enums else {}
        self._cell_vars = cell_vars or {}
        self._free_vars = free_vars or {}
        self._global_vars = global_vars or {}
        self._function_defaults: dict[str, list[Expression | None]] = {}
        self._variable_arity_functions: dict[str, int] = (
            dict(variable_arity_functions) if variable_arity_functions else {}
        )
        self._imports: dict[SourceLocation, ModuleImport] = {}

    def _is_cell_var(self, name: str) -> bool:
        """Return True if *name* is a cell or free variable of the current function."""
        fn_name = self._current.name
        return name in self._cell_vars.get(fn_name, set()) or name in self._free_vars.get(
            fn_name, set()
        )

    def _is_global_var(self, name: str) -> bool:
        """Return True if *name* is a top-level variable used inside the current function."""
        if self._current is self._main:
            return False
        return name in self._global_vars.get(self._current.name, set())

    # -- Public API -----------------------------------------------------------

    def compile(
        self,
        program: Program,
        *,
        imports: Mapping[SourceLocation, ModuleImport] | None = None,
    ) -> CompiledProgram:
        """Compile *program* and return a :class:`CompiledProgram`.

        *imports* says what each of the program's ``.pbl`` import
        statements does, by the statement's location (the resolver's
        :attr:`~pebble.resolver.ModuleResolver.import_plans`). Without
        it, an import of a ``.pbl`` file compiles to nothing.
        """
        self._imports = dict(imports) if imports else {}
        for stmt in program.statements:
            self._compile_statement(stmt)
        self._emit(OpCode.HALT)
        return CompiledProgram(
            main=self._main,
            functions=self._functions,
            structs=self._structs,
            struct_field_types=self._struct_field_types,
            class_methods=self._class_methods,
            enums=self._enums,
            class_parents=self._class_parents,
        )

    # -- Emit helpers ---------------------------------------------------------

    def _emit(
        self,
        opcode: OpCode,
        operand: int | str | None = None,
        *,
        location: SourceLocation | None = None,
    ) -> int:
        """Append an instruction and return its index."""
        self._current.instructions.append(Instruction(opcode, operand, location=location))
        return len(self._current.instructions) - 1

    def _emit_constant(
        self,
        value: int | float | str | bool | None,
        *,
        location: SourceLocation | None = None,
    ) -> None:
        """Add *value* to the constant pool and emit LOAD_CONST."""
        idx = self._current.add_constant(value)
        self._emit(OpCode.LOAD_CONST, idx, location=location)

    def _emit_store(
        self,
        name: str,
        *,
        location: SourceLocation | None = None,
    ) -> None:
        """Emit STORE_CELL, STORE_GLOBAL or STORE_NAME depending on where *name* lives."""
        if self._is_cell_var(name):
            opcode = OpCode.STORE_CELL
        elif self._is_global_var(name):
            opcode = OpCode.STORE_GLOBAL
        else:
            opcode = OpCode.STORE_NAME
        self._emit(opcode, name, location=location)

    def _emit_load(
        self,
        name: str,
        *,
        location: SourceLocation | None = None,
    ) -> None:
        """Emit LOAD_CELL, LOAD_GLOBAL or LOAD_NAME depending on where *name* lives."""
        if self._is_cell_var(name):
            opcode = OpCode.LOAD_CELL
        elif self._is_global_var(name):
            opcode = OpCode.LOAD_GLOBAL
        else:
            opcode = OpCode.LOAD_NAME
        self._emit(opcode, name, location=location)

    def _current_index(self) -> int:
        """Return the index where the *next* instruction will be emitted."""
        return len(self._current.instructions)

    def _patch_jump_to(self, instruction_index: int, target: int) -> None:
        """Backpatch the jump at *instruction_index* to *target*."""
        old = self._current.instructions[instruction_index]
        self._current.instructions[instruction_index] = Instruction(
            old.opcode, target, location=old.location
        )

    def _patch_jump(self, instruction_index: int) -> None:
        """Backpatch the jump at *instruction_index* to the current position."""
        self._patch_jump_to(instruction_index, self._current_index())

    # -- Statement dispatch ---------------------------------------------------

    def _compile_statement(self, stmt: Statement) -> None:  # noqa: C901, PLR0912, PLR0915
        """Dispatch to the appropriate compilation method."""
        match stmt:
            # Variable declarations and reassignments
            case Assignment():
                self._compile_assignment(stmt)
            case UnpackAssignment():
                self._compile_unpack_assignment(stmt)
            case ConstAssignment():
                self._compile_const_assignment(stmt)
            case UnpackConstAssignment():
                self._compile_unpack_const_assignment(stmt)
            case Reassignment():
                self._compile_reassignment(stmt)
            case UnpackReassignment():
                self._compile_unpack_reassignment(stmt)
            case PrintStatement():
                self._compile_print(stmt)
            # Control flow
            case IfStatement():
                self._compile_if(stmt)
            case WhileLoop():
                self._compile_while(stmt)
            case ForLoop():
                self._compile_for(stmt)
            # Function-related
            case FunctionDef():
                self._compile_function_def(stmt)
            case AsyncFunctionDef():
                self._compile_async_function_def(stmt)
            case ReturnStatement():
                self._compile_return(stmt)
            case YieldStatement():
                self._compile_yield(stmt)
            # Loop control
            case BreakStatement():
                self._compile_break(stmt)
            case ContinueStatement():
                self._compile_continue(stmt)
            # Compound assignments
            case IndexAssignment():
                self._compile_index_assignment(stmt)
            case FieldAssignment():
                self._compile_field_assignment(stmt)
            # Advanced statements
            case TryCatch():
                self._compile_try(stmt)
            case ThrowStatement():
                self._compile_throw(stmt)
            case MatchStatement():
                self._compile_match(stmt)
            # Type definitions
            case StructDef():
                self._compile_struct_def(stmt)
            case ClassDef():
                self._compile_class_def(stmt)
            case EnumDef():
                self._compile_enum_def(stmt)
            case ImportStatement() | FromImportStatement():
                self._compile_import(stmt)
            case _:
                # Expression statement (e.g. bare function call)
                self._compile_expression(stmt)  # type: ignore[arg-type]
                self._emit(OpCode.POP)

    # -- Statement compilers --------------------------------------------------

    def _compile_import(self, stmt: ImportStatement | FromImportStatement) -> None:
        """Compile an import of a ``.pbl`` file: set the file up, then copy its variables.

        Everything else about an import (its functions, structs and the
        built-in modules) was settled by the resolver, so a built-in
        module like ``math`` compiles to nothing.
        """
        plan = self._imports.get(stmt.location)
        if plan is None:
            return
        self._emit(OpCode.IMPORT_MODULE, plan.module, location=stmt.location)
        for name in plan.variables:
            operand = module_variable_operand(plan.module, name)
            self._emit(OpCode.LOAD_MODULE_VARIABLE, operand, location=stmt.location)
            self._emit_store(name, location=stmt.location)

    def _compile_assignment(self, node: Assignment) -> None:
        """Compile ``let name[: Type] = value``."""
        self._compile_expression(node.value)
        if node.type_annotation is not None:
            self._emit(OpCode.CHECK_TYPE, str(node.type_annotation), location=node.location)
        self._emit_store(node.name, location=node.location)

    def _compile_const_assignment(self, node: ConstAssignment) -> None:
        """Compile ``const name[: Type] = value`` — identical to ``let`` at bytecode level."""
        self._compile_assignment(node)  # type: ignore[arg-type]

    def _compile_reassignment(self, node: Reassignment) -> None:
        """Compile ``name = value``."""
        self._compile_expression(node.value)
        self._emit_store(node.name, location=node.location)

    def _compile_unpack_assignment(self, node: UnpackAssignment) -> None:
        """Compile ``let x, y = value`` — emit value, UNPACK_SEQUENCE, then STORE each name."""
        self._compile_expression(node.value)
        self._emit(OpCode.UNPACK_SEQUENCE, len(node.names), location=node.location)
        for name in node.names:
            self._emit_store(name, location=node.location)

    def _compile_unpack_const_assignment(self, node: UnpackConstAssignment) -> None:
        """Compile ``const x, y = value`` — identical to unpack let at bytecode level."""
        self._compile_unpack_assignment(node)  # type: ignore[arg-type]

    def _compile_unpack_reassignment(self, node: UnpackReassignment) -> None:
        """Compile ``x, y = value`` — identical to unpack let at bytecode level."""
        self._compile_unpack_assignment(node)  # type: ignore[arg-type]

    def _compile_print(self, node: PrintStatement) -> None:
        """Compile ``print(expr)``."""
        self._compile_expression(node.expression)
        self._emit(OpCode.PRINT, location=node.location)

    def _compile_if(self, node: IfStatement) -> None:
        """Compile ``if condition { body } [else if ...] [else { else_body }]``.

        Each branch tests its condition and jumps to the next branch if it's
        false; a branch that ran jumps past all the rest. The ``else if``
        chain is walked in a loop (see ``else_if_chain``), not by calling
        this method once per branch, so a long chain is fine.
        """
        branches, final_else = else_if_chain(node)
        jumps_to_end: list[int] = []
        for branch in branches:
            self._compile_expression(branch.condition)
            jump_if_false = self._emit(OpCode.JUMP_IF_FALSE, 0, location=branch.location)
            for stmt in branch.body:
                self._compile_statement(stmt)
            if branch is not branches[-1] or final_else is not None:
                jumps_to_end.append(self._emit(OpCode.JUMP, 0))
            self._patch_jump(jump_if_false)

        for stmt in final_else or []:
            self._compile_statement(stmt)
        for jump in jumps_to_end:
            self._patch_jump(jump)

    def _compile_while(self, node: WhileLoop) -> None:
        """Compile ``while condition { body }``."""
        loop_start = self._current_index()
        self._compile_expression(node.condition)
        exit_jump = self._emit(OpCode.JUMP_IF_FALSE, 0, location=node.location)

        self._loop_contexts.append(_LoopContext(try_stack_len_at_entry=len(self._try_stack)))
        for stmt in node.body:
            self._compile_statement(stmt)
        ctx = self._loop_contexts.pop()

        # continue → back to condition check
        for patch in ctx.continue_patches:
            self._patch_jump_to(patch, loop_start)

        self._emit(OpCode.JUMP, loop_start, location=node.location)

        # break + normal exit → here (after loop)
        self._patch_jump(exit_jump)
        for patch in ctx.break_patches:
            self._patch_jump(patch)

    def _compile_for(self, node: ForLoop) -> None:
        """Compile ``for var in iterable { body }`` — range or general iteration."""
        match node.iterable:
            case FunctionCall(name="range"):
                self._compile_for_range(node)
            case _:
                self._compile_for_iter(node)

    def _compile_for_range(self, node: ForLoop) -> None:
        """Compile ``for var in range(...) { body }`` as a counted while loop."""
        counter = self._loop_var_counter
        limit_name = f"$for_limit_{counter}"
        self._loop_var_counter += 1
        loc = node.location

        if not isinstance(node.iterable, FunctionCall):
            msg = "for-range requires a function call as iterable"
            raise TypeError(msg)
        args = node.iterable.arguments
        nargs = len(args)

        # -- Init: set limit, step (if 3-arg), and loop variable --------------
        self._compile_for_init(args, nargs, limit_name, node.variable, counter, loc)

        # -- Condition --------------------------------------------------------
        loop_start = self._current_index()
        exit_jump = self._compile_for_condition(nargs, node.variable, limit_name, counter, loc)

        # -- Body -------------------------------------------------------------
        self._loop_contexts.append(_LoopContext(try_stack_len_at_entry=len(self._try_stack)))
        for stmt in node.body:
            self._compile_statement(stmt)
        ctx = self._loop_contexts.pop()

        # continue → increment section (current position)
        for patch in ctx.continue_patches:
            self._patch_jump(patch)

        # -- Increment --------------------------------------------------------
        self._emit_load(node.variable, location=loc)
        if nargs <= _MAX_SIMPLE_RANGE_ARGS:
            self._emit_constant(1, location=loc)
        else:
            self._emit_load(f"$for_step_{counter}", location=loc)
        self._emit(OpCode.ADD, location=loc)
        self._emit_store(node.variable, location=loc)

        self._emit(OpCode.JUMP, loop_start, location=loc)

        # break + normal exit → here (after loop)
        self._patch_jump(exit_jump)
        for patch in ctx.break_patches:
            self._patch_jump(patch)

    def _compile_for_iter(self, node: ForLoop) -> None:
        """Compile ``for var in iterable { body }`` using GET_ITER/FOR_ITER."""
        loc = node.location
        iter_name = f"$iter_{self._iter_var_counter}"
        self._iter_var_counter += 1

        # Evaluate iterable, convert to iterator, store
        self._compile_expression(node.iterable)
        self._emit(OpCode.GET_ITER, location=loc)
        self._emit_store(iter_name, location=loc)

        # Loop start: load iterator, FOR_ITER
        loop_start = self._current_index()
        self._emit_load(iter_name, location=loc)
        exit_jump = self._emit(OpCode.FOR_ITER, 0, location=loc)
        self._emit_store(node.variable, location=loc)

        # Body
        self._loop_contexts.append(_LoopContext(try_stack_len_at_entry=len(self._try_stack)))
        for stmt in node.body:
            self._compile_statement(stmt)
        ctx = self._loop_contexts.pop()

        # continue → loop start
        for patch in ctx.continue_patches:
            self._patch_jump_to(patch, loop_start)

        self._emit(OpCode.JUMP, loop_start, location=loc)

        # Exit target
        self._patch_jump(exit_jump)
        for patch in ctx.break_patches:
            self._patch_jump(patch)

    def _compile_for_init(
        self,
        args: list[Expression],
        nargs: int,
        limit_name: str,
        variable: str,
        counter: int,
        loc: SourceLocation,
    ) -> None:
        """Emit initialisation code for a for-loop's hidden variables."""
        if nargs == 1:
            # range(stop): limit = stop, start = 0
            self._compile_expression(args[0])
            self._emit_store(limit_name, location=loc)
            self._emit_constant(0, location=loc)
            self._emit_store(variable, location=loc)
        elif nargs == _TWO_ARG_RANGE:
            # range(start, stop): limit = stop, start = start
            self._compile_expression(args[1])
            self._emit_store(limit_name, location=loc)
            self._compile_expression(args[0])
            self._emit_store(variable, location=loc)
        else:
            # Three-arg form: store step, limit, then start
            step_name = f"$for_step_{counter}"
            self._compile_expression(args[2])
            self._emit_store(step_name, location=loc)
            self._compile_expression(args[1])
            self._emit_store(limit_name, location=loc)
            self._compile_expression(args[0])
            self._emit_store(variable, location=loc)

    def _compile_for_condition(
        self,
        nargs: int,
        variable: str,
        limit_name: str,
        counter: int,
        loc: SourceLocation,
    ) -> int:
        """Emit the loop condition and return the exit-jump instruction index."""
        if nargs <= _MAX_SIMPLE_RANGE_ARGS:
            # Simple condition: i < limit
            self._emit_load(variable, location=loc)
            self._emit_load(limit_name, location=loc)
            self._emit(OpCode.LESS_THAN, location=loc)
            return self._emit(OpCode.JUMP_IF_FALSE, 0, location=loc)

        # Runtime check: step must not be zero
        step_name = f"$for_step_{counter}"
        self._emit_load(step_name, location=loc)
        self._emit_constant(0, location=loc)
        self._emit(OpCode.EQUAL, location=loc)
        no_error_jump = self._emit(OpCode.JUMP_IF_FALSE, 0, location=loc)
        # Emit a constant error message string and THROW
        self._emit_constant("range() step cannot be zero", location=loc)
        self._emit(OpCode.THROW, location=loc)
        self._patch_jump(no_error_jump)

        # Dynamic condition: if step > 0 then i < limit else i > limit
        self._emit_load(step_name, location=loc)
        self._emit_constant(0, location=loc)
        self._emit(OpCode.GREATER_THAN, location=loc)
        neg_jump = self._emit(OpCode.JUMP_IF_FALSE, 0, location=loc)
        # Positive branch: i < limit
        self._emit_load(variable, location=loc)
        self._emit_load(limit_name, location=loc)
        self._emit(OpCode.LESS_THAN, location=loc)
        done_jump = self._emit(OpCode.JUMP, 0, location=loc)
        # Negative branch: i > limit
        self._patch_jump(neg_jump)
        self._emit_load(variable, location=loc)
        self._emit_load(limit_name, location=loc)
        self._emit(OpCode.GREATER_THAN, location=loc)
        self._patch_jump(done_jump)
        return self._emit(OpCode.JUMP_IF_FALSE, 0, location=loc)

    def _save_state(self) -> _CompilerSnapshot:
        """Snapshot all mutable compiler state before entering a function body."""
        return _CompilerSnapshot(
            current=self._current,
            loop_var_counter=self._loop_var_counter,
            match_var_counter=self._match_var_counter,
            comp_var_counter=self._comp_var_counter,
            iter_var_counter=self._iter_var_counter,
            loop_contexts=self._loop_contexts,
            try_stack=self._try_stack,
        )

    def _restore_state(self, snapshot: _CompilerSnapshot) -> None:
        """Restore compiler state from a previous snapshot."""
        self._current = snapshot.current
        self._loop_var_counter = snapshot.loop_var_counter
        self._match_var_counter = snapshot.match_var_counter
        self._comp_var_counter = snapshot.comp_var_counter
        self._iter_var_counter = snapshot.iter_var_counter
        self._loop_contexts = snapshot.loop_contexts
        self._try_stack = snapshot.try_stack

    def _compile_function_body(
        self,
        name: str,
        node_params: list[Parameter],
        body: list[Statement],
        return_type: TypeAnnotation | None,
    ) -> CodeObject:
        """Compile a function body into a separate CodeObject.

        Save and restore all compiler state so the caller's context is
        unaffected.  Return the new :class:`CodeObject`.
        """
        fn_code = CodeObject(name=name)
        fn_code.parameters = [p.name for p in node_params]
        fn_code.param_types = [p.type_annotation for p in node_params]
        fn_code.return_type = return_type
        fn_code.is_generator = self._contains_yield(body)
        fn_code.cell_variables = sorted(self._cell_vars.get(name, set()))
        fn_code.free_variables = sorted(self._free_vars.get(name, set()))
        self._function_defaults[name] = [p.default for p in node_params]

        snapshot = self._save_state()
        self._current = fn_code
        self._loop_var_counter = 0
        self._match_var_counter = 0
        self._comp_var_counter = 0
        self._iter_var_counter = 0
        self._loop_contexts = []
        self._try_stack = []

        for stmt in body:
            self._compile_statement(stmt)

        if self._can_fall_off_end(fn_code):
            self._emit_constant(None)
            if return_type is not None:
                self._emit(OpCode.CHECK_TYPE, str(return_type))
            self._emit(OpCode.RETURN)

        self._functions[name] = fn_code
        self._restore_state(snapshot)
        return fn_code

    @staticmethod
    def _can_fall_off_end(code: CodeObject) -> bool:
        """Return True if *code* needs an implicit ``return null`` tail.

        That is the case when the last instruction is not ``RETURN``, or when a
        jump targets the index one past the last instruction (for example the
        false branch of a trailing ``if`` whose body ends in ``return``).
        """
        instructions = code.instructions
        if not instructions or instructions[-1].opcode is not OpCode.RETURN:
            return True
        end = len(instructions)
        return any(instr.opcode in _JUMP_OPCODES and instr.operand == end for instr in instructions)

    def _compile_function_def(self, node: FunctionDef) -> None:
        """Compile a function definition into a separate CodeObject."""
        fn_code = self._compile_function_body(
            node.name,
            node.parameters,
            node.body,
            node.return_type,
        )
        # If the function captures variables, it's a closure — emit MAKE_CLOSURE
        if fn_code.free_variables:
            self._emit(OpCode.MAKE_CLOSURE, node.name, location=node.location)
            self._emit(OpCode.STORE_NAME, node.name, location=node.location)

    def _compile_async_function_def(self, node: AsyncFunctionDef) -> None:
        """Compile an async function definition — set is_async flag on CodeObject."""
        fn_code = self._compile_function_body(
            node.name,
            node.parameters,
            node.body,
            node.return_type,
        )
        fn_code.is_async = True
        # If the function captures variables, it's a closure — emit MAKE_CLOSURE
        if fn_code.free_variables:
            self._emit(OpCode.MAKE_CLOSURE, node.name, location=node.location)
            self._emit(OpCode.STORE_NAME, node.name, location=node.location)

    def _compile_await(self, node: AwaitExpression) -> None:
        """Compile ``await expr`` — compile inner expression, emit AWAIT."""
        self._compile_expression(node.value)
        self._emit(OpCode.AWAIT, location=node.location)

    def _emit_finally_unwind(
        self,
        location: SourceLocation | None,
        *,
        down_to: int = 0,
    ) -> None:
        """Run pending ``finally`` blocks and drop try handlers before an exit.

        Walk the enclosing ``try`` contexts from innermost outward (down to the
        ``down_to`` index) and, for each, remove its active handler and inline
        its ``finally`` body.  This is what makes ``finally`` run when a
        ``return``, ``break``, or ``continue`` jumps out of a ``try``.
        """
        for ctx in reversed(self._try_stack[down_to:]):
            if ctx.handler_active:
                self._emit(OpCode.POP_TRY, location=location)
            if ctx.finally_body is not None:
                for stmt in ctx.finally_body:
                    self._compile_statement(stmt)

    def _compile_return(self, node: ReturnStatement) -> None:
        """Compile ``return`` — run enclosing finally blocks first, then RETURN."""
        if node.value is not None:
            self._compile_expression(node.value)
        else:
            self._emit_constant(None, location=node.location)
        if self._current.return_type is not None:
            self._emit(OpCode.CHECK_TYPE, str(self._current.return_type), location=node.location)
        self._emit_finally_unwind(node.location)
        self._emit(OpCode.RETURN, location=node.location)

    def _compile_yield(self, node: YieldStatement) -> None:
        """Compile ``yield [expr]`` — push value and emit YIELD."""
        if node.value is not None:
            self._compile_expression(node.value)
        else:
            self._emit_constant(None, location=node.location)
        self._emit(OpCode.YIELD, location=node.location)

    @staticmethod
    def _contains_yield(stmts: list[Statement]) -> bool:
        """Return True if *stmts* contain a YieldStatement (non-recursing into fn/class)."""
        return any(Compiler._stmt_has_yield(stmt) for stmt in stmts)

    @staticmethod
    def _stmt_has_yield(stmt: Statement) -> bool:
        """Return True if a single statement contains a YieldStatement."""
        if isinstance(stmt, YieldStatement):
            return True
        nested = Compiler._nested_bodies(stmt)
        return any(Compiler._contains_yield(body) for body in nested)

    @staticmethod
    def _nested_bodies(stmt: Statement) -> list[list[Statement]]:
        """Return the list of nested statement bodies for yield checking.

        Skip function and class definitions because yield in a nested
        function belongs to that inner function, not the outer one.
        """
        if isinstance(stmt, IfStatement):
            branches, final_else = else_if_chain(stmt)
            bodies: list[list[Statement]] = [branch.body for branch in branches]
            if final_else is not None:
                bodies.append(final_else)
            return bodies
        if isinstance(stmt, WhileLoop | ForLoop):
            return [stmt.body]
        if isinstance(stmt, TryCatch):
            bodies = [stmt.body, stmt.catch_body]
            if stmt.finally_body is not None:
                bodies.append(stmt.finally_body)
            return bodies
        if isinstance(stmt, MatchStatement):
            return [case.body for case in stmt.cases]
        return []

    def _compile_break(self, node: BreakStatement) -> None:
        """Compile ``break`` — run finally blocks inside the loop, then JUMP."""
        ctx = self._loop_contexts[-1]
        self._emit_finally_unwind(node.location, down_to=ctx.try_stack_len_at_entry)
        patch = self._emit(OpCode.JUMP, 0, location=node.location)
        ctx.break_patches.append(patch)

    def _compile_continue(self, node: ContinueStatement) -> None:
        """Compile ``continue`` — run finally blocks inside the loop, then JUMP."""
        ctx = self._loop_contexts[-1]
        self._emit_finally_unwind(node.location, down_to=ctx.try_stack_len_at_entry)
        patch = self._emit(OpCode.JUMP, 0, location=node.location)
        ctx.continue_patches.append(patch)

    def _compile_try(self, node: TryCatch) -> None:
        """Compile ``try { body } catch [e] { handler } [finally { cleanup }]``.

        The ``finally`` block is the "no matter what" clean-up crew: it runs when
        the try body finishes normally, when the catch handles an error, *and*
        when the catch itself throws.  To guarantee that, the finally body is
        emitted on each of those exit paths (early ``return`` / ``break`` /
        ``continue`` are handled separately by :meth:`_emit_finally_unwind`).
        """
        loc = node.location
        fin = node.finally_body
        end_jumps: list[int] = []

        # -- try body: handler jumps to the catch section on an exception -----
        setup_try = self._emit(OpCode.SETUP_TRY, 0, location=loc)
        self._try_stack.append(_TryContext(finally_body=fin, handler_active=True))
        for stmt in node.body:
            self._compile_statement(stmt)
        self._try_stack.pop()

        # Normal completion of the try body: drop handler, run finally, done.
        self._emit(OpCode.POP_TRY, location=loc)
        self._emit_finally_body(fin)
        end_jumps.append(self._emit(OpCode.JUMP, 0, location=loc))

        # -- catch section (handler target); exception value is on the stack --
        self._patch_jump(setup_try)
        if node.catch_variable is not None:
            self._emit_store(node.catch_variable, location=loc)
        else:
            self._emit(OpCode.POP, location=loc)

        # With a finally, guard the catch body so a re-throw still runs finally.
        catch_setup = self._emit(OpCode.SETUP_TRY, 0, location=loc) if fin is not None else None
        self._try_stack.append(_TryContext(finally_body=fin, handler_active=fin is not None))
        for stmt in node.catch_body:
            self._compile_statement(stmt)
        self._try_stack.pop()

        if fin is not None:
            # Normal completion of the catch body: drop guard, run finally, done.
            self._emit(OpCode.POP_TRY, location=loc)
            self._emit_finally_body(fin)
            end_jumps.append(self._emit(OpCode.JUMP, 0, location=loc))

            # Exception during the catch body: run finally, then re-raise it.
            if catch_setup is not None:
                self._patch_jump(catch_setup)
            self._emit_finally_body(fin)
            self._emit(OpCode.THROW, location=loc)

        # -- end: every normal exit path converges here -----------------------
        for jump_idx in end_jumps:
            self._patch_jump(jump_idx)

    def _emit_finally_body(self, finally_body: list[Statement] | None) -> None:
        """Compile the ``finally`` statements inline (no-op when there is none)."""
        if finally_body is not None:
            for stmt in finally_body:
                self._compile_statement(stmt)

    def _compile_throw(self, node: ThrowStatement) -> None:
        """Compile ``throw expr`` — evaluate expression and emit THROW."""
        self._compile_expression(node.value)
        self._emit(OpCode.THROW, location=node.location)

    def _compile_match(self, node: MatchStatement) -> None:
        """Compile ``match value { case pattern { body } ... }``."""
        loc = node.location
        match_var = f"$match_{self._match_var_counter}"
        self._match_var_counter += 1

        # Evaluate value and store in hidden variable
        self._compile_expression(node.value)
        self._emit(OpCode.STORE_NAME, match_var, location=loc)

        end_jumps: list[int] = []

        for match_case in node.cases:
            jump = self._compile_match_case(match_case, match_var, loc)
            if jump is not None:
                end_jumps.append(jump)

        # Backpatch all end jumps
        for jump_idx in end_jumps:
            self._patch_jump(jump_idx)

    def _compile_match_case(
        self,
        match_case: MatchCase,
        match_var: str,
        loc: SourceLocation,
    ) -> int | None:
        """Compile a single match case and return the end-jump index, if any."""
        pattern = match_case.pattern
        body = match_case.body
        match pattern:
            case LiteralPattern() | OrPattern() | EnumPattern():
                self._compile_match_test(pattern, match_var, loc)
                skip = self._emit(OpCode.JUMP_IF_FALSE, 0, location=loc)
                for stmt in body:
                    self._compile_statement(stmt)
                end_jump = self._emit(OpCode.JUMP, 0, location=loc)
                self._patch_jump(skip)
                return end_jump
            case CapturePattern():
                self._emit(OpCode.LOAD_NAME, match_var, location=loc)
                self._emit_store(pattern.name, location=loc)
                for stmt in body:
                    self._compile_statement(stmt)
            case WildcardPattern():
                for stmt in body:
                    self._compile_statement(stmt)
        return None

    def _compile_match_test(
        self,
        pattern: LiteralPattern | OrPattern | EnumPattern,
        match_var: str,
        loc: SourceLocation,
    ) -> None:
        """Emit the comparison test for a match pattern, leaving a bool on the stack."""
        match pattern:
            case LiteralPattern():
                self._emit(OpCode.LOAD_NAME, match_var, location=loc)
                self._emit_constant(pattern.value, location=loc)
                self._emit(OpCode.EQUAL, location=loc)
            case OrPattern():
                self._emit(OpCode.LOAD_NAME, match_var, location=loc)
                self._emit_constant(pattern.patterns[0].value, location=loc)
                self._emit(OpCode.EQUAL, location=loc)
                for alt in pattern.patterns[1:]:
                    self._emit(OpCode.LOAD_NAME, match_var, location=loc)
                    self._emit_constant(alt.value, location=loc)
                    self._emit(OpCode.EQUAL, location=loc)
                    self._emit(OpCode.OR, location=loc)
            case EnumPattern():
                variant_key = f"{pattern.enum_name}:{pattern.variant_name}"
                idx = self._current.add_constant(variant_key)
                self._emit(OpCode.LOAD_NAME, match_var, location=loc)
                self._emit(OpCode.LOAD_ENUM_VARIANT, idx, location=loc)
                self._emit(OpCode.EQUAL, location=loc)

    # -- Expression dispatch --------------------------------------------------

    def _compile_expression(self, expr: Expression) -> None:  # noqa: C901, PLR0912
        """Dispatch to the appropriate expression compiler."""
        match expr:
            # Literals
            case IntegerLiteral() | FloatLiteral() | StringLiteral() | BooleanLiteral():
                self._emit_constant(expr.value, location=expr.location)
            case NullLiteral():
                self._emit_constant(None, location=expr.location)
            case Identifier():
                self._emit_load(expr.name, location=expr.location)
            # Operators
            case BinaryOp():
                self._compile_binary(expr)
            case UnaryOp():
                self._compile_unary(expr)
            # Calls and interpolation
            case FunctionCall():
                self._compile_call(expr)
            case StringInterpolation():
                self._compile_string_interpolation(expr)
            # Collections
            case ArrayLiteral():
                self._compile_array_literal(expr)
            case ListComprehension():
                self._compile_list_comprehension(expr)
            case DictLiteral():
                self._compile_dict_literal(expr)
            # Index and slice
            case IndexAccess():
                self._compile_index_access(expr)
            case SliceAccess():
                self._compile_slice_access(expr)
            # Member access
            case MethodCall():
                self._compile_method_call(expr)
            case FieldAccess():
                self._compile_field_access(expr)
            case SuperMethodCall():
                self._compile_super_method_call(expr)
            case FunctionExpression():
                self._compile_function_expression(expr)
            case AwaitExpression():
                self._compile_await(expr)

    # -- Expression compilers -------------------------------------------------

    def _compile_binary(self, node: BinaryOp) -> None:
        """Compile a binary operation: left, right, then operator.

        ``and`` / ``or`` are special: they *short-circuit*.  Like a careful
        shopper who stops reading a receipt the moment they spot a deal-breaker,
        the right-hand side is only evaluated when the left-hand side does not
        already decide the answer.  They lower to a peek-and-jump instruction
        rather than the eager :data:`OpCode.AND` / :data:`OpCode.OR` opcodes.
        """
        if node.operator == "and":
            self._compile_expression(node.left)
            skip = self._emit(OpCode.JUMP_IF_FALSE_OR_POP, 0, location=node.location)
            self._compile_expression(node.right)
            self._patch_jump(skip)
            return
        if node.operator == "or":
            self._compile_expression(node.left)
            skip = self._emit(OpCode.JUMP_IF_TRUE_OR_POP, 0, location=node.location)
            self._compile_expression(node.right)
            self._patch_jump(skip)
            return
        self._compile_expression(node.left)
        self._compile_expression(node.right)
        self._emit(_BINARY_OPS[node.operator], location=node.location)

    def _compile_unary(self, node: UnaryOp) -> None:
        """Compile a unary operation: operand, then operator."""
        self._compile_expression(node.operand)
        self._emit(_UNARY_OPS[node.operator], location=node.location)

    def _compile_call(self, node: FunctionCall) -> None:
        """Compile a function call: push arguments, fill defaults, then CALL."""
        for arg in node.arguments:
            self._compile_expression(arg)
        defaults = self._function_defaults.get(node.name)
        if defaults:
            nargs = len(node.arguments)
            for i in range(nargs, len(defaults)):
                default_expr = defaults[i]
                if default_expr is None:
                    msg = "Expected default expression but got None"
                    raise TypeError(msg)
                self._compile_expression(default_expr)
        elif node.name in self._variable_arity_functions:
            # Variable-arity imported functions (e.g. stdlib input()) —
            # pad to max arity with METHOD_NONE so the VM can pop a
            # consistent number of values from the stack.
            max_arity = self._variable_arity_functions[node.name]
            for _ in range(max_arity - len(node.arguments)):
                self._emit_constant(METHOD_NONE, location=node.location)
        self._emit(OpCode.CALL, node.name, location=node.location)

    def _compile_method_call(self, node: MethodCall) -> None:
        """Compile a method call: builtin → CALL_METHOD, class → CALL_INSTANCE_METHOD."""
        if node.method in METHOD_ARITIES:
            # Builtin method path: target, args, pad, CALL_METHOD
            self._compile_expression(node.target)
            for arg in node.arguments:
                self._compile_expression(arg)
            expected = METHOD_ARITIES[node.method]
            max_arity = max(expected) if isinstance(expected, tuple) else expected
            for _ in range(max_arity - len(node.arguments)):
                self._emit_constant(METHOD_NONE, location=node.location)
            self._emit(OpCode.CALL_METHOD, node.method, location=node.location)
        else:
            # Class instance method: target, args, CALL_INSTANCE_METHOD
            self._compile_expression(node.target)
            for arg in node.arguments:
                self._compile_expression(arg)
            operand = f"{node.method}:{len(node.arguments)}"
            self._emit(OpCode.CALL_INSTANCE_METHOD, operand, location=node.location)

    def _compile_string_interpolation(self, node: StringInterpolation) -> None:
        """Compile a string interpolation: push each part, then BUILD_STRING."""
        for part in node.parts:
            self._compile_expression(part)
        self._emit(OpCode.BUILD_STRING, len(node.parts), location=node.location)

    def _compile_array_literal(self, node: ArrayLiteral) -> None:
        """Compile an array literal: push elements, then BUILD_LIST."""
        for element in node.elements:
            self._compile_expression(element)
        self._emit(OpCode.BUILD_LIST, len(node.elements), location=node.location)

    def _compile_list_comprehension(self, node: ListComprehension) -> None:
        """Compile ``[mapping for var in iterable]`` — range or general iteration."""
        match node.iterable:
            case FunctionCall(name="range"):
                self._compile_list_comprehension_range(node)
            case _:
                self._compile_list_comprehension_iter(node)

    def _compile_list_comprehension_range(self, node: ListComprehension) -> None:
        """Compile ``[mapping for var in range(...)]`` with optional filter."""
        loc = node.location
        comp_name = f"$comp_{self._comp_var_counter}"
        self._comp_var_counter += 1

        # Reuse the for-loop counter for hidden limit/step variables
        counter = self._loop_var_counter
        limit_name = f"$for_limit_{counter}"
        self._loop_var_counter += 1

        # Build empty result list and store in hidden variable
        self._emit(OpCode.BUILD_LIST, 0, location=loc)
        self._emit_store(comp_name, location=loc)

        if not isinstance(node.iterable, FunctionCall):
            msg = "for-range requires a function call as iterable"
            raise TypeError(msg)
        args = node.iterable.arguments
        nargs = len(args)

        # Init: set limit, step (if 3-arg), and loop variable
        self._compile_for_init(args, nargs, limit_name, node.variable, counter, loc)

        # Condition
        loop_start = self._current_index()
        exit_jump = self._compile_for_condition(nargs, node.variable, limit_name, counter, loc)

        # Optional filter
        skip_jump: int | None = None
        if node.condition is not None:
            self._compile_expression(node.condition)
            skip_jump = self._emit(OpCode.JUMP_IF_FALSE, 0, location=loc)

        # Compile mapping expression and append to result list
        self._compile_expression(node.mapping)
        self._emit(OpCode.LIST_APPEND, comp_name, location=loc)

        # Patch skip jump (filter false → skip append)
        if skip_jump is not None:
            self._patch_jump(skip_jump)

        # Increment loop variable
        self._emit_load(node.variable, location=loc)
        if nargs <= _MAX_SIMPLE_RANGE_ARGS:
            self._emit_constant(1, location=loc)
        else:
            self._emit_load(f"$for_step_{counter}", location=loc)
        self._emit(OpCode.ADD, location=loc)
        self._emit_store(node.variable, location=loc)

        self._emit(OpCode.JUMP, loop_start, location=loc)

        # Exit
        self._patch_jump(exit_jump)

        # Leave the result list on the stack
        self._emit_load(comp_name, location=loc)

    def _compile_list_comprehension_iter(self, node: ListComprehension) -> None:
        """Compile ``[mapping for var in iterable]`` using GET_ITER/FOR_ITER."""
        loc = node.location
        comp_name = f"$comp_{self._comp_var_counter}"
        self._comp_var_counter += 1

        iter_name = f"$iter_{self._iter_var_counter}"
        self._iter_var_counter += 1

        # Build empty result list
        self._emit(OpCode.BUILD_LIST, 0, location=loc)
        self._emit_store(comp_name, location=loc)

        # Evaluate iterable, convert to iterator, store
        self._compile_expression(node.iterable)
        self._emit(OpCode.GET_ITER, location=loc)
        self._emit_store(iter_name, location=loc)

        # Loop
        loop_start = self._current_index()
        self._emit_load(iter_name, location=loc)
        exit_jump = self._emit(OpCode.FOR_ITER, 0, location=loc)
        self._emit_store(node.variable, location=loc)

        # Optional filter
        skip_jump: int | None = None
        if node.condition is not None:
            self._compile_expression(node.condition)
            skip_jump = self._emit(OpCode.JUMP_IF_FALSE, 0, location=loc)

        # Compile mapping expression and append
        self._compile_expression(node.mapping)
        self._emit(OpCode.LIST_APPEND, comp_name, location=loc)

        if skip_jump is not None:
            self._patch_jump(skip_jump)

        self._emit(OpCode.JUMP, loop_start, location=loc)

        # Exit
        self._patch_jump(exit_jump)

        # Leave result on stack
        self._emit_load(comp_name, location=loc)

    def _compile_dict_literal(self, node: DictLiteral) -> None:
        """Compile a dict literal: push key/value pairs, then BUILD_DICT."""
        for key, value in node.entries:
            self._compile_expression(key)
            self._compile_expression(value)
        self._emit(OpCode.BUILD_DICT, len(node.entries), location=node.location)

    def _compile_index_access(self, node: IndexAccess) -> None:
        """Compile an index access: push target and index, then INDEX_GET."""
        self._compile_expression(node.target)
        self._compile_expression(node.index)
        self._emit(OpCode.INDEX_GET, location=node.location)

    def _compile_slice_access(self, node: SliceAccess) -> None:
        """Compile a slice access: push target, start, stop, step, then SLICE_GET."""
        self._compile_expression(node.target)
        for component in (node.start, node.stop, node.step):
            if component is not None:
                self._compile_expression(component)
            else:
                self._emit_constant(SLICE_NONE, location=node.location)
        self._emit(OpCode.SLICE_GET, location=node.location)

    def _compile_function_expression(self, node: FunctionExpression) -> None:
        """Compile an anonymous function expression into a closure on the stack."""
        self._compile_function_body(
            node.name,
            node.parameters,
            node.body,
            node.return_type,
        )
        # Always emit MAKE_CLOSURE — leaves a Closure value on the stack
        self._emit(OpCode.MAKE_CLOSURE, node.name, location=node.location)

    def _compile_index_assignment(self, node: IndexAssignment) -> None:
        """Compile an index assignment: push target, index, value, then INDEX_SET."""
        self._compile_expression(node.target)
        self._compile_expression(node.index)
        self._compile_expression(node.value)
        self._emit(OpCode.INDEX_SET, location=node.location)

    def _compile_struct_def(self, node: StructDef) -> None:
        """Compile a struct definition — store field metadata, emit no bytecode."""
        self._structs[node.name] = [f.name for f in node.fields]
        annotated = {f.name: str(f.type_annotation) for f in node.fields if f.type_annotation}
        if annotated:
            self._struct_field_types[node.name] = annotated

    def _compile_class_def(self, node: ClassDef) -> None:
        """Compile a class definition — store field metadata, compile methods."""
        own_fields = [f.name for f in node.fields]

        if node.parent is not None:
            # Merge parent fields (already computed by analyzer)
            parent_fields = list(self._structs.get(node.parent, []))
            all_fields = parent_fields + own_fields
            self._structs[node.name] = all_fields

            # Merge parent field type annotations
            parent_types = dict(self._struct_field_types.get(node.parent, {}))
            own_types = {f.name: str(f.type_annotation) for f in node.fields if f.type_annotation}
            merged_types = {**parent_types, **own_types}
            if merged_types:
                self._struct_field_types[node.name] = merged_types

            # Record parent relationship
            self._class_parents[node.name] = node.parent
        else:
            self._structs[node.name] = own_fields
            annotated = {f.name: str(f.type_annotation) for f in node.fields if f.type_annotation}
            if annotated:
                self._struct_field_types[node.name] = annotated

        # Build set of child-defined method names
        child_method_names = {m.name for m in node.methods}

        # Compile each method as a mangled function
        method_names: list[str] = []
        for method in node.methods:
            mangled_name = f"{node.name}.{method.name}"
            self._compile_function_body(
                mangled_name,
                method.parameters,
                method.body,
                method.return_type,
            )
            method_names.append(method.name)

        # Inherit parent methods not overridden by child
        if node.parent is not None:
            parent_methods = self._class_methods.get(node.parent, [])
            for mname in parent_methods:
                if mname not in child_method_names:
                    # Copy parent's CodeObject reference under child's mangled name
                    parent_mangled = f"{node.parent}.{mname}"
                    child_mangled = f"{node.name}.{mname}"
                    if parent_mangled in self._functions:
                        self._functions[child_mangled] = self._functions[parent_mangled]
                    method_names.append(mname)

        self._class_methods[node.name] = method_names

    def _compile_enum_def(self, node: EnumDef) -> None:
        """Compile an enum definition — store metadata, emit no bytecode."""
        self._enums[node.name] = list(node.variants)

    def _compile_super_method_call(self, node: SuperMethodCall) -> None:
        """Compile ``super.method(args)`` as CALL to parent's mangled function."""
        # Push self onto the stack
        self._emit_load("self", location=node.location)
        # Push each argument
        for arg in node.arguments:
            self._compile_expression(arg)
        # Resolve parent class from current function name
        class_name = self._current.name.split(".")[0]
        parent_name = self._class_parents[class_name]
        mangled = f"{parent_name}.{node.method}"
        self._emit(OpCode.CALL, mangled, location=node.location)

    def _compile_field_access(self, node: FieldAccess) -> None:
        """Compile a field read: enum variant or struct field."""
        if isinstance(node.target, Identifier) and node.target.name in self._enums:
            variant_key = f"{node.target.name}:{node.field}"
            idx = self._current.add_constant(variant_key)
            self._emit(OpCode.LOAD_ENUM_VARIANT, idx, location=node.location)
            return
        self._compile_expression(node.target)
        self._emit(OpCode.GET_FIELD, node.field, location=node.location)

    def _compile_field_assignment(self, node: FieldAssignment) -> None:
        """Compile a field write: push target, push value, then SET_FIELD."""
        self._compile_expression(node.target)
        self._compile_expression(node.value)
        self._emit(OpCode.SET_FIELD, node.field, location=node.location)
