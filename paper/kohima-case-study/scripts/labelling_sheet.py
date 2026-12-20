"""Blind labelling sheet (CSV) and Google Earth Pro pins (KML) from TerraX's validation sample, plus the key.

The sheet has no map class and is shuffled (TerraX's ids run class by class), so labels are made blind to the map.
The key (id -> map class) is written separately, for computing accuracy afterwards.

Usage: python labelling_sheet.py [sample folder]   (default sample; the TerraX sample files are in <folder>/key)
"""
import csv
import glob
import random
import sys
from xml.sax.saxutils import escape

D = sys.argv[1] if len(sys.argv) > 1 else "sample"
src = glob.glob(f"{D}/key/*_validation_sample.csv")[0]
with open(src, encoding="utf-8") as f:
    rows = list(csv.DictReader(f))
random.Random(20250102).shuffle(rows)  # a fixed seed, so the order can be rebuilt
with open(f"{D}/kohima_labelling_sheet.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["order", "point_id", "lat", "lon", "paste_into_google_earth", "before_image_date", "after_image_date",
                "reference_class", "known_on_ground", "notes"])
    for i, r in enumerate(rows, 1):
        w.writerow([i, r["id"], r["lat"], r["lon"], f'{float(r["lat"]):.6f}, {float(r["lon"]):.6f}', "", "", "", "", ""])
with open(f"{D}/key/kohima_sample_key.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["point_id", "map_class", "row", "col"])
    for r in sorted(rows, key=lambda r: r["id"]):
        w.writerow([r["id"], r["map_class"], r["row"], r["col"]])
pins = "\n".join(
    f'    <Placemark><name>{escape(r["id"])}</name><description>Order {i}</description>'
    f'<Point><coordinates>{r["lon"]},{r["lat"]},0</coordinates></Point></Placemark>'
    for i, r in enumerate(rows, 1))
with open(f"{D}/kohima_sample_points.kml", "w", encoding="utf-8") as f:
    f.write('<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2">\n  <Document>\n'
            "    <name>Kohima validation sample (300 points)</name>\n" + pins + "\n  </Document>\n</kml>\n")
print(len(rows), "points; first three in labelling order:", [r["id"] for r in rows[:3]])
