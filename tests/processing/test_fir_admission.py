"""Admission of filtered EEG, including replay with a missing or unusable cache."""

from __future__ import annotations

import json
import os

import numpy as np
import pytest

from Main_App.processing import preprocess
from Main_App.processing.oddball_recording import RecordingSelection
from Main_App.processing.oddball_waveforms import EpochOptions
from Main_App.workers import process_runner
from Tools.Oddball_Waveforms.project import inventory, source_matches
from tests.processing.test_filter_downsample_order import _comparison_raw, _params
from tests.processing.test_oddball_project import reviewed_project
from tests.processing.test_preprocessed_cache_filter_info import _cache_case


@pytest.mark.parametrize("matching_acquisition", [False, True])
def test_requested_fir_exception_stops_even_with_matching_header(monkeypatch, matching_acquisition):
    raw = _comparison_raw()
    if matching_acquisition:
        with raw.info._unlock():
            raw.info.update(highpass=0.1, lowpass=50.0)
    params = {**_params(), "_fpvs_fir_applied": True}
    logs = []

    def fail(*args, **kwargs):
        raise OSError("synthetic FIR failure")

    monkeypatch.setattr(preprocess, "filter_raw_with_prepared_fir", fail)
    result, _ = preprocess.perform_preprocessing(raw, params, logs.append, "example.bdf")
    assert result is None
    assert params.get("_fpvs_fir_applied") is not True
    error = params["_fpvs_preprocessing_error"]
    for fragment in ("synthetic FIR failure", "example.bdf", "512", "256", "0.1", "50.0"):
        assert fragment in error
    assert not any("Downsample check" in line for line in logs)


def test_grid_preflight_preserves_approved_kernel_and_supports_disabled_fir():
    params = _params()
    preprocess.check_temporal_filter_grid(512.0, params, "example.bdf")
    params["downsample_rate"] = 512.0
    with pytest.raises(ValueError, match="8449.*16897"):
        preprocess.check_temporal_filter_grid(512.0, params, "example.bdf")
    params.update(high_pass=None, low_pass=None)
    preprocess.check_temporal_filter_grid(512.0, params, "example.bdf")


@pytest.mark.parametrize("high_pass", [None, 0, 0.0, "0"])
def test_no_filter_replay_stays_explicit_and_distinct_from_failed_filter(high_pass):
    from Main_App.processing.preprocessed_cache_info import snapshot_preprocessed_filter_info

    settings = {**_params(), "high_pass": high_pass, "low_pass": None, "_fpvs_fir_applied": True}
    raw, _ = preprocess.perform_preprocessing(_comparison_raw(), settings, lambda message: None)
    assert raw is not None and settings.get("_fpvs_fir_applied") is not True
    receipt = snapshot_preprocessed_filter_info(raw.info, settings, cache_key="test")
    assert receipt["fir_applied"] is False


@pytest.mark.parametrize("high_pass, low_pass", [(-0.1, None), (False, None), (None, 0)])
def test_zero_high_pass_compatibility_does_not_relax_other_edges(high_pass, low_pass):
    from Main_App.processing.spectral_eligibility import SpectralEligibilityError, validate_applied_filter_snapshot

    with pytest.raises(SpectralEligibilityError):
        validate_applied_filter_snapshot(
            sampling_rate_hz=256, requested_high_pass_hz=high_pass, requested_low_pass_hz=low_pass,
            applied_high_pass_hz=0.0, applied_low_pass_hz=128.0,
        )


def _replay(tmp_path):
    path = reviewed_project(tmp_path)
    state = inventory(tmp_path)
    snap = state.snapshot
    selection = RecordingSelection("P001", "P001", "control", "", ("Faces",),
                                   {"Posterior": ("Pz",)}, EpochOptions(-50, 200))

    def prepare(**overrides):
        return process_runner.prepare_waveform_recording(
            tmp_path, path, {**snap["settings"], **overrides}, snap["event_map"], selection,
        )["traces"][0]

    return prepare


@pytest.mark.parametrize("mode", ["disabled", "cold", "warm", "write_error"])
def test_replay_checks_fir_independently_of_optional_cache(monkeypatch, tmp_path, mode):
    prepare = _replay(tmp_path)
    original = prepare()
    assert original.evidence["preprocessed_cache_status"] == "stored"
    cache = tmp_path / ".fpvs_cache" / "preprocessed"
    if mode in {"cold", "write_error"}:
        next(cache.glob("*_raw.fif")).unlink()
    if mode == "write_error":
        monkeypatch.setattr(process_runner, "_store_preprocessed_cache", lambda **kwargs: "write_error")
        retry = prepare()
        assert retry.evidence["preprocessed_cache_status"] == "write_error"
        np.testing.assert_array_equal(original.total, retry.total)

    def fail(*args, **kwargs):
        raise OSError("synthetic FIR failure")

    monkeypatch.setattr(preprocess, "filter_raw_with_prepared_fir", fail)
    if mode == "warm":
        hit = prepare()
        assert hit.evidence["preprocessed_cache_status"] == "hit"
        np.testing.assert_array_equal(original.total, hit.total)
    else:
        with pytest.raises(ValueError, match="synthetic FIR failure"):
            prepare(enable_preprocessed_cache=mode != "disabled")


def test_no_receipt_no_cache_even_if_header_matches(tmp_path):
    raw, kwargs, *_ = _cache_case(tmp_path)
    kwargs["settings"].pop("_fpvs_fir_applied", None)
    assert process_runner._store_preprocessed_cache(
        raw=raw, audit_before={}, n_rejected=0, **kwargs,
    ) != "stored"


def test_filter_receipt_is_required_on_warm_replay(tmp_path):
    _raw, kwargs, _, _, meta = _cache_case(tmp_path)
    metadata = json.loads(meta.read_text(encoding="utf-8"))
    metadata["exact_filter_info"].pop("fir_applied", None)
    meta.write_text(json.dumps(metadata), encoding="utf-8")
    assert process_runner._load_preprocessed_cache(**kwargs)[0] is None


def test_same_layout_wrong_fif_never_hits(tmp_path):
    raw, kwargs, _, fif, _ = _cache_case(tmp_path)
    before = fif.stat()
    raw._data[0] *= 5
    raw.save(fif, fmt="double", buffer_size_sec=4.0, overwrite=True, verbose=False)
    assert fif.stat().st_size == before.st_size
    os.utime(fif, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert process_runner._load_preprocessed_cache(**kwargs)[0] is None


def test_second_fif_part_is_bound_to_the_cache_sidecar(tmp_path):
    # Exercise the actual split writer on a small cache without a multi-GiB input.
    from unittest.mock import patch

    import mne

    source, kwargs, *_ = _cache_case(tmp_path)
    raw = mne.io.RawArray(np.tile(source.get_data(), (1, 480)), source.info.copy(), verbose=False)
    save = process_runner.save_raw_fif

    with patch.object(process_runner, "save_raw_fif",
                      lambda *args, **kw: save(*args, split_size="2MB", **kw)):
        assert process_runner._store_preprocessed_cache(
            raw=raw, audit_before={}, n_rejected=0, **kwargs,
        ) == "stored"
    loaded, _, _, status = process_runner._load_preprocessed_cache(**kwargs)
    assert status == "hit"
    with loaded:
        assert len(loaded.filenames) > 1
        part = loaded.filenames[1]
    with part.open("r+b") as handle:
        handle.seek(100_000)
        value = handle.read(1)
        handle.seek(100_000)
        handle.write(bytes([value[0] ^ 1]))
    assert process_runner._load_preprocessed_cache(**kwargs)[0] is None


def test_same_size_bdf_rewrite_with_restored_mtime_blocks_waveform_replay(tmp_path):
    path = reviewed_project(tmp_path)
    record = next(iter(inventory(tmp_path).cells.values()))
    assert source_matches(record) == path
    before = path.stat()
    original = bytearray(path.read_bytes())
    original[-1] ^= 1
    path.write_bytes(original)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    with pytest.raises(ValueError, match="changed"):
        source_matches(record)


@pytest.mark.parametrize("problem", ["missing_receipt", "wrong_edges"])
def test_uncached_waveforms_require_both_success_and_realized_edges(monkeypatch, tmp_path, problem):
    prepare = _replay(tmp_path)
    original = preprocess.perform_preprocessing

    def damaged_preprocessing(*args, **kwargs):
        raw, count = original(*args, **kwargs)
        if problem == "missing_receipt":
            kwargs["params"].pop("_fpvs_fir_applied")
        else:
            with raw.info._unlock():
                raw.info["lowpass"] = 20.0
        return raw, count

    monkeypatch.setattr(preprocess, "perform_preprocessing", damaged_preprocessing)
    with pytest.raises(ValueError, match="FIR filtering|Applied low-pass"):
        prepare(enable_preprocessed_cache=False)


@pytest.mark.parametrize("native,target,expected", [
    (512, 256, "completed"),
    (256, 256, "completed"),
    (512, 512, "changed_settings"),
    (1024, 512, "changed_settings"),
])
def test_incremental_reuse_rechecks_unverified_legacy_fir_grids(tmp_path, native, target, expected):
    from Main_App.io.eeg_geometry import biosemi64_geometry_identity
    from Main_App.processing.processing_ledger import classify_processing_inputs, record_processing_results
    from tests.processing.test_processing_ledger import _project_with_raw, _settings, _write_expected_outputs

    project, info = _project_with_raw(tmp_path)
    settings = {**_settings(), "downsample": target, "downsample_rate": target}
    plan = classify_processing_inputs(project, [info], settings, project.event_map)
    _write_expected_outputs(plan)
    record_processing_results(
        project, plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path),
          "audit": {"source_analysis_span_plan": {"source_grid": {"sfreq_hz": native}},
                    "realized_analysis_span_plan": {"target_grid": {"sfreq_hz": target}}}}],
        run_mode="Batch", user_choice="incremental", cancelled=False,
    )
    check = classify_processing_inputs(project, [info], settings, project.event_map)
    assert check.states[0].status == expected
    if expected == "changed_settings":
        assert "FIR" in check.states[0].reason


def test_recorded_source_revision_invalidates_incremental_reuse_after_same_stat_rewrite(tmp_path):
    from Main_App.io.eeg_geometry import biosemi64_geometry_identity
    from Main_App.io.recording_sources import recording_revision
    from Main_App.processing.processing_ledger import classify_processing_inputs, record_processing_results
    from tests.processing.test_processing_ledger import _project_with_raw, _settings, _write_expected_outputs

    project, info = _project_with_raw(tmp_path)
    settings = _settings()
    plan = classify_processing_inputs(project, [info], settings, project.event_map)
    _write_expected_outputs(plan)
    record_processing_results(
        project, plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path),
          "source_revision": recording_revision(info.path), "audit": {"fir_applied": True}}],
        run_mode="Batch", user_choice="incremental", cancelled=False,
    )
    assert classify_processing_inputs(project, [info], settings, project.event_map).states[0].status == "completed"
    before = info.path.stat()
    info.path.write_bytes(b"new")
    os.utime(info.path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert classify_processing_inputs(project, [info], settings, project.event_map).states[0].status == "changed_raw"
