"""Output-format policy and the API subset of the locally validated schema."""
from __future__ import annotations

import copy
import json
from itertools import combinations
from collections.abc import Mapping


def resolve_response_format(value=None):
    if value is None:
        return {"type": "json_object"}
    if not isinstance(value, Mapping):
        raise ValueError("agent_model.response_format must be a mapping")
    policy = dict(value)
    if policy == {"type": "json_object"}:
        return policy
    if set(policy) == {'type', 'strict'} and policy.get('type') == 'json_schema' and policy.get('strict') is True:
        return policy
    raise ValueError("agent_model.response_format must be {type: json_object} or {type: json_schema, strict: true}")


def strict_schema(schema, *, model_name=""):
    """Compile action schemas without making optional arguments nullable.

    Optional object fields become explicit presence/absence branches. Action
    oneOf branches have distinct action-name constants, so anyOf is equivalent.
    Unsupported bounds remain in descriptions and in the original local schema.
    """
    anthropic = model_name.startswith("anthropic/")

    def visit(node):
        if isinstance(node, list):
            return [visit(item) for item in node]
        if not isinstance(node, dict):
            return node
        result = copy.deepcopy(node)
        for key in ("$schema", "default"):
            result.pop(key, None)
        hints = {}
        for key in ("uniqueItems", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minItems", "maxItems"):
            if key in result and (key == "uniqueItems" or anthropic and
                    (key != "minItems" or result[key] not in (0, 1))):
                hints[key] = result.pop(key)
        if hints:
            result['description'] = (result.get('description', '') +
                ' Locally validated constraints: ' + str(hints)).strip()
        if "const" in result:
            value = result.pop("const")
            result.update(type="string", enum=[value])
        if "oneOf" in result:
            result["anyOf"] = result.pop("oneOf")
        # Recurse through schema-bearing keywords, never through arbitrary keys.
        for key in ("properties", "$defs"):
            if key in result:
                result[key] = {name: visit(value) for name, value in result[key].items()}
        for key in ("items", "anyOf"):
            if key in result:
                result[key] = visit(result[key])
        # Many actions share exactly the same argument shape. Merge their name
        # enums instead of compiling duplicate grammars (27 actions -> 8 shapes
        # in the current grounded catalog), retaining name/argument coupling.
        branches = result.get('anyOf', [])
        if branches and all(set(b.get('properties', {})) == {'name', 'arguments'}
                            and 'enum' in b['properties']['name'] for b in branches):
            grouped = {}
            for branch in branches:
                arguments = branch['properties']['arguments']
                identity = json.dumps(arguments, sort_keys=True)
                if identity not in grouped:
                    grouped[identity] = copy.deepcopy(branch)
                    grouped[identity].pop('description', None)
                else:
                    grouped[identity]['properties']['name']['enum'].extend(branch['properties']['name']['enum'])
            result['anyOf'] = list(grouped.values())
        types = result.get('type')
        nullable_object = isinstance(types, list) and 'object' in types and 'null' in types
        if result.get('type') == 'object' or nullable_object:
            properties = result.get('properties', {})
            required = result.get('required', [])
            optional = [key for key in properties if key not in required]
            base = {**result, 'type': 'object', 'additionalProperties': False}
            if len(optional) > 8:
                raise ValueError('Too many optional fields for strict schema presence branches')
            variants = []
            for size in range(len(optional) + 1):
                for selected in combinations(optional, size):
                    keys = [key for key in properties if key in required or key in selected]
                    variants.append({**base, 'properties': {key: properties[key] for key in keys}, 'required': keys})
            if nullable_object:
                variants.append({'type': 'null'})
            return variants[0] if len(variants) == 1 else {'anyOf': variants}
        return result

    return visit(schema)


def build_response_format(policy=None, *, output_schema=None, model_name=""):
    policy = resolve_response_format(policy)
    if policy['type'] == 'json_object':
        return policy
    if output_schema is None:
        raise ValueError('json_schema output requires the caller to supply output_schema')
    return {'type': 'json_schema', 'json_schema': {'name': 'pbench_response', 'strict': True,
            'schema': strict_schema(output_schema, model_name=model_name)}}
