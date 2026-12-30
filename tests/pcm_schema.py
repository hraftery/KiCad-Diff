"""Small JSON Schema validator for the KiCad PCM schema keyword subset.

The KiCad PCM schemas use only a small, draft-07-compatible subset of JSON
Schema.  Implementing it here keeps the tests dependency-free while checking
the generated documents against the real schemas shipped with KiCad.
"""

import functools
import json
from pathlib import Path
import re


FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "pcm"
SCHEMAS = {
    "v1-legacy": FIXTURE_DIR / "pcm-v1-legacy.schema.json",
    "v1": FIXTURE_DIR / "pcm-v1.schema.json",
    "v2": FIXTURE_DIR / "pcm-v2.schema.json",
}


class SchemaError(AssertionError):
    """Raised when a document does not satisfy a PCM schema."""


@functools.lru_cache(maxsize=None)
def load_schema(name):
    return json.loads(SCHEMAS[name].read_text(encoding="utf-8"))


def _resolve_ref(root, ref):
    if not ref.startswith("#/"):
        raise SchemaError("unsupported schema reference: {}".format(ref))
    node = root
    for part in ref[2:].split("/"):
        node = node[part]
    return node


def _type_matches(value, expected):
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    raise SchemaError("unsupported schema type: {}".format(expected))


def _validate(instance, schema, root, path):
    if "$ref" in schema:
        _validate(instance, _resolve_ref(root, schema["$ref"]), root, path)
        return

    if "type" in schema and not _type_matches(instance, schema["type"]):
        raise SchemaError(
            "{}: expected {}, got {}".format(path, schema["type"], type(instance).__name__)
        )

    if "enum" in schema and instance not in schema["enum"]:
        raise SchemaError(
            "{}: {!r} is not one of the allowed values".format(path, instance)
        )

    if "minimum" in schema and instance < schema["minimum"]:
        raise SchemaError(
            "{}: {!r} is less than minimum {}".format(path, instance, schema["minimum"])
        )

    if isinstance(instance, str):
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            raise SchemaError(
                "{}: string is longer than {}".format(path, schema["maxLength"])
            )
        if "pattern" in schema and re.search(schema["pattern"], instance) is None:
            raise SchemaError(
                "{}: {!r} does not match pattern {!r}".format(
                    path, instance, schema["pattern"]
                )
            )

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            raise SchemaError(
                "{}: expected at least {} items".format(path, schema["minItems"])
            )
        if schema.get("uniqueItems"):
            seen = []
            for item in instance:
                if item in seen:
                    raise SchemaError("{}: array items are not unique".format(path))
                seen.append(item)
        if "items" in schema:
            for index, item in enumerate(instance):
                _validate(item, schema["items"], root, "{}[{}]".format(path, index))

    if isinstance(instance, dict):
        properties = schema.get("properties", {})
        pattern_properties = schema.get("patternProperties", {})
        for required in schema.get("required", []):
            if required not in instance:
                raise SchemaError(
                    "{}: required property {!r} not found".format(path, required)
                )

        for key, value in instance.items():
            matched = False
            if key in properties:
                matched = True
                _validate(value, properties[key], root, "{}.{}".format(path, key))
            for pattern, subschema in pattern_properties.items():
                if re.search(pattern, key) is not None:
                    matched = True
                    _validate(value, subschema, root, "{}.{}".format(path, key))
            if not matched:
                additional = schema.get("additionalProperties", True)
                if additional is False:
                    raise SchemaError(
                        "{}: additional property {!r} is not allowed".format(path, key)
                    )
                if isinstance(additional, dict):
                    _validate(value, additional, root, "{}.{}".format(path, key))


def validate(instance, schema_name, definition):
    """Validate ``instance`` against ``#/definitions/<definition>``."""

    root = load_schema(schema_name)
    target = root["definitions"][definition]
    _validate(instance, target, root, definition)
