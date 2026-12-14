# 9Shift user guide

9Shift turns your municipal address and road data into carrier-ready NG911
deliveries (NENA GIS Data Model v3, Canadian profile) and checks finished
files the way a carrier would.

## How this guide is organized

| Page | What it covers |
| --- | --- |
| [Getting started](01-getting-started.md) | What 9Shift does, supported data, opening the app |
| [The transform wizard](02-transform-wizard.md) | The six steps, from agency setup to a finished delivery |
| [Mapping fields](03-mapping.md) | The field-by-field screen: suggestions, conversions, fallbacks, expressions |
| [Validating output](04-validate.md) | Checking finished files, severities, exporting flagged features |
| [Delivery and packaging](05-delivery.md) | One delivery from many layers, manifests, deltas |
| [Troubleshooting](06-troubleshooting.md) | Common messages and what to do about them |
| [Known limitations](07-limitations.md) | What 9Shift does not do (yet) |

## The short version

1. Pick your NENA layer and load your source (a file or a live ArcGIS
   service).
2. Map your fields to the NENA ones - 9Shift suggests matches and converts
   common spellings.
3. Preview, run, and the layer is written as a FileGDB and a GeoPackage.
4. Repeat for each layer; package them into one delivery zip.
5. Validate the finished files before sending them on.
