# Jsoft-Camera-Data

Public offline NSW address data for JSoft Camera. The Android application's source code remains in its separate private repository.

The release ZIP contains a single file, `nsw-gnaf.sqlite`. Download and install through JSoft Camera's **Download NSW address database** menu, or extract and import manually.

Dataset: November 2026 G-NAF (GDA2020), 4,551,367 converted address records. See [Releases](../../releases) for published assets and [DATA-LICENCE.md](DATA-LICENCE.md) for the source, modifications, required attribution and licence conditions.

This repository contains only data preparation scripts, the data publishing workflow and licensing information.

## NSW Property boundaries (new, separate dataset)

The property polygon archive is independent of G-NAF. It is built from the official NSW Spatial Services statewide Property layer bulk export (not the Lot or Property Fragment layers). Request the [GDA2020 Property export](https://data.nsw.gov.au/data/en/dataset/1-4ed12ae0987642deb03eb97fa3421a7c), including address and housenumber, as a zipped File Geodatabase with explicit CRS. The portal may send an email download link.

Run **Build and publish NSW property boundaries** with the export URL; if the URL is private, set repository Actions secret `NSW_PROPERTY_EXPORT_URL` instead. The workflow builds a validated artifact and can publish to the fixed `nsw-property-v1` tag when the publish input is enabled. G-NAF remains the latest release. The initial property release does not exist until the first full successful export build. A minimum record-count guard is not proof of statewide completeness; confirm the export covers all NSW and examine counts before publishing. See [PROPERTY-DATA-LICENCE.md](PROPERTY-DATA-LICENCE.md).

Manual conversion on Linux with `python3-gdal`:
```sh
/usr/bin/python3 tools/build_nsw_property.py exported.gdb nsw-property.sqlite --layer Property --min-count 1000000
```
