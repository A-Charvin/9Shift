# Mapping fields

Each row maps one NENA target field. The left side names the target (with
pills like **Required**, **If applicable** and a type chip such as
`code list`, `number` or `date`); the right side is how you fill it.

## The three tiers

- **Required** - the delivery cannot succeed without it. Continue is blocked
  until it is satisfied.
- **If applicable** - required when your data has that thing (for example a
  house number for a normal civic address). Optional rows can be added from
  **All fields** at the bottom.
- Everything else is optional.

## Fill modes

- **Existing field** - copy one source column. Use **If blank, use** to name
  a second field as a fallback (for example NAME_FULL when STREET_BODY_NAME
  has gaps).
- **Combine fields** - join several columns in order, with a separator.
- **Set a value** - the same value on every row (a text, a code from a list,
  or a date and time - the calendar field has a **Now** button).

### Advanced expressions

With **Set a value** active, turn on **Use an expression instead**. The
editor is plain DuckDB SQL over your source fields:

- **Fields** - click a field name to insert it.
- **Sample values** - after choosing a field, its distinct sample values are
  listed; click one to insert it quoted.
- **Building blocks** - CASE WHEN, AND/OR, IS NULL, IN, comparisons and a
  few string functions.
- **Test on sample rows** - runs the expression against real sample rows and
  shows the results (or the exact syntax error).

Example - left municipality decides the province code:

```sql
CASE WHEN LEFT_MUNICIPALITY = 'Some Township' THEN 'ON' ELSE 'ON' END
```

## Suggestions (the orange tag)

Rows matched automatically from your source field names carry a
**Suggested** tag. Matching uses exact names, known Ontario field-name
patterns, word meaning (St_PreMod = street name pre modifier matches
PRE_MODIFIER) and sample values. Suggestions are proposals, not decisions -
review them. Editing a row removes the tag.

## Values that do not fit

When a chosen source contains values that cannot go into the target
(width, type, range or code list), the row is flagged and shows the offending
values. Continue is blocked until you either:

- pick another field,
- fix the values in the **convert** panel (each value gets a box for its
  corrected value), or
- change the policy for values that are not valid NENA codes: keep them,
  leave them blank, or replace with Other/Unknown.

Known spellings (case variants, `Ontario` -> `ON`, `EVEN` -> `E`, ...) convert
automatically and are not flagged.

## Special rows

- **NGUID** - minted from a local ID field. Choose a unique, stable field
  (GlobalID or your own address ID). The assembled value is
  `urn:emergency:uid:gis:<layer>:<id>:<agency domain>`. Once a delivery has
  been sent, this choice must never change.
- **Parity_L / Parity_R** - grouped in one box. Turn on **Derive from address
  ranges** to compute parity from the mapped From/To numbers (numbers only,
  never geometry); the four range fields must be chosen. Turn it off to use
  your source parity values instead.
- **St_Name** - carries the French/English toggle used when parsing street
  types and directions.

## Managing fields

**All fields** at the bottom lists every field in the layer: required ones
are checked and locked, any other can be toggled on or off. Optional rows can
also be removed with the × next to their name.
