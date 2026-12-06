---
title: "Modules: sharing code between files"
description: "How Pebble's import and from ... import share functions, structs, classes and variables between .pbl files, how a module's code runs once when it is first imported, and how the resolver finds and checks modules."
---

# Modules

## The Sharing Machine

Imagine you and your friends each have a toolbox. Every time you
start a new project, you don't buy a brand-new set of hammers, saws,
and screwdrivers -- you borrow the tools you need from a friend's
toolbox. That way, everyone builds their own tools once, and the
whole group benefits.

A **module** in Pebble is like a friend's toolbox. It's a `.pbl`
file full of functions, structs and variables that you can borrow
into your own program.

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

This brings in *every* function, struct, class, enum and top-level
variable that `helpers.pbl` defines. It's the easiest way to grab a
whole toolbox at once.

## Importing Specific Names

If you only need a few tools, use `from ... import`:

```pebble
from "helpers.pbl" import add, multiply

print(add(2, multiply(3, 4)))   # 14
```

Names you don't list stay out of your program. This is like saying
"I only need the hammer and the tape measure, thanks."

## What Gets Imported

These travel from a module into the file that imports it:

- `fn` function definitions
- `struct` struct definitions
- `class` class definitions
- `enum` enum definitions
- `let` and `const` variables written at the top of the module (not
  inside a function, loop or `if`)

## A Module Runs Once, When You First Import It

Opening a new toolbox for the first time means unpacking it: setting
out the tools and filling up anything that needs filling. Pebble does
the same with a module. The **first** time a module is imported, Pebble
runs the module's top-level code from top to bottom, just like it runs
your own program. Then it carries on with the file that imported it.

```pebble
# noisy.pbl
print("Setting up noisy.pbl")

fn quiet() {
    return 0
}
```

```pebble
import "noisy.pbl"

print("Hello from main")
print(quiet())
```

```
Setting up noisy.pbl
Hello from main
0
```

The module's `print` ran at the `import`, before `print("Hello from
main")`. Its `let` and `const` lines run too, so its variables get their
values, and its functions can use them:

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
print(rate)
```

```
6
2
```

### Only Once, However Many Imports

If two modules both import the same module, it is still set up only
once, and everyone shares it. Here a counter is shared by a red button
and a blue button:

```pebble
# counter.pbl
print("Setting up the counter")
let count = 0

fn tick() {
    count = count + 1
    return count
}
```

```pebble
# red.pbl
import "counter.pbl"

fn red_button() {
    return tick()
}
```

```pebble
# blue.pbl
import "counter.pbl"

fn blue_button() {
    return tick()
}
```

```pebble
import "red.pbl"
import "blue.pbl"

print(red_button())
print(blue_button())
print(red_button())
```

```
Setting up the counter
1
2
3
```

"Setting up the counter" appears once, and both buttons add to the same
`count`. Pebble remembers every module it has already set up (in the
REPL too, from one line to the next), so importing it again just hands
back the same module. You can even import the same file twice in one
program, or use `import` and `from ... import` on it together; the
second import runs nothing and gives you the very same names:

```pebble
import "counter.pbl"
import "counter.pbl"
from "counter.pbl" import tick

print(tick())
```

```
Setting up the counter
1
```

Two *different* files that both define a `tick` still clash, though:
Pebble can't tell which one you mean, so it says "Function 'tick'
already defined".

### An Imported Variable Is a Copy of the Name

When you import a variable, your file gets its **own** name for the
value the variable had at the moment of the import. This is exactly how
Python's `from ... import` works. If the module's functions later change
the module's variable, your copy doesn't follow:

```pebble
import "counter.pbl"

tick()
tick()
print(count)
print(tick())
```

```
Setting up the counter
0
3
```

`count` is still `0` in this file, but the counter itself has moved on,
so the third `tick()` returns `3`. To see the module's current value, ask
the module: give it a function that returns it. (A list is different: a
list you import is the very same list the module has, so if the module
`push`es onto it, you see the new item.)

You can reassign an imported `let` variable in your own file; that only
changes your copy, never the module's. An imported `const` stays
constant, so reassigning it is an error, just as in the module itself.

```pebble
import "prices.pbl"

rate = 10
print(rate)
print(cost(3))
```

```
10
6
```

A module function can use anything from its own file -- its variables,
other functions, structs, classes, enums -- and any stdlib names the
module imported itself. It always gets its own module's names, never a
variable of the same name in the file that imported it:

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

```pebble
from "prices.pbl" import cost

let rate = 100
print(cost(3))   # 6 -- cost uses prices.pbl's rate, not this one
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
twice. When `a.pbl` is imported, it first imports `b.pbl`, which first
imports `c.pbl`, so their top-level code runs innermost first: `c.pbl`,
then `b.pbl`, then `a.pbl`, then your program carries on.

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
   detects this before anything runs and reports an error that names
   the whole loop. (Python lets you do this and hands you a
   half-set-up module; Pebble keeps things simple and says no.)

3. **No `export` keyword.** Every top-level `fn`, `struct`, `class`,
   `enum`, `let` and `const` is automatically available to importers.
   A name you import can't also be declared with `let` in your file --
   that's the "already declared" error you'd get for any duplicate.

4. **Imported names go into your scope.** There are no namespaces
   (separate boxes of names, like Python's `math.sqrt`) or prefixes -- `add` from `math.pbl` is just called `add`.

## Error Cases

Pebble catches import problems early:

```
# File not found
import "nonexistent.pbl"
# Error: Module 'nonexistent.pbl' not found

# Name not exported
from "math.pbl" import multiply
# Error: Module 'math.pbl' does not export 'multiply'

# Import after code
let x = 1
import "math.pbl"
# Error: Imports must appear at the top of the file
```

A circular import is reported at the `import` line that closes the
loop. Say `farm.pbl` imports `chicken.pbl`, `chicken.pbl` imports
`eggs.pbl`, and `eggs.pbl` imports `chicken.pbl` again. Running
`pebble farm.pbl` shows:

```
In eggs.pbl:
1 | import "chicken.pbl"
    ^
Circular import: chicken.pbl -> eggs.pbl -> chicken.pbl
```

The first line names the file, and the line shown is from that file:
`eggs.pbl`'s `import "chicken.pbl"` is the one that goes back to a file
already being imported, so that is the line to change.

Pebble checks a module's code before anything runs, just like your own
file. If it finds a mistake there (a typo in a name, a missing bracket),
the error names the module's file and shows the module's own line:

```pebble
# settings.pbl
let width = 10
let height = 0
let ratio = width / hieght
```

```pebble
import "settings.pbl"

print(ratio)
```

```
In settings.pbl:
3 | let ratio = width / hieght
                        ^
Undeclared variable 'hieght'
```

A mistake in a module's own code that only shows up when its code runs
happens at the import. The error names the module's file, so you know which file the
line number belongs to:

```pebble
# settings.pbl
let width = 10
let height = 0
let ratio = width / height
```

```pebble
import "settings.pbl"

print(ratio)
```

```
Traceback (most recent call last):
  line 1, in <main>
Error: Division by zero at line 3, column 19 in settings.pbl
```

Line 1 of your program (the `import`) ran `settings.pbl`, and the
division on line 3 of `settings.pbl` went wrong.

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

Importing happens in two halves. At compile time (before any code
runs), the **resolver** finds and checks every module:

```mermaid
flowchart TD
    accTitle: How the resolver handles an import
    accDescr: For import "math.pbl", the resolver finds the path relative to the current file. If the module is already compiled, it uses the cached result. If importing it would go round in a circle, it stops with a circular import error. Otherwise it reads the file, lexes, parses, resolves nested imports, analyses and compiles it, notes the names it exports, caches the result, registers the names in the importer's scope and merges the module's functions, structs and top-level code into the CompiledProgram.
    A["import \"math.pbl\""] --> B[Resolve path relative to current file]
    B --> C{Already compiled?}
    C -- Yes --> D[Use cached result]
    C -- No --> E{Circular?}
    E -- Yes --> F[Error: circular import]
    E -- No --> G[Read file]
    G --> H[Lex → Parse → Resolve nested imports → Analyse → Compile]
    H --> I[Note exported fn, struct, class, enum and variable names]
    I --> J[Cache result]
    J --> K[Register names in importer's scope]
    K --> L[Merge functions, structs and the module's top-level code into CompiledProgram]
```

The module's functions are merged into your program, so calling an
imported function is exactly like calling a local one. The module's
top-level code is kept too, and the compiler turns the `import`
statement itself into two new instructions:

```
IMPORT_MODULE "prices.pbl"                  # set the module up, if not done yet
LOAD_MODULE_VARIABLE "prices.pbl:rate"      # push the module's rate
STORE_NAME "rate"                           # keep it as this file's rate
```

(The real operands hold the module's full path.) At runtime (while the
program runs), `IMPORT_MODULE` checks whether the module is already set
up. If not, the VM gives the module a fresh table of top-level variables
of its own, pushes a frame that runs the module's top-level code in that
table, and marks the module as set up when that code finishes. The
module's functions use the same table whenever they read or change one
of the module's variables, which is why they never see yours. Then one
`LOAD_MODULE_VARIABLE` and `STORE_NAME` pair copies each imported
variable into your file.

## Summary

| Syntax | What it does |
| --- | --- |
| `import "path.pbl"` | Bring in all functions, structs, classes, and enums from a file module |
| `from "path.pbl" import name` | Bring in specific names only |
| `import "math"` / `import "io"` | Import a built-in stdlib module |
| `fn`, `struct`, `class`, `enum`, `let`, `const` in a module | Automatically available to importers |
| A module's top-level code (like `print(...)`) | Runs once, the first time the module is imported |
| A module function using the module's own variable | Works: the module's `let` ran at the import |
| Importing a variable | Copies the value it had at the import into your file |
| Relative paths | Resolved from the importing file's directory |
| Built-in module names | Checked before file lookup (`"math"`, `"io"`) |
| Circular imports | Detected and reported as an error |
| Caching | Each module is compiled at most once and set up at most once per run |

## What's Next

[Using Pebble from Python](using-pebble-from-python.md) shows how to run Pebble programs from your own Python code.
