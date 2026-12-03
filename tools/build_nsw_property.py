#!/usr/bin/env python3
"""Convert a NSW Spatial Services statewide Property layer export into JSoft SQLite.

Requires GDAL Python bindings (Ubuntu: python3-gdal). Input may be a file
geodatabase, shapefile, GeoPackage or GeoJSON with an identified CRS. The
official export is preferred over tens of thousands of small REST requests.
Only principal addressed property polygons are kept; no private data.
"""
import argparse
import datetime
import math
import pathlib
import re
import sqlite3
import struct
import zipfile
import hashlib
from osgeo import ogr, osr, gdal

ATTRIBUTION = "© State of New South Wales (Spatial Services, a business unit of the Department of Customer Service NSW). Adapted by JSoft."
SOURCE = "https://portal.spatial.nsw.gov.au/server/rest/services/NSW_Land_Parcel_Property_Theme_multiCRS/FeatureServer/12"
SCHEMA = "jsoft-property-v1"

def choose_layer(path, name):
    dataset = ogr.Open(str(path))
    if dataset is None:
        raise ValueError(f"Cannot open {path}")
    for i in range(dataset.GetLayerCount()):
        layer = dataset.GetLayerByIndex(i)
        if layer.GetName().lower() == name.lower():
            return dataset, layer
    if dataset.GetLayerCount() == 1:
        return dataset, dataset.GetLayerByIndex(0)
    raise ValueError("Choose the Property layer explicitly: " + ", ".join(dataset.GetLayerByIndex(i).GetName() for i in range(dataset.GetLayerCount())))

def rings_of(geometry):
    kind = ogr.GT_Flatten(geometry.GetGeometryType())
    if kind == ogr.wkbPolygon:
        for i in range(geometry.GetGeometryCount()):
            r = geometry.GetGeometryRef(i)
            pts = []
            for j in range(r.GetPointCount()):
                x, y, *_ = r.GetPoint(j)
                if not (math.isfinite(x) and math.isfinite(y) and 140 <= x <= 160 and -38 <= y <= -27):
                    raise ValueError("Coordinates outside expected NSW bounds")
                q = (round(x * 10**7), round(y * 10**7))
                if not pts or q != pts[-1]:
                    pts.append(q)
            if len(pts) > 1 and pts[0] == pts[-1]:
                pts.pop()
            if len(set(pts)) < 3:
                if i == 0:
                    return
                continue
            yield pts
    elif kind in (ogr.wkbMultiPolygon, ogr.wkbGeometryCollection):
        for i in range(geometry.GetGeometryCount()):
            yield from rings_of(geometry.GetGeometryRef(i))

def clean_label(address, house):
    address = re.sub(r"\s+", " ", str(address or "")).strip(" ,")
    house = re.sub(r"\s+", " ", str(house or "")).strip(" ,")
    if not address or not house or address.lower() in {"unknown", "not available", "null"}:
        return ""
    # Official exports may provide the house number separately or already
    # include it in the principal address. Never duplicate it.
    if not re.match(re.escape(house) + r"(?:\s|,|$)", address, re.I):
        address = f"{house} {address}"
    return address

def convert(source, output, layer_name, min_count):
    gdal.UseExceptions()
    dataset, layer = choose_layer(source, layer_name)
    definition = layer.GetLayerDefn()
    fields = {definition.GetFieldDefn(i).GetName().lower(): i for i in range(definition.GetFieldCount())}
    if not {"address", "housenumber"}.issubset(fields):
        raise ValueError("Input is not the Property layer: expected address and housenumber fields")
    source_crs = layer.GetSpatialRef()
    if source_crs is None:
        raise ValueError("Input CRS missing; export with an explicit GDA2020 or WGS84 CRS")
    source_crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    target = osr.SpatialReference()
    target.ImportFromEPSG(4326)
    target.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    transform = osr.CoordinateTransformation(source_crs, target)
    pending = pathlib.Path(str(output) + ".building")
    pending.unlink(missing_ok=True)
    seen = kept = skipped = repaired = 0
    db = sqlite3.connect(pending)
    try:
        db.executescript("""
            PRAGMA journal_mode=OFF;
            PRAGMA synchronous=OFF;
            PRAGMA temp_store=MEMORY;
            CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE properties(id INTEGER PRIMARY KEY, source_id INTEGER, propid TEXT, label TEXT NOT NULL, geometry BLOB NOT NULL);
            CREATE VIRTUAL TABLE property_index USING rtree(id,min_lon,max_lon,min_lat,max_lat);
        """)
        for feature in layer:
            seen += 1
            label = clean_label(feature.GetField(fields["address"]), feature.GetField(fields["housenumber"]))
            if not label:
                skipped += 1
                continue
            geom = feature.GetGeometryRef()
            if geom is None or geom.IsEmpty():
                skipped += 1
                continue
            geom = geom.Clone()
            if geom.HasCurveGeometry():
                geom = geom.GetLinearGeometry()
            if geom.Transform(transform) != 0:
                raise ValueError(f"CRS transform failed at feature {feature.GetFID()}")
            if not geom.IsValid():
                geom = geom.MakeValid()
                repaired += 1
            rings = list(rings_of(geom))
            if not rings:
                skipped += 1
                continue
            data = bytearray(struct.pack("<i", len(rings)))
            xs, ys = [], []
            for ring in rings:
                data.extend(struct.pack("<i", len(ring)))
                for x, y in ring:
                    data.extend(struct.pack("<ii", x, y))
                    xs.append(x)
                    ys.append(y)
            kept += 1
            propid = feature.GetField(fields["propid"]) if "propid" in fields else None
            db.execute("INSERT INTO properties VALUES(?,?,?,?,?)", (kept, feature.GetFID(), propid, label, data))
            db.execute("INSERT INTO property_index VALUES(?,?,?,?,?)", (kept, min(xs)/1e7, max(xs)/1e7, min(ys)/1e7, max(ys)/1e7))
            if kept % 20000 == 0:
                db.commit()
                print(f"Kept {kept:,} / seen {seen:,}", flush=True)
        if kept < min_count:
            raise ValueError(f"Only {kept:,} addressed polygons; expected at least {min_count:,}. Do not publish a partial export as NSW.")
        metadata = {"schema": SCHEMA, "state": "NSW", "source": SOURCE, "attribution": ATTRIBUTION,
                    "crs": "EPSG:4326", "geometry": "rings-e7-le", "built_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "features_seen": str(seen), "features_kept": str(kept), "features_skipped": str(skipped), "geometries_repaired": str(repaired)}
        db.executemany("INSERT INTO metadata VALUES(?,?)", metadata.items())
        db.commit()
        assert db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert db.execute("SELECT count(*) FROM property_index").fetchone()[0] == kept
        assert db.execute("SELECT count(*) FROM properties").fetchone()[0] == kept
    finally:
        db.close()
    pending.replace(output)
    if output.stat().st_size > 4_000_000_000:
        raise ValueError("SQLite exceeds current APK's 4 GB installation limit")
    print(f"Seen {seen:,}; kept {kept:,}; skipped {skipped:,}; repaired {repaired:,}; {output.stat().st_size:,} bytes")

def main():
    p = argparse.ArgumentParser()
    p.add_argument("source", type=pathlib.Path)
    p.add_argument("output", type=pathlib.Path)
    p.add_argument("--layer", default="Property")
    p.add_argument("--min-count", type=int, default=1)
    args = p.parse_args()
    convert(args.source, args.output, args.layer, args.min_count)
    archive = args.output.with_name("nsw-property-sqlite.zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as z:
        z.write(args.output, "nsw-property.sqlite")
    digest = hashlib.sha256()
    with archive.open("rb") as f:
        for chunk in iter(lambda: f.read(1024*1024), b""):
            digest.update(chunk)
    archive.with_suffix(".zip.sha256").write_text(f"{digest.hexdigest()}  {archive.name}\n")
    print(f"ZIP size {archive.stat().st_size:,} bytes")
    if archive.stat().st_size >= 2*1024**3:
        raise ValueError("ZIP exceeds GitHub's single-release-asset limit; split distribution required")

if __name__ == "__main__":
    main()
