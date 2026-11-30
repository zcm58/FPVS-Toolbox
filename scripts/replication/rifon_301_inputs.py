"""Fetch the raw Rifon Experiment 2 signal and selected reference, pinned to OSF SHA-256."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen


FILES = {
    "raw_header.lw5": ("6937fa5c2e9a903a3b8441fd", "a6d9c9bbe18f7cb45518b86aaa862ca264a8b2fea7421968c506779f8a4de203"),
    "raw_signal.mat": ("6937fb5b2da3bf439484446a", "c16e70ba8a5b50b0d4e82553c11cc25fffe57c2e0d39503c52157cb5fb4b350c"),
    "reference_header.lw6": ("68c199c3eeac9d40b35d844e", "f7cee172e9426ddf00343982f6bfdeb63b1204ee0d865f2234fe4eb143d732a4"),
    "reference_spectrum.mat": ("68c199c3738fb9ab8503554f", "ae720b72937b1be86c34493e0a0d3efbb7fb0f7114cd344b655200aa1187a503"),
    "reference_51_header.lw6": ("68c19a15a8c16e04b374e826", "aff0e53bcee69ee070d018425bc996975ad884bfa11c7bfafa154fc7025e128a"),
    "reference_51_spectrum.mat": ("68c19a17becd2388eca6bf59", "46dfcb26cfa342c6713bd1019a1a9af04994a7f383ba64cd39cde9dca2fd7385"),
}
REFERENCE_NAMES = {
    "50": ("reference_header.lw6", "reference_spectrum.mat"),
    "51": ("reference_51_header.lw6", "reference_51_spectrum.mat"),
}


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
