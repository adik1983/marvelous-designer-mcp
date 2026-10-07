"""Offline validation of md_recipe_start steps against the command catalog (bridge/commands.json).

Implements the JSON-Schema subset the catalog uses for the block-plan commands (type, enum, const,
minimum/maximum, minLength/maxLength, required, properties, additionalProperties, items, minItems/maxItems,
uniqueItems). Any other keyword raises, so a schema change cannot silently skip a constraint. Step-level
rules mirror src/recipe.ts: known kind, unique id ^[A-Za-z0-9][A-Za-z0-9-]{0,63}$, args object, at most 500
steps; the runner strips timeout_ms/operation_id/document_id/expected_observation from args and resolves
whole-string ${STEP:<id>.<path>} placeholders from earlier steps before the command is validated.
"""
from __future__ import annotations

import functools
import json
import math
import re
from pathlib import Path

CATALOG = Path(__file__).resolve().parents[1] / "bridge" / "commands.json"
STEP_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,63}$")
PLACEHOLDER = re.compile(r"^\$\{(UUID|STEP):([^}]+)\}$")
RECIPE_LIMIT = 500
RUNNER_METADATA = ("timeout_ms", "operation_id", "document_id", "expected_observation")
SUPPORTED = {"type", "enum", "const", "minimum", "maximum", "minLength", "maxLength", "required", "properties",
             "additionalProperties", "items", "minItems", "maxItems", "uniqueItems", "default", "description", "title"}
_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v),
    "null": lambda v: v is None,
}


@functools.lru_cache(maxsize=4)
def load_catalog(path=CATALOG):
    with open(path) as fh:
        return {c["kind"]: c for c in json.load(fh)["commands"]}


def validate(schema, value, path="$", placeholders=None):
    """Problems of value against schema (empty list = valid). placeholders: set of earlier step ids."""
    unknown = set(schema) - SUPPORTED
    if unknown:
        raise ValueError("%s: unsupported schema keywords %s" % (path, sorted(unknown)))
    if isinstance(value, str) and placeholders is not None:
        match = PLACEHOLDER.match(value)
        if match:
            if match.group(1) == "STEP" and match.group(2).split(".")[0] not in placeholders:
                return ["%s: placeholder %s refers to no earlier step" % (path, value)]
            return []          # typed by the runner after resolution
    problems = []
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_TYPES[t](value) for t in types):
            return ["%s: expected %s, got %r" % (path, "/".join(types), value)]
    if "const" in schema and value != schema["const"]:
        problems.append("%s: must be %r" % (path, schema["const"]))
    if "enum" in schema and value not in schema["enum"]:
        problems.append("%s: %r not in %s" % (path, value, schema["enum"]))
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            problems.append("%s: %r < minimum %r" % (path, value, schema["minimum"]))
        if "maximum" in schema and value > schema["maximum"]:
            problems.append("%s: %r > maximum %r" % (path, value, schema["maximum"]))
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            problems.append("%s: shorter than %d" % (path, schema["minLength"]))
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            problems.append("%s: longer than %d" % (path, schema["maxLength"]))
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                problems.append("%s: missing required %r" % (path, key))
        for key, item in value.items():
            if key in props:
                problems += validate(props[key], item, "%s.%s" % (path, key), placeholders)
            elif schema.get("additionalProperties") is False:
                problems.append("%s: unexpected property %r" % (path, key))
            elif isinstance(schema.get("additionalProperties"), dict):
                problems += validate(schema["additionalProperties"], item, "%s.%s" % (path, key), placeholders)
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            problems.append("%s: fewer than %d items" % (path, schema["minItems"]))
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            problems.append("%s: more than %d items" % (path, schema["maxItems"]))
        if schema.get("uniqueItems") and len({json.dumps(v, sort_keys=True) for v in value}) != len(value):
            problems.append("%s: items are not unique" % path)
        if isinstance(schema.get("items"), dict):
            for i, item in enumerate(value):
                problems += validate(schema["items"], item, "%s[%d]" % (path, i), placeholders)
    return problems


def validate_steps(steps, catalog=None):
    """Problems of a md_recipe_start step list (recipe rules + each command against its input_schema)."""
    catalog = catalog if catalog is not None else load_catalog()
    if not isinstance(steps, list) or not 1 <= len(steps) <= RECIPE_LIMIT:
        return ["a recipe needs 1..%d steps" % RECIPE_LIMIT]
    problems, seen = [], set()
    for n, step in enumerate(steps):
        extra = set(step) - {"id", "kind", "args", "continue_on_error"}
        if extra:
            problems.append("step %d: unexpected keys %s" % (n, sorted(extra)))
        kind = step.get("kind")
        if kind not in catalog:
            problems.append("step %d: unknown command kind %r" % (n, kind))
            continue
        sid = step.get("id", "step-%d" % n)
        if not isinstance(sid, str) or not STEP_ID.match(sid) or sid in seen:
            problems.append("step %d: id %r must be unique letters/digits/hyphens" % (n, sid))
        args = step.get("args", {})
        if not isinstance(args, dict):
            problems.append("step %d: args must be an object" % n)
            continue
        command = {"kind": kind, **{k: v for k, v in args.items() if k not in RUNNER_METADATA}}
        problems += ["step %d (%s): %s" % (n, sid, p) for p in validate(catalog[kind]["input_schema"], command, "$", seen)]
        seen.add(sid)
    return problems
