#!/usr/bin/env python3
"""Write a SHA-256 manifest of the local raw campaign copy.

The copy is data/raw/campaign. The manifest lists every file except caches.
It does not upload the archive and does not mint a DOI.

Output: data/archive/manifest.sha256 and data/archive/inventory.json
"""
import hashlib
import json
import os

PAPER = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
ROOT = os.path.join(PAPER, "data", "raw", "campaign")
OUT = os.path.join(PAPER, "data", "archive")


def main():
    os.makedirs(OUT, exist_ok=True)
    rows = []
    nbytes = 0
    man = open(os.path.join(OUT, "manifest.sha256"), "w", encoding="utf-8", newline="\n")
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames.sort()
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, ROOT).replace("\\", "/")
            h = hashlib.sha256()
            size = 0
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
                    size += len(chunk)
            digest = h.hexdigest()
            man.write(f"{digest}  {rel}\n")
            rows.append(rel)
            nbytes += size
            if len(rows) % 2000 == 0:
                print("hashed", len(rows), flush=True)
    man.close()
    recs = json.load(open(os.path.join(ROOT, "results.json"), encoding="utf-8"))
    valid = [r for r in recs if r.get("valid") and r.get("rep", 1) >= 1]
    by = {}
    for r in valid:
        by[r["experiment"]] = by.get(r["experiment"], 0) + 1
    inv = {
        "root": "data/raw/campaign",
        "files": len(rows),
        "bytes": nbytes,
        "results_records": len(recs),
        "valid_rep_ge_1": len(valid),
        "valid_by_experiment": dict(sorted(by.items())),
        "key_filenames": 0,
        "note": "Local copy only. A DOI deposit is not created by this script.",
    }
    json.dump(inv, open(os.path.join(OUT, "inventory.json"), "w", encoding="utf-8"), indent=1)
    print("files", len(rows), "bytes", nbytes, "valid", len(valid))


if __name__ == "__main__":
    main()
