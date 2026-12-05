"""Tests for top-level (global) variables seen from inside functions.

A function can read a variable declared at the top of the program, and
reassign it, just like the hallway whiteboard everyone can see. It always
sees the value the variable has *when the function runs*, not when the
function was written.
"""

from io import StringIO
from pathlib import Path

import pytest

import pebble
from pebble.bytecode import OpCode
from pebble.errors import PebbleImportError, PebbleRuntimeError, SemanticError
from pebble.repl import Repl
from tests.conftest import compile_source, debug_run_source, run_source

# -- Helpers ------------------------------------------------------------------


def _run(source: str) -> str:
    """Run *source* through the public API and return what it printed."""
    return pebble.run_source(source)


# -- Reading globals ----------------------------------------------------------


class TestReadGlobal:
    """A function reads a top-level variable."""

    def test_function_reads_global(self) -> None:
        """The bug report: a function returns a top-level variable."""
        assert _run("let x = 1\nfn f() { return x }\nprint(f())") == "1\n"

    def test_conftest_pipeline_reads_global(self) -> None:
        """The test helper pipeline gives the same answer."""
        assert run_source("let x = 1\nfn f() { return x }\nprint(f())") == "1\n"

    def test_sees_value_at_call_time(self) -> None:
        """A later reassignment at the top level is seen by the next call."""
        source = "let x = 1\nfn f() { return x }\nprint(f())\nx = 2\nprint(f())"
        assert _run(source) == "1\n2\n"

    def test_function_defined_before_variable_is_rejected(self) -> None:
        """A function can't use a variable declared further down the file."""
        with pytest.raises(SemanticError, match="Undeclared variable 'x'"):
            _run("fn f() { return x }\nlet x = 1\nprint(f())")

    def test_undeclared_name_still_rejected(self) -> None:
        """The analyzer still rejects a name that is never declared anywhere."""
        with pytest.raises(SemanticError, match="Undeclared variable 'nope'"):
            _run("let x = 1\nfn f() { return nope }\nprint(f())")

    def test_function_calls_function_reading_global(self) -> None:
        """A function that calls another function which reads a global."""
        source = (
            'let greeting = "hi"\n'
            "fn inner() { return greeting }\n"
            'fn outer() { return inner() + "!" }\n'
            "print(outer())"
        )
        assert _run(source) == "hi!\n"

    def test_const_global(self) -> None:
        """A top-level constant is visible inside a function."""
        assert _run("const LIMIT = 3\nfn f(n) { return n < LIMIT }\nprint(f(2))") == "true\n"

    def test_parameter_hides_global(self) -> None:
        """A parameter with the same name wins over the global."""
        assert _run("let x = 1\nfn f(x) { return x }\nprint(f(5))\nprint(x)") == "5\n1\n"

    def test_local_let_hides_global_without_changing_it(self) -> None:
        """A local ``let`` with the global's name makes a new local variable."""
        source = "let x = 1\nfn f() {\n    let x = 99\n    return x\n}\nprint(f())\nprint(x)"
        assert _run(source) == "99\n1\n"

    def test_read_global_then_hide_it(self) -> None:
        """Reading the global, then declaring a local of the same name, keeps both apart."""
        source = (
            "let x = 1\n"
            "fn f() {\n"
            "    let before = x\n"
            "    let x = 50\n"
            "    x = x + 1\n"
            "    return before + x\n"
            "}\n"
            "print(f())\n"
            "print(x)"
        )
        assert _run(source) == "52\n1\n"

    def test_global_inside_block_scope(self) -> None:
        """A global read inside loops and ifs in a function."""
        source = (
            "let step = 2\n"
            "fn total(n) {\n"
            "    let sum = 0\n"
            "    for i in range(n) {\n"
            "        if i > 0 {\n"
            "            sum = sum + step\n"
            "        }\n"
            "    }\n"
            "    return sum\n"
            "}\n"
            "print(total(4))"
        )
        assert _run(source) == "6\n"

    def test_shadowed_top_level_block_variable(self) -> None:
        """A function in a top-level block sees that block's own variable."""
        source = (
            "let x = 1\n"
            "if true {\n"
            "    let x = 2\n"
            "    fn f() { return x }\n"
            "    print(f())\n"
            "}\n"
            "print(x)"
        )
        assert _run(source) == "2\n1\n"

    def test_global_function_value(self) -> None:
        """A global holding a function can be called from inside another function."""
        source = (
            "let double = fn(n) { return n * 2 }\n"
            "fn apply(n) { return double(n) }\n"
            "print(apply(21))"
        )
        assert _run(source) == "42\n"

    def test_global_list_is_shared(self) -> None:
        """A function can change the list a global holds."""
        source = "let items = [1]\nfn add(v) { items.push(v) }\nadd(2)\nprint(items)"
        assert _run(source) == "[1, 2]\n"

    def test_stdlib_constant_in_function(self) -> None:
        """An imported stdlib constant is visible inside a function."""
        source = 'from "math" import pi\nfn tau() { return pi * 2 }\nprint(tau() > 6)'
        assert _run(source) == "true\n"


# -- Assigning globals ---------------------------------------------------------


class TestAssignGlobal:
    """A function reassigns a top-level variable."""

    def test_reassign_global(self) -> None:
        """``count = count + 1`` inside a function changes the global."""
        source = "let count = 0\nfn tick() { count = count + 1 }\ntick()\ntick()\nprint(count)"
        assert _run(source) == "2\n"

    def test_reassign_global_in_loop(self) -> None:
        """A loop inside a function keeps adding to a global."""
        source = (
            "let score = 10\n"
            "fn bonus(n) {\n"
            "    for i in range(n) {\n"
            "        score = score + 5\n"
            "    }\n"
            "}\n"
            "bonus(3)\n"
            "print(score)"
        )
        assert _run(source) == "25\n"

    def test_unpack_reassign_global(self) -> None:
        """Tuple-style reassignment of two globals from inside a function."""
        source = 'let a = 1\nlet b = 2\nfn swap() { a, b = [b, a] }\nswap()\nprint("{a} {b}")'
        assert _run(source) == "2 1\n"

    def test_reassign_constant_still_rejected(self) -> None:
        """A top-level constant can't be reassigned from inside a function."""
        with pytest.raises(SemanticError, match="constant"):
            _run("const X = 1\nfn f() { X = 2 }\nf()")


# -- Closures, recursion, generators, async, classes ---------------------------


class TestGlobalsEverywhere:
    """Globals work in every kind of function."""

    def test_closure_reads_global(self) -> None:
        """A closure made at the top level reads a global."""
        source = (
            "let base = 100\n"
            "fn make_adder(n) {\n"
            "    fn add(v) { return base + n + v }\n"
            "    return add\n"
            "}\n"
            "let add5 = make_adder(5)\n"
            "print(add5(1))\n"
            "base = 0\n"
            "print(add5(1))"
        )
        assert _run(source) == "106\n6\n"

    def test_anonymous_function_reads_global(self) -> None:
        """An anonymous function reads a global."""
        source = "let factor = 3\nlet times = fn(n) { return n * factor }\nprint(times(4))"
        assert _run(source) == "12\n"

    def test_recursion_with_global(self) -> None:
        """A recursive function reads and updates a global."""
        source = (
            "let calls = 0\n"
            "fn fact(n) {\n"
            "    calls = calls + 1\n"
            "    if n <= 1 { return 1 }\n"
            "    return n * fact(n - 1)\n"
            "}\n"
            "print(fact(5))\n"
            "print(calls)"
        )
        assert _run(source) == "120\n5\n"

    def test_generator_reads_global(self) -> None:
        """A generator sees the global's value each time it resumes."""
        source = (
            "let scale = 1\n"
            "fn gen() {\n"
            "    yield scale\n"
            "    yield scale\n"
            "}\n"
            "let g = gen()\n"
            "print(next(g))\n"
            "scale = 10\n"
            "print(next(g))"
        )
        assert _run(source) == "1\n10\n"

    def test_async_reads_global(self) -> None:
        """An async function reads a global."""
        source = 'let name = "pebble"\nasync fn hello() { return name }\nprint(async_run(hello()))'
        assert _run(source) == "pebble\n"

    def test_method_reads_global(self) -> None:
        """A class method reads a global."""
        source = (
            "let bonus = 7\n"
            "class Box {\n"
            "    value\n"
            "    fn total(self) { return self.value + bonus }\n"
            "}\n"
            "print(Box(3).total())"
        )
        assert _run(source) == "10\n"


# -- Compiler ------------------------------------------------------------------


class TestCompilerGlobals:
    """The compiler emits LOAD_GLOBAL and STORE_GLOBAL inside functions."""

    def test_load_global_in_function(self) -> None:
        """Reading a top-level variable inside a function uses LOAD_GLOBAL."""
        compiled = compile_source("let x = 1\nfn f() { return x }")
        opcodes = [i.opcode for i in compiled.functions["f"].instructions]
        assert OpCode.LOAD_GLOBAL in opcodes

    def test_store_global_in_function(self) -> None:
        """Reassigning a top-level variable inside a function uses STORE_GLOBAL."""
        compiled = compile_source("let x = 1\nfn f() { x = 2 }")
        opcodes = [i.opcode for i in compiled.functions["f"].instructions]
        assert OpCode.STORE_GLOBAL in opcodes

    def test_main_still_uses_names(self) -> None:
        """Top-level code keeps using LOAD_NAME and STORE_NAME."""
        compiled = compile_source("let x = 1\nprint(x)")
        opcodes = [i.opcode for i in compiled.main.instructions]
        assert OpCode.LOAD_GLOBAL not in opcodes
        assert OpCode.STORE_NAME in opcodes

    def test_local_uses_names(self) -> None:
        """A function's own variables still use LOAD_NAME."""
        compiled = compile_source("fn f() {\n    let y = 1\n    return y\n}")
        opcodes = [i.opcode for i in compiled.functions["f"].instructions]
        assert OpCode.LOAD_GLOBAL not in opcodes


# -- Modules -------------------------------------------------------------------


class TestModuleGlobals:
    """A function from a module sees its own module's names, never the importer's."""

    def test_module_function_does_not_see_importer_variable(self, tmp_path: Path) -> None:
        """An importer's ``pi`` doesn't replace the ``pi`` a module imported for itself."""
        (tmp_path / "circle.pbl").write_text(
            'from "math" import pi\nfn half_turn() { return pi }\n'
        )
        source = 'import "circle.pbl"\nlet pi = 3\nprint(half_turn() > 3.14)\nprint(pi)'
        assert pebble.run_source(source, base_dir=tmp_path) == "true\n3\n"

    def test_module_function_calls_its_stdlib_import(self, tmp_path: Path) -> None:
        """A module function can call a stdlib function the module imported."""
        (tmp_path / "roots.pbl").write_text('import "math"\nfn root(n) { return sqrt(n) }\n')
        source = 'import "roots.pbl"\nprint(root(16))'
        assert pebble.run_source(source, base_dir=tmp_path) == "4.0\n"

    def test_module_function_uses_its_own_function_as_value(self, tmp_path: Path) -> None:
        """A module function passes another function of its module as a value."""
        (tmp_path / "lib.pbl").write_text(
            "fn double(n) { return n * 2 }\nfn twice(n) { return map(double, [n])[0] }\n"
        )
        source = 'import "lib.pbl"\nprint(twice(4))'
        assert pebble.run_source(source, base_dir=tmp_path) == "8\n"

    def test_module_variable_used_by_function_is_import_error(self, tmp_path: Path) -> None:
        """A module's top-level code doesn't run, so a function needing its variable is refused."""
        (tmp_path / "lib.pbl").write_text("let rate = 2\nfn cost(n) { return n * rate }\n")
        source = 'import "lib.pbl"\nprint(cost(3))'
        with pytest.raises(PebbleImportError, match="rate"):
            pebble.run_source(source, base_dir=tmp_path)

    def test_module_function_runs_in_its_own_file(self, tmp_path: Path) -> None:
        """The same file run as the main program can use its variable."""
        (tmp_path / "lib.pbl").write_text("let rate = 2\nfn cost(n) { return n * rate }\n")
        source = (tmp_path / "lib.pbl").read_text() + "print(cost(3))\n"
        assert pebble.run_source(source, base_dir=tmp_path) == "6\n"


# -- REPL ----------------------------------------------------------------------


class TestReplGlobals:
    """Functions typed into the REPL see top-level variables."""

    def test_function_reads_earlier_variable(self) -> None:
        """A function on one line reads a variable from an earlier line."""
        buf = StringIO()
        r = Repl(output=buf)
        r.eval_line("let x = 1")
        r.eval_line("fn f() { return x }")
        r.eval_line("print(f())")
        r.eval_line("x = 5")
        r.eval_line("print(f())")
        assert buf.getvalue() == "1\n5\n"

    def test_function_assigns_variable(self) -> None:
        """A function on one line changes a variable that later lines see."""
        buf = StringIO()
        r = Repl(output=buf)
        r.eval_line("let count = 0")
        r.eval_line("fn tick() { count = count + 1 }")
        r.eval_line("tick()")
        r.eval_line("tick()")
        r.eval_line("print(count)")
        assert buf.getvalue() == "2\n"

    def test_variable_from_later_line_is_rejected(self) -> None:
        """A function can't name a variable that doesn't exist yet."""
        r = Repl(output=StringIO())
        with pytest.raises(SemanticError, match="Undeclared variable 'later'"):
            r.eval_line("fn f() { return later }")


# -- Errors and debugger -------------------------------------------------------


class TestGlobalErrorsAndDebugger:
    """Runtime errors and the debugger work with globals."""

    def test_error_inside_function_using_global(self) -> None:
        """An error that involves a global still points at the right line."""
        with pytest.raises(PebbleRuntimeError) as info:
            _run("let x = 0\nfn f() {\n    return 1 / x\n}\nprint(f())")
        assert info.value.line == LINE_3

    def test_debugger_prints_global_inside_function(self) -> None:
        """``print x`` in the debugger finds a global while paused in a function."""
        source = "let x = 7\nfn f() {\n    return x\n}\nprint(f())"
        commands = "break 3\ncontinue\nprint x\ncontinue\n"
        dbg_out, prog_out = debug_run_source(source, commands)
        assert "x = 7" in dbg_out
        assert prog_out == "7\n"


LINE_3 = 3
