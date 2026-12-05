"""Tests for errors found while checking an imported module, and for importing again.

When something is wrong inside a file you imported, Pebble should point
at *that* file and show *its* line, not a line of your own program.
And importing a file you have already imported (on a later REPL line, or
twice in one program) just hands you the same tools again.
"""

import sys
from io import StringIO
from pathlib import Path

import pytest

import pebble
from pebble.cli import main
from pebble.errors import PebbleImportError, PebbleRuntimeError, SemanticError
from pebble.repl import Repl, repl

LINE_1 = 1
LINE_4 = 4

TOOLS_WITH_TYPO = "fn helper() {\n    return 1\n}\nlet y = undefined_name\n"
TOOLS = 'print("loading tools")\nlet size = 3\nfn helper() {\n    return size * 2\n}\n'


def _write(tmp_path: Path, files: dict[str, str]) -> None:
    """Write each of *files* into *tmp_path*."""
    for name, text in files.items():
        (tmp_path / name).write_text(text)


def _run_cli(
    tmp_path: Path,
    files: dict[str, str],
    main_file: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> str:
    """Run ``pebble <main_file>`` and return what it wrote to stderr."""
    _write(tmp_path, files)
    monkeypatch.setattr(sys, "argv", ["pebble", str(tmp_path / main_file)])
    with pytest.raises(SystemExit):
        main()
    return capsys.readouterr().err


def _repl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Repl, StringIO]:
    """Return a REPL working in *tmp_path* and the buffer it prints to."""
    monkeypatch.setattr(Path, "cwd", staticmethod(lambda: tmp_path))
    buf = StringIO()
    return Repl(output=buf), buf


class TestModuleCompileErrors:
    """A mistake inside an imported file names that file and shows its line."""

    def test_error_remembers_its_module(self, tmp_path: Path) -> None:
        """The error says which file it is in, and that file's line number."""
        _write(tmp_path, {"tools.pbl": TOOLS_WITH_TYPO})
        with pytest.raises(SemanticError) as info:
            pebble.run_source('import "tools.pbl"\nprint(helper())', base_dir=tmp_path)
        assert info.value.module == "tools.pbl"
        assert info.value.line == LINE_4
        assert str(info.value).endswith("in tools.pbl")

    def test_cli_shows_module_source_line(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """The CLI shows the module's own line, under the module's name."""
        files = {"tools.pbl": TOOLS_WITH_TYPO, "main.pbl": 'import "tools.pbl"\nprint(helper())\n'}
        err = _run_cli(tmp_path, files, "main.pbl", monkeypatch, capsys)
        assert err == (
            "In tools.pbl:\n"
            "4 | let y = undefined_name\n"
            "            ^\n"
            "Undeclared variable 'undefined_name'\n"
        )

    def test_cli_syntax_error_in_module(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """A syntax error in a module is shown against the module's source."""
        files = {"bad.pbl": "let x = (1 +\n", "main.pbl": 'print("hi")\nimport "bad.pbl"\n'}
        err = _run_cli(tmp_path, files, "main.pbl", monkeypatch, capsys)
        assert err.startswith("In bad.pbl:\n1 | let x = (1 +\n")

    def test_nested_module_error_names_innermost_file(self, tmp_path: Path) -> None:
        """An error two imports deep names the file that has the mistake."""
        files = {"outer.pbl": 'import "tools.pbl"\n', "tools.pbl": TOOLS_WITH_TYPO}
        _write(tmp_path, files)
        with pytest.raises(SemanticError) as info:
            pebble.run_source('import "outer.pbl"', base_dir=tmp_path)
        assert info.value.module == "tools.pbl"

    def test_missing_import_inside_module_names_module(self, tmp_path: Path) -> None:
        """A module importing a file that isn't there points at the module's import line."""
        _write(tmp_path, {"outer.pbl": 'let a = 1\nimport "nowhere.pbl"\n'})
        with pytest.raises(PebbleImportError) as info:
            pebble.run_source('import "outer.pbl"', base_dir=tmp_path)
        assert info.value.module == "outer.pbl"

    def test_error_in_main_program_has_no_module(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """A mistake in the program being run is shown as before, with no file name."""
        err = _run_cli(tmp_path, {"main.pbl": "print(nope)\n"}, "main.pbl", monkeypatch, capsys)
        assert err == "1 | print(nope)\n          ^\nUndeclared variable 'nope'\n"

    def test_runtime_error_in_main_str_unchanged(self) -> None:
        """A runtime error in the main program reads as it always did."""
        with pytest.raises(PebbleRuntimeError) as info:
            pebble.run_source("print(1 / 0)")
        assert str(info.value) == "Division by zero at line 1, column 9"


class TestCircularImportReport:
    """A circular import points at the ``import`` line that closes the loop."""

    def test_error_names_file_that_closes_loop(self, tmp_path: Path) -> None:
        """``b.pbl`` importing ``a.pbl`` closes the loop, so the error is in ``b.pbl``."""
        files = {"a.pbl": 'import "b.pbl"\n', "b.pbl": 'let b = 2\nimport "a.pbl"\n'}
        _write(tmp_path, files)
        with pytest.raises(PebbleImportError) as info:
            pebble.run_source('import "a.pbl"', base_dir=tmp_path)
        assert info.value.module == "b.pbl"

    def test_cli_shows_closing_import_line(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """The CLI shows ``b.pbl``'s ``import "a.pbl"`` line, not a line of main."""
        files = {
            "a.pbl": 'import "b.pbl"\n',
            "b.pbl": 'import "a.pbl"\n',
            "main.pbl": 'print(1)\nimport "a.pbl"\n',
        }
        err = _run_cli(tmp_path, files, "main.pbl", monkeypatch, capsys)
        assert err == (
            'In b.pbl:\n1 | import "a.pbl"\n    ^\nCircular import: a.pbl -> b.pbl -> a.pbl\n'
        )


class TestImportAgain:
    """Importing a module that is already set up is harmless and runs nothing."""

    def test_repl_import_twice(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """A second ``import`` on a later line is fine and doesn't rerun the module."""
        _write(tmp_path, {"tools.pbl": TOOLS})
        r, buf = _repl(tmp_path, monkeypatch)
        r.eval_line('import "tools.pbl"')
        r.eval_line('import "tools.pbl"')
        r.eval_line("print(helper())")
        assert buf.getvalue() == "loading tools\n6\n"

    def test_repl_from_import_after_import(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``from ... import`` after a whole ``import`` of the same file works."""
        _write(tmp_path, {"tools.pbl": TOOLS})
        r, buf = _repl(tmp_path, monkeypatch)
        r.eval_line('import "tools.pbl"')
        r.eval_line('from "tools.pbl" import helper, size')
        r.eval_line("print(helper() + size)")
        assert buf.getvalue() == "loading tools\n9\n"

    def test_repl_import_after_from_import(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A whole ``import`` after ``from ... import`` of the same file works."""
        _write(tmp_path, {"tools.pbl": TOOLS})
        r, buf = _repl(tmp_path, monkeypatch)
        r.eval_line('from "tools.pbl" import helper')
        r.eval_line('import "tools.pbl"')
        r.eval_line("print(helper() + size)")
        assert buf.getvalue() == "loading tools\n9\n"

    def test_repl_reimport_shares_module_state(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Functions from a second import use the same module variables as the first."""
        counter = "let count = 0\nfn tick() {\n    count = count + 1\n    return count\n}\n"
        _write(tmp_path, {"counter.pbl": counter})
        r, buf = _repl(tmp_path, monkeypatch)
        r.eval_line('import "counter.pbl"')
        r.eval_line("tick()")
        r.eval_line('import "counter.pbl"')
        r.eval_line("print(tick())")
        assert buf.getvalue() == "2\n"

    def test_repl_import_stdlib_twice(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Importing a built-in module again is fine too."""
        r, buf = _repl(tmp_path, monkeypatch)
        r.eval_line('import "math"')
        r.eval_line('from "math" import sqrt')
        r.eval_line('import "math"')
        r.eval_line("print(sqrt(16))")
        assert buf.getvalue() == "4.0\n"

    def test_program_imports_same_file_twice(self, tmp_path: Path) -> None:
        """Two imports of one file in a program are fine; it is set up once."""
        _write(tmp_path, {"tools.pbl": TOOLS})
        source = 'import "tools.pbl"\nfrom "tools.pbl" import helper\nprint(helper())'
        assert pebble.run_source(source, base_dir=tmp_path) == "loading tools\n6\n"

    def test_clash_between_two_modules_still_errors(self, tmp_path: Path) -> None:
        """Two *different* files that both define ``helper`` still clash."""
        _write(tmp_path, {"a.pbl": "fn helper() {\n    return 1\n}\n", "b.pbl": TOOLS})
        with pytest.raises(SemanticError, match="Function 'helper' already defined"):
            pebble.run_source('import "a.pbl"\nimport "b.pbl"', base_dir=tmp_path)

    def test_clash_with_own_function_still_errors(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Importing a name you defined yourself on an earlier line still clashes."""
        _write(tmp_path, {"tools.pbl": TOOLS})
        r, _ = _repl(tmp_path, monkeypatch)
        r.eval_line("fn helper() {\n    return 0\n}")
        with pytest.raises(SemanticError, match="already defined"):
            r.eval_line('import "tools.pbl"')

    def test_repl_reports_module_name(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """The interactive REPL names the module when an import has a mistake in it."""
        _write(tmp_path, {"tools.pbl": TOOLS_WITH_TYPO})
        monkeypatch.setattr(Path, "cwd", staticmethod(lambda: tmp_path))
        monkeypatch.setattr(sys, "stdin", StringIO('import "tools.pbl"\n'))
        out = StringIO()
        repl(out)
        err = capsys.readouterr().err
        assert (
            err == "Error: Undeclared variable 'undefined_name' at line 4, column 9 in tools.pbl\n"
        )
