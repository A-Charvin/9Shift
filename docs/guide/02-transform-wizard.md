# The transform wizard

The wizard converts one NENA layer at a time. Six steps, each with a
Continue button at the bottom - a step only lets you continue when its
required inputs are satisfied.

![The six wizard steps](wizard-flow.svg)

## 1. Carrier and agency

- **Carrier** - Bell or TELUS. The Canadian data model is the same either
  way; this sets whose onboarding values apply.
- **Place / authority name** - used for saved profiles and package file
  names (for example `Frontenac`).
- **Agency ID (your domain)** and **Discrepancy Agency ID** - your agency's
  domain name, for example `yourcounty.ca`. The discrepancy ID is usually
  the same value.

## 2. Layer and source

- **NENA layer** - the feature class you are producing (for example
  RoadCenterLine or SiteStructureAddressPoint).
- **Source type** - a file on this computer, or a URL of an ArcGIS service.
- **Read fields & suggest mappings** - loads the source's fields and sample
  rows, proposes matches, and prepares the Mapping step.

You can add several sources; they are stacked into one table before mapping.
That is for the same layer published in pieces, not for different layers.

## 3. Mapping

One row per NENA field. This is where most of the work happens - see
[Mapping fields](03-mapping.md). Continue stays blocked until every required
field is actually satisfied.

## 4. Questions

Layer-specific extras that do not belong in a single row. Currently that is
**AddCode**: the short disambiguation code carriers expect when a street
address may repeat across municipalities.

## 5. Preview

**Preview transformed sample** runs the real transformation on a sample of
your rows and shows the first rows plus the required-field blanks. This is
the same code path as the final run, so a clean preview means the mapping is
sound. Fix anything shown here before continuing.

## 6. Run and package

- **File Geodatabase output / GeoPackage output** - where the layer is
  written. The default name is
  `NG911_<place>_<layer>_<timestamp>`, stamped when you run. Browse… picks a
  folder and name.
- **Run transform** - writes both formats. A finished run is added to the
  delivery list automatically.
- **Convert another layer** - back to step 2 to set up the next layer; the
  delivery list keeps what you already ran.
- **Create delivery zip** - packages every layer in the delivery list into
  one zip: the layers are merged into a single FileGDB and a single
  GeoPackage, with a manifest.

Tip: the delivery list survives closing the wizard; use × on an entry to
drop it.
