"""Module resolver for the Pebble import system.

Resolve ``import`` and ``from ... import`` statements by compiling
imported modules through the full pipeline, caching results, and
detecting circular imports.

Each imported file's top-level code is compiled too, and each import
statement gets a :class:`~pebble.bytecode.ModuleImport` saying which file
to set up and which of its variables to copy, so the VM can run the
file's code the first time it is imported.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from pebble.analyzer import SemanticAnalyzer
from pebble.ast_nodes import (
    Assignment,
    ClassDef,
    ConstAssignment,
    EnumDef,
    FromImportStatement,
    FunctionDef,
    ImportStatement,
    Program,
    Statement,
    StructDef,
    UnpackAssignment,
    UnpackConstAssignment,
)
from pebble.builtins import Value
from pebble.bytecode import CodeObject, ModuleImport
from pebble.compiler import Compiler
from pebble.errors import PebbleError, PebbleImportError
from pebble.lexer import Lexer
from pebble.parser import Parser
from pebble.stdlib import STDLIB_MODULES, StdlibHandler, StdlibModule
from pebble.tokens import SourceLocation


@dataclass(frozen=True)
class ResolvedModule:
    """Definitions extracted from a compiled module.

    Attributes:
        functions: ALL function CodeObjects (including transitive imports).
        structs: ALL struct field lists (including transitive imports).
        exported_functions: Only THIS module's top-level fn names → arities.
        exported_structs: Only THIS module's top-level struct names → field counts.
        exported_variables: Only THIS module's top-level ``let`` and
            ``const`` names, each mapped to True if it is a ``const``.
        module: This module's path, the ``module`` of all its code.
        modules: The top-level code of this module and every module it
            imports (directly or not), by path.
        stdlib_handlers: Stdlib functions the module (or its imports) imported,
            so its functions can call them.
        stdlib_constants: Stdlib constants the module (or its imports)
            imported, so its functions can read them.

    """

    functions: dict[str, CodeObject]
    structs: dict[str, list[str]]
    struct_field_types: dict[str, dict[str, str]]
    class_methods: dict[str, list[str]]
    class_method_arities: dict[str, dict[str, int]]
    enums: dict[str, list[str]]
    class_parents: dict[str, str]
    class_fields: dict[str, list[str]]
    exported_functions: dict[str, int]
    exported_structs: dict[str, int]
    exported_classes: dict[str, int]
    exported_enums: dict[str, list[str]]
    exported_variables: dict[str, bool]
    module: str
    modules: dict[str, CodeObject]
    stdlib_handlers: dict[str, tuple[int | tuple[int, ...], StdlibHandler]]
    stdlib_constants: dict[str, Value]


class ModuleResolver:
    """Resolve import statements by compiling modules and caching results.

    Args:
        base_dir: Directory from which relative import paths are resolved.
        modules: The importable built-in modules, by name. Defaults to
            Pebble's own table (``math``, ``io``, ...); the public API
            passes its own table so each run can have extra modules
            without touching the shared one.

    """

    def __init__(
        self,
        *,
        base_dir: Path,
        modules: Mapping[str, StdlibModule] | None = None,
        cache: dict[Path, ResolvedModule] | None = None,
        resolving: list[Path] | None = None,
    ) -> None:
        """Create a resolver rooted at *base_dir*.

        *cache* and *resolving* are shared with the resolvers made for
        nested imports: *cache* holds every module already compiled, and
        *resolving* is the chain of modules being compiled right now
        (outermost first), used to spot and describe a circular import.
        """
        self._base_dir = base_dir
        self._modules: Mapping[str, StdlibModule] = STDLIB_MODULES if modules is None else modules
        self._cache: dict[Path, ResolvedModule] = cache if cache is not None else {}
        self._resolving: list[Path] = resolving if resolving is not None else []
        self._merged_functions: dict[str, CodeObject] = {}
        self._merged_structs: dict[str, list[str]] = {}
        self._merged_struct_field_types: dict[str, dict[str, str]] = {}
        self._merged_class_methods: dict[str, list[str]] = {}
        self._merged_class_method_arities: dict[str, dict[str, int]] = {}
        self._merged_class_parents: dict[str, str] = {}
        self._merged_class_fields: dict[str, list[str]] = {}
        self._merged_enums: dict[str, list[str]] = {}
        self._merged_stdlib_handlers: dict[str, tuple[int | tuple[int, ...], StdlibHandler]] = {}
        self._merged_stdlib_constants: dict[str, Value] = {}
        self._merged_modules: dict[str, CodeObject] = {}
        self._import_plans: dict[SourceLocation, ModuleImport] = {}

    # -- Public API -----------------------------------------------------------

    @property
    def merged_functions(self) -> dict[str, CodeObject]:
        """Return all imported function CodeObjects for merging into CompiledProgram."""
        return dict(self._merged_functions)

    @property
    def merged_structs(self) -> dict[str, list[str]]:
        """Return all imported struct definitions for merging into CompiledProgram."""
        return dict(self._merged_structs)

    @property
    def merged_struct_field_types(self) -> dict[str, dict[str, str]]:
        """Return all imported struct field type annotations for merging."""
        return dict(self._merged_struct_field_types)

    @property
    def merged_class_methods(self) -> dict[str, list[str]]:
        """Return all imported class method metadata for merging."""
        return dict(self._merged_class_methods)

    @property
    def merged_class_method_arities(self) -> dict[str, dict[str, int]]:
        """Return all imported class method arities for analyzer registration."""
        return dict(self._merged_class_method_arities)

    @property
    def merged_class_parents(self) -> dict[str, str]:
        """Return all imported class parent relationships for merging."""
        return dict(self._merged_class_parents)

    @property
    def merged_class_fields(self) -> dict[str, list[str]]:
        """Return all imported class field lists for merging."""
        return dict(self._merged_class_fields)

    @property
    def merged_enums(self) -> dict[str, list[str]]:
        """Return all imported enum definitions for merging."""
        return dict(self._merged_enums)

    @property
    def merged_stdlib_handlers(
        self,
    ) -> dict[str, tuple[int | tuple[int, ...], StdlibHandler]]:
        """Return all imported stdlib function handlers for VM dispatch."""
        return dict(self._merged_stdlib_handlers)

    @property
    def merged_stdlib_constants(self) -> dict[str, Value]:
        """Return all imported stdlib constants for VM globals injection."""
        return dict(self._merged_stdlib_constants)

    @property
    def merged_modules(self) -> dict[str, CodeObject]:
        """Return the top-level code of every imported ``.pbl`` file, by path."""
        return dict(self._merged_modules)

    @property
    def import_plans(self) -> dict[SourceLocation, ModuleImport]:
        """Return what each ``.pbl`` import statement does, by the statement's location.

        The compiler uses this to emit ``IMPORT_MODULE`` (and a
        ``LOAD_MODULE_VARIABLE`` for each imported variable) at the import.
        """
        return dict(self._import_plans)

    @property
    def variable_arity_functions(self) -> dict[str, int]:
        """Return variable-arity stdlib functions as ``{name: max_arity}``."""
        result: dict[str, int] = {}
        for name, (arity, _) in self._merged_stdlib_handlers.items():
            if isinstance(arity, tuple):
                result[name] = max(arity)
        return result

    def resolve_imports(self, program: Program, analyzer: SemanticAnalyzer) -> None:
        """Walk *program*'s import statements, resolve each, and register names in *analyzer*."""
        for stmt in program.statements:
            if isinstance(stmt, ImportStatement):
                self._resolve_import(stmt, analyzer)
            elif isinstance(stmt, FromImportStatement):
                self._resolve_from_import(stmt, analyzer)

    # -- Internal -------------------------------------------------------------

    def _resolve_import(self, stmt: ImportStatement, analyzer: SemanticAnalyzer) -> None:
        """Resolve an ``import "path.pbl"`` or ``import "math"`` statement."""
        stdlib = self._modules.get(stmt.path)
        if stdlib is not None:
            self._register_stdlib(stdlib, analyzer, stmt.location, origin=stmt.path)
            return
        resolved = self._compile_module(stmt.path, stmt.location)
        origin = resolved.module
        # Register all exported names in analyzer scope
        for name, arity in resolved.exported_functions.items():
            analyzer.register_imported_function(name, arity, stmt.location, origin=origin)
        for name, field_count in resolved.exported_structs.items():
            analyzer.register_imported_struct(name, field_count, stmt.location, origin=origin)
        for name, field_count in resolved.exported_classes.items():
            method_arities = resolved.class_method_arities.get(name, {})
            fields = resolved.class_fields.get(name)
            analyzer.register_imported_class(
                name, field_count, method_arities, stmt.location, fields=fields, origin=origin
            )
            if name in resolved.class_parents:
                analyzer.register_imported_class_parent(
                    name, resolved.class_parents[name], fields or []
                )
        for name, variants in resolved.exported_enums.items():
            analyzer.register_imported_enum(name, variants, stmt.location, origin=origin)
        for name, constant in resolved.exported_variables.items():
            analyzer.register_imported_variable(name, stmt.location, constant=constant)
        self._import_plans[stmt.location] = ModuleImport(
            resolved.module, tuple(resolved.exported_variables)
        )
        # Merge all definitions (including transitive) for CompiledProgram
        self._merge_resolved(resolved)

    def _resolve_from_import(self, stmt: FromImportStatement, analyzer: SemanticAnalyzer) -> None:
        """Resolve a ``from "path.pbl" import name1, name2`` statement."""
        stdlib = self._modules.get(stmt.path)
        if stdlib is not None:
            self._register_stdlib_selective(stdlib, stmt, analyzer)
            return
        resolved = self._compile_module(stmt.path, stmt.location)
        origin = resolved.module
        variables: list[str] = []
        for name in stmt.names:
            if name in resolved.exported_variables:
                constant = resolved.exported_variables[name]
                analyzer.register_imported_variable(name, stmt.location, constant=constant)
                variables.append(name)
            elif name in resolved.exported_functions:
                arity = resolved.exported_functions[name]
                analyzer.register_imported_function(name, arity, stmt.location, origin=origin)
            elif name in resolved.exported_structs:
                field_count = resolved.exported_structs[name]
                analyzer.register_imported_struct(name, field_count, stmt.location, origin=origin)
            elif name in resolved.exported_classes:
                field_count = resolved.exported_classes[name]
                method_arities = resolved.class_method_arities.get(name, {})
                fields = resolved.class_fields.get(name)
                analyzer.register_imported_class(
                    name,
                    field_count,
                    method_arities,
                    stmt.location,
                    fields=fields,
                    origin=origin,
                )
                if name in resolved.class_parents:
                    analyzer.register_imported_class_parent(
                        name, resolved.class_parents[name], fields or []
                    )
            elif name in resolved.exported_enums:
                variants = resolved.exported_enums[name]
                analyzer.register_imported_enum(name, variants, stmt.location, origin=origin)
            else:
                msg = f"Module '{stmt.path}' does not export '{name}'"
                raise PebbleImportError(msg, line=stmt.location.line, column=stmt.location.column)
        self._import_plans[stmt.location] = ModuleImport(resolved.module, tuple(variables))
        # Merge all definitions for CompiledProgram
        self._merge_resolved(resolved)

    def _merge_resolved(self, resolved: ResolvedModule) -> None:
        """Merge all definitions from *resolved* into the accumulated state."""
        self._merged_functions.update(resolved.functions)
        self._merged_structs.update(resolved.structs)
        self._merged_struct_field_types.update(resolved.struct_field_types)
        self._merged_class_methods.update(resolved.class_methods)
        self._merged_class_method_arities.update(resolved.class_method_arities)
        self._merged_class_parents.update(resolved.class_parents)
        self._merged_class_fields.update(resolved.class_fields)
        self._merged_enums.update(resolved.enums)
        self._merged_stdlib_handlers.update(resolved.stdlib_handlers)
        self._merged_stdlib_constants.update(resolved.stdlib_constants)
        self._merged_modules.update(resolved.modules)

    def _register_stdlib(
        self,
        module: StdlibModule,
        analyzer: SemanticAnalyzer,
        location: SourceLocation,
        *,
        origin: str,
    ) -> None:
        """Register all names from a stdlib module in *analyzer* and merge handlers."""
        for name, (arity, handler) in module.functions.items():
            analyzer.register_imported_function(name, arity, location, origin=origin)
            self._merged_stdlib_handlers[name] = (arity, handler)
        for name, value in module.constants.items():
            analyzer.register_imported_constant(name, location, origin=origin)
            self._merged_stdlib_constants[name] = value

    def _register_stdlib_selective(
        self,
        module: StdlibModule,
        stmt: FromImportStatement,
        analyzer: SemanticAnalyzer,
    ) -> None:
        """Register only requested names from a stdlib module."""
        for name in stmt.names:
            if name in module.functions:
                arity, handler = module.functions[name]
                analyzer.register_imported_function(name, arity, stmt.location, origin=stmt.path)
                self._merged_stdlib_handlers[name] = (arity, handler)
            elif name in module.constants:
                analyzer.register_imported_constant(name, stmt.location, origin=stmt.path)
                self._merged_stdlib_constants[name] = module.constants[name]
            else:
                msg = f"Module '{stmt.path}' does not export '{name}'"
                raise PebbleImportError(msg, line=stmt.location.line, column=stmt.location.column)

    def _resolve_path(self, import_path: str, location: SourceLocation) -> Path:
        """Resolve *import_path* relative to *base_dir*."""
        resolved = (self._base_dir / import_path).resolve()
        if not resolved.is_file():
            msg = f"Module '{import_path}' not found"
            raise PebbleImportError(msg, line=location.line, column=location.column)
        return resolved

    def _compile_module(self, import_path: str, location: SourceLocation) -> ResolvedModule:
        """Compile an imported module and return its resolved definitions."""
        path = self._resolve_path(import_path, location)

        # Cache hit — no recompilation needed
        if path in self._cache:
            return self._cache[path]

        # Circular import detection
        if path in self._resolving:
            loop = [*self._resolving[self._resolving.index(path) :], path]
            msg = "Circular import: " + " -> ".join(step.name for step in loop)
            raise PebbleImportError(msg, line=location.line, column=location.column)

        source = path.read_text()
        self._resolving.append(path)
        try:
            tokens = Lexer(source).tokenize()
            program = Parser(tokens).parse()

            # Extract this module's own top-level defs
            exported_functions = _extract_function_defs(program.statements)
            exported_structs = _extract_struct_defs(program.statements)
            exported_classes = _extract_class_defs(program.statements)
            exported_enums = _extract_enum_defs(program.statements)
            exported_variables = _extract_variable_defs(program.statements)

            # Recursively resolve nested imports in a fresh sub-resolver
            sub_resolver = ModuleResolver(
                base_dir=path.parent.resolve(),
                modules=self._modules,
                cache=self._cache,
                resolving=self._resolving,
            )
            sub_analyzer = SemanticAnalyzer()
            sub_resolver.resolve_imports(program, sub_analyzer)

            # Analyse and compile
            analyzed = sub_analyzer.analyze(program)
            compiled = Compiler(
                cell_vars=sub_analyzer.cell_vars,
                free_vars=sub_analyzer.free_vars,
                global_vars=sub_analyzer.global_vars,
                variable_arity_functions=sub_resolver.variable_arity_functions,
                enums=sub_analyzer.enums,
                class_parents=sub_analyzer.class_parents,
            ).compile(analyzed, imports=sub_resolver.import_plans)

            # Tag this module's own code, so its functions see its own globals
            for code in (compiled.main, *compiled.functions.values()):
                code.module = str(path)
            compiled.main.name = "<module>"

            # Build merged function/struct dicts (transitive + own)
            all_functions = {**sub_resolver.merged_functions, **compiled.functions}
            all_structs = {**sub_resolver.merged_structs, **compiled.structs}
            all_struct_field_types = {
                **sub_resolver.merged_struct_field_types,
                **compiled.struct_field_types,
            }
            all_class_methods = {
                **sub_resolver.merged_class_methods,
                **compiled.class_methods,
            }
            all_class_method_arities = {
                **sub_resolver.merged_class_method_arities,
                **sub_analyzer.class_methods,
            }
            all_class_parents = {
                **sub_resolver.merged_class_parents,
                **compiled.class_parents,
            }
            all_class_fields = {
                **sub_resolver.merged_class_fields,
                **sub_analyzer.class_fields,
            }
            all_enums = {
                **sub_resolver.merged_enums,
                **compiled.enums,
            }

            result = ResolvedModule(
                functions=all_functions,
                structs=all_structs,
                struct_field_types=all_struct_field_types,
                class_methods=all_class_methods,
                class_method_arities=all_class_method_arities,
                enums=all_enums,
                class_parents=all_class_parents,
                class_fields=all_class_fields,
                exported_functions=exported_functions,
                exported_structs=exported_structs,
                exported_classes=exported_classes,
                exported_enums=exported_enums,
                exported_variables=exported_variables,
                module=str(path),
                modules={**sub_resolver.merged_modules, str(path): compiled.main},
                stdlib_handlers=sub_resolver.merged_stdlib_handlers,
                stdlib_constants=sub_resolver.merged_stdlib_constants,
            )
        except PebbleError as exc:
            _blame_module(exc, path, source)
            raise
        else:
            self._cache[path] = result
            return result
        finally:
            self._resolving.pop()


def _blame_module(error: PebbleError, path: Path, source: str) -> None:
    """Record that *error* is in the imported file at *path*, unless it already names a file.

    An error deeper down (in a file *path* imports) already names its own
    file, and that is the one to show, so it is left alone.
    """
    if error.module:
        return
    error.module = path.name
    error.module_source = source


# -- Extraction helpers -------------------------------------------------------


def _extract_function_defs(stmts: list[Statement]) -> dict[str, int]:
    """Extract top-level function names and arities from a statement list."""
    return {stmt.name: len(stmt.parameters) for stmt in stmts if isinstance(stmt, FunctionDef)}


def _extract_struct_defs(stmts: list[Statement]) -> dict[str, int]:
    """Extract top-level struct names and field counts from a statement list."""
    return {stmt.name: len(stmt.fields) for stmt in stmts if isinstance(stmt, StructDef)}


def _extract_class_defs(stmts: list[Statement]) -> dict[str, int]:
    """Extract top-level class names and field counts from a statement list."""
    return {stmt.name: len(stmt.fields) for stmt in stmts if isinstance(stmt, ClassDef)}


def _extract_enum_defs(stmts: list[Statement]) -> dict[str, list[str]]:
    """Extract top-level enum names and variant lists from a statement list."""
    return {stmt.name: list(stmt.variants) for stmt in stmts if isinstance(stmt, EnumDef)}


def _extract_variable_defs(stmts: list[Statement]) -> dict[str, bool]:
    """Extract top-level ``let`` and ``const`` names, each mapped to True for a ``const``."""
    variables: dict[str, bool] = {}
    for stmt in stmts:
        match stmt:
            case Assignment():
                variables[stmt.name] = False
            case ConstAssignment():
                variables[stmt.name] = True
            case UnpackAssignment():
                variables.update(dict.fromkeys(stmt.names, False))
            case UnpackConstAssignment():
                variables.update(dict.fromkeys(stmt.names, True))
            case _:
                pass
    return variables
