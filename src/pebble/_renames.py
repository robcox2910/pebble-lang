"""Give block variables their own storage names, so shadowing works at run time.

Think of two children called Sam in one classroom. The teacher calls the
new one "Sam B" on the register so nobody mixes them up, even though
everyone still says "Sam" out loud.

The semantic analyzer knows which ``let x`` inside a block hides an outer
``x``. It writes down a new storage name (``x$1``) for that inner
variable and for every place that uses it. This module then builds a copy
of the syntax tree with those names swapped in, so the compiler and the
VM keep the two variables apart. Nodes with nothing to change are reused
as they are.
"""

from collections.abc import Mapping
from dataclasses import fields, is_dataclass, replace
from typing import cast

from pebble.ast_nodes import IfStatement, Program, Statement, else_if_chain

type Renames = Mapping[int, Mapping[str, object]]
"""Field changes to make, keyed by the ``id`` of the node that needs them."""

STORAGE_SEPARATOR = "$"
"""Joins a variable's source name to its block number, as in ``x$1``."""


def storage_name(name: str, number: int) -> str:
    """Return the storage name for block variable number *number* called *name*."""
    return f"{name}{STORAGE_SEPARATOR}{number}"


def source_name(storage: str) -> str:
    """Return the name a programmer wrote for the variable stored as *storage*.

    Compiler-made names (which start with ``$``) come back unchanged.
    """
    head, separator, _ = storage.partition(STORAGE_SEPARATOR)
    return head if separator and head else storage


def apply_renames(program: Program, renames: Renames) -> Program:
    """Return *program* with the storage names in *renames* swapped in.

    Args:
        program: The analysed program.
        renames: For each node to change (by ``id``), its new field values.

    Returns:
        The same program if there is nothing to change, otherwise a copy
        that shares every unchanged node with the original.

    """
    if not renames:
        return program
    return cast("Program", _rename(program, renames))


def _rename(node: object, renames: Renames) -> object:
    """Return *node* with renames applied to it and everything inside it."""
    if isinstance(node, list):
        items = cast("list[object]", node)
        new_items = [_rename(item, renames) for item in items]
        changed = any(new is not old for new, old in zip(new_items, items, strict=True))
        return new_items if changed else items
    if isinstance(node, tuple):
        parts = cast("tuple[object, ...]", node)
        new_parts = tuple(_rename(part, renames) for part in parts)
        changed = any(new is not old for new, old in zip(new_parts, parts, strict=True))
        return new_parts if changed else parts
    if isinstance(node, IfStatement):
        return _rename_if_chain(node, renames)
    if not is_dataclass(node) or isinstance(node, type):
        return node
    changes = dict(renames.get(id(node), {}))
    for field in fields(node):
        if field.name in changes:
            continue
        old = cast("object", getattr(node, field.name))
        new = _rename(old, renames)
        if new is not old:
            changes[field.name] = new
    return replace(node, **changes) if changes else node


def _rename_if_chain(node: IfStatement, renames: Renames) -> IfStatement:
    """Rename an ``if`` / ``else if`` chain with a loop, so long chains don't use up the stack."""
    branches, final_else = else_if_chain(node)
    tail: list[Statement] | None = (
        None if final_else is None else cast("list[Statement]", _rename(final_else, renames))
    )
    for index in range(len(branches) - 1, 0, -1):
        rebuilt = _rename_branch(branches[index], tail, renames)
        outer_else = branches[index - 1].else_body
        replacement: list[Statement] = [rebuilt]
        tail = outer_else if rebuilt is branches[index] else replacement
    return _rename_branch(branches[0], tail, renames)


def _rename_branch(
    branch: IfStatement, else_body: list[Statement] | None, renames: Renames
) -> IfStatement:
    """Rename one branch's condition and body, and attach its (already renamed) *else_body*."""
    changes: dict[str, object] = {}
    condition = _rename(branch.condition, renames)
    if condition is not branch.condition:
        changes["condition"] = condition
    body = _rename(branch.body, renames)
    if body is not branch.body:
        changes["body"] = body
    if else_body is not branch.else_body:
        changes["else_body"] = else_body
    return replace(branch, **changes) if changes else branch
