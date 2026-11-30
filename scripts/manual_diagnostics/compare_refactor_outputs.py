"""Compare two source checkouts on the same EEG, source-map and statistics fixtures.

Run from the candidate checkout with its test dependencies installed:
    python scripts/manual_diagnostics/compare_refactor_outputs.py --baseline ../FPVS-Toolbox-Repo

Each checkout runs in a fresh interpreter. Compare native results as whole files
and FIFs by channel, sample grid and decoded sample bytes (FIF headers may include
run-specific IDs). The existing integration fixture exercises both a cold run and
a cache hit. All generated data stay in temporary directories.
"""

import argparse
import hashlib
import inspect
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch


CANDIDATE = Path(__file__).resolve().parents[2]


def file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def snapshot_outputs(project: Path) -> dict:
    import mne

    bundle, = project.rglob("*.fpvs")
    # Include file names so a changed or unexpected export is visible too.
    files = [*project.glob("P01.*"), *bundle.parent.iterdir()]
    snapshot = {p.relative_to(project).as_posix(): file_hash(p) for p in files if p.is_file()}
    for stage, folder in (("preprocessed", project / ".fpvs_cache" / "preprocessed"),
                          ("source-ready", project / "6 - Source Localization")):
        fif, = folder.rglob("*_raw.fif")
        with mne.io.read_raw_fif(fif, verbose=False) as raw:
            data = raw.get_data()
            snapshot[stage] = {
                "channels": raw.ch_names, "channel_types": raw.get_channel_types(),
                "first_sample": raw.first_samp, "sfreq": raw.info["sfreq"],
                "shape": list(data.shape), "dtype": data.dtype.str,
                "samples_sha256": hashlib.sha256(data.tobytes(order="C")).hexdigest(),
            }
    return snapshot


def record_outputs(checkout: Path, work: Path, receipt: Path) -> None:
    # Use one fixture definition, but import all application code from the
    # selected checkout.
    sys.path[:0] = [str(checkout / "src"), str(CANDIDATE)]
    from tests.processing import test_brain_products_integration as fixture
    from refactor_detectability_fixture import detectability_outputs
    from refactor_fhc_fixture import fhc_publication_outputs
    from refactor_policy_fixture import policy_parity_outputs
    from refactor_projects_fixture import project_parity_outputs
    from refactor_source_fixture import fullfft_input_hashes, source_output_hashes
    from refactor_stats_fixture import stats_parity_outputs

    run = fixture._run_full_pipeline_for_file
    if not Path(inspect.getfile(run)).resolve().is_relative_to(checkout / "src"):
        raise RuntimeError(f"The processing pipeline was not imported from {checkout}")
    snapshots = {}

    def observe_run(path, *args, **kwargs):
        result = run(path, *args, **kwargs)
        if result["status"] == "ok":
            case = path.parent.parent.name
            key = f"{case}/{result['preproc_cache_status']}"
            audit = result["audit"]
            snapshots[key] = {
                **snapshot_outputs(path.parent),
                "geometry": result["geometry"],
                "events": result["events_info"],
                "source_analysis_spans": audit["source_analysis_span_plan"],
                "realized_analysis_spans": audit["realized_analysis_span_plan"],
                "raw_qc": {name: value for name, value in audit.items() if name.startswith("raw_qc_")},
            }
            print(f"{checkout.name} {key}: {result['elapsed_ms']} ms", flush=True)
        return result

    # Observe the real pipeline at the fixture's call site, before its warm
    # run has a chance to replace the cold run's exports.
    with patch.object(fixture, "_run_full_pipeline_for_file", observe_run):
        for label, extension, ram, montage, channels in (
            ("vhdr-disk", ".vhdr", False, "recorded", fixture.CHANNELS),
            ("bvrh-ram", ".bvrh", True, "recorded", fixture.CHANNELS),
            ("acticap-128", ".bvrh", True, fixture.ACTICAP_GACS_128, None),
        ):
            case = work / label
            case.mkdir(parents=True)
            fixture.test_real_recording_to_spectral_export(case, extension, ram, montage, channels)
            if not all(f"{label}/{phase}" in snapshots for phase in ("stored", "hit")):
                raise RuntimeError(f"Missing a cold or warm snapshot for {label}")
            cold, warm = snapshots[f"{label}/stored"], snapshots[f"{label}/hit"]
            if cold != warm:
                different = differing_artifacts(cold, warm)
                raise RuntimeError(f"{label} changed after cache reload: {', '.join(different)}")
    snapshots["source-writers"] = source_output_hashes(work / "source-writers")
    snapshots["source-FullFFT"] = fullfft_input_hashes(work / "source-FullFFT")
    snapshots["FHC-publication"] = fhc_publication_outputs(work / "FHC-publication")
    snapshots["individual-detectability"] = detectability_outputs(work / "detectability")
    snapshots["project-contracts"] = project_parity_outputs(work / "project-contracts")
    snapshots["stats"] = stats_parity_outputs(work / "stats")
    snapshots["harmonic-selection-and-qc"] = policy_parity_outputs(work / "policy")
    receipt.write_text(json.dumps(snapshots, sort_keys=True), encoding="utf-8")


def differing_artifacts(before: dict, after: dict) -> list[str]:
    missing = object()
    return sorted(key for key in before.keys() | after.keys() if before.get(key, missing) != after.get(key, missing))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path, help="Path to the reference checkout")
    parser.add_argument("--record", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    baseline = args.baseline.resolve()
    if not (baseline / "src" / "Main_App").is_dir():
        parser.error(f"No Toolbox checkout at {baseline}")
    if args.record:
        record_outputs(baseline, args.record.parent / "projects", args.record)
        return 0
    if baseline == CANDIDATE:
        parser.error("Select two different checkouts")
    snapshots = []
    for checkout in (baseline, CANDIDATE):
        with tempfile.TemporaryDirectory(prefix="fpvs-refactor-") as folder:
            receipt = Path(folder) / "receipt.json"
            env = dict(os.environ, MPLBACKEND="Agg", SOURCE_DATE_EPOCH="1704067200",
                       OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1",
                       MKL_NUM_THREADS="1", FPVS_CONFIG_HOME=str(Path(folder) / "preferences"))
            subprocess.run([sys.executable, str(Path(__file__).resolve()), "--baseline", str(checkout),
                            "--record", str(receipt)], cwd=checkout, env=env, check=True)
            snapshots.append(json.loads(receipt.read_text(encoding="utf-8")))
    before, after = snapshots
    differences = []
    for case in sorted(before.keys() | after.keys()):
        left, right = before.get(case, {}), after.get(case, {})
        differences.extend(f"{case}/{artifact}" for artifact in differing_artifacts(left, right))
    if differences:
        print("Different or missing outputs:\n" + "\n".join(differences), file=sys.stderr)
        return 1
    print(f"Exact matches for {sum(map(len, before.values()))} input/output checks across {len(before)} fixture results.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
