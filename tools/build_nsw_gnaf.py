#!/usr/bin/env python3
"""Convert the official G-NAF GDA2020 PSV ZIP to a compact NSW SQLite index."""
import argparse, csv, io, math, pathlib, sqlite3, zipfile

ATTRIBUTION = ("Incorporates or developed using G-NAF © Geoscape Australia "
               "licensed by the Commonwealth of Australia under the Open Geo-coded "
               "National Address File (G-NAF) End User Licence Agreement.")
LICENCE = "https://data.gov.au/data/dataset/geocoded-national-address-file-g-naf/resource/09f74802-08b1-4214-a6ea-3591b2753d30"

def rows(z, name):
    matches = [n for n in z.namelist() if pathlib.PurePosixPath(n).name.upper() == name.upper()]
    if len(matches) != 1:
        raise ValueError(f"Expected one {name}, found {len(matches)}")
    with z.open(matches[0]) as raw, io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f, delimiter="|", quoting=csv.QUOTE_NONE)

def n(r, prefix):
    return "".join(r.get(prefix+s, "") or "" for s in ("_PREFIX", "", "_SUFFIX"))

def convert(archive, output):
    output = pathlib.Path(output)
    temp = output.with_suffix(".building")
    if temp.exists():
        temp.unlink()
    with zipfile.ZipFile(archive) as z, sqlite3.connect(temp) as db:
        db.executescript("""
        PRAGMA journal_mode=OFF;
        PRAGMA synchronous=OFF;
        PRAGMA temp_store=FILE;
        CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE addresses(cell INTEGER NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL, label TEXT NOT NULL);
        CREATE TABLE geocodes(pid TEXT PRIMARY KEY, lat REAL, lon REAL) WITHOUT ROWID;
        CREATE TABLE details(pid TEXT PRIMARY KEY, label TEXT) WITHOUT ROWID;
        """)
        streets = {r["STREET_LOCALITY_PID"]: " ".join(x for x in
                   (r["STREET_NAME"], r.get("STREET_TYPE_CODE"), r.get("STREET_SUFFIX_CODE")) if x)
                   for r in rows(z,"NSW_STREET_LOCALITY_psv.psv") if not r.get("DATE_RETIRED")}
        localities = {r["LOCALITY_PID"]: r["LOCALITY_NAME"]
                      for r in rows(z,"NSW_LOCALITY_psv.psv") if not r.get("DATE_RETIRED")}
        def geocodes():
            for r in rows(z,"NSW_ADDRESS_DEFAULT_GEOCODE_psv.psv"):
                if r.get("DATE_RETIRED") or r.get("GEOCODE_TYPE_CODE") in ("STL","LOC"):
                    continue
                try:
                    lat,lon=float(r["LATITUDE"]),float(r["LONGITUDE"])
                except (ValueError, TypeError):
                    continue
                if -38<=lat<=-27 and 140<=lon<=155:
                    yield r["ADDRESS_DETAIL_PID"],lat,lon
        db.executemany("INSERT OR REPLACE INTO geocodes VALUES(?,?,?)",geocodes())
        db.commit()
        def details():
            for r in rows(z,"NSW_ADDRESS_DETAIL_psv.psv"):
                if r.get("DATE_RETIRED") or r.get("CONFIDENCE") == "-1" or r.get("ALIAS_PRINCIPAL") == "A":
                    continue
                street=streets.get(r["STREET_LOCALITY_PID"])
                locality=localities.get(r["LOCALITY_PID"])
                num=n(r,"NUMBER_FIRST")
                last=n(r,"NUMBER_LAST")
                if not num:
                    lot=n(r,"LOT_NUMBER")
                    num="LOT "+lot if lot else ""
                if not (street and locality and num):
                    continue
                if last: num += "-"+last
                unit=n(r,"FLAT_NUMBER")
                level=n(r,"LEVEL_NUMBER")
                pre=("UNIT "+unit+" " if unit else "")+("LEVEL "+level+" " if level else "")
                label=(pre+num+" "+street+", "+locality+" NSW "+(r.get("POSTCODE") or "")).strip()
                yield r["ADDRESS_DETAIL_PID"],label
        db.executemany("INSERT OR REPLACE INTO details VALUES(?,?)",details())
        db.commit()
        # floor is computed in Python for SQLite builds without math functions.
        def joined():
            for lat,lon,label in db.execute("SELECT g.lat,g.lon,d.label FROM geocodes g JOIN details d USING(pid)"):
                cell=(math.floor(lat*100)+9000)*36001+math.floor(lon*100)+18000
                yield cell,lat,lon,label
        db.executemany("INSERT INTO addresses VALUES(?,?,?,?)",joined())
        count=db.execute("SELECT count(*) FROM addresses").fetchone()[0]
        if count < 1000000:
            raise ValueError(f"Unexpectedly small NSW dataset: {count}")
        db.executescript("DROP TABLE geocodes; DROP TABLE details; CREATE INDEX addresses_cell ON addresses(cell);")
        db.executemany("INSERT INTO metadata VALUES(?,?)",[
            ("schema","jsoft-gnaf-v1"),("state","NSW"),("source",pathlib.Path(archive).name),
            ("attribution",ATTRIBUTION),("licence",LICENCE),("count",str(count))])
        db.commit()
        db.execute("VACUUM")
        assert db.execute("PRAGMA quick_check").fetchone()[0]=="ok"
        print(f"NSW address rows: {count:,}",flush=True)
    temp.replace(output)
    print(f"{output}: {output.stat().st_size:,} bytes")

if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive",help="Official G-NAF GDA2020 PSV ZIP")
    p.add_argument("output",nargs="?",default="nsw-gnaf.sqlite")
    a=p.parse_args()
    convert(a.archive,a.output)
