"""Extract syntax facts. No compiler flags, includes or build files are loaded."""

import re
from collections.abc import Iterator
from hashlib import sha256
from time import monotonic
from types import ModuleType
from typing import Any

import tree_sitter_cpp
from tree_sitter import Language, Node, Parser

from .semantics import diagnostics

try:
    import tree_sitter_c

    c_grammar: ModuleType = tree_sitter_c
except ImportError:
    c_grammar = tree_sitter_cpp


def digest(text: str) -> str:
    return sha256(text.encode()).hexdigest()


def walk(node: Node) -> Iterator[Node]:
    pending = [node]
    while pending:
        item = pending.pop()
        yield item
        pending.extend(reversed(item.named_children))


def text(node: Node | None) -> str:
    return (node.text or b"").decode() if node else ""


def field(node: Node, key: str) -> Node | None:
    return node.child_by_field_name(key)


def unwrap(node: Node | None, stop: str = "") -> Node | None:
    while node and node.type != stop and (child := field(node, "declarator")):
        node = child
    return node


def function(node: Node, path: str) -> dict[str, Any] | None:
    fn = unwrap(node, "function_declarator")
    body = field(node, "body")
    if not body or not fn or fn.type != "function_declarator":
        return None
    name = text(field(fn, "declarator"))
    raw = node.text or b""
    signature = raw[: body.start_byte - node.start_byte].decode().strip()
    return_type = re.sub(
        r"\b(static|inline|extern)\b",
        "",
        raw[: fn.start_byte - node.start_byte].decode(),
    ).strip()
    params = field(fn, "parameters")
    inputs = (
        [
            text(x)
            for x in params.named_children
            if x.type != "comment" and text(x) != "void"
        ]
        if params
        else []
    )
    local = (
        {text(unwrap(p)) for p in params.named_children if field(p, "declarator")}
        if params
        else set()
    )
    calls = set()
    refs = set()
    writes = set()
    reads = set()
    complexity = 1
    hazards = set()
    types = set()
    for n in walk(node):
        t = n.type
        if t in {
            "string_literal",
            "concatenated_string",
            "attribute_specifier",
            "attribute_declaration",
            "compound_literal_expression",
        } or (t == "type_qualifier" and text(n) in {"volatile", "_Atomic"}):
            hazards.add("non-scalar or platform-specific semantics")
        if t == "type_identifier":
            types.add(text(n))
        if t == "declaration":
            local.update(
                text(unwrap(d)) for d in n.children_by_field_name("declarator")
            )
            if any(
                text(child) in {"static", "extern", "thread_local", "_Thread_local"}
                for child in n.children
                if child.type == "storage_class_specifier"
            ):
                hazards.add("persistent local state")
        if t == "identifier":
            refs.add(text(n))
            parent = n.parent
            if not (
                parent
                and parent.type == "assignment_expression"
                and field(parent, "left") == n
                and text(field(parent, "operator")) == "="
            ):
                reads.add(text(n))
        if t == "call_expression":
            callee = field(n, "function")
            if callee and callee.type == "identifier":
                calls.add(text(callee))
            else:
                hazards.add("indirect or qualified call")
        if t in {"assignment_expression", "update_expression"}:
            target = field(n, "left") or field(n, "argument")
            if target and target.type == "identifier":
                writes.add(text(target))
            else:
                hazards.add("indirect write")
        if t in {
            "pointer_declarator",
            "array_declarator",
            "pointer_expression",
            "subscript_expression",
            "reference_declarator",
        }:
            hazards.add("pointer, reference or array semantics")
        if (
            t.startswith("preproc_")
            or "asm" in t
            or t in {"goto_statement", "try_statement"}
        ):
            hazards.add("conditional compilation or unsupported control flow")
        if (
            t
            in {
                "if_statement",
                "for_statement",
                "while_statement",
                "do_statement",
                "conditional_expression",
                "catch_clause",
            }
            or (t == "case_statement" and field(n, "value"))
            or (t == "binary_expression" and text(field(n, "operator")) in {"&&", "||"})
        ):
            complexity += 1
    if calls & local:
        hazards.add("indirect call")
    if not return_type or "..." in signature or not name.isidentifier():
        hazards.add("unsupported signature")
    source = raw.decode()
    return {
        "name": name,
        "path": path,
        "source": source,
        "source_hash": digest(source),
        "range": [node.start_point.row + 1, node.end_point.row + 1],
        "byte_range": [node.start_byte, node.end_byte],
        "lines": node.end_point.row - node.start_point.row + 1,
        "complexity": complexity,
        "interface": {
            "signature": signature,
            "inputs": inputs,
            "outputs": [] if return_type == "void" else [return_type],
        },
        "calls": sorted(calls),
        "references": sorted(refs - local - calls - {name}),
        "writes": sorted(writes - local),
        "reads": sorted(reads - local - calls - {name}),
        "locals": sorted(local),
        "types": sorted(types),
        "blockers": sorted(hazards),
        "internal": bool(re.search(r"\bstatic\b", signature)),
    }


def parse(path: str, source: str, semantic: bool) -> dict[str, Any]:
    cpp = not path.endswith((".c", ".h"))
    grammar = tree_sitter_cpp if cpp else c_grammar
    parser = Parser(Language(grammar.language()))
    data = source.encode()
    deadline = monotonic() + 2
    root = parser.parse(
        lambda offset, _: data[offset : offset + 4096],
        progress_callback=lambda *_: monotonic() > deadline,
    ).root_node
    if root.descendant_count > 200000:
        raise ValueError("syntax tree exceeds analysis budget")
    functions = []
    symbols: list[dict[str, Any]] = []
    includes = []
    context = []
    pending = [root]
    visited = set()
    while pending:
        item = pending.pop()
        if item.id in visited:
            continue
        visited.add(item.id)
        kind = item.type
        if kind == "function_definition":
            if fn := function(item, path):
                if item.parent and item.parent.type.startswith("preproc_"):
                    fn["blockers"].append("conditional definition")
                functions.append(fn)
                if len(functions) > 512:
                    raise ValueError("function budget exceeded")
            continue
        if kind in {
            "translation_unit",
            "declaration_list",
            "namespace_definition",
            "linkage_specification",
            "field_declaration_list",
            "template_declaration",
        } or kind.startswith(("preproc_if", "preproc_else", "preproc_elif")):
            if kind.startswith("preproc_"):
                context.append(text(item).partition("\n")[0])
            pending.extend(reversed(item.named_children))
            continue
        value = text(item)
        context.append(value)
        names = []
        if kind == "preproc_include":
            includes.append(text(field(item, "path")).strip('<>"'))
        elif kind in {"preproc_def", "preproc_function_def"}:
            names.append(("macro", text(field(item, "name"))))
        elif kind == "declaration":
            for decl in item.children_by_field_name("declarator"):
                names.append(
                    (
                        "prototype" if decl.type == "function_declarator" else "global",
                        text(unwrap(decl)),
                    )
                )
        elif kind == "type_definition":
            names.append(("type", text(unwrap(item))))
        if kind in {
            "class_specifier",
            "struct_specifier",
            "enum_specifier",
            "union_specifier",
            "type_definition",
            "declaration",
        }:
            for sub in walk(item):
                if sub.type in {
                    "class_specifier",
                    "struct_specifier",
                    "enum_specifier",
                    "union_specifier",
                } and field(sub, "body"):
                    names.append(("type", text(field(sub, "name"))))
                    if cpp and (block := field(sub, "body")):
                        pending.append(block)
        for cls, name in sorted(set(names)):
            if name:
                if len(symbols) >= 5000:
                    raise ValueError("symbol budget exceeded")
                symbols.append(
                    {
                        "name": name,
                        "type": cls,
                        "kind": "typedef"
                        if kind == "type_definition"
                        else kind.removesuffix("_specifier")
                        if cls == "type"
                        else cls,
                        "path": path,
                        "line": item.start_point.row + 1,
                        "declaration": value[:2048],
                    }
                )
    issues = (
        diagnostics(source)
        if semantic and path.endswith(".c") and not root.has_error
        else None
    )
    return {
        "functions": functions,
        "symbols": symbols,
        "includes": includes,
        "cpp": cpp,
        "grammar": "cpp" if grammar is tree_sitter_cpp else "c",
        "syntax_errors": root.has_error,
        "semantic_issues": issues,
        "digest": digest(source),
        "context": digest("\0".join(context)),
        "lines": len(source.splitlines()),
    }
