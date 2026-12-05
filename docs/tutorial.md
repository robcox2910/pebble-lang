---
title: "Build your own programming language in Python, step by step"
description: "A hands-on tutorial: build a tiny programming language in plain Python, with a lexer that sorts characters into tokens, a parser that knows * comes before +, a tree-walking evaluator, variables and print."
---

# Build your own programming language, step by step

In this tutorial you'll write a tiny programming language from nothing,
in plain Python. There are no libraries and nothing to install. You need
Python 3.10 or newer and a text editor.

Your language is a very small slice of Pebble, so we'll call it Tiny
Pebble. It has whole numbers, the four sums `+`, `-`, `*` and `/`,
brackets, variables made with `let`, and `print`. Here's a Tiny Pebble
program, and every line of it is real Pebble too:

```
let width = 6
let height = 4
let area = width * height
print(area)
```

Pebble runs a program through a long assembly line of stages (see the
[home page](index.md)). Yours keeps the three that matter most:

1. A lexer sorts the characters of a line into tokens.
2. A parser arranges the tokens into a tree.
3. An evaluator walks the tree and works out the answer.

Make a new file called `tiny_pebble.py` and build it up as you go.

## Step 1: Sort the Characters Into Tokens

Think of the postal worker from the [lexer](concepts/lexer.md) page,
sorting a sack of letters into labelled bins. Your lexer reads a line
one character at a time, from left to right, and drops each piece into
a bin. A run of digits becomes an `INTEGER` token. A run of letters
becomes an `IDENTIFIER` (a name), unless the word is in `KEYWORDS`, in
which case it gets its own kind, like `LET`. Each symbol has a kind of
its own too, and spaces are skipped.

A token here is a tuple of three things: its kind, the text it came
from, and the column where it starts. The column is there so that
error messages can point at the exact spot. Anything the lexer doesn't
recognise raises a `PebbleError`, which carries a message and a column.

```python
KEYWORDS = {"let": "LET"}
SYMBOLS = {
    "+": "PLUS",
    "-": "MINUS",
    "*": "STAR",
    "/": "SLASH",
    "=": "EQUAL",
    "(": "LEFT_PAREN",
    ")": "RIGHT_PAREN",
}


class PebbleError(Exception):
    """A mistake in a Tiny Pebble line: what went wrong, and the column where it happened."""


def tokenize(line):
    """Sort the characters of one line into tokens: (kind, value, column) triples."""
    tokens = []
    i = 0
    while i < len(line):
        char = line[i]
        start = i
        if char == " ":
            i += 1
            continue
        if char.isdigit():
            while i < len(line) and line[i].isdigit():
                i += 1
            kind = "INTEGER"
        elif char.isalpha() or char == "_":
            while i < len(line) and (line[i].isalnum() or line[i] == "_"):
                i += 1
            kind = KEYWORDS.get(line[start:i], "IDENTIFIER")
        elif char in SYMBOLS:
            i += 1
            kind = SYMBOLS[char]
        else:
            raise PebbleError(f"Unexpected character {char!r}", i + 1)
        tokens.append((kind, line[start:i], start + 1))
    tokens.append(("EOF", "", len(line) + 1))
    return tokens
```

The last token is always `EOF`, short for "end of file". It's a marker
that says there's nothing left, so the parser never has to check
whether it has run off the end of the list.

Try it:

```python
for token in tokenize("let x = 2 + 3 * 4"):
    print(token)
try:
    tokenize("let x = 5 @ 3")
except PebbleError as error:
    print(error.args)
```

```text
('LET', 'let', 1)
('IDENTIFIER', 'x', 5)
('EQUAL', '=', 7)
('INTEGER', '2', 9)
('PLUS', '+', 11)
('INTEGER', '3', 13)
('STAR', '*', 15)
('INTEGER', '4', 17)
('EOF', '', 18)
("Unexpected character '@'", 11)
```

Pebble's own lexer gives exactly these kinds, values and columns for
this line, and it complains about the `@` at column 11 too.

## Step 2: Draw a Tree

A list of tokens is flat, and a flat list can't say which sum to do
first. In `2 + 3 * 4`, maths says you multiply before you add, so the
answer is 14. Working from left to right would give 20. A tree can show
the right order. The multiplication sits
lower down, and the lower parts of a tree get worked out first.

Each node of your tree is a tuple too. The first item names the kind
of node, using the same names as Pebble's [AST](concepts/ast.md):
`IntegerLiteral` for a number, `Identifier` for a name, `BinaryOp` for
two things joined by an operator, and `UnaryOp` for a minus sign in
front of something. Anything in the tuple that is itself a tuple is a
child node.

`draw` prints a tree with each node's children indented underneath it.
It shows the first thing after a node's kind, if that isn't a child,
and leaves out anything else, such as the column a name was found at.

```python
def draw(node, indent=""):
    """Print a tree one node per line, with each node's children indented under it."""
    kind, *parts = node
    label = "" if isinstance(parts[0], tuple) else f" {parts[0]}"
    print(indent + kind + label)
    for part in parts:
        if isinstance(part, tuple):
            draw(part, indent + "    ")
```

Try it on a tree built by hand for `2 + 3 * 4`:

```python
tree = (
    "BinaryOp",
    "+",
    ("IntegerLiteral", 2),
    ("BinaryOp", "*", ("IntegerLiteral", 3), ("IntegerLiteral", 4)),
)
draw(tree)
```

```text
BinaryOp +
    IntegerLiteral 2
    BinaryOp *
        IntegerLiteral 3
        IntegerLiteral 4
```

## Step 3: A Parser That Knows * Comes Before +

Building trees by hand is slow work, so the parser builds them for you,
like the grammar teacher on the [parser](concepts/parser.md) page who
diagrams a sentence.

Yours is a recursive-descent parser: one method for each rule of the
grammar, and the methods call each other. There are three rules, from
loosest to tightest:

- An expression is one or more terms joined by `+` or `-`.
- A term is one or more factors joined by `*` or `/`.
- A factor is a number, a name, a minus sign in front of a factor, or a
  whole expression in brackets.

Because `expression` asks `term` for each of its pieces, the `*` and `/`
inside a term are already wrapped up in their own little tree before
`+` gets to see them. That's how multiplication ends up lower down.
Each `while` loop folds the tree to the left as it goes, so
`10 - 3 - 2` means `(10 - 3) - 2`. And when `factor` finds a bracket, it
starts again from the top with `expression`, which is why brackets beat
everything else.

`peek` looks at the next token's kind without using it up. `take` uses
up the next token, but only if it's the kind the parser expects;
otherwise it raises a `PebbleError` that says what it wanted.

```python
class Parser:
    """Arrange a line's tokens into a tree, with one method for each rule of the grammar."""

    def __init__(self, tokens):
        self.tokens = tokens
        self.position = 0  # which token we're looking at

    def peek(self):
        """Return the kind of the next token without using it up."""
        return self.tokens[self.position][0]

    def take(self, kind):
        """Use up the next token, which must be of the given kind, and return its text."""
        found, value, column = self.tokens[self.position]
        if found != kind:
            raise PebbleError(f"Expected {kind} but found {found}", column)
        self.position += 1
        return value

    def expression(self):
        """Parse a sum: terms joined by + or -. These bind loosest, so they end up on top."""
        node = self.term()
        while self.peek() in ("PLUS", "MINUS"):
            symbol = self.take(self.peek())
            node = ("BinaryOp", symbol, node, self.term())
        return node

    def term(self):
        """Parse a product: factors joined by * or /. These bind tighter than + and -."""
        node = self.factor()
        while self.peek() in ("STAR", "SLASH"):
            symbol = self.take(self.peek())
            node = ("BinaryOp", symbol, node, self.factor())
        return node

    def factor(self):
        """Parse the smallest pieces: a number, a name, a minus sign or a bracketed expression."""
        kind, _, column = self.tokens[self.position]
        if kind == "INTEGER":
            return ("IntegerLiteral", int(self.take("INTEGER")))
        if kind == "IDENTIFIER":
            return ("Identifier", self.take("IDENTIFIER"), column)
        if kind == "MINUS":
            return ("UnaryOp", self.take("MINUS"), self.factor())
        if kind == "LEFT_PAREN":
            self.take("LEFT_PAREN")
            node = self.expression()
            self.take("RIGHT_PAREN")
            return node
        raise PebbleError(f"Expected expression but found {kind}", column)
```

Try it on the same sum, then with brackets, then with a bracket
missing:

```python
draw(Parser(tokenize("2 + 3 * 4")).expression())
draw(Parser(tokenize("(2 + 3) * 4")).expression())
try:
    Parser(tokenize("(2 + 3 * 4")).expression()
except PebbleError as error:
    print(error.args)
```

```text
BinaryOp +
    IntegerLiteral 2
    BinaryOp *
        IntegerLiteral 3
        IntegerLiteral 4
BinaryOp *
    BinaryOp +
        IntegerLiteral 2
        IntegerLiteral 3
    IntegerLiteral 4
('Expected RIGHT_PAREN but found EOF', 11)
```

The first tree is the one you built by hand. In the second, the
brackets pulled `+` down below `*`, so the addition happens first.

## Step 4: Work Out the Answer

Now walk the tree. `evaluate` looks at a node's kind. A number is just
its value. A name is looked up in `variables`, a dictionary from names
to values. For an operator, it works out both children first, then
uses `OPERATIONS` to look up what the symbol means. Because the
children are always answered before their parent, the deepest parts
of the tree are done first, exactly as the tree says.

```python
OPERATIONS = {
    "+": lambda left, right: left + right,
    "-": lambda left, right: left - right,
    "*": lambda left, right: left * right,
    "/": lambda left, right: left / right,
}


def evaluate(node, variables):
    """Work out the value of an expression tree, answering the children before their parent."""
    kind = node[0]
    if kind == "IntegerLiteral":
        return node[1]
    if kind == "Identifier":
        name, column = node[1], node[2]
        if name not in variables:
            raise PebbleError(f"Undeclared variable {name!r}", column)
        return variables[name]
    if kind == "UnaryOp":
        return -evaluate(node[2], variables)
    left = evaluate(node[2], variables)
    right = evaluate(node[3], variables)
    return OPERATIONS[node[1]](left, right)
```

Try it:

```python
for source in ["2 + 3 * 4", "(2 + 3) * 4", "10 - 3 - 2", "-24 / 5"]:
    print(source, "=", evaluate(Parser(tokenize(source)).expression(), {}))
print(evaluate(Parser(tokenize("x * x")).expression(), {"x": 7}))
```

```text
2 + 3 * 4 = 14
(2 + 3) * 4 = 20
10 - 3 - 2 = 5
-24 / 5 = -4.8
49
```

`/` always gives a decimal answer, like Pebble's `/` does, so
`-24 / 5` is `-4.8`.

## Step 5: Statements, and Running a Whole Program

So far you've only had expressions, which give an answer. A statement
does something instead, like an instruction on a to-do list (see
[statements](concepts/statements.md)). Tiny Pebble has two:

- `let name = expression` works out the expression and keeps the
  answer in a variable. It's like writing a label on a box and putting
  the answer inside.
- `print(expression)` works out the expression and prints it.

Add a `statement` method to `Parser`. It peeks at the first token to
decide which kind of line it's reading, like Pebble's parser does. In
Pebble, `print` isn't a keyword; the lexer sorts it as an
`IDENTIFIER`, so the parser checks the word itself. After the
statement there must be nothing left on the line but `EOF`.

<!-- fmt:off -->
```python
    def statement(self):
        """Parse a whole line: either `let name = expression` or `print(expression)`."""
        kind, value, column = self.tokens[self.position]
        if kind == "LET":
            self.take("LET")
            name = self.take("IDENTIFIER")
            self.take("EQUAL")
            node = ("Assignment", name, self.expression())
        elif value == "print":
            self.take("IDENTIFIER")
            self.take("LEFT_PAREN")
            node = ("PrintStatement", self.expression())
            self.take("RIGHT_PAREN")
        else:
            raise PebbleError("Expected 'let' or 'print'", column)
        self.take("EOF")
        return node
```
<!-- fmt:on -->

`run` takes a whole program, skips blank lines, and sends each line
through all three stages: tokens, then a tree, then the answer. One
dictionary of variables lasts for the whole program, so a `let` on one
line can be used on the next.

If anything goes wrong, `run` prints the line with a `^` under the
column where the problem is, then the message, and stops. That's the
same layout Pebble uses for its own [error messages](concepts/errors.md).

```python
def run(program):
    """Run a Tiny Pebble program line by line, stopping at the first mistake."""
    variables = {}
    for number, line in enumerate(program.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            statement = Parser(tokenize(line)).statement()
            if statement[0] == "Assignment":
                variables[statement[1]] = evaluate(statement[2], variables)
            else:
                print(evaluate(statement[1], variables))
        except PebbleError as error:
            message, column = error.args
            print(f"{number} | {line}")
            print(" " * (len(str(number)) + 2 + column) + "^")
            print(message)
            return
```

Try it. First the tree for a `let` line, then a little program, then a
line with a mistake:

```python
draw(Parser(tokenize("let x = 2 + 3 * 4")).statement())
run("let x = 2 + 3 * 4\nprint(x)\nprint(x * 2)")
run("print(1 + )")
```

```text
Assignment x
    BinaryOp +
        IntegerLiteral 2
        BinaryOp *
            IntegerLiteral 3
            IntegerLiteral 4
14
28
1 | print(1 + )
              ^
Expected expression but found RIGHT_PAREN
```

## The Whole Program

Here's everything together, with a demo at the bottom. Save it as
`tiny_pebble.py` and run `python tiny_pebble.py`:

<!-- tutorial:program:start -->
```python
KEYWORDS = {"let": "LET"}
SYMBOLS = {
    "+": "PLUS",
    "-": "MINUS",
    "*": "STAR",
    "/": "SLASH",
    "=": "EQUAL",
    "(": "LEFT_PAREN",
    ")": "RIGHT_PAREN",
}


class PebbleError(Exception):
    """A mistake in a Tiny Pebble line: what went wrong, and the column where it happened."""


def tokenize(line):
    """Sort the characters of one line into tokens: (kind, value, column) triples."""
    tokens = []
    i = 0
    while i < len(line):
        char = line[i]
        start = i
        if char == " ":
            i += 1
            continue
        if char.isdigit():
            while i < len(line) and line[i].isdigit():
                i += 1
            kind = "INTEGER"
        elif char.isalpha() or char == "_":
            while i < len(line) and (line[i].isalnum() or line[i] == "_"):
                i += 1
            kind = KEYWORDS.get(line[start:i], "IDENTIFIER")
        elif char in SYMBOLS:
            i += 1
            kind = SYMBOLS[char]
        else:
            raise PebbleError(f"Unexpected character {char!r}", i + 1)
        tokens.append((kind, line[start:i], start + 1))
    tokens.append(("EOF", "", len(line) + 1))
    return tokens


def draw(node, indent=""):
    """Print a tree one node per line, with each node's children indented under it."""
    kind, *parts = node
    label = "" if isinstance(parts[0], tuple) else f" {parts[0]}"
    print(indent + kind + label)
    for part in parts:
        if isinstance(part, tuple):
            draw(part, indent + "    ")


class Parser:
    """Arrange a line's tokens into a tree, with one method for each rule of the grammar."""

    def __init__(self, tokens):
        self.tokens = tokens
        self.position = 0  # which token we're looking at

    def peek(self):
        """Return the kind of the next token without using it up."""
        return self.tokens[self.position][0]

    def take(self, kind):
        """Use up the next token, which must be of the given kind, and return its text."""
        found, value, column = self.tokens[self.position]
        if found != kind:
            raise PebbleError(f"Expected {kind} but found {found}", column)
        self.position += 1
        return value

    def expression(self):
        """Parse a sum: terms joined by + or -. These bind loosest, so they end up on top."""
        node = self.term()
        while self.peek() in ("PLUS", "MINUS"):
            symbol = self.take(self.peek())
            node = ("BinaryOp", symbol, node, self.term())
        return node

    def term(self):
        """Parse a product: factors joined by * or /. These bind tighter than + and -."""
        node = self.factor()
        while self.peek() in ("STAR", "SLASH"):
            symbol = self.take(self.peek())
            node = ("BinaryOp", symbol, node, self.factor())
        return node

    def factor(self):
        """Parse the smallest pieces: a number, a name, a minus sign or a bracketed expression."""
        kind, _, column = self.tokens[self.position]
        if kind == "INTEGER":
            return ("IntegerLiteral", int(self.take("INTEGER")))
        if kind == "IDENTIFIER":
            return ("Identifier", self.take("IDENTIFIER"), column)
        if kind == "MINUS":
            return ("UnaryOp", self.take("MINUS"), self.factor())
        if kind == "LEFT_PAREN":
            self.take("LEFT_PAREN")
            node = self.expression()
            self.take("RIGHT_PAREN")
            return node
        raise PebbleError(f"Expected expression but found {kind}", column)

    def statement(self):
        """Parse a whole line: either `let name = expression` or `print(expression)`."""
        kind, value, column = self.tokens[self.position]
        if kind == "LET":
            self.take("LET")
            name = self.take("IDENTIFIER")
            self.take("EQUAL")
            node = ("Assignment", name, self.expression())
        elif value == "print":
            self.take("IDENTIFIER")
            self.take("LEFT_PAREN")
            node = ("PrintStatement", self.expression())
            self.take("RIGHT_PAREN")
        else:
            raise PebbleError("Expected 'let' or 'print'", column)
        self.take("EOF")
        return node


OPERATIONS = {
    "+": lambda left, right: left + right,
    "-": lambda left, right: left - right,
    "*": lambda left, right: left * right,
    "/": lambda left, right: left / right,
}


def evaluate(node, variables):
    """Work out the value of an expression tree, answering the children before their parent."""
    kind = node[0]
    if kind == "IntegerLiteral":
        return node[1]
    if kind == "Identifier":
        name, column = node[1], node[2]
        if name not in variables:
            raise PebbleError(f"Undeclared variable {name!r}", column)
        return variables[name]
    if kind == "UnaryOp":
        return -evaluate(node[2], variables)
    left = evaluate(node[2], variables)
    right = evaluate(node[3], variables)
    return OPERATIONS[node[1]](left, right)


def run(program):
    """Run a Tiny Pebble program line by line, stopping at the first mistake."""
    variables = {}
    for number, line in enumerate(program.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            statement = Parser(tokenize(line)).statement()
            if statement[0] == "Assignment":
                variables[statement[1]] = evaluate(statement[2], variables)
            else:
                print(evaluate(statement[1], variables))
        except PebbleError as error:
            message, column = error.args
            print(f"{number} | {line}")
            print(" " * (len(str(number)) + 2 + column) + "^")
            print(message)
            return


if __name__ == "__main__":
    run(
        "let width = 6\n"
        "let height = 4\n"
        "let area = width * height\n"
        "print(area)\n"
        "print(area - (width + height) * 2)\n"
        "print(-area / 5)\n"
        "print(are + 1)\n"
        "print(area)\n"
    )
```
<!-- tutorial:program:end -->

<!-- tutorial:output:start -->
```text
24
4
-4.8
7 | print(are + 1)
          ^
Undeclared variable 'are'
```
<!-- tutorial:output:end -->

The first six lines ran, and the three `print` lines showed their
answers. Line 7 has a typo,
`are` instead of `area`, so `run` pointed at it and stopped, and the
last line never ran. Pebble would catch that typo too, but earlier: its
[semantic analyzer](concepts/analyzer.md) checks every name before the
program starts, so Pebble wouldn't print anything at all.

## Make It Better

Your language works, but Pebble does a lot more. Here are some things
to try, with the Pebble pages that show how it does them:

- Try `print(1 / 0)`. Your language stops with a Python error, but
  Pebble points at the `/` and says `Division by zero`. Add a check to
  `evaluate`. See the [VM](concepts/vm.md) page for where Pebble's
  runtime errors come from.
- Add `**`, comparisons like `<` and `==`, and `and`/`or`. Each new
  level of priority needs another rule in the parser. Pebble has a dozen
  levels, so it uses Pratt parsing, which handles them all in one loop.
  See [parser](concepts/parser.md) and [operators](concepts/operators.md).
- Add strings, decimals and `true`/`false`. See [tokens](concepts/tokens.md)
  and [types](concepts/types.md).
- Let a variable change with `x = x + 1`, and add `if`, `while` and
  `for` with blocks in curly braces. See
  [statements](concepts/statements.md).
- Catch mistakes before anything runs: names that were never declared,
  a `let` for the same name twice. See
  [semantic analysis](concepts/analyzer.md).
- Instead of walking the tree every time, turn it into a list of simple
  numbered instructions and run those on a stack. That's what Pebble
  does. See [compiler](concepts/compiler.md), [VM](concepts/vm.md) and
  [optimizer](concepts/optimizer.md).
- Make functions with `fn` and `return`. See
  [functions](concepts/functions.md).
- Type lines in one at a time and see each answer straight away. See
  [REPL](concepts/repl.md).

Or install Pebble and compare it with yours:
`pip install fromscratch-pebble`.

<!-- series:next-tutorial:start -->
## What's Next

Want to go deeper? The [Pebble docs](index.md) explain every idea from this tutorial in more detail and show what the full project can do.

Next tutorial: [PyDB](https://robcox2910.github.io/pydb/tutorial/): you'll build a table of trading cards you can add to, search with WHERE, and speed up with an index.

Or pick any other tutorial from the [Build It Yourself](https://robcox2910.github.io/tutorials/) page. Each one stands on its own, so you can start wherever you like.
<!-- series:next-tutorial:end -->
