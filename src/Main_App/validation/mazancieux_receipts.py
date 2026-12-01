"""Reuse only verified, complete project-local Mazancieux participant artifacts."""
import json
import shutil
from importlib.metadata import version
from pathlib import Path

from .published_replay import _sha256


PREVIOUS_COMPLETE_VERSION = "mazancieux_bdf_to_roi_power_snr_v1"
ALGORITHM_VERSION = "mazancieux_bdf_to_roi_power_snr_v2"
ARTIFACTS = ("roi_snr.csv", "trial_alignment.csv", "preprocessing.json")


def identity(pid, recipe, source_hashes):
    packages = ("mne", "pyprep", "numpy", "scipy", "scikit-learn", "pandas", "threadpoolctl")
    return {"algorithm": ALGORITHM_VERSION, "participant": pid, "recipe": recipe, "source_sha256": source_hashes,
            "versions": {p: version(p) for p in packages}, "pyprep_seed": 21, "fastica_seed": 21}


def write_receipt(folder, expected, check):
    hashes = {name: _sha256(folder / name, check) for name in ARTIFACTS}
    receipt = {"identity": expected, "artifact_sha256": hashes}
    (folder / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")


def copy_verified(root, folder, expected, check):
    """Validate after copying to the private output directory to avoid a check/use race."""
    if root is None:
        return False
    root = Path(root)
    for run in sorted(root.glob("mazancieux_2026-*"), reverse=True):
        check()
        old = run / folder.name
        paths = [run, run / "report.json", old, old / "receipt.json", *(old / n for n in ARTIFACTS)]
        if any(p.is_symlink() or p.is_junction() or not p.exists() for p in paths):
            continue
        try:
            report = json.loads((run / "report.json").read_text(encoding="utf-8"))
            receipt = json.loads((old / "receipt.json").read_text(encoding="utf-8"))
            if (report.get("study") != "mazancieux_2026" or report.get("recipe") != expected["recipe"]
                    or expected["participant"] not in report["participants"] or receipt["identity"] != expected
                    or set(receipt["artifact_sha256"]) != set(ARTIFACTS)):
                continue
            folder.mkdir(exist_ok=True)
            for name in ARTIFACTS:
                check()
                shutil.copyfile(old / name, folder / name)
            if any(_sha256(folder / n, check) != receipt["artifact_sha256"][n] for n in ARTIFACTS):
                continue
            (folder / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
            return True
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return False
