"""Fetch the raw Rifon Experiment 2 signal and selected reference, pinned to OSF SHA-256."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen


from Main_App.validation.archive_manifest import FILES, REFERENCE_NAMES


def ensure_inputs(directory: Path, condition="50") -> dict:
    directory.mkdir(parents=True, exist_ok=True)
    names = ("raw_header.lw5", "raw_signal.mat", *REFERENCE_NAMES[condition])

    def fetch(name):
        identifier, digest = FILES[name]
        dest = directory / name
        if dest.exists():
            from hashlib import file_digest

            with dest.open("rb") as source:
                if file_digest(source, "sha256").hexdigest() == digest:
                    return
            raise ValueError(f"Existing {dest} has an unexpected SHA-256.")
        checksum = sha256()
        tmp = None
        try:
            with urlopen(f"https://osf.io/download/{identifier}/", timeout=90) as source:
                with NamedTemporaryFile(dir=directory, delete=False) as out:
                    tmp = Path(out.name)
                    while chunk := source.read(1024 * 1024):
                        checksum.update(chunk)
                        out.write(chunk)
            if checksum.hexdigest() != digest:
                raise ValueError(f"OSF {name} differs from the pinned release.")
            tmp.replace(dest)
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)

    with ThreadPoolExecutor(max_workers=len(names)) as pool:
        list(pool.map(fetch, names))
    return {name: FILES[name][1] for name in names}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--held-out-51", action="store_true", help="Fetch condition 51's reference")
    args = parser.parse_args()
    ensure_inputs(args.directory, "51" if args.held_out_51 else "50")
