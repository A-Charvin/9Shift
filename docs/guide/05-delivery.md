# Delivery and packaging

![From single-layer runs to one delivery](delivery.svg)

## One run, one layer

Every transform run produces one NENA layer as its own FileGDB and its own
GeoPackage. The Run step shows exactly what it wrote:

```
FGDB: C:\Users\you\9Shift\Outputs\Untitled\NG911_YourCounty_RoadCenterLine_20261212T203646Z.gdb
GPKG: C:\Users\you\9Shift\Outputs\Untitled\NG911_YourCounty_RoadCenterLine_20261212T203646Z.gpkg
```

A finished run is added to the **delivery** list automatically - the list is
exactly what will be packaged, so there is nothing to "add again". Use × to
drop an entry, or **Convert another layer** to run the next feature class.

## Packaging the delivery

**Create delivery zip** packages every layer in the delivery list:

- Layers in the same format are merged into **one FileGDB** with every
  feature class and **one GeoPackage** with every layer (not a bag of
  separate files).
- The zip is named `ng911-<place>-<timestamp>.zip` and contains the merged
  GDB, the merged GPKG, and `manifest.json`.

The manifest records the profile used (place, carrier, agency IDs, source
URLs, every mapping, NGUID and parity settings), a SHA-256 and size for each
file, and a per-NGUID snapshot of every layer - the baseline a delta is
diffed against later.

Rename the zip if you like; the contents are what matters.

## Delta packages

After onboarding, carriers normally want only the changes. In the delta
section, point at the previous run's FGDB/GPKG:

- added and changed rows ship with the new values,
- rows that disappeared ship retired, with `Expire` stamped.

## Sending it

The delivery zip is what goes to the carrier's NG911 onboarding channel
(Bell or TELUS). Keep the manifest with it - it is your record of exactly
what was sent.
