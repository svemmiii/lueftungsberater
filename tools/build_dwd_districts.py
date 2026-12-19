"""Build the independent DWD Kreis layer from an offline WFS GeoJSON export."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
import zlib

SOURCE = ("https://maps.dwd.de/geoserver/wfs?service=WFS&version=2.0.0&request=GetFeature"
          "&typeNames=dwd:Warngebiete_Kreise&outputFormat=application/json")


def rows(path):
    features = json.loads(path.read_bytes())["features"]
    items = {}
    for item in features:
        props = item["properties"]
        code = str(props["WARNCELLID"])
        geometry = item["geometry"]
        if (len(code) != 9 or not code.isdigit() or code in items
                or geometry["type"] not in ("Polygon", "MultiPolygon")
                or not geometry["coordinates"]):
            raise ValueError(f"Unusable feature {code}")
        raw = json.dumps(geometry, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
        items[code] = (code, zlib.compress(raw, 9), sha256(code.encode() + raw).digest())
    return [items[key] for key in sorted(items)]


def build(path, output):
    if output.exists():
        raise FileExistsError(output)
    records = rows(path)
    fingerprint = sha256(b"".join(row[2] for row in records)).hexdigest()
    if len(records) != 402 or fingerprint != "ae07a8fa984462db3328a3b3aae076beca9743e1bb16ea88437ae25f24525526":
        raise ValueError(f"Unreviewed DWD edition {len(records)} / {fingerprint}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(output)) as db, db:
        db.execute("PRAGMA page_size=1024")
        db.execute("CREATE TABLE district(code TEXT PRIMARY KEY, shape BLOB, digest BLOB) WITHOUT ROWID")
        db.executemany("INSERT INTO district VALUES(?,?,?)", records)
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Invalid SQLite file")


if __name__ == "__main__":
    build(Path(sys.argv[1]), Path(sys.argv[2]))
