"""Processing-owned FullFFT provenance persistence tests."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
from types import SimpleNamespace

import numpy as np
from openpyxl import Workbook
import pytest

from Main_App.processing import full_fft_provenance
from Main_App.processing.frequency_domain_qc import (
    FrequencyDomainCoverageDecisions,
    load_frequency_domain_qc_state,
    mark_frequency_domain_outputs_current,
    mark_frequency_domain_outputs_stale,
)
from Main_App.processing.full_fft_provenance import (
    FullFftProvenanceError,
    FullFftProvenanceStaleError,
    require_current_project_workbook_geometry,
    require_current_project_pre_review_geometry,
    require_current_project_full_fft_provenance,
    validate_project_full_fft_provenance,
    write_project_full_fft_provenance,
)
from Main_App.io.eeg_geometry import (
    BIOSEMI64_CHANNELS,
    biosemi64_geometry_identity,
)
from Main_App.processing.processing_ledger import PROCESSING_FINGERPRINT_VERSION
from Main_App.projects import FrequencyProtocol, Project


def test_common_text_grid_reads_all_sources_and_parses_every_changed_or_non_text_header(tmp_path, monkeypatch):
    grid = ["Electrode", "0_Hz", "0.6_Hz", "1.2_Hz", "1.8_Hz"]
    class Text(str):
        pass

    headers = [grid.copy(), tuple(grid), [*grid, "QC"], [Text(label) for label in grid],
               [*grid, 7], grid.copy()]
    paths = [f"record-{i}.fpvs" for i in range(len(headers))]
    reads = []
    parsed = []
    canonical = full_fft_provenance._grid_identity

    def read(path):
        reads.append(path.name)
        return headers[len(reads) - 1]

    def parse(header, **kwargs):
        parsed.append(header)
        return canonical(header, **kwargs)

    monkeypatch.setattr(full_fft_provenance, "_read_full_fft_header", read)
    monkeypatch.setattr(full_fft_provenance, "_grid_identity", parse)
    actual = full_fft_provenance._project_grid_identity(tmp_path, SimpleNamespace(source_paths=paths), oddball_frequency_hz=1.2)
    assert actual == canonical(grid, oddball_frequency_hz=1.2)
    assert reads == paths
    assert [id(header) for header in parsed] == [id(headers[index]) for index in (0, 2, 3, 4)]


@pytest.mark.parametrize("problem", ["mismatch", "missing_electrode", "duplicate", "unreadable"])
def test_grid_reuse_preserves_first_invalid_source_and_exact_diagnostic(tmp_path, monkeypatch, problem):
    valid = ["Electrode", "0_Hz", "0.6_Hz", "1.2_Hz"]
    failures = {
        "mismatch": ["Electrode", "0_Hz", "1.2_Hz"],
        "missing_electrode": ["0_Hz", "0.6_Hz", "1.2_Hz"],
        "duplicate": [*valid, "1.2_Hz"],
    }
    paths = ["first.xlsx", "same.fpvs", "bad.fpvs", "never-read.xlsx"]
    reads = []

    def read(path):
        reads.append(path.name)
        if path.name != "bad.fpvs":
            return valid.copy()
        if problem == "unreadable":
            raise OSError("companion could not be read")
        return failures[problem]

    monkeypatch.setattr(full_fft_provenance, "_read_full_fft_header", read)
    with pytest.raises(FullFftProvenanceError) as failure:
        full_fft_provenance._project_grid_identity(tmp_path, SimpleNamespace(source_paths=paths), oddball_frequency_hz=1.2)
    assert reads == paths[:3]
    if problem == "mismatch":
        expected = "All active processed workbooks must share one exact FullFFT grid; bad.fpvs differs from the first workbook."
    else:
        if problem == "unreadable":
            reason = "companion could not be read"
        else:
            with pytest.raises(FullFftProvenanceError) as canonical:
                full_fft_provenance._grid_identity(failures[problem], oddball_frequency_hz=1.2)
            reason = str(canonical.value)
        expected = f"Could not inspect {full_fft_provenance.FULL_FFT_SHEET_NAME!r} in bad.fpvs: {reason}"
    assert str(failure.value) == expected


@pytest.fixture(autouse=True)
def _completed_frequency_review(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        full_fft_provenance,
        "resolve_frequency_qc_coverage_decisions",
        lambda _root: FrequencyDomainCoverageDecisions(
            decision_fingerprint="reviewed-frequency-qc-fixture",
            review_complete=True,
            excluded_participants=frozenset(),
            excluded_recordings=frozenset(),
            excluded_participant_conditions=frozenset(),
            excluded_recording_conditions=frozenset(),
            excluded_electrodes_by_participant_condition={},
            excluded_electrodes_by_recording_condition={},
            reviewed_decisions=(),
        ),
    )


def _write_geometry_ledger(
    root: Path,
    geometry_by_participant: dict[str, dict[str, object]],
) -> None:
    path = root / ".fpvs_processing" / "processing_ledger.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    entries = {
        participant: {
            "participant_id": participant,
            "status": "completed",
            "processing_fingerprint_version": PROCESSING_FINGERPRINT_VERSION,
            "processing_fingerprint": "fixture-processing-fingerprint",
            "condition_completeness": "complete",
            "geometry": geometry,
        }
        for participant, geometry in geometry_by_participant.items()
    }
    path.write_text(
        json.dumps({"schema_version": 1, "entries": entries}, indent=2),
        encoding="utf-8",
    )


def _managed_full_fft_project(
    tmp_path: Path,
    *,
    presentation_rate_hz: float = 6.0,
    oddball_every_n: int = 5,
) -> Path:
    root = tmp_path / "Project"
    root.mkdir()
    protocol = FrequencyProtocol.from_recurrence(
        presentation_rate_hz,
        oddball_every_n,
        expected_analyzed_oddball_cycles=144,
        expected_analyzed_oddball_cycles_source="manual",
    )
    (root / "project.json").write_text(
        json.dumps(
            {
                "results_folder": ".",
                "subfolders": {"excel": "1 - Excel Data Files"},
                "participants": {"P1": {}, "P2": {}},
                "preprocessing": {},
                "frequency_protocol": protocol.to_manifest(),
                "tools": {"unrelated": {"preserved": True}},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    frequencies = np.arange(151, dtype=np.float64) * 0.025
    header = ["Electrode", *(f"{value:.6f}_Hz" for value in frequencies)]
    for participant in ("P1", "P2"):
        path = (
            root
            / "1 - Excel Data Files"
            / "Faces"
            / f"{participant}_Faces_Results.xlsx"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        workbook = Workbook(write_only=True)
        sheet = workbook.create_sheet("FullFFT Amplitude (uV)")
        sheet.append(header)
        sheet.append(["Fp1", *(1.0 for _ in frequencies)])
        workbook.save(path)
    geometry = biosemi64_geometry_identity()
    _write_geometry_ledger(root, {"P1": geometry, "P2": geometry})
    return root


def _recorded_geometry(*, offset: float = 0.0, names=("Fp1", "Fp2", "O1", "O2")):
    import mne
    from Main_App.io.recorded_eeg_geometry import attach_raw_recorded_geometry

    raw = mne.io.RawArray(np.zeros((len(names), 1)), mne.create_info(list(names), 256, "eeg"), verbose=False)
    coordinates = np.array([[-.04, .07, .06], [.04, .07, .06], [-.04, -.07, .06], [.04, -.07, .06]])
    coordinates[0, 0] += offset
    raw.set_montage(mne.channels.make_dig_montage(
        ch_pos=dict(zip(names, coordinates, strict=True)), coord_frame="head",
    ), verbose=False)
    return attach_raw_recorded_geometry(raw)


def _brain_products_full_fft_project(tmp_path: Path):
    root = _managed_full_fft_project(tmp_path)
    manifest_path = root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["preprocessing"] = {
        "hardware_platform": "brain_products", "hardware_confirmed": True,
        "electrode_montage": "recorded", "initial_reference": "recorded",
    }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    geometries = {"P1": _recorded_geometry(), "P2": _recorded_geometry(offset=.001)}
    _write_geometry_ledger(root, geometries)
    return root, geometries


def test_recorded_full_fft_cohort_preserves_individual_digitization_and_roi_roundtrip(tmp_path):
    from Main_App.processing.recorded_cohort_geometry import RECORDED_COHORT_GEOMETRY_VERSION
    from Main_App.processing.roi_coverage import (
        _source_evidence_from_payload, freeze_retained_scalp_identity, validate_roi_source_rows,
    )

    root, geometries = _brain_products_full_fft_project(tmp_path)
    pre_review = require_current_project_pre_review_geometry(root)
    assert pre_review["geometry_version"] == RECORDED_COHORT_GEOMETRY_VERSION
    assert pre_review["source_geometries"] == {key.lower(): value for key, value in geometries.items()}
    assert pre_review["source_identity_kind"] == "participant_id"
    assert pre_review["coordinate_frame"] == "per_recording"
    assert "channel_coordinates_m" not in pre_review
    assert pre_review["interpolation_supported"] is False
    assert geometries["P1"]["coordinate_fingerprint"] != geometries["P2"]["coordinate_fingerprint"]
    written = write_project_full_fft_provenance(root, base_frequency_hz=6.0, oddball_frequency_hz=1.2)
    assert written.method_version == full_fft_provenance.RECORDED_FULL_FFT_PROVENANCE_METHOD_VERSION
    validated = validate_project_full_fft_provenance(root, base_frequency_hz=6.0, oddball_frequency_hz=1.2)
    assert validated.geometry_identity == pre_review
    assert validated.geometry_fingerprint == written.geometry_fingerprint
    assert require_current_project_workbook_geometry(root) == pre_review

    scalp = freeze_retained_scalp_identity(validated.geometry_identity)
    assert scalp.channels == ("Fp1", "Fp2", "O1", "O2")
    assert freeze_retained_scalp_identity(scalp.to_payload()) == scalp
    evidence = validate_roi_source_rows(
        [{"Electrode": name, "1.200000_Hz": 5.0} for name in scalp.channels],
        retained_scalp=scalp, required_columns=["1.200000_Hz"],
    )
    assert _source_evidence_from_payload(evidence.to_payload()) == evidence


def test_recorded_full_fft_coordinates_remain_freshness_bound(tmp_path):
    root, geometries = _brain_products_full_fft_project(tmp_path)
    original = write_project_full_fft_provenance(root, base_frequency_hz=6.0, oddball_frequency_hz=1.2)
    geometries["P2"] = _recorded_geometry(offset=.002)
    _write_geometry_ledger(root, geometries)
    with pytest.raises(FullFftProvenanceStaleError, match="electrode geometry identity changed"):
        validate_project_full_fft_provenance(root, base_frequency_hz=6.0, oddball_frequency_hz=1.2)
    rebuilt = write_project_full_fft_provenance(root, base_frequency_hz=6.0, oddball_frequency_hz=1.2)
    assert rebuilt.geometry_fingerprint != original.geometry_fingerprint


@pytest.mark.parametrize("names", [("Fp2", "Fp1", "O1", "O2"), ("Fp1", "Fp2", "O1", "Oz")])
def test_recorded_full_fft_rejects_mixed_channel_order_or_labels(tmp_path, names):
    root, geometries = _brain_products_full_fft_project(tmp_path)
    geometries["P2"] = _recorded_geometry(names=names)
    _write_geometry_ledger(root, geometries)
    with pytest.raises(FullFftProvenanceError, match="ordered scalp channels"):
        require_current_project_workbook_geometry(root)


def test_recorded_full_fft_rejects_mixed_processing_policy(tmp_path):
    root, _ = _brain_products_full_fft_project(tmp_path)
    path = root / ".fpvs_processing" / "processing_ledger.json"
    ledger = json.loads(path.read_text(encoding="utf-8"))
    ledger["entries"]["P2"]["processing_fingerprint"] = "different-reference-policy"
    path.write_text(json.dumps(ledger), encoding="utf-8")
    with pytest.raises(FullFftProvenanceError, match="different processing policies"):
        require_current_project_workbook_geometry(root)


@pytest.mark.parametrize("mutation", ["coordinate", "omit_source", "substitute_first", "method", "source_kind"])
def test_recorded_full_fft_saved_cohort_rejects_tampering(tmp_path, mutation):
    root, geometries = _brain_products_full_fft_project(tmp_path)
    write_project_full_fft_provenance(root, base_frequency_hz=6.0, oddball_frequency_hz=1.2)
    path = root / "project.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    metadata = manifest["tools"]["processing"]["full_fft_provenance"]
    if mutation == "coordinate":
        metadata["geometry"]["source_geometries"]["p2"]["channel_coordinates_m"]["Fp1"][0] += .001
    elif mutation == "omit_source":
        metadata["geometry"]["source_geometries"].pop("p2")
    elif mutation == "substitute_first":
        metadata["geometry"] = geometries["P1"]
    elif mutation == "method":
        metadata["method_version"] = full_fft_provenance.FULL_FFT_PROVENANCE_METHOD_VERSION
    else:
        metadata["method_version"] = full_fft_provenance.REPEATED_RECORDED_FULL_FFT_PROVENANCE_METHOD_VERSION
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(FullFftProvenanceStaleError):
        require_current_project_full_fft_provenance(root)


def test_recorded_cohort_retains_separate_repeat_session_digitizations():
    from types import SimpleNamespace

    index = SimpleNamespace(is_repeated_session=True, manifest={"preprocessing": {
        "hardware_platform": "brain_products", "hardware_confirmed": True,
        "electrode_montage": "recorded",
    }})
    records = [SimpleNamespace(recording_id="P1__visit_1"), SimpleNamespace(recording_id="P1__visit_2")]
    geometries = [_recorded_geometry(), _recorded_geometry(offset=.001)]
    rows = [{
        "participant_id": "P1", "recording_id": record.recording_id,
        "processing_fingerprint_version": PROCESSING_FINGERPRINT_VERSION,
        "processing_fingerprint": "same-policy", "geometry": geometry,
    } for record, geometry in zip(records, geometries, strict=True)]
    result = full_fft_provenance._active_geometry_identity(index, records, rows, ledger_filter_applied=True)
    assert result["source_identity_kind"] == "recording_id"
    assert result["source_geometries"] == {"p1__visit_1": geometries[0], "p1__visit_2": geometries[1]}


def test_full_fft_provenance_rebases_when_managed_project_is_copied(
    tmp_path: Path,
) -> None:
    source = _managed_full_fft_project(tmp_path)
    written = write_project_full_fft_provenance(
        source,
        base_frequency_hz=6.0,
        oddball_frequency_hz=1.2,
    )
    copied = tmp_path / "Copied Project"
    shutil.copytree(source, copied, copy_function=shutil.copy2)

    validated = validate_project_full_fft_provenance(
        copied,
        base_frequency_hz=6.0,
        oddball_frequency_hz=1.2,
    )
    copied_manifest = json.loads(
        (copied / "project.json").read_text(encoding="utf-8")
    )

    assert validated.project_root == copied.resolve()
    assert validated.source_fingerprint == written.source_fingerprint
    assert copied_manifest["tools"]["unrelated"] == {"preserved": True}
    assert written.geometry_identity == biosemi64_geometry_identity()
    assert written.geometry_fingerprint == written.geometry_identity[
        "geometry_identity_fingerprint"
    ]
    assert all(not Path(value).is_absolute() for value in validated.source_paths)


@pytest.mark.parametrize("screen", ["raw_signal_screening_enabled", "kurtosis_screening_enabled", "raw_spectral_screening"])
def test_preprocessing_screen_change_requires_processing_before_reuse(tmp_path: Path, screen: str) -> None:
    root = _managed_full_fft_project(tmp_path)
    write_project_full_fft_provenance(root, base_frequency_hz=6.0, oddball_frequency_hz=1.2)
    manifest_path = root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["experimental_qc"] = {screen: {"enabled": False} if screen == "raw_spectral_screening" else False}
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    for check in (require_current_project_pre_review_geometry, require_current_project_full_fft_provenance):
        with pytest.raises(FullFftProvenanceStaleError, match="Run Processing again"):
            check(root)


def test_preprocessing_guard_checks_unregistered_workbook_but_ignores_unused_history(tmp_path: Path) -> None:
    root = _managed_full_fft_project(tmp_path)
    write_project_full_fft_provenance(root, base_frequency_hz=6.0, oddball_frequency_hz=1.2)
    manifest_path = root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["participants"].pop("P2")
    manifest["experimental_qc"] = {"raw_signal_screening_enabled": False}
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    ledger_path = root / ".fpvs_processing" / "processing_ledger.json"
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    ledger["entries"]["P1"]["preprocessing_qc_settings"] = {
        "raw_signal_screening_enabled": False,
        "kurtosis_screening_enabled": True,
        "raw_spectral_screening_enabled": True,
    }
    ledger_path.write_text(json.dumps(ledger), encoding="utf-8")

    for check in (require_current_project_pre_review_geometry, require_current_project_full_fft_provenance):
        with pytest.raises(FullFftProvenanceStaleError, match="P2"):
            check(root)
    with pytest.raises(FullFftProvenanceStaleError, match="P2"):
        write_project_full_fft_provenance(root, base_frequency_hz=6.0, oddball_frequency_hz=1.2)

    # Once the old source is no longer consumed, its retained ledger history
    # must not demand reprocessing a recording outside the current project.
    (root / "1 - Excel Data Files" / "Faces" / "P2_Faces_Results.xlsx").unlink()
    require_current_project_pre_review_geometry(root)
    rebuilt = write_project_full_fft_provenance(root, base_frequency_hz=6.0, oddball_frequency_hz=1.2)
    assert len(rebuilt.source_paths) == 1
    assert "P1_Faces_Results.xlsx" in rebuilt.source_paths[0]


def test_failed_manifest_replace_preserves_project_and_cleans_staging(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _managed_full_fft_project(tmp_path)
    manifest_path = root / "project.json"
    before = manifest_path.read_bytes()
    from Main_App.projects import manifest_store

    original_replace = manifest_store.os.replace

    def fail_provenance_replace(path: Path, target: Path) -> Path:
        if target == manifest_path:
            raise PermissionError("simulated manifest replace failure")
        return original_replace(path, target)

    monkeypatch.setattr(manifest_store.os, "replace", fail_provenance_replace)

    with pytest.raises(PermissionError, match="simulated"):
        write_project_full_fft_provenance(
            root,
            base_frequency_hz=6.0,
            oddball_frequency_hz=1.2,
        )

    assert manifest_path.read_bytes() == before
    assert not list(root.glob(".project.json.*.tmp"))


@pytest.mark.parametrize("staging_kind", ["file", "symlink"])
def test_manifest_write_preserves_predictable_staging_path(
    tmp_path: Path,
    staging_kind: str,
) -> None:
    root = _managed_full_fft_project(tmp_path)
    victim = tmp_path / "outside.txt"
    outside_content = b"outside content\n"
    victim.write_bytes(outside_content)
    predictable_staging = root / ".project.json.full-fft-provenance.tmp"
    if staging_kind == "symlink":
        try:
            predictable_staging.symlink_to(victim)
        except OSError as exc:
            if os.name == "nt" and exc.winerror == 1314:
                pytest.skip("Windows symlink creation requires additional privileges")
            raise
    else:
        predictable_staging.write_bytes(outside_content)

    written = write_project_full_fft_provenance(
        root,
        base_frequency_hz=6.0,
        oddball_frequency_hz=1.2,
    )

    assert victim.read_bytes() == outside_content
    assert predictable_staging.read_bytes() == outside_content
    assert predictable_staging.is_symlink() is (staging_kind == "symlink")
    manifest_path = root / "project.json"
    assert not manifest_path.is_symlink()
    saved = json.loads(manifest_path.read_bytes())
    assert saved["tools"]["processing"]["full_fft_provenance"]["fingerprints"][
        "sources"
    ] == written.source_fingerprint
    assert saved["tools"]["unrelated"] == {"preserved": True}
    assert set(root.glob(".project.json.*.tmp")) == {predictable_staging}


def test_require_current_full_fft_provenance_uses_saved_rates_and_checks_inputs(
    tmp_path: Path,
) -> None:
    root = _managed_full_fft_project(
        tmp_path,
        presentation_rate_hz=7.5,
        oddball_every_n=6,
    )
    written = write_project_full_fft_provenance(
        root,
        base_frequency_hz=7.5,
        oddball_frequency_hz=1.25,
    )

    current = require_current_project_full_fft_provenance(root)

    assert current == written
    assert current.base_frequency_hz == 7.5
    assert current.oddball_frequency_hz == 1.25
    assert current.frequency_protocol_fingerprint

    workbook_path = root / Path(current.source_paths[0])
    workbook_path.touch()
    with pytest.raises(FullFftProvenanceStaleError, match="workbook path, size"):
        require_current_project_full_fft_provenance(root)


def test_completion_timestamp_refresh_does_not_invalidate_full_fft(
    tmp_path: Path,
) -> None:
    root = _managed_full_fft_project(tmp_path)
    mark_frequency_domain_outputs_stale(root, reason="Processing in progress")
    mark_frequency_domain_outputs_current(root)
    written = write_project_full_fft_provenance(
        root, base_frequency_hz=6.0, oddball_frequency_hz=1.2,
    )
    # The GUI refreshes completion state after the worker has already published
    # neutral provenance. Neither that write nor repeated reads changes inputs.
    mark_frequency_domain_outputs_current(root)
    manifest_path = root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["tools"]["frequency_domain_qc"]["last_outputs_refreshed_at"] = (
        "2099-01-01T00:00:00+00:00"
    )
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    before = manifest_path.read_bytes()

    for _ in range(3):
        assert require_current_project_full_fft_provenance(root) == written
    assert manifest_path.read_bytes() == before


def test_unfinished_plan_blocks_old_geometry_and_spectra_even_with_a_saved_index(tmp_path):
    from Main_App.processing.expected_processing_ledger import EXPECTED_RECORDING_CONDITION_PLAN_LEDGER_KEY
    from Main_App.processing.ledger_store import load_ledger, save_ledger

    root = _managed_full_fft_project(tmp_path)
    write_project_full_fft_provenance(root, base_frequency_hz=6., oddball_frequency_hz=1.2)
    index = full_fft_provenance.load_project_dataset_index(root)
    before = (root / "project.json").read_bytes()
    ledger = load_ledger(root)
    ledger[EXPECTED_RECORDING_CONDITION_PLAN_LEDGER_KEY] = {"run_id": "next", "fingerprint": "new"}
    save_ledger(root, ledger)
    for check in (require_current_project_pre_review_geometry, require_current_project_workbook_geometry,
                  require_current_project_full_fft_provenance):
        with pytest.raises(FullFftProvenanceStaleError, match="current recording plan"):
            check(root, dataset_index=index)
    with pytest.raises(FullFftProvenanceStaleError, match="current recording plan"):
        write_project_full_fft_provenance(root, base_frequency_hz=6., oddball_frequency_hz=1.2)
    assert (root / "project.json").read_bytes() == before


def test_full_fft_rechecks_processing_while_reading_headers(tmp_path, monkeypatch):
    from Main_App.processing.ledger_store import load_ledger, save_ledger

    root = _managed_full_fft_project(tmp_path)
    before = (root / "project.json").read_bytes()
    read_header = full_fft_provenance._read_full_fft_header

    def changed(path):
        ledger = load_ledger(root)
        ledger["entries"]["P2"]["processing_fingerprint"] = "reprocessed"
        save_ledger(root, ledger)
        return read_header(path)

    monkeypatch.setattr(full_fft_provenance, "_read_full_fft_header", changed)
    with pytest.raises(FullFftProvenanceStaleError, match="changed while provenance"):
        write_project_full_fft_provenance(root, base_frequency_hz=6., oddball_frequency_hz=1.2)
    assert (root / "project.json").read_bytes() == before


@pytest.mark.parametrize("reuse_index", [False, True])
def test_current_protocol_read_uses_only_a_fresh_index_manifest(tmp_path, monkeypatch, reuse_index):
    root = _managed_full_fft_project(tmp_path)
    written = write_project_full_fft_provenance(root, base_frequency_hz=6.0, oddball_frequency_hz=1.2)
    index = full_fft_provenance.load_project_dataset_index(root) if reuse_index else None
    reads = []
    read_manifest = full_fft_provenance._read_manifest

    def counted_read(path):
        reads.append(path)
        return read_manifest(path)

    monkeypatch.setattr(full_fft_provenance, "_read_manifest", counted_read)
    assert require_current_project_full_fft_provenance(root, dataset_index=index) == written
    assert reads == [root] * (2 if reuse_index else 1)

    # Change the protocol *after* the saved record is read, even when the
    # caller supplied an index that still contains the original protocol.
    saved_record = full_fft_provenance._saved_full_fft_provenance

    def change_after_read(path):
        record = saved_record(path)
        manifest = read_manifest(path)
        manifest["frequency_protocol"] = FrequencyProtocol.from_recurrence(
            6, 5, expected_analyzed_oddball_cycles=120,
            expected_analyzed_oddball_cycles_source="manual",
        ).to_manifest()
        (root / "project.json").write_text(json.dumps(manifest), encoding="utf-8")
        return record

    monkeypatch.setattr(full_fft_provenance, "_saved_full_fft_provenance", change_after_read)
    with pytest.raises(FullFftProvenanceStaleError, match="project frequency protocol changed"):
        require_current_project_full_fft_provenance(root, dataset_index=index)


def test_invalid_current_protocol_precedes_failed_index_diagnostic(tmp_path, monkeypatch):
    root = _managed_full_fft_project(tmp_path)
    write_project_full_fft_provenance(root, base_frequency_hz=6.0, oddball_frequency_hz=1.2)
    manifest = full_fft_provenance._read_manifest(root)
    del manifest["frequency_protocol"]
    (root / "project.json").write_text(json.dumps(manifest), encoding="utf-8")

    def broken_index(_root):
        raise ValueError("broken dataset index")

    monkeypatch.setattr(full_fft_provenance, "load_project_dataset_index", broken_index)
    with pytest.raises(FullFftProvenanceStaleError, match="project has no frequency protocol"):
        require_current_project_full_fft_provenance(root)


def test_snr_settings_save_preserves_newly_completed_full_fft(
    tmp_path: Path,
) -> None:
    root = _managed_full_fft_project(tmp_path)
    Project.load(root).save()
    mark_frequency_domain_outputs_stale(root, reason="Previous run failed")
    # Model a GUI Project that predates the background worker's completion.
    gui_project = Project.load(root)
    assert gui_project.manifest["tools"]["frequency_domain_qc"][
        "downstream_outputs_stale"
    ]
    mark_frequency_domain_outputs_current(root)
    written = write_project_full_fft_provenance(
        root, base_frequency_hz=6.0, oddball_frequency_hz=1.2,
    )

    gui_project.manifest["tools"]["snr_plot"] = {"plot_type": "SNR"}
    gui_project.save(updated_tool_namespaces={"snr_plot"})

    state = load_frequency_domain_qc_state(root)
    assert state["downstream_outputs_stale"] is False
    assert "stale_reason" not in state
    assert require_current_project_full_fft_provenance(root) == written


def test_rate_mismatch_wins_when_saved_full_fft_inputs_are_also_stale(
    tmp_path: Path,
) -> None:
    root = _managed_full_fft_project(tmp_path)
    record = write_project_full_fft_provenance(
        root,
        base_frequency_hz=6.0,
        oddball_frequency_hz=1.2,
    )
    (root / Path(record.source_paths[0])).touch()

    with pytest.raises(
        FullFftProvenanceStaleError,
        match="Current Project Settings rates do not match",
    ):
        validate_project_full_fft_provenance(
            root,
            base_frequency_hz=7.5,
            oddball_frequency_hz=1.2,
        )


def test_current_full_fft_provenance_rejects_changed_project_protocol(
    tmp_path: Path,
) -> None:
    root = _managed_full_fft_project(tmp_path)
    record = write_project_full_fft_provenance(
        root,
        base_frequency_hz=6.0,
        oddball_frequency_hz=1.2,
    )
    manifest_path = root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    changed_protocol = FrequencyProtocol.from_recurrence(
        6,
        5,
        expected_analyzed_oddball_cycles=120,
        expected_analyzed_oddball_cycles_source="manual",
    )
    manifest["frequency_protocol"] = changed_protocol.to_manifest()
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    with pytest.raises(
        FullFftProvenanceStaleError,
        match="project frequency protocol changed",
    ):
        require_current_project_full_fft_provenance(root)

    assert record.frequency_protocol_fingerprint != changed_protocol.fingerprint


def test_full_fft_provenance_rejects_unknown_legacy_geometry(tmp_path: Path) -> None:
    root = _managed_full_fft_project(tmp_path)
    (root / ".fpvs_processing" / "processing_ledger.json").unlink()

    with pytest.raises(FullFftProvenanceError, match="Legacy or unknown geometry"):
        write_project_full_fft_provenance(
            root,
            base_frequency_hz=6.0,
            oddball_frequency_hz=1.2,
        )


def test_processing_time_geometry_gate_accepts_current_geometry_without_saved_record(
    tmp_path: Path,
) -> None:
    root = _managed_full_fft_project(tmp_path)

    geometry = require_current_project_workbook_geometry(root)

    assert geometry == biosemi64_geometry_identity()
    manifest = json.loads((root / "project.json").read_text(encoding="utf-8"))
    assert "processing" not in manifest.get("tools", {})


def test_processing_time_geometry_gate_rejects_missing_geometry_ledger(
    tmp_path: Path,
) -> None:
    root = _managed_full_fft_project(tmp_path)
    (root / ".fpvs_processing" / "processing_ledger.json").unlink()

    with pytest.raises(FullFftProvenanceError, match="Legacy or unknown geometry"):
        require_current_project_workbook_geometry(root)


def test_processing_time_geometry_gate_rejects_standard_1005_identity(
    tmp_path: Path,
) -> None:
    root = _managed_full_fft_project(tmp_path)
    legacy = biosemi64_geometry_identity()
    legacy["montage_id"] = "standard_1005"
    _write_geometry_ledger(root, {"P1": legacy, "P2": legacy})

    with pytest.raises(FullFftProvenanceError, match="unknown or legacy"):
        require_current_project_workbook_geometry(root)


def test_full_fft_provenance_rejects_mixed_retained_geometry(tmp_path: Path) -> None:
    root = _managed_full_fft_project(tmp_path)
    manifest_path = root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["preprocessing"]["max_chan_idx_keep"] = 63
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    _write_geometry_ledger(
        root,
        {
            "P1": biosemi64_geometry_identity(
                retained_channels=BIOSEMI64_CHANNELS[:63]
            ),
            "P2": biosemi64_geometry_identity(
                retained_channels=BIOSEMI64_CHANNELS[1:]
            ),
        },
    )

    with pytest.raises(FullFftProvenanceError, match="mixed electrode geometries"):
        write_project_full_fft_provenance(
            root,
            base_frequency_hz=6.0,
            oddball_frequency_hz=1.2,
        )


def test_geometry_gate_rejects_uniform_wrong_subset_with_expected_count(
    tmp_path: Path,
) -> None:
    root = _managed_full_fft_project(tmp_path)
    manifest_path = root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["preprocessing"]["max_chan_idx_keep"] = 63
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    wrong_subset = biosemi64_geometry_identity(
        retained_channels=BIOSEMI64_CHANNELS[1:]
    )
    _write_geometry_ledger(root, {"P1": wrong_subset, "P2": wrong_subset})

    with pytest.raises(FullFftProvenanceError, match="exact retained scalp set"):
        require_current_project_workbook_geometry(root)


def test_saved_legacy_full_fft_schema_requires_eeg_reprocessing(
    tmp_path: Path,
) -> None:
    root = _managed_full_fft_project(tmp_path)
    write_project_full_fft_provenance(
        root,
        base_frequency_hz=6.0,
        oddball_frequency_hz=1.2,
    )
    manifest_path = root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["tools"]["processing"]["full_fft_provenance"]["schema_version"] = 1
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    with pytest.raises(
        FullFftProvenanceStaleError,
        match="predates the current EEG geometry and project-frequency-protocol contract",
    ):
        require_current_project_full_fft_provenance(root)


@pytest.mark.parametrize("damage", ["missing", "altered"])
@pytest.mark.parametrize("companion_key", ["spectral_companion", "condition_companion"])
def test_companion_provenance_is_portable_and_rejects_changed_arrays(
    tmp_path: Path, damage: str, companion_key: str,
) -> None:
    import pandas as pd
    from Main_App.io.condition_data import (
        condition_manifest_frame,
        write_condition_companion,
    )
    from Main_App.io.spectral_data import (
        spectral_manifest_frame,
        write_spectral_companion,
    )
    from Main_App.processing.full_fft_grid_qc import _inspect_workbook_grid
    from Main_App.projects import load_project_dataset_index
    from fractions import Fraction

    root = _managed_full_fft_project(tmp_path)
    frequencies = np.arange(151, dtype=np.float64) * 0.025
    descriptors = {}
    for workbook in (root / "1 - Excel Data Files").rglob("*.xlsx"):
        frame = pd.DataFrame(
            np.ones((1, len(frequencies))),
            columns=[f"{frequency:.6f}_Hz" for frequency in frequencies],
        )
        frame.insert(0, "Electrode", ["Fp1"])
        descriptor = write_spectral_companion(
            workbook, {"FullFFT Amplitude (uV)": frame},
            metadata={"frequencies_hz": frequencies},
        )
        condition_descriptor = write_condition_companion(workbook, {
            "BCA (uV)": pd.DataFrame({"Electrode": ["Fp1"], "1.200000_Hz": [0.5]}),
        })
        with pd.ExcelWriter(workbook, engine="xlsxwriter") as writer:
            spectral_manifest_frame(descriptor).to_excel(
                writer, sheet_name="Spectral Data", index=False,
            )
            condition_manifest_frame(condition_descriptor).to_excel(
                writer, sheet_name="Condition Data", index=False,
            )
        descriptors[workbook.name] = {
            "spectral_companion": descriptor,
            "condition_companion": condition_descriptor,
        }

    written = write_project_full_fft_provenance(
        root, base_frequency_hz=6.0, oddball_frequency_hz=1.2,
    )
    manifest = json.loads((root / "project.json").read_text(encoding="utf-8"))
    sources = manifest["tools"]["processing"]["full_fft_provenance"]["source_workbooks"]
    assert all(
        row[key] == descriptors[Path(row["path"]).name][key]
        for row in sources for key in ("spectral_companion", "condition_companion")
    )
    assert written.frequency_column_count == len(frequencies)
    copied = tmp_path / "Copied Project"
    shutil.copytree(root, copied, copy_function=shutil.copy2)
    validated = require_current_project_full_fft_provenance(copied)
    assert validated.source_fingerprint == written.source_fingerprint
    record = load_project_dataset_index(copied).workbooks[0]
    grid = _inspect_workbook_grid(
        record, already_excluded=False, oddball_frequency_hz=Fraction(6, 5),
    )
    assert grid.issue is None
    assert grid.frequency_column_count == len(frequencies)

    descriptor = descriptors[record.path.name][companion_key]
    companion = record.path.with_name(str(descriptor["path"]))
    workbook_bytes = record.path.read_bytes()
    if damage == "missing":
        companion.unlink()
    else:
        data = bytearray(companion.read_bytes())
        data[len(data) // 2] ^= 1
        companion.write_bytes(data)
    assert record.path.read_bytes() == workbook_bytes
    with pytest.raises(FullFftProvenanceError, match="companion"):
        require_current_project_full_fft_provenance(copied)
    grid = _inspect_workbook_grid(
        record, already_excluded=False, oddball_frequency_hz=Fraction(6, 5),
    )
    # A damaged BCA companion invalidates dataset provenance, while the
    # independent FullFFT grid remains usable by its dedicated validator.
    assert (grid.issue is not None) == (companion_key == "spectral_companion")
