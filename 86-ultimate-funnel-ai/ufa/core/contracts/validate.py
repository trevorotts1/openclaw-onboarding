"""Check a value against the schema files in schemas/.

It reads the part of JSON Schema (draft 2020-12) the files use, with the standard library alone, so the
engine and its tests need no package. A keyword it does not know stops the load: no rule in a schema
file can be written down and then quietly not be checked. In one thing it is stricter than the standard:
1.0 is not a whole number, because it is not written the same as 1.
"""
from __future__ import annotations

import json
import math
import re
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

SCHEMAS = Path(__file__).resolve().parent / "schemas"
TYPES = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float),
         "boolean": bool, "null": type(None)}
KNOWN = {"$schema", "$id", "$defs", "$ref", "title", "description", "type", "enum", "pattern", "minLength",
         "minimum", "maximum", "properties", "required", "additionalProperties", "items", "minItems",
         "maxItems", "uniqueItems", "allOf", "anyOf", "not", "if", "then", "else"}


class Problem(NamedTuple):
    where: str
    code: str
    message: str

    def __str__(self):
        return f"{self.where or 'the record'}: {self.message}"


class SchemaError(ValueError):
    """A schema file itself is wrong."""


def _known(schema, name):
    if isinstance(schema, bool):
        return
    unknown = set(schema) - KNOWN
    if unknown:
        raise SchemaError(f"{name}: {sorted(unknown)} is not checked by validate.py")
    for key in ("$defs", "properties"):
        for part in schema.get(key, {}).values():
            _known(part, name)
    for key in ("allOf", "anyOf"):
        for part in schema.get(key, ()):
            _known(part, name)
    for key in ("items", "additionalProperties", "not", "if", "then", "else"):
        if key in schema:
            _known(schema[key], name)


@lru_cache(maxsize=None)
def load(name):
    """One schema file by its name, for example 'command.json'."""
    if not re.fullmatch(r"[a-z_]+\.json", name):
        raise SchemaError(f"{name!r} is not a schema file")
    schema = json.loads((SCHEMAS / name).read_text(encoding="utf-8"))
    _known(schema, name)
    return schema


def resolve(ref, name):
    """(schema, the file it stands in) for a $ref written in the file `name`."""
    target, _, inner = ref.partition("#")
    name = target or name
    schema = load(name)
    for part in inner.strip("/").split("/") if inner else ():
        if part not in schema:
            raise SchemaError(f"{ref} in {name} leads nowhere")
        schema = schema[part]
    return schema, name


def _is(value, kind):
    if isinstance(value, bool) and kind in ("integer", "number"):
        return False
    return isinstance(value, TYPES[kind])


def _same(a, b):
    """1 and True are different values in JSON."""
    return a == b and isinstance(a, bool) == isinstance(b, bool)


def problems(value, schema, name, where=""):
    """Every way `value` breaks `schema`; `name` is the file the schema stands in."""
    if isinstance(schema, bool):
        return [] if schema else [Problem(where, "unknown_field", "is not a field of this record")]
    found = []

    def bad(code, message):
        found.append(Problem(where, code, message))

    def test(part):
        return problems(value, part, name, where)

    if "$ref" in schema:
        part, part_name = resolve(schema["$ref"], name)
        found += problems(value, part, part_name, where)
    if "type" in schema and not _is(value, schema["type"]):
        bad("wrong_type", f"must be {schema['type']}, not {type(value).__name__}")
        return found
    if "enum" in schema and not any(_same(value, x) for x in schema["enum"]):
        bad("not_allowed", f"{value!r} is not one of {', '.join(map(str, schema['enum']))}")
    if isinstance(value, str):
        # Python's $ also matches before a last line break; the schema files mean the very end.
        if "pattern" in schema and (value.endswith("\n") or not re.search(schema["pattern"], value)):
            bad("bad_form", f"{value[:80]!r} is not in the required form")
        if len(value) < schema.get("minLength", 0):
            bad("too_small", "is empty")
    elif _is(value, "number"):
        if not math.isfinite(value) or value < schema.get("minimum", value) or value > schema.get("maximum", value):
            bad("out_of_range", f"{value} is out of range")
    elif isinstance(value, list):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", len(value)):
            bad("wrong_count", f"holds {len(value)} entries")
        if schema.get("uniqueItems") and any(_same(a, b) for i, a in enumerate(value) for b in value[:i]):
            bad("repeated", "holds one entry twice")
        if "items" in schema:
            for i, item in enumerate(value):
                found += problems(item, schema["items"], name, f"{where}[{i}]")
    elif isinstance(value, dict):
        def inside(key):
            return f"{where}.{key}" if where else str(key)
        for key in schema.get("required", ()):
            if key not in value:
                found.append(Problem(inside(key), "missing", "is required"))
        named = schema.get("properties", {})
        for key, item in value.items():
            if key in named:
                found += problems(item, named[key], name, inside(key))
            elif "additionalProperties" in schema:
                found += problems(item, schema["additionalProperties"], name, inside(key))
    for part in schema.get("allOf", ()):
        found += test(part)
    if "anyOf" in schema:
        answers = [test(part) for part in schema["anyOf"]]
        if all(answers):
            # A null choice only says "or nothing at all"; the other choice names the real fault.
            real = [a for a, part in zip(answers, schema["anyOf"]) if part != {"type": "null"}]
            found += min(real or answers, key=len)
    if "not" in schema and not test(schema["not"]):
        bad("not_allowed", "is a form this field may not take")
    if "if" in schema:
        found += test(schema.get("else" if test(schema["if"]) else "then", True))
    return found
