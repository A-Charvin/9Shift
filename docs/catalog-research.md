# Node catalog research

Scope research for 9Shift's node library: what a mature commercial
data-transformation app covers, so our own catalog can be planned against a
known breadth rather than invented ad hoc. This is a capability inventory, not a
feature-by-feature copy - 9Shift's nodes are its own modules.

Source: the published reference documentation of a leading commercial
data-transformation product, consulted 2026-11-23. The individual topic pages
are JavaScript-rendered and returned a 404 redirect to a plain fetch, but the
**complete index** exposed every entry name with its category memberships and a
one-line capability summary. The findings below come from that index.

## The category model

The reference organizes roughly 600 entries into 19 categories:

3D · **Attributes** · Calculated Values · Cartography and Reports · Coordinates ·
Data Quality · Database · Filters and Joins · Format Specific · Geometries ·
Integrations · Point Clouds · Rasters · Spatial Analysis · Strings · Web ·
Workflows

Four matter most for 9Shift's attribute-node wave: **Attributes**,
**Strings**, **Calculated Values**, and **Data Quality**.

## The Attributes category

Thirty entries. The important design signal: **the category is built around one
multi-purpose entry plus focused single-purpose ones.**

| Entry | What it does |
|---|---|
| **AttributeManager** | The flagship: adds, renames, copies, deletes, reorders attributes; sets values from constants, other attributes, conditionals, expressions, or parameters; values may reference adjacent features. |
| AttributeCreator | Adds attributes, optionally with values (which may reference other features). |
| AttributeCopier | Copies an attribute to a new name, original left intact. |
| AttributeRenamer | Renames one or more attributes, values retained. |
| BulkAttributeRenamer | Renames many attributes by pattern / prefix-suffix rules. |
| AttributeRemover | Removes selected attributes and list attributes. |
| BulkAttributeRemover | Removes attributes matching a pattern. |
| AttributeKeeper | Removes everything except the named attributes (inverse of Remover). |
| AttributeSplitter | Splits values on a delimiter or fixed-width pattern into a list attribute. |
| AttributeExploder | Turns every attribute into name/value pairs - as a list, or as one new feature per pair. |
| AttributeExposer | Surfaces format-level (hidden) attributes so downstream nodes can use them. |
| NullAttributeMapper | Maps values to/from null, empty string, and *missing* attributes. |
| AttributeRangeMapper | Classifies numeric values into user-defined ranges, adding a range-label attribute. |
| AttributeRounder | Rounds numerics to N decimals; nearest / up / down. |
| AttributeTrimmer | Strips leading/trailing characters from selected attributes. |
| AttributeDereferencer | Indirect lookup: one attribute names another whose value is fetched. |
| AttributeFileReader / Writer | Reads an external file into an attribute / writes an attribute out to a file. |
| AttributeCompressor / Decompressor | Compresses/encrypts attribute values and reverses it. |
| AttributeEncoder | Encodes attribute values (text encoding). |
| AttributePivoter | Restructures rows into a pivot table with summary statistics. |
| AttributeFilter | Routes features to output ports by attribute value. |
| AttributeRangeFilter | Routes features by numeric range. |
| AttributeValidator | Validates attributes against test conditions, routing pass/fail and reporting failures. |

Also in this category (list-oriented, lower priority for us): Aggregator,
Deaggregator, List{Builder, Concatenator, Copier, Exploder, Indexer, Populator,
Renamer, Sorter, ExpressionPopulator}, DatabaseJoiner.

## The Strings category

| Entry | What it does |
|---|---|
| StringReplacer | Replaces substrings by literal text or **regular expression**. |
| StringPairReplacer | Replaces characters by replacement key/value pairs. |
| StringSearcher | Regex match, populating captured groups. |
| StringCaseChanger | UPPER, lower, Title, or Full Title Case. |
| StringPadder | Pads left/right to a length with a character. |
| StringConcatenator | Joins any number of attributes, parameters, and constants. |
| StringFormatter | Reformats held data (numbers, dates, etc.). |
| SubstringExtractor | Extracts a character range. |
| StringLengthCalculator | String length / blob byte count. |

## Calculated Values

ExpressionEvaluator (math over feature functions, string/math functions,
operators, attributes, literals, parameters) · StatisticsCalculator ·
AttributeRounder · SubstringExtractor · DateTimeStamper, and the date/time set.

## Data Quality

AttributeValidator · NullAttributeMapper · geometry validity checkers ·
duplicate/unique checkers, plus the "require" family.

## What this means for 9Shift

9Shift today has 38 nodes: 8 readers, 8 writers, and attribute/geometry/
validation transforms including `field.create`, `field.rename`, `field.cast`,
`field.select`, `field.replace`, `row.filter`, `row.sort`, `row.dedupe`,
`validate.required`, `validate.domain`, `validate.unique`.

Gaps worth filling, mapped to what exists:

1. **A flagship `field.manage`** - the AttributeManager pattern. One node that
   adds / renames / copies / deletes / reorders in a single operation, with
   values settable from constants, other fields, conditionals, or expressions.
   This is the single highest-value addition and directly matches the user's
   "some nodes should let people do more than one thing" observation.
2. **Field removal / retention as first-class nodes** - `field.remove` (named,
   or by pattern) and `field.keep` (everything except). Today `field.select`
   partly covers this; pattern-based bulk forms do not exist.
3. **String family** - `string.replace` (literal + regex), `string.case`,
   `string.trim`/`pad`, `string.split` (delimiter or fixed-width), `string.concat`.
4. **Range mapping** - `field.range_map`: bucket numerics into labeled ranges.
5. **Null/empty mapping** - a node that maps null ↔ empty string ↔ missing, since
   our readers already track null semantics.
6. **Conditional values** - the "set this field when…" pattern (CASE WHEN),
   building on the existing `expr.py` validator.

Design stance: keep each node a drop-in module (per the authoring guide),
favor the **declarative field-expression** model with a Python escape hatch, and
prefer one capable node with modes over several narrow ones where the capable
form is genuinely clearer - but do not collapse distinct operations into a
single confusing node.