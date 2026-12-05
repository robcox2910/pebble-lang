"""Tests for running a module's top-level code when it is imported.

Importing a file is like opening a new box of tools: the first time you
open it, everything inside gets set up (its ``let`` and ``const``
variables get their values and its top-level ``print`` calls run).
Open the same box again and you get the very same tools, already set
up, so the module's code runs only once.
"""

from io import StringIO
from pathlib import Path

import pytest

import pebble
from pebble._pipeline import compile_program, run_program
from pebble.debugger import Debugger
from pebble.errors import PebbleImportError, PebbleRuntimeError, SemanticError, format_traceback
from pebble.repl import Repl
from pebble.stdlib import STDLIB_MODULES

LINE_2 = 2
LINE_3 = 3

COUNTER = "let count = 0\nfn tick() {\n    count = count + 1\n    return count\n}\n"


def _run(tmp_path: Path, files: dict[str, str], source: str) -> str:
    """Write *files* into *tmp_path*, run *source* there and return what it printed."""
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    return pebble.run_source(source, base_dir=tmp_path)


class TestModuleVariables:
    """A module's own variables get their values when it is imported."""

    def test_import_gives_variables_their_values(self, tmp_path: Path) -> None:
        """``import`` brings in the module's ``let`` and ``const`` values."""
        lib = 'let greeting = "hi"\nconst rate = 2\n'
        source = 'import "lib.pbl"\nprint(greeting)\nprint(rate)'
        assert _run(tmp_path, {"lib.pbl": lib}, source) == "hi\n2\n"

    def test_from_import_a_variable(self, tmp_path: Path) -> None:
        """``from ... import`` can name a variable."""
        lib = "let level = 1\nconst rate = 2\n"
        source = 'from "lib.pbl" import rate\nprint(rate)'
        assert _run(tmp_path, {"lib.pbl": lib}, source) == "2\n"

    def test_from_import_leaves_other_variables_out(self, tmp_path: Path) -> None:
        """A variable that wasn't named in ``from ... import`` is not available."""
        lib = "let level = 1\nconst rate = 2\n"
        source = 'from "lib.pbl" import rate\nprint(level)'
        with pytest.raises(SemanticError, match="Undeclared variable 'level'"):
            _run(tmp_path, {"lib.pbl": lib}, source)

    def test_function_uses_module_variable(self, tmp_path: Path) -> None:
        """A module function can read its module's own variable."""
        lib = "let rate = 2\nfn cost(n) { return n * rate }\n"
        source = 'import "lib.pbl"\nprint(cost(3))'
        assert _run(tmp_path, {"lib.pbl": lib}, source) == "6\n"

    def test_from_import_function_only_still_sets_up_module(self, tmp_path: Path) -> None:
        """Importing just a function still runs the module, so its variable has a value."""
        lib = "let rate = 2\nfn cost(n) { return n * rate }\n"
        source = 'from "lib.pbl" import cost\nprint(cost(5))'
        assert _run(tmp_path, {"lib.pbl": lib}, source) == "10\n"

    def test_function_changes_module_variable(self, tmp_path: Path) -> None:
        """A module function can reassign its module's variable and remember it."""
        source = 'import "counter.pbl"\ntick()\nprint(tick())'
        assert _run(tmp_path, {"counter.pbl": COUNTER}, source) == "2\n"

    def test_imported_variable_is_a_copy_of_the_name(self, tmp_path: Path) -> None:
        """Like Python, the importer's name keeps the value it had at import time."""
        source = 'import "counter.pbl"\ntick()\nprint(count)'
        assert _run(tmp_path, {"counter.pbl": COUNTER}, source) == "0\n"

    def test_imported_list_is_shared(self, tmp_path: Path) -> None:
        """A list from a module is the same list the module's functions change."""
        lib = "let items = []\nfn add(x) { items.push(x) }\n"
        source = 'import "lib.pbl"\nadd(1)\nadd(2)\nprint(items)'
        assert _run(tmp_path, {"lib.pbl": lib}, source) == "[1, 2]\n"

    def test_reassigning_imported_let_does_not_change_module(self, tmp_path: Path) -> None:
        """The importer may reassign its own copy; the module keeps its value."""
        lib = "let level = 1\nfn get_level() { return level }\n"
        source = 'import "lib.pbl"\nlevel = 5\nprint(level)\nprint(get_level())'
        assert _run(tmp_path, {"lib.pbl": lib}, source) == "5\n1\n"

    def test_imported_const_cannot_be_reassigned(self, tmp_path: Path) -> None:
        """An imported ``const`` stays constant in the importer too."""
        source = 'import "lib.pbl"\nrate = 3'
        with pytest.raises(SemanticError, match="Cannot reassign constant 'rate'"):
            _run(tmp_path, {"lib.pbl": "const rate = 2\n"}, source)

    def test_importer_function_reads_imported_variable(self, tmp_path: Path) -> None:
        """The importer's own functions can read an imported variable."""
        source = 'import "lib.pbl"\nfn show() { return rate * 10 }\nprint(show())'
        assert _run(tmp_path, {"lib.pbl": "const rate = 2\n"}, source) == "20\n"

    def test_module_never_sees_importer_variable(self, tmp_path: Path) -> None:
        """A module's code uses its own variable, even if the importer has one too."""
        lib = "let rate = 2\nfn cost(n) { return n * rate }\n"
        source = 'from "lib.pbl" import cost\nlet rate = 100\nprint(cost(1))'
        assert _run(tmp_path, {"lib.pbl": lib}, source) == "2\n"

    def test_unpacked_variables_are_exported(self, tmp_path: Path) -> None:
        """``let a, b = ...`` at the top of a module exports both names."""
        source = 'import "lib.pbl"\nprint(low + high)'
        assert _run(tmp_path, {"lib.pbl": "let low, high = [1, 9]\n"}, source) == "10\n"

    def test_unpacked_consts_are_exported_as_consts(self, tmp_path: Path) -> None:
        """``const a, b = ...`` exports both names, and they stay constant."""
        lib = "const low, high = [1, 9]\n"
        assert _run(tmp_path, {"lib.pbl": lib}, 'import "lib.pbl"\nprint(high)') == "9\n"
        with pytest.raises(SemanticError, match="Cannot reassign constant 'low'"):
            _run(tmp_path, {"lib.pbl": lib}, 'import "lib.pbl"\nlow = 0')

    def test_methods_and_closures_use_module_variable(self, tmp_path: Path) -> None:
        """A module's class methods, anonymous functions and closures see its variables."""
        lib = (
            "let scale = 3\n"
            "class Box {\n    size\n    fn grow(self) {\n        return self.size * scale\n    }\n}\n"
            "let triple = fn(n) { return n * scale }\n"
            "fn maker() {\n    fn inner(n) {\n        return n + scale\n    }\n    return inner\n}\n"
        )
        source = (
            'import "lib.pbl"\nprint(Box(2).grow())\nprint(triple(2))\nlet m = maker()\nprint(m(1))'
        )
        assert _run(tmp_path, {"lib.pbl": lib}, source) == "6\n6\n4\n"


class TestRunsOnce:
    """A module's top-level code runs exactly once, however often it is imported."""

    def test_top_level_print_runs_before_importer(self, tmp_path: Path) -> None:
        """A module's top-level ``print`` runs at the import, before the importer's code."""
        source = 'import "noisy.pbl"\nprint("main")'
        assert _run(tmp_path, {"noisy.pbl": 'print("loading")\n'}, source) == "loading\nmain\n"

    def test_top_level_print_runs_once(self, tmp_path: Path) -> None:
        """Three imports of the same module (direct and indirect) print once."""
        files = {
            "noisy.pbl": 'print("loading")\n',
            "a.pbl": 'import "noisy.pbl"\n',
            "b.pbl": 'import "noisy.pbl"\n',
        }
        source = 'import "a.pbl"\nimport "b.pbl"\nimport "noisy.pbl"\nprint("done")'
        assert _run(tmp_path, files, source) == "loading\ndone\n"

    def test_nested_modules_run_innermost_first(self, tmp_path: Path) -> None:
        """A module's own imports finish setting up before the module carries on."""
        files = {"a.pbl": 'import "b.pbl"\nprint("a")\n', "b.pbl": 'print("b")\n'}
        assert _run(tmp_path, files, 'import "a.pbl"\nprint("main")') == "b\na\nmain\n"

    def test_state_shared_across_two_importers(self, tmp_path: Path) -> None:
        """Two modules importing the same counter share one count."""
        files = {
            "counter.pbl": COUNTER,
            "a.pbl": 'import "counter.pbl"\nfn from_a() { return tick() }\n',
            "b.pbl": 'import "counter.pbl"\nfn from_b() { return tick() }\n',
        }
        source = 'import "a.pbl"\nimport "b.pbl"\nprint(from_a())\nprint(from_b())'
        assert _run(tmp_path, files, source) == "1\n2\n"

    def test_each_run_starts_fresh(self, tmp_path: Path) -> None:
        """Running one compiled program twice sets its modules up afresh each time."""
        (tmp_path / "counter.pbl").write_text(COUNTER)
        program = pebble.compile_source('import "counter.pbl"\nprint(tick())', base_dir=tmp_path)
        assert program.run() == "1\n"
        assert program.run() == "1\n"


class TestStdlibInsideModules:
    """A module's top-level code can use the built-in modules it imports."""

    def test_stdlib_function_at_module_top_level(self, tmp_path: Path) -> None:
        """A module's ``let`` can call a stdlib function the module imported."""
        lib = 'from "math" import sqrt\nlet root = sqrt(16)\n'
        assert _run(tmp_path, {"lib.pbl": lib}, 'import "lib.pbl"\nprint(root)') == "4.0\n"

    def test_stdlib_constant_at_module_top_level(self, tmp_path: Path) -> None:
        """A module's ``const`` can use a stdlib constant the module imported."""
        lib = 'import "math"\nconst whole_turn = pi * 2\n'
        source = 'import "lib.pbl"\nprint(whole_turn > 6.28)'
        assert _run(tmp_path, {"lib.pbl": lib}, source) == "true\n"


class TestCircularImports:
    """A loop of imports is a clear Pebble error that names the loop."""

    def test_two_module_cycle(self, tmp_path: Path) -> None:
        """``a`` imports ``b`` and ``b`` imports ``a``."""
        files = {"a.pbl": 'import "b.pbl"\n', "b.pbl": 'import "a.pbl"\n'}
        with pytest.raises(PebbleImportError, match=r"Circular import: a\.pbl -> b\.pbl -> a\.pbl"):
            _run(tmp_path, files, 'import "a.pbl"')

    def test_module_importing_itself(self, tmp_path: Path) -> None:
        """A module that imports itself is a cycle of one."""
        with pytest.raises(PebbleImportError, match=r"Circular import: a\.pbl -> a\.pbl"):
            _run(tmp_path, {"a.pbl": 'import "a.pbl"\n'}, 'import "a.pbl"')

    def test_longer_cycle(self, tmp_path: Path) -> None:
        """The whole loop is named, starting where it begins."""
        files = {
            "a.pbl": 'import "b.pbl"\n',
            "b.pbl": 'import "c.pbl"\n',
            "c.pbl": 'import "b.pbl"\n',
        }
        with pytest.raises(PebbleImportError, match=r"b\.pbl -> c\.pbl -> b\.pbl"):
            _run(tmp_path, files, 'import "a.pbl"')


class TestModuleErrors:
    """An error in a module's code names the module's file and line."""

    def test_error_in_module_top_level(self, tmp_path: Path) -> None:
        """A failing ``let`` in a module points at the module file and line."""
        lib = "let a = 1\nlet b = a / 0\n"
        with pytest.raises(PebbleRuntimeError) as info:
            _run(tmp_path, {"lib.pbl": lib}, 'import "lib.pbl"\nprint(b)')
        assert info.value.line == LINE_2
        assert info.value.module == "lib.pbl"
        report = format_traceback(info.value)
        assert "line 1, in <main>" in report
        assert report.endswith("Error: Division by zero at line 2, column 11 in lib.pbl")

    def test_throw_in_module_top_level(self, tmp_path: Path) -> None:
        """An uncaught ``throw`` in a module names the module."""
        with pytest.raises(PebbleRuntimeError) as info:
            _run(tmp_path, {"lib.pbl": 'let a = 1\nthrow "boom"\n'}, 'import "lib.pbl"')
        assert info.value.line == LINE_2
        assert info.value.module == "lib.pbl"

    def test_error_in_module_function(self, tmp_path: Path) -> None:
        """A failing module function names its file in the traceback."""
        lib = "fn broken() {\n    let x = 1\n    return x / 0\n}\n"
        with pytest.raises(PebbleRuntimeError) as info:
            _run(tmp_path, {"lib.pbl": lib}, 'import "lib.pbl"\nprint(broken())')
        assert info.value.line == LINE_3
        assert info.value.module == "lib.pbl"
        assert format_traceback(info.value).endswith("in lib.pbl")

    def test_error_in_main_program_has_no_module(self) -> None:
        """An error in the program being run doesn't name a module."""
        with pytest.raises(PebbleRuntimeError) as info:
            pebble.run_source("print(1 / 0)")
        assert not info.value.module
        assert format_traceback(info.value) == "Error: Division by zero at line 1, column 9"

    def test_traceback_names_module_frames(self, tmp_path: Path) -> None:
        """A call from a module's top-level code shows the module in the traceback."""
        lib = "fn broken() {\n    return 1 / 0\n}\nlet x = broken()\n"
        with pytest.raises(PebbleRuntimeError) as info:
            _run(tmp_path, {"lib.pbl": lib}, 'import "lib.pbl"')
        report = format_traceback(info.value)
        assert "  lib.pbl, line 4, in <module>" in report


class TestReplModules:
    """The REPL remembers a module's state between lines."""

    def test_module_state_survives_between_lines(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A module imported on one line keeps its count on later lines."""
        (tmp_path / "counter.pbl").write_text('print("loading")\n' + COUNTER)
        (tmp_path / "a.pbl").write_text('import "counter.pbl"\nfn from_a() { return tick() }\n')
        monkeypatch.setattr(Path, "cwd", staticmethod(lambda: tmp_path))
        buf = StringIO()
        r = Repl(output=buf)
        r.eval_line('import "counter.pbl"')
        r.eval_line("print(tick())")
        r.eval_line('import "a.pbl"')
        r.eval_line("print(from_a())")
        assert buf.getvalue() == "loading\n1\n2\n"

    def test_imported_variable_in_repl(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A module variable imported on one line can be read on the next."""
        (tmp_path / "lib.pbl").write_text("const rate = 2\n")
        monkeypatch.setattr(Path, "cwd", staticmethod(lambda: tmp_path))
        buf = StringIO()
        r = Repl(output=buf)
        r.eval_line('import "lib.pbl"')
        r.eval_line("print(rate)")
        assert buf.getvalue() == "2\n"


class TestDebuggerModules:
    """The debugger runs a module's code without stopping in it."""

    def test_debugger_runs_module_code(self, tmp_path: Path) -> None:
        """Module code runs (its print appears) but the debugger stops only in your file."""
        (tmp_path / "lib.pbl").write_text('print("loading")\nlet rate = 2\n')
        source = 'import "lib.pbl"\nprint(rate)'
        program = compile_program(source, modules=STDLIB_MODULES, base_dir=tmp_path)
        debug_out = StringIO()
        debugger = Debugger(source=source, output=debug_out, input_stream=StringIO("s\ns\ns\n"))
        printed = run_program(program, None, debug_hook=debugger)
        assert printed == "loading\n2\n"
        shown = debug_out.getvalue()
        assert '1: import "lib.pbl"' in shown
        assert "2: print(rate)" in shown
        assert "loading" not in shown
