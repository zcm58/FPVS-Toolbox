"""Fetch or verify the specific public Baker files used by the cohort replay."""

import argparse
import csv
import hashlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen


def ensure_file(base, row):
    dest = base / row["directory"] / row["filename"]
    dest.parent.mkdir(parents=True, exist_ok=True)
    digest = row["sha256"]
    if dest.is_file():
        with dest.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != digest:
                raise ValueError(f"Existing file fails integrity check: {dest}")
        return
    tmp = None
    try:
        with urlopen(f"https://osf.io/download/{row['osf_id']}/", timeout=120) as src:
            with NamedTemporaryFile(dir=dest.parent, delete=False) as output:
                tmp = Path(output.name)
                h = hashlib.sha256()
                while chunk := src.read(1024 * 1024):
                    output.write(chunk)
                    h.update(chunk)
        if h.hexdigest() != digest:
            raise ValueError(f"Download fails integrity check: {dest.name}")
        tmp.replace(dest)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    args = parser.parse_args()
    manifest = Path(__file__).with_name("baker_reference") / "inputs.csv"
    with manifest.open(newline="") as source:
        rows = list(csv.DictReader(source))
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda r: ensure_file(args.base, r), rows))
    print(f"Verified {len(rows)} public files")
