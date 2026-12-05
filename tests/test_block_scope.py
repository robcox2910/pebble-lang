"""Tests for block scoping: a ``let`` inside a block makes a new variable.

The new variable hides (shadows) any outer variable with the same name
until the block ends. When the block ends, the outer variable is back,
unchanged.
"""

from io import StringIO

import pytest

from pebble.analyzer import SemanticAnalyzer
from pebble.errors import SemanticError
from pebble.lexer import Lexer
from pebble.parser import Parser
from pebble.repl import Repl
from tests.conftest import analyze, run_source, run_source_with_stdlib


class TestShadowingAtTopLevel:
    """A block at the top level of a program gets its own variables."""

    def test_if_block_shadow_leaves_outer_alone(self) -> None:
        """The example from the analyzer page prints 99 then 1."""
        source = "let x = 1\nif true {\n    let x = 99\n    print(x)\n}\nprint(x)\n"
        assert run_source(source) == "99\n1\n"

    def test_else_block_shadow(self) -> None:
        """An ``else`` block can shadow too."""
        source = "let x = 1\nif false {\n    print(0)\n} else {\n    let x = 2\n    print(x)\n}\nprint(x)\n"
        assert run_source(source) == "2\n1\n"

    def test_while_block_shadow(self) -> None:
        """A ``while`` body can shadow a variable used in its condition."""
        source = (
            "let n = 0\nlet x = 1\n"
            "while n < 2 {\n    let x = n * 10\n    print(x)\n    n = n + 1\n}\n"
            "print(x)\n"
        )
        assert run_source(source) == "0\n10\n1\n"

    def test_for_block_shadow(self) -> None:
        """A ``for`` body can shadow an outer variable."""
        source = "let x = 5\nfor i in range(2) {\n    let x = i\n    print(x)\n}\nprint(x)\n"
        assert run_source(source) == "0\n1\n5\n"

    def test_for_loop_variable_shadows_outer(self) -> None:
        """A ``for`` loop variable with an outer name leaves the outer one alone."""
        source = "let i = 42\nfor i in range(3) {\n    print(i)\n}\nprint(i)\n"
        assert run_source(source) == "0\n1\n2\n42\n"

    def test_for_each_variable_shadows_outer(self) -> None:
        """A ``for`` over a list with an outer name leaves the outer one alone."""
        source = 'let c = "outer"\nfor c in ["a", "b"] {\n    print(c)\n}\nprint(c)\n'
        assert run_source(source) == "a\nb\nouter\n"

    def test_nested_blocks_shadow_twice(self) -> None:
        """Each nested block gets its own ``x``."""
        source = (
            "let x = 1\nif true {\n    let x = 2\n    if true {\n        let x = 3\n"
            "        print(x)\n    }\n    print(x)\n}\nprint(x)\n"
        )
        assert run_source(source) == "3\n2\n1\n"

    def test_reassignment_inside_block_changes_inner(self) -> None:
        """Assigning to a shadowed name changes the inner variable only."""
        source = "let x = 1\nif true {\n    let x = 2\n    x = x + 1\n    print(x)\n}\nprint(x)\n"
        assert run_source(source) == "3\n1\n"

    def test_reassignment_without_let_changes_outer(self) -> None:
        """Without ``let``, assigning inside a block still changes the outer variable."""
        source = "let x = 1\nif true {\n    x = 2\n}\nprint(x)\n"
        assert run_source(source) == "2\n"

    def test_unpack_shadow(self) -> None:
        """``let a, b = ...`` inside a block shadows both names."""
        source = "let a = 1\nlet b = 2\nif true {\n    let a, b = [3, 4]\n    print(a + b)\n}\nprint(a + b)\n"
        assert run_source(source) == "7\n3\n"

    def test_const_shadow(self) -> None:
        """A ``const`` in a block can shadow an outer ``let``."""
        source = "let x = 1\nif true {\n    const x = 2\n    print(x)\n}\nprint(x)\n"
        assert run_source(source) == "2\n1\n"

    def test_list_comprehension_variable_shadows_outer(self) -> None:
        """A list comprehension's variable leaves an outer variable alone."""
        source = "let x = 7\nlet doubled = [x * 2 for x in [1, 2]]\nprint(doubled)\nprint(x)\n"
        assert run_source(source) == "[2, 4]\n7\n"

    def test_catch_variable_shadows_outer(self) -> None:
        """A ``catch`` variable with an outer name leaves the outer one alone."""
        source = (
            'let e = "outer"\ntry {\n    throw "boom"\n} catch e {\n    print(e)\n}\nprint(e)\n'
        )
        assert run_source(source) == "boom\nouter\n"

    def test_match_capture_shadows_outer(self) -> None:
        """A ``match`` capture with an outer name leaves the outer one alone."""
        source = "let v = 0\nmatch 5 {\n    case let v {\n        print(v)\n    }\n}\nprint(v)\n"
        assert run_source(source) == "5\n0\n"


class TestShadowingInFunctions:
    """Blocks inside a function body shadow the function's variables."""

    def test_if_block_in_function(self) -> None:
        """A block inside a function leaves the function's variable alone."""
        source = (
            "fn f() {\n    let y = 1\n    if true {\n        let y = 99\n        print(y)\n"
            "    }\n    print(y)\n}\nf()\n"
        )
        assert run_source(source) == "99\n1\n"

    def test_block_shadows_parameter(self) -> None:
        """A block can shadow a parameter."""
        source = (
            "fn f(n) {\n    while n > 0 {\n        let n = 0\n        print(n)\n        break\n"
            "    }\n    return n\n}\nprint(f(4))\n"
        )
        assert run_source(source) == "0\n4\n"

    def test_for_body_in_function(self) -> None:
        """A ``for`` body inside a function shadows the function's variable."""
        source = (
            "fn total() {\n    let sum = 0\n    let x = 100\n    for i in range(3) {\n"
            "        let x = i\n        sum = sum + x\n    }\n    return sum + x\n}\n"
            "print(total())\n"
        )
        assert run_source(source) == "103\n"

    def test_recursion_with_shadowing(self) -> None:
        """Shadowing still works when the function calls itself."""
        source = (
            "fn f(n) {\n    let x = n\n    if n > 0 {\n        let x = f(n - 1)\n"
            "        print(x)\n    }\n    return x\n}\nprint(f(2))\n"
        )
        assert run_source(source) == "0\n1\n2\n"

    def test_method_block_shadow(self) -> None:
        """A block inside a method shadows the method's variable."""
        source = (
            "class C {\n    fn m(self) {\n        let x = 1\n        if true {\n"
            "            let x = 2\n        }\n        return x\n    }\n}\nprint(C().m())\n"
        )
        assert run_source(source) == "1\n"

    def test_generator_block_shadow(self) -> None:
        """A block inside a generator shadows across a ``yield``."""
        source = (
            "fn gen() {\n    let x = 1\n    if true {\n        let x = 2\n        yield x\n"
            "    }\n    yield x\n}\nfor v in gen() {\n    print(v)\n}\n"
        )
        assert run_source(source) == "2\n1\n"


class TestClosuresCapturingBlockVariables:
    """Closures capture the variable they can see, inner or outer."""

    def test_closure_captures_inner_variable(self) -> None:
        """A closure made inside the block sees the inner variable."""
        source = (
            "fn make() {\n    let x = 1\n    let get = fn() { return x }\n    if true {\n"
            "        let x = 2\n        get = fn() { return x }\n    }\n    return get\n}\n"
            "let g = make()\nprint(g())\n"
        )
        assert run_source(source) == "2\n"

    def test_closure_captures_outer_variable(self) -> None:
        """A closure made before the block keeps seeing the outer variable."""
        source = (
            "fn make() {\n    let x = 1\n    let get = fn() { return x }\n    if true {\n"
            "        let x = 2\n        print(x)\n    }\n    return get\n}\n"
            "let g = make()\nprint(g())\n"
        )
        assert run_source(source) == "2\n1\n"

    def test_inner_function_block_does_not_change_captured(self) -> None:
        """A block in an inner function shadows a captured variable without changing it."""
        source = (
            "fn outer() {\n    let x = 1\n    fn inner() {\n        if true {\n"
            "            let x = 50\n            print(x)\n        }\n        return x\n    }\n"
            "    print(inner())\n    return x\n}\nprint(outer())\n"
        )
        assert run_source(source) == "50\n1\n1\n"

    def test_closure_keeps_block_variable_after_block(self) -> None:
        """A closure can still use a block variable after the block has ended."""
        source = (
            "fn make() {\n    let get = fn() { return 0 }\n    if true {\n"
            "        let secret = 42\n        get = fn() { return secret }\n    }\n"
            "    return get\n}\nlet g = make()\nprint(g())\n"
        )
        assert run_source(source) == "42\n"

    def test_counter_in_block(self) -> None:
        """A closure can change a shadowing block variable it captured."""
        source = (
            "fn make() {\n    let count = 100\n    let inc = fn() { return 0 }\n    if true {\n"
            "        let count = 0\n        inc = fn() {\n            count = count + 1\n"
            "            return count\n        }\n    }\n    inc()\n    print(count)\n"
            "    return inc\n}\nlet c = make()\nprint(c())\n"
        )
        assert run_source(source) == "100\n2\n"


class TestShadowingAndGlobals:
    """A function's block can shadow a top-level name without touching it."""

    def test_stdlib_constant_not_overwritten(self) -> None:
        """A block can shadow an imported constant and the constant comes back."""
        source = (
            'from "math" import pi\nlet r = 0\nif true {\n    let pi = 3\n    r = pi\n}\n'
            "print(r)\nprint(pi > 3)\n"
        )
        assert run_source_with_stdlib(source) == "3\ntrue\n"


class TestScopeRulesKept:
    """The analyzer's existing scope rules still hold."""

    def test_redeclare_in_same_block_rejected(self) -> None:
        """Two ``let`` of one name in the same block is still an error."""
        source = "let x = 1\nif true {\n    let x = 2\n    let x = 3\n}\n"
        with pytest.raises(SemanticError, match="Variable 'x' already declared"):
            analyze(source)

    def test_redeclare_at_top_level_rejected(self) -> None:
        """Two ``let`` of one name at the top level is still an error."""
        with pytest.raises(SemanticError, match="Variable 'x' already declared"):
            analyze("let x = 1\nlet x = 2\n")

    def test_block_variable_gone_after_block(self) -> None:
        """A block's own variable can't be used after the block."""
        with pytest.raises(SemanticError, match="Undeclared variable 'y'"):
            analyze("if true {\n    let y = 1\n}\nprint(y)\n")

    def test_const_shadow_still_constant(self) -> None:
        """A shadowing ``const`` can't be reassigned inside its block."""
        source = "let x = 1\nif true {\n    const x = 2\n    x = 3\n}\n"
        with pytest.raises(SemanticError, match="Cannot reassign constant 'x'"):
            analyze(source)

    def test_outer_let_reassignable_after_const_shadow(self) -> None:
        """After a ``const`` shadow ends, the outer ``let`` can be reassigned."""
        source = "let x = 1\nif true {\n    const x = 2\n}\nx = 5\nprint(x)\n"
        assert run_source(source) == "5\n"

    def test_errors_use_source_names(self) -> None:
        """Error messages name the variable as written, even when it shadows."""
        source = "let x = 1\nif true {\n    let x = 2\n    let x = 3\n}\n"
        with pytest.raises(SemanticError) as excinfo:
            analyze(source)
        assert "$" not in excinfo.value.message


LONG_CHAIN_BRANCHES = 600


class TestRenamingSafety:
    """Swapping in storage names keeps the rest of the program as it was."""

    def test_program_without_shadowing_is_unchanged(self) -> None:
        """A program with no shadowing comes back as the very same object."""
        tokens = Lexer("let x = 1\nif true {\n    let y = 2\n}\n").tokenize()
        program = Parser(tokens).parse()
        assert SemanticAnalyzer().analyze(program) is program

    def test_long_else_if_chain_with_shadowing(self) -> None:
        """A long ``else if`` chain with a shadowing block doesn't run out of stack."""
        branches = "".join(
            f"}} else if x == {n} {{\n    let x = {n}\n    print(x)\n"
            for n in range(1, LONG_CHAIN_BRANCHES)
        )
        source = f"let x = 5\nif x == 0 {{\n    print(0)\n{branches}}}\nprint(x)\n"
        assert run_source(source) == "5\n5\n"

    def test_repl_keeps_outer_value(self) -> None:
        """In the REPL, a block typed on one line leaves the outer variable alone."""
        out = StringIO()
        repl = Repl(output=out)
        repl.eval_line("let x = 1")
        repl.eval_line("if true { let x = 2 print(x) }")
        repl.eval_line("print(x)")
        assert out.getvalue() == "2\n1\n"
