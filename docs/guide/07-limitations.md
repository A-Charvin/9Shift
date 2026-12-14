# Known limitations

These are deliberate boundaries, not bugs. Most of them concern data that
belongs to the source system rather than to the transformation.

## Delivery

- **One manifest profile per delivery.** Layers from several authorities are
  kept separate (keyed by layer + place, one FileGDB per authority), but the
  package manifest records the profile of the authority configured last.
- **No automatic AddCode assignment.** 9Shift flags blank AddCode values;
  the disambiguation codes themselves come from the addressing authority.

## Source data

- **9Shift never invents values.** If a source has no street name, no house
  number or a blanked field, the output has the same gap and the validator
  reports it. Missing data must be fixed at the source by the data owner.
- **Duplicate addresses and NGUIDs come from the source.** 9Shift reports
  them; it does not decide which record is correct.
- **Geometry is passed through.** 9Shift converts attributes and standards;
  it does not edit, merge or redraw geometry.

## Formats and model limits

- **FileGDB DateTime has no time-zone offset.** Use UTC values if the
  carrier requires it.
- **Some model constraints cannot be enforced over existing data.** If a
  required field already contains NULLs, the writer keeps it nullable and
  Validate reports the rows instead of silently dropping them.
- **Only the NENA layers in the model are available.** Other feature classes
  can be read and transformed as generic data, but not delivered as NG911
  layers.

## Performance

- **Very large layers take minutes.** Reading tens of thousands of rows from
  a live ArcGIS service is the slow part; writing is fast.

## Platform

- **Exact-schema writing needs the GDAL bindings**, which the Windows build
  bundles. Elsewhere the writer falls back to the plain GDAL write (values
  are written, model metadata such as widths and domains is not).
- **Distribution packaging is not finished yet.** For now the app runs from
  the development setup described in the repository README.
