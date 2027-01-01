"""Writes web/src/requests.ts: the body of every request, from the models that validate it.

`--check` compares instead of writing, so a changed model without regenerated types fails.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from pydantic.json_schema import models_json_schema

from antibody.api import schemas

OUT = Path(__file__).parents[1] / "web/src/requests.ts"
PLAIN = {
    "string": "string",
    "integer": "number",
    "number": "number",
    "boolean": "boolean",
    "null": "null",
}


def typescript(field: dict[str, Any]) -> str:
    if "$ref" in field:
        return str(field["$ref"].rsplit("/", 1)[1])
    if "const" in field:
        return json.dumps(field["const"])
    if "enum" in field:
        return " | ".join(json.dumps(value) for value in field["enum"])
    for union in ("anyOf", "oneOf"):
        if union in field:
            return " | ".join(typescript(option) for option in field[union])
    if "prefixItems" in field:
        return f"[{', '.join(typescript(item) for item in field['prefixItems'])}]"
    if field.get("type") == "array":
        return f"({typescript(field['items'])})[]"
    if field.get("type") == "object":
        values = field.get("additionalProperties")
        return f"Record<string, {typescript(values) if isinstance(values, dict) else 'unknown'}>"
    return PLAIN[field["type"]]


def render() -> str:
    models = [
        m for m in vars(schemas).values()
        if isinstance(m, type) and issubclass(m, schemas.Body) and m is not schemas.Body
    ]  # fmt: skip
    _, document = models_json_schema([(m, "validation") for m in models])
    lines = ["// Generated from src/antibody/api/schemas.py by `make reference`."]
    for name, schema in sorted(document["$defs"].items()):
        if schema.get("type") != "object":
            lines += ["", f"export type {name} = {typescript(schema)};"]
            continue
        required = schema.get("required", [])
        lines += ["", f"export interface {name} {{"]
        lines += [
            f"  {key}{'' if key in required else '?'}: {typescript(field)};"
            for key, field in schema.get("properties", {}).items()
        ]
        lines.append("}")
    return "\n".join(lines) + "\n"


def main() -> None:
    text = render()
    if "--check" not in sys.argv:
        OUT.write_text(text)
    elif OUT.read_text() != text:
        raise SystemExit(f"{OUT.name} is out of date; run `make reference`")


main()
