"""Verify and fetch exact historical Letswave files needed for the MATLAB audit."""

import hashlib
import json
from pathlib import Path
from urllib.request import urlopen

INPUT_SHA256 = {
    "raw_header.lw5": "a6d9c9bbe18f7cb45518b86aaa862ca264a8b2fea7421968c506779f8a4de203",
    "raw_signal.mat": "c16e70ba8a5b50b0d4e82553c11cc25fffe57c2e0d39503c52157cb5fb4b350c",
    "reference_header.lw6": "f7cee172e9426ddf00343982f6bfdeb63b1204ee0d865f2234fe4eb143d732a4",
    "reference_spectrum.mat": "ae720b72937b1be86c34493e0a0d3efbb7fb0f7114cd344b655200aa1187a503",
}


def verify_sources():
    root = Path(__file__).resolve().parent
    for name, digest in INPUT_SHA256.items():
        with (root.parent / "input" / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError(f"Input checksum mismatch: {name}")
    manifest = json.loads((root / "letswave_source_manifest.json").read_text())
    for entry in manifest:
        dst = root / entry["source"]
        if dst.is_file():
            digest = hashlib.sha256(dst.read_bytes()).hexdigest()
            if digest != entry["sha256"]:
                raise ValueError(f"Source file has been modified: {dst}")
            continue
        with urlopen(entry["url"], timeout=45) as response:
            content = response.read()
        if hashlib.sha256(content).hexdigest() != entry["sha256"]:
            raise ValueError(f"Upstream source checksum mismatch: {entry['url']}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(content)
    print(f"Verified {len(INPUT_SHA256)} archive inputs and {len(manifest)} upstream files.")


if __name__ == "__main__":
    verify_sources()
