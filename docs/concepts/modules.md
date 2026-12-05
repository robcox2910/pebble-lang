---
title: "Modules: sharing code between files"
description: "How Pebble's import and from ... import share functions, structs and classes between .pbl files, and how the resolver finds and checks them."
---

# Modules

## The Sharing Machine

Imagine you and your friends each have a toolbox. Every time you
start a new project, you don't buy a brand-new set of hammers, saws,
and screwdrivers -- you borrow the tools you need from a friend's
toolbox. That way, everyone builds their own tools once, and the
whole group benefits.

A **module** in Pebble is like a friend's toolbox. It's a `.pbl`
file full of functions and structs that you can borrow into your
own program.

## Why Modules?

Without modules, every program would have to contain *everything* it
needs. If you wrote a handy `add` function in one project and wanted
to use it in another, you'd have to copy-paste it. That leads to:

- **Repetition** -- the same code in ten different files.
- **Mistakes** -- fix a bug in one copy but forget the other nine.
- **Messiness** -- one giant file that's hard to read.

Modules solve all three problems. Write it once, import it anywhere.

## Importing Everything

Use `import` followed by a path in quotes:

```pebble
import "helpers.pbl"

print(add(1, 2))   # 3
```

This brings in *every* function, struct, and class that `helpers.pbl`
defines. It's the easiest way to grab a whole toolbox at once.

## Importing Specific Names

If you only need a few tools, use `from ... import`:

```pebble
from "helpers.pbl" import add, multiply

print(add(2, multiply(3, 4)))   # 14
```

Names you don't list stay out of your program. This is like saying
"I only need the hammer and the tape measure, thanks."

## What Gets Imported

Only **definitions** travel between files:

- `fn` function definitions
- `struct` struct definitions
- `class` class definitions
- `enum` enum definitions

Executable statements like `print(...)`, `let x = ...`, or loops
do **not** run when you import a module. The module's code is read
for its blueprints, not executed line by line.

```pebble
# noisy.pbl
print("I am noisy!")       # this does NOT execute during import
fn quiet() { return 0 }   # this IS available to importers
```

Because a module's `let` lines never run, its top-level variables never
get a value. So a module function can't use one: Pebble stops at the
`import` and tells you why, instead of letting the function fail later.

```pebble
# prices.pbl
let rate = 2

fn cost(n) {
    return n * rate
}
```

```pebble
import "prices.pbl"
print(cost(3))
# Error: Function 'cost' in module 'prices.pbl' uses the top-level variable
# 'rate', but a module's top-level code doesn't run when it is imported
```

Pass the value in as a parameter instead (`fn cost(n, rate)`), or put the
function in your main program, where top-level variables work as usual
(see [Functions](functions.md#using-variables-from-outside-globals)).

A module function *can* use anything else from its own file -- other
functions, structs, classes, enums -- and any stdlib names the module
imported itself. It always gets its own module's names, never a variable
of the same name in the file that imported it:

```pebble
# shapes.pbl
from "math" import pi

fn circle_area(r) {
    return pi * r * r
}
```

```pebble
import "shapes.pbl"
print(circle_area(1))   # 3.141592653589793
```

## File Paths

Import paths are **strings** that point to `.pbl` files. They are
resolved relative to the file that contains the `import`:

```pebble
import "math.pbl"           # same directory
import "lib/utils.pbl"      # subdirectory called lib
```

## Creating a Module

Any `.pbl` file is automatically a module. Just write functions and
structs:

```pebble
# geometry.pbl

struct Point { x, y }

fn distance(p) {
    return (p.x ** 2 + p.y ** 2) ** 0.5
}
```

Then another file can import it:

```pebble
import "geometry.pbl"

let p = Point(3, 4)
print(distance(p))   # 5.0
```

## Nested Imports

Modules can import other modules. If `a.pbl` imports `b.pbl`, and
`b.pbl` imports `c.pbl`, everything works automatically:

```pebble
# c.pbl
fn base() { return 1 }

# b.pbl
import "c.pbl"
fn mid() { return base() + 10 }

# a.pbl
import "b.pbl"
fn top() { return mid() + 100 }
```

```pebble
import "a.pbl"
print(top())   # 111
```

Pebble handles the chain for you and never compiles the same module
twice.

## Built-in Modules

Not every module is a `.pbl` file. Pebble comes with two **built-in
modules** that are always available to import — no file needed:

- **`"math"`** — numeric functions like `sqrt`, `abs`, `floor`, and
  constants like `pi` and `e`
- **`"io"`** — the `input()` function for reading from the keyboard

```pebble
import "math"
print(sqrt(16))   # 4.0
print(pi)         # 3.141592653589793
```

```pebble
from "io" import input
let name = input("Name? ")
print("Hi, " + name)
```

These use exactly the same `import` / `from ... import` syntax as
file modules. The resolver checks for built-in module names first;
if there's no match, it looks for a `.pbl` file.

See [Standard Library](stdlib.md) for the full list of built-in
module functions and constants.

## Import Rules

1. **Imports must come first.** All `import` and `from ... import`
   lines must appear at the very top of your file, before any other
   statements.

2. **No circular imports.** If `a.pbl` imports `b.pbl`, then `b.pbl`
   cannot import `a.pbl` (directly or through a chain). Pebble
   detects this and reports an error.

3. **No `export` keyword.** Every top-level `fn`, `struct`, `class` and
   `enum` is automatically available to importers.

4. **Imported names go into your scope.** There are no namespaces
   (separate boxes of names, like Python's `math.sqrt`) or prefixes -- `add` from `math.pbl` is just called `add`.

## Error Cases

Pebble catches import problems early:

```
# File not found
import "nonexistent.pbl"
# Error: Module 'nonexistent.pbl' not found

# Circular import
# a.pbl imports b.pbl, b.pbl imports a.pbl
# Error: Circular import detected: 'a.pbl'

# Name not exported
from "math.pbl" import multiply
# Error: Module 'math.pbl' does not export 'multiply'

# Import after code
let x = 1
import "math.pbl"
# Error: Imports must appear at the top of the file
```

## Practical Examples

### Helper Library

```pebble
# helpers.pbl
fn add(a, b) { return a + b }
fn sub(a, b) { return a - b }
fn mul(a, b) { return a * b }
```

```pebble
from "helpers.pbl" import add, mul
print(add(2, mul(3, 4)))   # 14
```

### Geometry with Structs

```pebble
# geometry.pbl
struct Point { x, y }

fn distance(p) {
    return (p.x ** 2 + p.y ** 2) ** 0.5
}

fn translate(p, dx, dy) {
    return Point(p.x + dx, p.y + dy)
}
```

```pebble
import "geometry.pbl"

let p = Point(3, 4)
print(distance(p))            # 5.0
let moved = translate(p, 1, 1)
print(moved)                   # Point(x=4, y=5)
```

## How It Works Under the Hood

When Pebble sees an `import` statement, here's what happens at
compile time (before any code runs):

```mermaid
flowchart TD
    A["import \"math.pbl\""] --> B[Resolve path relative to current file]
    B --> C{Already compiled?}
    C -- Yes --> D[Use cached result]
    C -- No --> E{Circular?}
    E -- Yes --> F[Error: circular import]
    E -- No --> G[Read file]
    G --> H[Lex → Parse → Resolve nested imports → Analyze → Compile]
    H --> I[Extract exported fn/struct names]
    I --> J[Cache result]
    J --> K[Register names in importer's scope]
    K --> L[Merge all functions/structs into CompiledProgram]
```

The key insight: no new bytecode opcodes are needed. The resolver
compiles each module independently, extracts its function and struct
definitions, and merges them into the importing program's
`CompiledProgram`. At runtime (while the program runs), calling an imported function is
exactly like calling a local one -- the VM doesn't know the
difference.

## Summary

| Syntax | What it does |
| --- | --- |
| `import "path.pbl"` | Bring in all functions, structs, classes, and enums from a file module |
| `from "path.pbl" import name` | Bring in specific names only |
| `import "math"` / `import "io"` | Import a built-in stdlib module |
| `fn` / `struct` in a module | Automatically available to importers |
| `print(...)` in a module | Does NOT execute during import |
| A module function using the module's own `let` variable | Import error (that `let` never runs) |
| Relative paths | Resolved from the importing file's directory |
| Built-in module names | Checked before file lookup (`"math"`, `"io"`) |
| Circular imports | Detected and reported as an error |
| Caching | Each module is compiled at most once |

## What's Next

[Using Pebble from Python](using-pebble-from-python.md) shows how to run Pebble programs from your own Python code.
