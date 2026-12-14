# Node authoring guide

A 9Shift node is a self-contained unit that takes table(s) in and produces
table(s) out. Nodes are meant to be **modules people can open, read, copy,
improve, or replace** - not a closed built-in list you have to edit to extend.
This guide describes the format a node module follows.

> Status: the node contract below is implemented and used by every built-in.
> Discovery is a **scan**: `nineshift.engine.registry` imports every node module
> under `nineshift.engine.nodes` (plus any package advertising the
> `nineshift.nodes` entry-point group) and registers their concrete `Node`
> subclasses. Drop a module in and it is picked up - no central list to edit.

## The contract

Every node subclasses `nineshift.engine.node.Node` and implements two symmetric
halves:

- **`infer_schema(input_schemas) -> {output_port: Schema}`** - *pure* schema
  propagation. No execution, no I/O beyond cached peeks. Raises `SchemaError`
  (with a `hint`) on invalid configuration.
- **`run(inputs) -> {output_port: FeatureTable}`** - executes the transform.
  It should call `infer_schema` to obtain the output schema so the two halves
  can't drift apart.

Class metadata (all `ClassVar`):

| Attribute | Meaning |
|-----------|---------|
| `type_id` | Stable dotted id, e.g. `"field.rename"`. The key in graphs and the registry. |
| `display_name` | Human label shown in the UI library. |
| `category` | Grouping, e.g. `"transform"`, `"geometry"`, `"validate"`. |
| `description` | One-line summary for the library and `/nodes`. |
| `input_ports` / `output_ports` | `{name: PortSpec(...)}` describing each port. |

`params_schema()` (a classmethod returning JSON Schema) declares the node's
`params`. It is validated on construction, so a bad config fails loudly and
early with a user-facing hint, and it drives the UI inspector form.

## A minimal node

Most of the catalog is a *transform*: one table in, one table out. Subclass
`TransformNode` (`nineshift.engine.nodes._transform`) to inherit the `in`/`out`
ports and the `_table(...)` helper that carries CRS + geometry column through:

```python
"""field.upper -- uppercase a text column."""

from __future__ import annotations

from typing import Any

from nineshift.engine.nodes._sql import quote_ident
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.model import registered
from nineshift.engine.schema import Schema, SchemaError


class UpperField(TransformNode):
    type_id = "field.upper"
    display_name = "Uppercase Field"
    category = "transform"
    description = "Uppercase the text values of a column."

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {"field": {"type": "string"}},
            "required": ["field"],
            "additionalProperties": False,
        }

    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        # validate params against the incoming schema; raise SchemaError(hint=...)
        return {"out": in_schema}  # same shape: only values change

    def run(self, inputs):
        src = inputs["in"]
        out_schema = self.infer_schema({"in": src.schema})["out"]
        field = quote_ident(str(self.params["field"]))
        with registered({"in": src}) as aliases:
            rel = src.connection.sql(
                f"SELECT * REPLACE (UPPER({field}) AS {field}) FROM {aliases['in']}"
            )
        return {"out": self._table(src, rel, schema=out_schema)}
```

### Guidelines that keep nodes consistent

- **Fail loud, hint the fix.** Raise `SchemaError(message, field=..., hint=...)`
  for every invalid config - a missing column, a type mismatch, a name
  collision. Use `nineshift.engine.expr.suggest_field` to offer "Did you mean
  ...?" The engine never silently coerces.
- **Stay symmetric.** `run` obtains its output schema from `infer_schema`; never
  hand-maintain a second copy of the shape.
- **Quote identifiers.** Use `nineshift.engine.nodes._sql.quote_ident` for column
  names in generated SQL.
- **Preserve spatial metadata.** For transforms that don't change shape, let
  `Schema.with_fields` / `_table(...)` carry the CRS and geometry column; pass a
  new `Schema` only when you deliberately change them.
- **Validate with `expr.validate_expression`** when a param is a SQL expression
  (see `field.create`), so a bad expression is caught at propagate time, not
  mid-run.

## Declarative vs. code

The authoring model is **declarative field-expressions first**, with a Python
escape hatch for real code:

- *Declarative* - most attribute nodes are a `params_schema` plus a SQL
  expression validated by `nineshift.engine.expr` (the ArcGIS Field-Calculator
  analog). `field.create`, `field.rename`, and the coming
  retype/split/map/range/string/case/trim/conditional nodes follow this:
  set-based, schema-aware, fast, and inspectable as data.
- *Escape hatch* - when an expression can't express the logic, a node
  can run Python. Embedded user scripting (e.g. a Lua-like layer) is a possible
  later addition, not the default.

## Discovery

Node discovery is a scan, not a registry list:

- **Builtins** - on first use the registry imports every module under
  `nineshift.engine.nodes` (names from `pkgutil.iter_modules`) and registers each
  concrete `Node` subclass defined there. A new node is just a new module in
  that package; no central import list to update.
- **Third-party** - packages advertise node modules through the
  `nineshift.nodes` entry-point group; the registry imports each advertised module
  the same way. `pip install` your node package and it appears in the library
  and `/nodes`.

A class becomes a node by being a **concrete** `Node` subclass with a unique
`type_id`. Abstract intermediates (e.g. `TransformNode`) and classes imported
from elsewhere are skipped, and a duplicate `type_id` is a hard error rather
than a silent overwrite. The `register` primitive
(`nineshift.engine.registry.register`) remains available for explicit registration
and is what the scanner calls internally.