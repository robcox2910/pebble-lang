---
title: "Stack traces: the trail of breadcrumbs"
description: "How Pebble shows the chain of function calls that led to an error, and how the VM builds that list from its call stack."
---

# Stack Traces

## Following the Breadcrumb Trail

Imagine you're exploring a maze. At every turn, you drop a breadcrumb so
you can trace your path back to the entrance. If you get stuck, you can
look at the trail of breadcrumbs and see exactly how you got there.

Stack traces work the same way. When your program calls a function, the
computer drops a "breadcrumb" -- it remembers *where* the call happened.
If something goes wrong deep inside a chain of function calls, those
breadcrumbs tell you the full path the program took to reach the error.

## What a Stack Trace Looks Like

Here's a program with a bug hiding inside nested function calls:

```pebble
fn divide(a, b) {
  return a / b
}

fn calculate() {
  divide(10, 0)
}

calculate()
```

When you run this, Pebble shows:

```
Traceback (most recent call last):
  line 9, in <main>
  line 6, in calculate
Error: Division by zero at line 2, column 12
```

Reading from top to bottom:

1. **line 9, in `<main>`** -- the program started here, calling `calculate()`.
2. **line 6, in `calculate`** -- inside `calculate`, it called `divide(10, 0)`.
3. **Error** -- inside `divide`, division by zero happened at line 2.

The trace reads like a story: "I was on line 9 of the main program,
which called `calculate` on line 6, which hit a division-by-zero error
on line 2."

## Why Stack Traces Matter

Without a stack trace, you'd only see:

```
Error: Division by zero at line 2, column 12
```

That tells you *what* went wrong and *where* the error happened, but not
*how the program got there*. If `divide` is called from ten different
places, you wouldn't know which call caused the problem.

The stack trace answers the question: **"What was the program doing when
things went wrong?"**

## Deeper Call Chains

The more functions involved, the longer the trace:

```pebble
fn step_one() {
  let x = 1 / 0
}

fn step_two() {
  step_one()
}

fn step_three() {
  step_two()
}

step_three()
```

```
Traceback (most recent call last):
  line 13, in <main>
  line 10, in step_three
  line 6, in step_two
Error: Division by zero at line 2, column 13
```

Each line in the trace is one "breadcrumb" -- one function call that
led to the next, all the way down to the error.

## Errors in Imported Files

When the trail leads into a [module](modules.md) you imported, the line
numbers belong to *that* file, so the trace names it. Lines with no file
name are in your own program:

```pebble
# tools.pbl
fn divide(a, b) {
  return a / b
}

fn split_bill() {
  return divide(30, 0)
}
```

```pebble
import "tools.pbl"

split_bill()
```

```
Traceback (most recent call last):
  line 3, in <main>
  tools.pbl, line 6, in split_bill
Error: Division by zero at line 2, column 12 in tools.pbl
```

Your program called `split_bill()` on its line 3; `split_bill` called
`divide` on line 6 of `tools.pbl`; and the division went wrong on line 2
of `tools.pbl`. A mistake in a module's own top-level code shows up as
`in <module>`, because that code runs when the module is first imported.

Some mistakes Pebble finds before anything runs, such as a misspelt
name. Those don't get a traceback, because nothing has been called yet.
If the mistake is in an imported file, Pebble names the file on the
first line and shows that file's own line. With `divid` typed instead
of `divide` on line 6 of `tools.pbl`:

```
In tools.pbl:
6 |   return divid(30, 0)
             ^
Undeclared function 'divid'
```

## Try/Catch and Stack Traces

When you catch an error with `try/catch`, the stack trace doesn't
appear -- because the error was *handled*. The program keeps running:

```pebble
fn risky() {
  let x = 1 / 0
}

try {
  risky()
} catch e {
  print("Caught: {e}")
}
```

Output: `Caught: Division by zero`

No stack trace, because the `catch` block dealt with the problem.
Stack traces only appear for **uncaught** errors -- ones that nobody
handled.

## Using the Debugger

The debugger's `bt` (backtrace) command shows you the call stack
*while the program is running*, with line numbers for each frame (one
function call; more on frames below):

```
(pdb) bt
  > inner (line 2)
    outer (line 5)
    <main> (line 8)
```

The `>` arrow marks the frame you're currently in. This is handy for
understanding where you are when stepping through code.

## How It Works Under the Hood

Every time Pebble calls a function, the VM pushes a **frame** onto the
call stack. Each frame remembers:

- Which function it belongs to (the function name).
- Which instruction it was about to execute (the instruction pointer).
- The local variables for that call.

When an error happens, the VM walks the call stack from bottom to top.
For each frame, it looks at the instruction that made the call and reads
its source location (line and column). It packs all of these into a list
of **TraceEntry** objects and attaches them to the error.

The `format_traceback` function then turns that list into the
human-readable output you see on screen.

```mermaid
graph TD
    accTitle: How a stack trace is built
    accDescr: main calls calculate() on line 9, calculate calls divide() on line 6, and divide hits an error on line 2. The VM then walks the frames from main to calculate, builds a list of TraceEntry records, and format_traceback turns that list into the output you see.
    A["main calls calculate() on line 9"] --> B["calculate calls divide() on line 6"]
    B --> C["divide hits error on line 2"]
    C --> D["VM walks frames: main -> calculate"]
    D --> E["Builds TraceEntry list"]
    E --> F["format_traceback renders output"]
```

## Summary

| Concept | What It Means |
|---------|--------------|
| Stack trace | The chain of function calls that led to an error |
| Frame | One "breadcrumb" -- a function call with its line number |
| `<main>` | The top-level program (not inside any function) |
| `<module>` | An imported file's top-level code, run when it is first imported |
| `tools.pbl, line 6` | A line in an imported file rather than your own |
| Traceback | Pebble's name for the stack trace in the error output |
| `bt` command | Debugger command to see the call stack while running |

## What's Next

The [Debugger](debugger.md) lets you pause a program and step through it one line, or one instruction, at a time.
