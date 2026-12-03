"""Download the Texas A&M synthetic grids used by the large-grid study and check them against data/sources_large.csv.

The official Electric Grid Test Case Repository pages link the dataset zips from Google Drive; the file ids below are
the ones those pages point at (recorded in data/sources_large.csv together with the page URLs). Only the MATPOWER
case files are extracted, into data/.

Usage: python bench/fetch_large.py [--check-only]
  --check-only  do not download; just hash data/*.m and compare with the CSV
"""
from __future__ import annotations

import csv
import hashlib
import os
import sys
import urllib.request
import zipfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
CSV = os.path.join(ROOT, "data", "sources_large.csv")
DRIVE = "https://drive.usercontent.google.com/download?id={id}&export=download&confirm=t"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def rows():
    with open(CSV, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def file_id(url):
    return url.split("/file/d/")[1].split("/")[0]


def main():
    check_only = "--check-only" in sys.argv
    ok = True
    for r in rows():
        out = os.path.join(ROOT, r["file"])
        if not check_only:
            zpath = os.path.join(ROOT, ".tmp", r["case"] + ".zip")
            os.makedirs(os.path.dirname(zpath), exist_ok=True)
            if not os.path.exists(zpath):
                print("downloading", r["case"], "from", r["repository_page"], flush=True)
                urllib.request.urlretrieve(DRIVE.format(id=file_id(r["url"])), zpath)
            with zipfile.ZipFile(zpath) as z:
                name = r["case"] + ".m"
                with z.open(name) as src, open(out, "wb") as dst:
                    dst.write(src.read())
                print("extracted", name, "->", out)
        got = sha256(out) if os.path.exists(out) else None
        same = got == r["sha256"]
        ok &= same
        print(f"{r['case']}: size {os.path.getsize(out) if got else 0} (want {r['size_bytes']}), sha256 {'matches' if same else 'MISMATCH'}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
