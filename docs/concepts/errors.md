---
title: "Error messages that point at the mistake"
description: "How Pebble's error messages show the line, the column and a caret under the mistake, and which part of the compiler raises each kind of error."
---

# Error Messages

## Why Do Errors Matter?

Imagine you're doing a maths test and your teacher marks one answer wrong --
but doesn't tell you *which* question, *which* part, or *what* went wrong.
Frustrating, right?

A good compiler is like a helpful teacher. When something goes wrong, it
doesn't just say "Error!" -- it circles the exact mistake on your homework,
underlines the word, and explains what it expected instead.

## The Pebble Error System

Pebble has a family of error types, one for each stage of the compiler:

| Error Type | When It Happens | Example |
|------------|----------------|---------|
| **LexerError** | Scanning characters | Unterminated string `"hello` |
| **ParseError** | Arranging tokens into a tree | Missing closing `)` |
| **SemanticError** | Checking the tree for logic mistakes | Using a variable that doesn't exist |
| **PebbleRuntimeError** | Running the [bytecode](compiler.md) (the numbered instructions) | Dividing by zero |
| **PebbleImportError** | Loading a module | File not found, circular import |

All of them are part of the same family: each one is a kind of `PebbleError`,
the way a robin and a sparrow are both kinds of bird. (Programmers say they
*inherit* from `PebbleError`.) So the compiler can catch *any* Pebble error
when it needs to.

## Anatomy of an Error

Every Pebble error carries three pieces of information:

1. **Message** -- What went wrong, in plain English
2. **Line** -- Which line of your code has the problem
3. **Column** -- Which column (character position) on that line

If the mistake is in a file you [imported](modules.md), the error also
remembers that file's name (its `module`), because the line and column
are in that file, not in yours.

## The Caret Pointer

When Pebble reports an error, it shows you the broken line from your source
code and draws a little arrow (`^`) pointing to the exact spot:

```
1 | let x = @
            ^
Unexpected character '@'
```

This is like a teacher using a red pen to circle the mistake. You don't have to
hunt through your whole program -- the compiler shows you right where to look.

Here's one from line 3 of a longer program:

```
3 | print(x + )
              ^
Unexpected token ')'
```

When the mistake is in an imported file, the first line names the file
and the line shown comes from that file:

```
In settings.pbl:
3 | let ratio = width / hieght
                        ^
Undeclared variable 'hieght'
```

## Collecting Multiple Errors

Some compilers stop at the first error they find. That's like a teacher who
reads one sentence of your essay, finds a spelling mistake, and hands it
straight back without reading the rest.

Pebble has a tool for the other way of working, called **ErrorCollector**.
It is a box you can drop several errors into, then print them all at once.
That way, you could fix several mistakes in one go instead of playing
whack-a-mole -- fix one, run again, find the next, fix it, run again...

The `pebble` command itself still stops at the first error it finds. You can
try the collector from Python:

```python
from pebble.errors import ErrorCollector, LexerError, ParseError

source = "let x = @\nlet y = 2\nprint(y\n"
errors = ErrorCollector()
errors.add(LexerError("Unexpected character '@'", line=1, column=9))
errors.add(ParseError("Expected ')' after print argument", line=3, column=8))
print(errors.format_all(source))
```

This prints:

```
1 | let x = @
            ^
Unexpected character '@'

3 | print(y
           ^
Expected ')' after print argument
```

Two errors, reported together, with a blank line between them.

## Summary

| Concept | Analogy |
|---------|---------|
| Error message | A teacher circling mistakes on your homework |
| Line & column | "Page 3, second paragraph, fifth word" |
| Caret pointer | A red arrow drawn under the mistake |
| ErrorCollector | A box that holds several mistakes so they can be marked at once |

## What's Next

Now the tokens get built into something bigger. [The Abstract Syntax Tree](ast.md) is the tree-shaped model the parser makes from them.
