"""``string.transform`` - one text node with the everyday string modes.

The companion to :mod:`nineshift.engine.nodes.field_manage`, for text instead of
structure. Real cleanup is rarely a single find/replace: you upper-case a code
column, trim the padding, pad a zip to five digits, and strip a suffix - and
chaining five single-purpose nodes makes a graph unreadable. This node carries
the string operations that edit a column *in place*:

``upper`` / ``lower`` / ``title``
    Case changes. There is no ``initcap`` in DuckDB, so title case is
    ``upper(first) || lower(rest)`` applied per word. ``title`` capitalises
    every word (``"saint paul"`` becomes ``"Saint Paul"``); ``title_first``
    capitalises only the first character of the value, which is what a person
    means by "Title Case" for a single field such as a name.

``trim`` / ``ltrim`` / ``rtrim``
    Strip whitespace, or an explicit ``characters`` set from either end.

``lpad`` / ``rpad``
    Pad to ``width`` with ``fill``, keeping the string as-is when it is already
    at least that long. A value equal to or longer than ``width`` is never
    shortened; a NULL is never padded. ``pad_empty`` controls whether an empty
    string is padded at all (the vendor defaults to padding it).

``replace``
    Literal find/replace, case-insensitive by default (see
    :class:`nineshift.engine.nodes.replace_text.ReplaceText` for the same
    operation as its own node).

``regex_replace``
    Pattern-based rewrite, global by default. Back-references use the vendor's
    ``\\1`` form - DuckDB accepts that and treats ``$1`` as literal text, so
    ``\\1`` is the only correct spelling.

``substring``
    A character range. ``start`` is 1-based and ``length`` optional; negative
    ``start`` counts from the end. A range that runs past the end of a value is
    clamped to what the value has, so a short value slices as far as it goes
    rather than padding.

Two deliberate omissions: ``concat`` is a separate node because it joins
*several* columns rather than editing one, and ``string.split`` is separate
because it fans one row out into several.

RE2-unsupported constructs (look-ahead, look-behind, atomic groups,
conditionals, in-pattern backreferences) are refused at configuration time -
they are detectable in the pattern text alone (engine-spec §15 decision 2).
A merely malformed pattern is still not caught by ``infer_schema``. DuckDB
compiles regexes when the query runs, not when it is built, so a syntactically
bad pattern surfaces as the engine's own error during ``run`` - loudly, with
the offending pattern named, but not as a red/green light in the inspector.
Catching syntactic validity earlier would mean asking the engine, which
``infer_schema`` (a pure function of the schemas) must not do. The pattern
argument of the registry's regexp function keeps that runtime limitation.
"""

from __future__ import annotations

import logging
from typing import Any

from nineshift.engine.functions import unsupported_regex_construct
from nineshift.engine.model import FeatureTable, registered
from nineshift.engine.nodes._sql import quote_ident, sql_lit
from nineshift.engine.nodes._transform import TransformNode
from nineshift.engine.schema import FieldDef, FieldType, Schema, SchemaError

__all__ = ["StringTransform"]

logger = logging.getLogger(__name__)

#: The in-place operations this node can apply.
_ACTIONS = (
    "upper",
    "lower",
    "title",
    "title_first",
    "trim",
    "ltrim",
    "rtrim",
    "lpad",
    "rpad",
    "replace",
    "regex_replace",
    "substring",
)

#: Actions that need a ``width`` (padding).
_NEEDS_WIDTH = {"lpad", "rpad"}

#: Actions that need a ``find`` and a ``replace``.
_NEEDS_FIND = {"replace", "regex_replace"}

#: Actions that need a ``start`` position.
_NEEDS_START = {"substring"}


class StringTransform(TransformNode):
    type_id = "string.transform"
    display_name = "Transform Text"
    category = "transform"
    description = (
        "Change the case, trim or pad, replace, or take a substring of a text column."
    )

    @classmethod
    def params_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "field": {
                    "type": "string",
                    "description": "Text column to edit in place.",
                },
                "action": {
                    "type": "string",
                    "enum": list(_ACTIONS),
                    "description": "What to do: change the case, 'trim'/'ltrim'/"
                    "'rtrim' the ends, 'lpad'/'rpad' to a width, 'replace' literal "
                    "text, 'regex_replace' by pattern, or 'substring'.",
                },
                "find": {
                    "type": "string",
                    "description": "Literal text to find ('replace').",
                },
                "pattern": {
                    "type": "string",
                    "description": "Regular expression to match ('regex_replace').",
                },
                "replace": {
                    "type": "string",
                    "description": "Replacement text. In 'regex_replace' it may "
                    "contain back-references like \\1 (DuckDB treats $1 as "
                    "literal text, so \\1 is the only correct spelling).",
                },
                "case_sensitive": {
                    "type": "boolean",
                    "default": False,
                    "description": "Match 'find' exactly. Off by default, so "
                    "'street' also finds 'STREET'. Ignored by 'regex_replace' "
                    "(case is set by the pattern itself).",
                },
                "global": {
                    "type": "boolean",
                    "default": True,
                    "description": "Replace every match ('regex_replace'). Off "
                    "replaces only the first.",
                },
                "characters": {
                    "type": "string",
                    "description": "Characters to strip from the ends ('trim' family). "
                    "Default is whitespace.",
                },
                "width": {
                    "type": "integer",
                    "description": "Target length ('lpad'/'rpad'). A value already "
                    "at least this long is left alone, and a NULL is never padded.",
                },
                "fill": {
                    "type": "string",
                    "default": " ",
                    "description": "Padding character ('lpad'/'rpad'). Default is "
                    "a space.",
                },
                "pad_empty": {
                    "type": "boolean",
                    "default": True,
                    "description": "Pad an empty string ('lpad'/'rpad'). A NULL "
                    "is never padded either way; only empty strings are affected.",
                },
                "start": {
                    "type": "integer",
                    "description": "First character to keep ('substring'), 1-based. "
                    "Negative counts from the end.",
                },
                "length": {
                    "type": "integer",
                    "description": "How many characters to keep ('substring'). "
                    "Omitted means everything from 'start' on.",
                },
                "target": {
                    "type": "string",
                    "enum": ["in_place", "new"],
                    "default": "in_place",
                    "description": "'in_place' overwrites the column; 'new' adds "
                    "'name' and leaves the original alone.",
                },
                "name": {
                    "type": "string",
                    "description": "Name for the new column when 'target' is 'new'.",
                },
            },
            "required": ["field", "action"],
            "additionalProperties": False,
        }

    # -- param readers ----------------------------------------------------
    def _action(self) -> str:
        action = str(self.params.get("action", ""))
        if action not in _ACTIONS:
            raise SchemaError(
                f"Unknown action {action!r}",
                field="action",
                hint=f"Use one of: {', '.join(_ACTIONS)}.",
            )
        return action

    def _field_param(self) -> str:
        name = self.params.get("field")
        if name is None or not str(name).strip():
            raise SchemaError(
                f"{self.display_name} needs a 'field'",
                field="field",
                hint="Name the text column to change.",
            )
        return str(name)

    def _target(self) -> str:
        target = str(self.params.get("target", "in_place"))
        if target not in ("in_place", "new"):
            raise SchemaError(
                f"Unknown target {target!r}",
                field="target",
                hint="Use 'in_place' to overwrite the column, or 'new' to add one.",
            )
        return target

    def _new_name(self) -> str:
        name = self.params.get("name")
        if name is None or not str(name).strip():
            raise SchemaError(
                f"{self.display_name} needs a 'name' for the new column",
                field="name",
                hint='Give the new column a name, e.g. "STREET_CLEAN".',
            )
        return str(name)

    def _int_param(self, key: str, label: str) -> int:
        raw = self.params.get(key)
        if raw is None:
            raise SchemaError(
                f"{self.display_name} needs '{key}' for the '{label}' action",
                field=key,
                hint=self._param_hint(key),
            )
        try:
            return int(raw)
        except (TypeError, ValueError) as exc:
            raise SchemaError(
                f"'{key}' must be a whole number, got {raw!r}",
                field=key,
                hint=self._param_hint(key),
            ) from exc

    def _param_hint(self, key: str) -> str:
        if key == "width":
            return "Give a target length, e.g. 5 to pad a ZIP code to five digits."
        if key == "start":
            return "Give a 1-based position, e.g. 1 for the first character."
        return "Give a whole number."

    def _text_param(self, key: str) -> str:
        raw = self.params.get(key)
        if raw is None:
            raise SchemaError(
                f"{self.display_name} needs '{key}' for this action",
                field=key,
                hint="Fill in the matching text.",
            )
        return str(raw)

    # -- lookup -----------------------------------------------------------
    def _real(self, schema: Schema, name: str) -> FieldDef:
        """The actual ``FieldDef`` for ``name``, or a hinted ``SchemaError``."""
        found = schema.get_field(name)
        if found is None:
            from nineshift.engine.expr import suggest_field

            hint = None
            suggestion = suggest_field(name, schema.field_names())
            if suggestion is not None:
                hint = f"Did you mean {suggestion.upper()}?"
            else:
                hint = "Available fields: " + ", ".join(schema.field_names())
            raise SchemaError(
                f"Column {name!r} is not in the incoming table",
                field="field",
                hint=hint,
            )
        return found

    # -- config checks (shared by both halves) ----------------------------
    def _check_action_params(self) -> None:
        """Every action must carry the parameters it needs, or fail with a hint."""
        action = self._action()
        if action in _NEEDS_WIDTH:
            width = self._int_param("width", action)
            if width < 1:
                raise SchemaError(
                    f"'width' must be at least 1, got {width}",
                    field="width",
                    hint="A padding width of 0 or less would delete the value.",
                )
        if action in _NEEDS_FIND:
            self._text_param("find" if action == "replace" else "pattern")
            self._text_param("replace")
        if action == "regex_replace":
            # RE2-unsupported constructs are visible in the pattern text
            # alone, so refuse them here (spec §15 decision 2) rather than
            # letting DuckDB fail raw at run time.
            bad = unsupported_regex_construct(self._text_param("pattern"))
            if bad is not None:
                raise SchemaError(
                    f"This pattern uses {bad}, which RE2 cannot run.",
                    field="pattern",
                    hint="Rewrite it without look-around or backreferences: "
                    "character classes, anchors and alternation cover most cases.",
                )
        if action in _NEEDS_START:
            start = self._int_param("start", action)
            length = self.params.get("length")
            if length is not None:
                if int(length) < 1:
                    raise SchemaError(
                        f"'length' must be at least 1, got {length!r}",
                        field="length",
                        hint="Give a positive character count, or omit 'length' "
                        "to keep everything from 'start' on.",
                    )
                # start + length - 1 is the last character kept; a non-positive
                # end would make DuckDB return the whole tail instead of nothing.
                end = start + int(length) - 1
                if start > 0 and end < 1:
                    raise SchemaError(
                        f"'start' {start} with 'length' {length} ends before the "
                        "first character",
                        field="start",
                        hint="Use a 'start' of 1 or more, or a larger 'length'.",
                    )

    # -- schema -----------------------------------------------------------
    def infer_schema(self, input_schemas: dict[str, Schema]) -> dict[str, Schema]:
        in_schema = self._input_schema(input_schemas)
        self._check_action_params()

        source = self._real(in_schema, self._field_param())
        if source.type is FieldType.GEOMETRY:
            raise SchemaError(
                "Cannot edit a text column that is geometry",
                field="field",
                hint="Pick an attribute column, or cast the geometry first.",
            )

        if self._target() == "in_place":
            return {"out": self._result_schema(in_schema, in_schema.fields)}

        new_name = self._new_name()
        if in_schema.has_field(new_name):
            raise SchemaError(
                f"Column {new_name!r} already exists",
                field="name",
                hint="Pick a different name, or use 'in_place' to overwrite.",
            )
        fields = (*in_schema.fields, self._derived(in_schema, source, new_name))
        return {"out": self._result_schema(in_schema, fields)}

    def _derived(self, in_schema: Schema, source: FieldDef, new_name: str) -> FieldDef:
        """The new field: text for every action except a count-free substring.

        A substring keeps the source type when it is text, since it is a slice of
        that text; every other action produces varchar.
        """
        action = self._action()
        if action == "substring" and source.type is FieldType.VARCHAR:
            ftype = source.type
        else:
            ftype = FieldType.VARCHAR
        return FieldDef(
            name=new_name,
            type=ftype,
            nullable=True,
            null_semantics=source.null_semantics,
        )

    def _result_schema(
        self,
        in_schema: Schema,
        fields: tuple[FieldDef, ...],
    ) -> Schema:
        """The output schema: ``fields`` with the geometry flag recomputed.

        Editing a value never touches the geometry column, so the port keeps its
        CRS and geometry field exactly as they were.
        """
        geom = in_schema.geometry_field
        geom_kept = geom is not None and any(f.name == geom for f in fields)
        return Schema(
            fields=fields,
            geometry_field=geom if geom_kept else None,
            crs=in_schema.crs if geom_kept else None,
            row_count=in_schema.row_count,
            provenance={**in_schema.provenance, "source": self.type_id},
        )

    # -- execution --------------------------------------------------------
    def run(self, inputs: dict[str, FeatureTable]) -> dict[str, FeatureTable]:
        src = inputs["in"]
        out_schema = self.infer_schema({"in": src.schema})["out"]
        real_name = self._real(src.schema, self._field_param()).name

        # 'title' is built from list_transform with a lambda; regex_replace
        # needs flag support. Both are DuckDB extras, so say so up front.
        action = self._action()
        if action == "title":
            src.engine.require("list_transform")
        if action == "regex_replace":
            src.engine.require("regexp_replace_flags")

        with registered({"in": src}) as aliases:
            alias = aliases["in"]
            expr = self._expression(src.schema, real_name)
            if self._target() == "in_place":
                rel = src.sql(
                    src.engine.select_replacing(
                        alias, src.schema.field_names(), {real_name: expr}
                    )
                )
            else:
                new_name = self._new_name()
                rel = src.sql(
                    f"SELECT *, {expr} AS {quote_ident(new_name)} FROM {alias}"
                )

        return {"out": self._table(src, rel, schema=out_schema)}

    def _expression(self, schema: Schema, real_name: str) -> str:
        """The SQL expression for this action over ``real_name``.

        The column is always wrapped in ``CAST(... AS VARCHAR)``: trim, pad,
        length and friends exist only for text, and a numeric column should be
        edited as its printed form rather than fail with a binder error.
        """
        action = self._action()
        col = f"CAST({quote_ident(real_name)} AS VARCHAR)"

        if action in ("upper", "lower"):
            return f"{action}({col})"
        if action == "title":
            return self._title_expr(col)
        if action == "title_first":
            # Capitalise only the first character of the value, leaving the rest
            # as it is. "saint paul" -> "Saint paul"; "SAINT PAUL" -> "SAINT PAUL"
            # (the first letter is already upper, the rest is untouched).
            return f"concat(upper(substr({col}, 1, 1)), substr({col}, 2))"
        if action in ("trim", "ltrim", "rtrim"):
            fn = "trim" if action == "trim" else action
            chars = self.params.get("characters")
            if chars is not None and str(chars) != "":
                return f"{fn}({col}, {sql_lit(str(chars))})"
            return f"{fn}({col})"
        if action in ("lpad", "rpad"):
            width = self._int_param("width", action)
            fill = str(self.params.get("fill", " "))
            # DuckDB's lpad/rpad *truncate* a value longer than ``width`` - the
            # opposite of what "pad to width" means. Guarding on length keeps a
            # long value intact instead of silently cutting it off.
            #
            # A NULL stays NULL (DuckDB pads it to the full width of fill
            # characters, which is not "no padding"), and an empty string is
            # padded only when ``pad_empty`` asks for it.
            pad = f"{action}({col}, {width}, {sql_lit(fill)})"
            pad = f"CASE WHEN length({col}) >= {width} THEN {col} ELSE {pad} END"
            if not bool(self.params.get("pad_empty", True)):
                pad = f"CASE WHEN {col} = '' THEN {col} ELSE {pad} END"
            return f"CASE WHEN {col} IS NULL THEN NULL ELSE {pad} END"
        if action == "replace":
            find = self._text_param("find")
            repl = self._text_param("replace")
            if bool(self.params.get("case_sensitive", False)):
                return f"replace({col}, {sql_lit(find)}, {sql_lit(repl)})"
            # Literal find text: escape regex metacharacters so "St." stays "St.".
            return (
                f"regexp_replace({col}, {sql_lit(_escape_regex(find))}, "
                f"{self._replacement_literal(repl)}, 'gi')"
            )
        if action == "regex_replace":
            pattern = self._text_param("pattern")
            repl = self._text_param("replace")
            flags = "g" if bool(self.params.get("global", True)) else ""
            return (
                f"regexp_replace({col}, {self._regex_literal(pattern)}, "
                f"{self._replacement_literal(repl, keep_backrefs=True)}, {sql_lit(flags)})"
            )
        # substring
        start = self._int_param("start", "substring")
        length = self.params.get("length")
        if length is None:
            return f"substr({col}, {start})"
        return f"substr({col}, {start}, {int(length)})"

    def _title_expr(self, col: str) -> str:
        """Title case without ``initcap`` (which DuckDB does not have).

        Splits on spaces and upper-cases the first character of each word, so
        ``"hello world"`` becomes ``"Hello World"``. DuckDB's lambda syntax
        takes ``lambda x:`` (the old ``x ->`` form is deprecated), and an empty
        word (a leading or doubled space) stays empty.
        """
        return (
            f"array_to_string(list_transform(string_split({col}, ' '), "
            "lambda w: CASE WHEN w = '' THEN '' "
            "ELSE upper(substr(w, 1, 1)) || substr(w, 2) END), ' ')"
        )

    # -- SQL literals -----------------------------------------------------
    @staticmethod
    def _regex_literal(text: str) -> str:
        """Quote ``text`` as a regex *pattern*.

        ``regex_replace``'s own pattern slot is already regex syntax, so a
        ``regex_replace`` pattern is passed through as written (back-references
        and all); only the literal ``replace`` action escapes its find text, so
        a ``.`` in "St." stays a literal dot.
        """
        return sql_lit(text)

    @staticmethod
    def _replacement_literal(text: str, *, keep_backrefs: bool = False) -> str:
        """Quote ``text`` as a regex *replacement*.

        Backslashes are structural in a replacement (``\\1`` is a group
        reference), so they are doubled to survive one round of unescaping -
        except in ``regex_replace`` mode, where back-references are the point.
        """
        if keep_backrefs:
            return sql_lit(text)
        return sql_lit(text.replace("\\", "\\\\"))


def _escape_regex(text: str) -> str:
    """Escape regex metacharacters so ``text`` matches itself literally."""
    out: list[str] = []
    for ch in text:
        if ch in r"\.^$|?*+()[]{}":
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)
