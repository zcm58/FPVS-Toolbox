from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from Main_App.processing import full_fft_provenance, harmonic_selection_qc
from Main_App.processing.roi_settings import build_roi_definition_snapshot
from Main_App.projects.project import Project
from Main_App.projects.frequency_protocol import (
    EXPECTED_CYCLES_SOURCE_MANUAL,
    FrequencyProtocol,
)
from Tools.Stats.analysis import dv_policies
from Tools.Stats.analysis import dv_policy_settings as policy_settings
from Tools.Stats.analysis import dv_policy_fixed_predefined as fixed_policy
from Tools.Stats.analysis import dv_policy_group_significant as group_policy
from Tools.Stats.analysis.dv_policy_fixed_predefined import build_fixed_harmonic_selection
from Tools.Stats.analysis.dv_policy_group_significant import (
    build_group_significant_harmonic_selection,
)
from Tools.Stats.analysis.dv_policy_settings import (
    FIXED_PREDEFINED_POLICY_NAME,
    GROUP_SIGNIFICANT_POLICY_NAME,
    normalize_dv_policy,
)
from Tools.Stats.analysis.stats_analysis import filter_to_oddball_harmonics
from Tools.Stats.workers import stats_workers


@pytest.fixture(autouse=True)
def _current_workbook_geometry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        full_fft_provenance,
        "require_current_project_workbook_geometry",
        lambda _root, *, dataset_index=None: {},
    )
    monkeypatch.setattr(
        full_fft_provenance,
        "require_current_project_full_fft_provenance",
        lambda _root, *, dataset_index=None: object(),
    )


def _bca_columns() -> list[str]:
    return [
        "1.2000_Hz",
        "2.4000_Hz",
        "3.6000_Hz",
        "4.8000_Hz",
        "6.0000_Hz",
        "7.2000_Hz",
    ]


def test_fixed_harmonic_selection_parses_dedupes_excludes_base_and_matches() -> None:
    selection = build_fixed_harmonic_selection(
        requested_values="1.2, 2.4, 2.4, 3.6, 4.8, 6.0, 7.2",
        bca_columns=_bca_columns(),
        base_frequency_hz=6.0,
        auto_exclude_base_overlaps=True,
        base_overlap_tolerance_hz=0.01,
        matching_tolerance_hz=0.01,
    )

    assert selection.included_frequencies_hz == pytest.approx([1.2, 2.4, 3.6, 4.8, 7.2])
    assert selection.oddball_frequency_hz == pytest.approx(1.2)
    assert selection.excluded_base_overlap_frequencies_hz == pytest.approx([6.0])
    assert selection.duplicate_frequencies_hz == pytest.approx([2.4])
    # The spacing between BCA columns cannot establish the underlying FFT grid.
    assert selection.frequency_resolution_hz is None
    assert selection.included_bin_indices == []
    assert all(row.matched_bin_index is None for row in selection.rows)
    assert selection.matched_columns == [
        "1.2000_Hz",
        "2.4000_Hz",
        "3.6000_Hz",
        "4.8000_Hz",
        "7.2000_Hz",
    ]


def test_fixed_harmonics_use_analyzed_cycles_despite_reordered_rounded_columns():
    selection = build_fixed_harmonic_selection(
        requested_values=f"{6 / 7}, {18 / 7}", oddball_frequency_hz=6 / 7,
        bca_columns=["Electrode", "2.5714_Hz", "0.8571_Hz"], base_frequency_hz=6,
        eligible_harmonic_orders=[1, 3], analyzed_oddball_cycles=15,
    )
    assert selection.frequency_resolution_hz == pytest.approx(1 / 17.5)
    assert selection.included_bin_indices == selection.matched_bin_indices == [15, 45]
    assert [row.matched_bin_index for row in selection.rows] == [15, 45]


def test_generated_fixed_domain_matches_nominal_midpoint_despite_recurring_odd_rate():
    from fractions import Fraction

    rate = Fraction(55, 96)  # 165 Hz, 24 frames per image, every twelfth image.
    columns = [f"{float(i * rate):.4f}_Hz" for i in range(1, 28)]
    options = dict(
        requested_values=None, input_mode="upper_harmonic_index", upper_harmonic_index=27,
        base_frequency_hz=6.875, oddball_frequency_hz=float(rate),
        eligible_harmonic_orders=range(1, 28), analyzed_oddball_cycles=55,
    )
    result = build_fixed_harmonic_selection(bca_columns=columns, **options)
    assert result.included_columns[-1] == "15.4688_Hz"
    assert result.included_frequencies_hz[-1] == 15.46875
    assert result.included_bin_indices[-1] == 27 * 55
    assert result.excluded_base_overlap_frequencies_hz == [6.875, 13.75]
    with pytest.raises(RuntimeError, match="15.4688_Hz"):
        build_fixed_harmonic_selection(bca_columns=[*columns[:-1], "15.4687_Hz"], **options)


def test_fixed_harmonic_selection_fails_when_requested_frequency_is_out_of_range() -> None:
    with pytest.raises(RuntimeError, match="validation failed"):
        build_fixed_harmonic_selection(
            requested_values="99.9",
            bca_columns=_bca_columns(),
            base_frequency_hz=6.0,
            matching_tolerance_hz=0.01,
        )


def test_fixed_harmonic_selection_rejects_nearest_bca_column_fallback() -> None:
    with pytest.raises(RuntimeError, match="requires exact BCA column 1.2000_Hz"):
        build_fixed_harmonic_selection(
            requested_values="1.2",
            bca_columns=["1.2001_Hz", "2.4000_Hz"],
            base_frequency_hz=6.0,
            matching_tolerance_hz=0.01,
        )


def test_filter_to_oddball_harmonics_uses_supplied_recurrence() -> None:
    result = filter_to_oddball_harmonics(
        [0.3, 0.6, 0.9, 3.0],
        base_freq=3.0,
        every_n=10,
        tol=1e-3,
    )

    assert result == [(0.3, 1), (0.6, 2), (0.9, 3), (3.0, 10)]


def test_filter_to_oddball_harmonics_accepts_explicit_project_rate() -> None:
    result = filter_to_oddball_harmonics(
        [2.0, 4.0, 6.0, 10.0],
        base_freq=10.0,
        every_n=99,
        oddball_frequency_hz=2.0,
    )

    assert result == [(2.0, 1), (4.0, 2), (6.0, 3), (10.0, 5)]


def test_legacy_max_frequency_requires_explicit_input() -> None:
    assert policy_settings._resolve_max_freq(None) is None
    assert policy_settings._resolve_max_freq(24.0) == 24.0


def test_managed_stats_uses_processing_rates_and_ignores_legacy_ceiling(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from Main_App.processing import frequency_domain_qc

    canonical = SimpleNamespace(
        metadata={
            "harmonic_policy": "group_level_significant_harmonics",
            "harmonic_selection_profile": "significant_only_exploratory",
            "harmonic_selection_profile_version": "1.0",
            "base_frequency_hz": 10.0,
            "oddball_frequency_hz": 2.0,
            "selected_harmonics_hz": [2.0, 4.0, 6.0],
            "included_harmonics_hz": [2.0, 4.0, 6.0],
            "selection_fingerprint": "canonical-selection",
        }
    )
    monkeypatch.setattr(
        dv_policies,
        "load_project_processing_harmonics",
        lambda **_kwargs: canonical,
    )
    monkeypatch.setattr(
        frequency_domain_qc,
        "filter_frequency_domain_subjects",
        lambda _root, subjects, subject_data: (subjects, subject_data, ()),
    )
    monkeypatch.setattr(
        dv_policies,
        "project_processing_signature_hash",
        lambda _root: "processing-signature",
    )
    captured: dict[str, object] = {}

    def _prepare(**kwargs):
        captured.update(kwargs)
        return {"S1": {"C1": {"Posterior": 1.0}}}

    monkeypatch.setattr(dv_policies, "_prepare_group_significant_bca_data", _prepare)

    result = dv_policies.prepare_summed_bca_data(
        subjects=["S1"],
        conditions=["C1"],
        subject_data={"S1": {"C1": str(tmp_path / "unused.xlsx")}},
        base_freq=10.0,
        log_func=lambda _message: None,
        rois={"Posterior": ["Oz"]},
        provenance_map={},
        dv_policy={"name": GROUP_SIGNIFICANT_POLICY_NAME},
        max_freq=16.8,
        project_root=str(tmp_path),
    )

    assert result is not None
    assert captured["base_freq"] == 10.0
    assert captured["max_freq"] is None
    assert captured["settings"].group_significant_oddball_frequency_hz == 2.0


def test_managed_stats_rejects_base_rate_that_disagrees_with_processing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from Main_App.processing import frequency_domain_qc

    monkeypatch.setattr(
        dv_policies,
        "load_project_processing_harmonics",
        lambda **_kwargs: SimpleNamespace(
            metadata={
                "harmonic_policy": "group_level_significant_harmonics",
                "harmonic_selection_profile": "significant_only_exploratory",
                "harmonic_selection_profile_version": "1.0",
                "base_frequency_hz": 10.0,
                "oddball_frequency_hz": 2.0,
                "selected_harmonics_hz": [2.0],
                "selection_fingerprint": "canonical-selection",
            }
        ),
    )
    monkeypatch.setattr(
        frequency_domain_qc,
        "filter_frequency_domain_subjects",
        lambda _root, subjects, subject_data: (subjects, subject_data, ()),
    )

    with pytest.raises(RuntimeError, match="base frequency does not match"):
        dv_policies.prepare_summed_bca_data(
            subjects=["S1"],
            conditions=["C1"],
            subject_data={"S1": {"C1": str(tmp_path / "unused.xlsx")}},
            base_freq=6.0,
            log_func=lambda _message: None,
            rois={"Posterior": ["Oz"]},
            provenance_map={},
            dv_policy={"name": GROUP_SIGNIFICANT_POLICY_NAME},
            project_root=str(tmp_path),
        )


def test_fixed_predefined_policy_sums_bca_uniformly_and_ignores_z(tmp_path: Path) -> None:
    subjects = ["S1", "S2"]
    conditions = ["C1", "C2"]
    rois = {"Posterior": ["O1", "O2"], "Central": ["FZ"]}
    subject_data: dict[str, dict[str, str]] = {}
    for subject_idx, subject in enumerate(subjects, start=1):
        subject_data[subject] = {}
        for condition_idx, condition in enumerate(conditions, start=1):
            path = tmp_path / f"{subject}_{condition}.xlsx"
            _write_workbook(path, subject_idx=subject_idx, condition_idx=condition_idx)
            subject_data[subject][condition] = str(path)

    dv_policies._DV_DATA_CACHE.clear()
    metadata: dict[str, object] = {}
    provenance: dict[tuple[str, str, str], dict[str, object]] = {}
    result = dv_policies.prepare_summed_bca_data(
        subjects=subjects,
        conditions=conditions,
        subject_data=subject_data,
        base_freq=6.0,
        log_func=lambda _message: None,
        rois=rois,
        provenance_map=provenance,
        dv_policy={
            "name": FIXED_PREDEFINED_POLICY_NAME,
            "fixed_harmonic_frequencies_hz": "1.2, 2.4, 3.6, 4.8, 6.0, 7.2",
            "fixed_harmonic_auto_exclude_base": True,
        },
        dv_metadata=metadata,
    )

    assert result is not None
    selected = metadata["fixed_predefined_harmonics"]["fixed_harmonic_included_frequencies_hz"]
    assert selected == pytest.approx([1.2, 2.4, 3.6, 4.8, 7.2])
    assert metadata["fixed_predefined_harmonics"]["snr_used_for_statistics"] is False

    for subject in subjects:
        for condition in conditions:
            for roi in rois:
                assert provenance[(subject, condition, roi)]["col_label"] == [
                    "1.2000_Hz",
                    "2.4000_Hz",
                    "3.6000_Hz",
                    "4.8000_Hz",
                    "7.2000_Hz",
                ]

    assert result["S1"]["C1"]["Posterior"] == pytest.approx(1.5)
    assert result["S1"]["C1"]["Central"] == pytest.approx(0.0001)
    assert result["S2"]["C2"]["Posterior"] == pytest.approx(4.5)


def test_fixed_predefined_policy_reads_selected_bca_once_per_workbook(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "fixed_selected_read.xlsx"
    _write_workbook(path, subject_idx=1, condition_idx=1)
    original_selected_reader = fixed_policy.read_xlsx_sheet_selected_columns
    calls: list[dict[str, object]] = []

    def _recording_selected_reader(path, *, sheet_name, required_columns, **kwargs):
        calls.append(
            {
                "path": str(path),
                "sheet_name": sheet_name,
                "required_columns": list(required_columns),
            }
        )
        return original_selected_reader(
            path,
            sheet_name=sheet_name,
            required_columns=required_columns,
            **kwargs,
        )

    monkeypatch.setattr(
        fixed_policy,
        "read_xlsx_sheet_selected_columns",
        _recording_selected_reader,
    )

    result = dv_policies.prepare_summed_bca_data(
        subjects=["S1"],
        conditions=["C1"],
        subject_data={"S1": {"C1": str(path)}},
        base_freq=6.0,
        log_func=lambda _message: None,
        rois={"Posterior": ["O1", "O2"], "Central": ["FZ"]},
        provenance_map={},
        dv_policy={
            "name": FIXED_PREDEFINED_POLICY_NAME,
            "fixed_harmonic_frequencies_hz": "1.2, 2.4, 3.6, 4.8, 6.0, 7.2",
            "fixed_harmonic_auto_exclude_base": True,
        },
        dv_metadata={},
    )

    assert result is not None
    assert calls == [
        {
            "path": str(path),
            "sheet_name": "BCA (uV)",
            "required_columns": [
                "Electrode",
                "1.2000_Hz",
                "2.4000_Hz",
                "3.6000_Hz",
                "4.8000_Hz",
                "7.2000_Hz",
            ],
        }
    ]


def test_group_significant_policy_selects_common_grand_average_harmonics(tmp_path: Path) -> None:
    subjects = ["S1", "S2"]
    conditions = ["C1", "C2"]
    rois = {"Posterior": ["O1", "O2"], "Central": ["FZ"]}
    subject_data: dict[str, dict[str, str]] = {}
    for subject_idx, subject in enumerate(subjects, start=1):
        subject_data[subject] = {}
        for condition_idx, condition in enumerate(conditions, start=1):
            path = tmp_path / f"group_{subject}_{condition}.xlsx"
            _write_group_policy_workbook(
                path,
                scale=subject_idx + condition_idx - 1,
            )
            subject_data[subject][condition] = str(path)

    settings = normalize_dv_policy({"name": GROUP_SIGNIFICANT_POLICY_NAME})
    selection = build_group_significant_harmonic_selection(
        subjects=subjects,
        conditions=conditions,
        subject_data=subject_data,
        base_frequency_hz=6.0,
        rois=rois,
        log_func=lambda _message: None,
        settings=settings,
        max_freq=8.4,
    )

    assert selection.detected_significant_harmonics_hz == pytest.approx([1.2, 3.6, 7.2])
    assert selection.selected_harmonics_hz == pytest.approx([1.2, 2.4, 3.6, 4.8, 7.2])
    assert selection.excluded_base_harmonics_hz == pytest.approx([6.0])
    assert selection.selection_scope == "group_level_union_roi_electrodes_all_selected_conditions"
    assert selection.summation_method == "through_highest_significant"
    assert selection.z_by_harmonic[1.2] > settings.group_significant_z_threshold
    assert selection.z_by_harmonic[2.4] < settings.group_significant_z_threshold
    row_24 = next(row for row in selection.rows if row.target_frequency_hz == pytest.approx(2.4))
    assert row_24.selected is False
    assert row_24.included_in_summation is True
    metadata = selection.to_metadata()
    assert metadata["detected_significant_harmonics_hz"] == pytest.approx([1.2, 3.6, 7.2])
    assert metadata["included_harmonics_hz"] == pytest.approx([1.2, 2.4, 3.6, 4.8, 7.2])
    assert metadata["detected_significant_harmonics_hz"] == [1.2, 3.6, 7.2]
    assert metadata["included_harmonics_hz"] == [1.2, 2.4, 3.6, 4.8, 7.2]
    assert metadata["highest_significant_harmonic_hz"] == pytest.approx(7.2)
    assert metadata["highest_significant_harmonic_index"] == 6
    assert metadata["highest_included_harmonic_hz"] == pytest.approx(7.2)
    assert metadata["summation_gap_guard_enabled"] is True
    assert metadata["summation_gap_guard_max_intervening_nonbase_harmonics"] == 10
    assert metadata["summation_gap_guard_intervening_nonbase_harmonic_count"] == 1
    assert metadata["summation_gap_guard_applied"] is False
    first_row = next(row for row in selection.rows if row.target_frequency_hz == pytest.approx(1.2))
    assert first_row.target_amplitude_uv == pytest.approx(20.0)
    assert first_row.noise_mean_uv is not None
    assert first_row.noise_std_uv is not None
    assert first_row.noise_bin_indices
    assert first_row.noise_used_bin_indices


def test_group_significant_policy_matches_roi_electrodes_case_insensitively(
    tmp_path: Path,
) -> None:
    group_policy.clear_group_significant_selection_cache()
    path = tmp_path / "mixed_case_roi_settings.xlsx"
    _write_group_policy_workbook(path, scale=1)

    try:
        selection = build_group_significant_harmonic_selection(
            subjects=["S1"],
            conditions=["C1"],
            subject_data={"S1": {"C1": str(path)}},
            base_frequency_hz=6.0,
            rois={"Posterior": ["o1", "o2"], "Central": ["fz"]},
            log_func=lambda _message: None,
            settings=normalize_dv_policy({"name": GROUP_SIGNIFICANT_POLICY_NAME}),
            max_freq=3.6,
        )
    finally:
        group_policy.clear_group_significant_selection_cache()

    assert selection.detected_significant_harmonics_hz == pytest.approx([1.2, 3.6])
    assert selection.selection_electrode_count == 3


def test_group_significant_policy_reports_tested_candidates_when_none_selected(
    tmp_path: Path,
) -> None:
    path = tmp_path / "no_selected_group_policy.xlsx"
    _write_group_policy_workbook(path, scale=1, peak_targets=set())
    messages: list[str] = []

    with pytest.raises(RuntimeError) as exc:
        build_group_significant_harmonic_selection(
            subjects=["S1"],
            conditions=["C1"],
            subject_data={"S1": {"C1": str(path)}},
            base_frequency_hz=6.0,
            rois={"Posterior": ["O1", "O2"]},
            log_func=messages.append,
            settings=normalize_dv_policy({"name": GROUP_SIGNIFICANT_POLICY_NAME}),
            max_freq=3.6,
        )

    message = str(exc.value)
    assert "Tested candidates:" in message
    assert "1.2000 Hz z=" in message
    assert "2.4000 Hz z=" in message
    assert "3.6000 Hz z=" in message
    assert any("tested candidates:" in item for item in messages)
    assert any("grand_avg_amp_uv=" in item for item in messages)
    assert any("noise_bins=[" in item for item in messages)


def test_group_significant_policy_uses_locked_oddball_independent_of_payload(
    tmp_path: Path,
) -> None:
    path = tmp_path / "locked_oddball_group_policy.xlsx"
    _write_group_policy_workbook(path, scale=1)
    settings = normalize_dv_policy(
        {
            "name": GROUP_SIGNIFICANT_POLICY_NAME,
            "oddball_frequency_hz": "6.0",
        }
    )

    selection = build_group_significant_harmonic_selection(
        subjects=["S1"],
        conditions=["C1"],
        subject_data={"S1": {"C1": str(path)}},
        base_frequency_hz=6.0,
        rois={"Posterior": ["O1", "O2"]},
        log_func=lambda _message: None,
        settings=settings,
        max_freq=3.6,
    )

    assert selection.oddball_frequency_hz == pytest.approx(1.2)
    assert [row.target_frequency_hz for row in selection.rows] == pytest.approx(
        [1.2, 2.4, 3.6]
    )


def test_group_significant_policy_sums_selected_common_bca_for_every_roi(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_root = tmp_path / "project"
    _write_stats_project_manifest(project_root)
    subjects = ["S1", "S2"]
    conditions = ["C1", "C2"]
    rois = {"Posterior": ["O1", "O2"], "Central": ["FZ"]}
    subject_data: dict[str, dict[str, str]] = {}
    for subject_idx, subject in enumerate(subjects, start=1):
        subject_data[subject] = {}
        for condition_idx, condition in enumerate(conditions, start=1):
            path = _project_workbook_path(project_root, subject, condition)
            _write_group_policy_workbook(
                path,
                scale=subject_idx + condition_idx - 1,
            )
            subject_data[subject][condition] = str(path)

    _persist_processing_harmonics(
        project_root,
        rois=rois,
        max_frequency_hz=8.4,
        monkeypatch=monkeypatch,
    )
    dv_policies._DV_DATA_CACHE.clear()
    metadata: dict[str, object] = {}
    provenance: dict[tuple[str, str, str], dict[str, object]] = {}
    result = dv_policies.prepare_summed_bca_data(
        subjects=subjects,
        conditions=conditions,
        subject_data=subject_data,
        base_freq=6.0,
        log_func=lambda _message: None,
        rois=rois,
        provenance_map=provenance,
        dv_policy={"name": GROUP_SIGNIFICANT_POLICY_NAME},
        dv_metadata=metadata,
        max_freq=8.4,
        project_root=str(project_root),
    )

    assert result is not None
    group_meta = metadata["group_significant_harmonics"]
    assert group_meta["detected_significant_harmonics_hz"] == pytest.approx([1.2, 3.6, 7.2])
    assert group_meta["selected_harmonics_hz"] == pytest.approx([1.2, 2.4, 3.6, 4.8, 7.2])
    assert group_meta["highest_significant_harmonic_hz"] == pytest.approx(7.2)
    assert group_meta["highest_significant_harmonic_index"] == 6
    assert group_meta["snr_used_for_statistics"] is False
    assert group_meta["applied_uniformly_across_rois"] is True
    worker_summary = stats_workers._summarize_dv_metadata_for_export(metadata)
    assert worker_summary["highest_significant_harmonic_hz"] == pytest.approx(7.2)
    assert worker_summary["highest_significant_harmonic_index"] == 6
    assert worker_summary["highest_included_harmonic_hz"] == pytest.approx(7.2)
    assert worker_summary["summation_gap_guard_enabled"] is True
    assert worker_summary[
        "summation_gap_guard_max_intervening_nonbase_harmonics"
    ] == 10
    assert worker_summary["summation_gap_guard_applied"] is False

    for subject in subjects:
        for condition in conditions:
            for roi in rois:
                assert provenance[(subject, condition, roi)]["col_label"] == [
                    "1.2000_Hz",
                    "2.4000_Hz",
                    "3.6000_Hz",
                    "4.8000_Hz",
                    "7.2000_Hz",
                ]

    assert result["S1"]["C1"]["Posterior"] == pytest.approx(203.0)
    assert result["S1"]["C1"]["Central"] == pytest.approx(200.7)
    assert result["S2"]["C2"]["Posterior"] == pytest.approx(206.0)


def test_group_significant_policy_limits_fullfft_columns_and_reads_bca_once_per_workbook(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    group_policy.clear_group_significant_selection_cache()
    project_root = tmp_path / "project"
    _write_stats_project_manifest(project_root)
    subjects = ["S1"]
    conditions = ["C1", "C2"]
    rois = {"Posterior": ["O1", "O2"], "Central": ["FZ"]}
    subject_data = {"S1": {}}
    for idx, condition in enumerate(conditions, start=1):
        path = _project_workbook_path(project_root, "S1", condition)
        _write_group_policy_workbook(path, scale=idx)
        subject_data["S1"][condition] = str(path)

    original_selected_reader = group_policy.read_xlsx_sheet_selected_columns
    original_fullfft_loader = group_policy._load_mean_amplitude_series
    original_fullfft_plan = group_policy._plan_workbook_full_fft_usecols_from_header
    calls: list[dict[str, object]] = []
    fullfft_load_count = 0
    planned_fullfft_usecols: list[list[str]] = []

    def _recording_selected_reader(path, *, sheet_name, required_columns, **kwargs):
        calls.append(
            {
                "path": str(path),
                "sheet_name": sheet_name,
                "required_columns": list(required_columns),
            }
        )
        return original_selected_reader(
            path,
            sheet_name=sheet_name,
            required_columns=required_columns,
            **kwargs,
        )

    def _recording_fullfft_loader(*args, **kwargs):
        nonlocal fullfft_load_count
        fullfft_load_count += 1
        return original_fullfft_loader(*args, **kwargs)

    def _recording_fullfft_plan(*args, **kwargs):
        usecols, mapping = original_fullfft_plan(*args, **kwargs)
        planned_fullfft_usecols.append(list(usecols))
        return usecols, mapping

    monkeypatch.setattr(
        group_policy,
        "read_xlsx_sheet_selected_columns",
        _recording_selected_reader,
    )
    monkeypatch.setattr(
        group_policy,
        "_load_mean_amplitude_series",
        _recording_fullfft_loader,
    )
    monkeypatch.setattr(
        group_policy,
        "_plan_workbook_full_fft_usecols_from_header",
        _recording_fullfft_plan,
    )
    _persist_processing_harmonics(
        project_root,
        rois=rois,
        max_frequency_hz=3.6,
        monkeypatch=monkeypatch,
    )
    group_policy.clear_group_significant_selection_cache()
    dv_policies._DV_DATA_CACHE.clear()

    result = dv_policies.prepare_summed_bca_data(
        subjects=subjects,
        conditions=conditions,
        subject_data=subject_data,
        base_freq=6.0,
        log_func=lambda _message: None,
        rois=rois,
        provenance_map={},
        dv_policy={"name": GROUP_SIGNIFICANT_POLICY_NAME},
        dv_metadata={},
        max_freq=3.6,
        project_root=str(project_root),
    )

    assert result is not None
    bca_calls = [call for call in calls if call["sheet_name"] == "BCA (uV)"]

    assert len([call for call in calls if call["sheet_name"] == "FullFFT Amplitude (uV)"]) == len(
        conditions
    )
    assert fullfft_load_count == len(conditions)
    assert len(planned_fullfft_usecols) == len(conditions)
    assert all("Electrode" in usecols for usecols in planned_fullfft_usecols)
    assert all(len(usecols) < 36 for usecols in planned_fullfft_usecols)

    assert len(bca_calls) == len(conditions)
    assert all(
        call["required_columns"] == ["Electrode", "1.2000_Hz", "2.4000_Hz", "3.6000_Hz"]
        for call in bca_calls
    )
    group_policy.clear_group_significant_selection_cache()


def test_processing_harmonic_selection_reuses_cached_selection_between_runs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    group_policy.clear_group_significant_selection_cache()
    project_root = tmp_path / "project"
    _write_stats_project_manifest(project_root)
    conditions = ["C1", "C2"]
    rois = {"Posterior": ["O1", "O2"], "Central": ["FZ"]}
    for idx, condition in enumerate(conditions, start=1):
        path = _project_workbook_path(project_root, "S1", condition)
        _write_group_policy_workbook(path, scale=idx)

    original_fullfft_loader = group_policy._load_mean_amplitude_series
    fullfft_load_count = 0

    def _recording_fullfft_loader(*args, **kwargs):
        nonlocal fullfft_load_count
        fullfft_load_count += 1
        return original_fullfft_loader(*args, **kwargs)

    monkeypatch.setattr(
        group_policy,
        "_load_mean_amplitude_series",
        _recording_fullfft_loader,
    )
    _patch_processing_harmonic_inputs(
        rois=rois,
        max_frequency_hz=3.6,
        monkeypatch=monkeypatch,
    )
    messages: list[str] = []

    try:
        for _run_idx in range(2):
            harmonic_selection_qc.run_processing_harmonic_selection_qc(
                Project.load(project_root),
                log_func=messages.append,
            )
    finally:
        group_policy.clear_group_significant_selection_cache()

    assert fullfft_load_count == len(conditions)
    assert any("Group harmonic selection cache hit" in message for message in messages)


def test_processing_harmonic_selection_force_recalculate_bypasses_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    group_policy.clear_group_significant_selection_cache()
    project_root = tmp_path / "project"
    _write_stats_project_manifest(project_root)
    conditions = ["C1", "C2"]
    rois = {"Posterior": ["O1", "O2"], "Central": ["FZ"]}
    for idx, condition in enumerate(conditions, start=1):
        path = _project_workbook_path(project_root, "S1", condition)
        _write_group_policy_workbook(path, scale=idx)

    original_fullfft_loader = group_policy._load_mean_amplitude_series
    fullfft_load_count = 0

    def _recording_fullfft_loader(*args, **kwargs):
        nonlocal fullfft_load_count
        fullfft_load_count += 1
        return original_fullfft_loader(*args, **kwargs)

    monkeypatch.setattr(
        group_policy,
        "_load_mean_amplitude_series",
        _recording_fullfft_loader,
    )
    _patch_processing_harmonic_inputs(
        rois=rois,
        max_frequency_hz=3.6,
        monkeypatch=monkeypatch,
    )
    messages: list[str] = []

    try:
        harmonic_selection_qc.run_processing_harmonic_selection_qc(
            Project.load(project_root)
        )
        report = harmonic_selection_qc.run_processing_harmonic_selection_qc(
            Project.load(project_root),
            log_func=messages.append,
            force_recalculate=True,
        )
    finally:
        group_policy.clear_group_significant_selection_cache()

    assert fullfft_load_count == 2 * len(conditions)
    assert report.selection_metadata["selection_cache_source"] == (
        "computed_this_run_saved_project_metadata"
    )
    assert any("Forced harmonic recalculation requested" in message for message in messages)


def test_processing_harmonic_selection_force_failure_preserves_saved_entry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    group_policy.clear_group_significant_selection_cache()
    project_root = tmp_path / "project"
    _write_stats_project_manifest(project_root)
    rois = {"Posterior": ["O1", "O2"], "Central": ["FZ"]}
    for idx, condition in enumerate(("C1", "C2"), start=1):
        path = _project_workbook_path(project_root, "S1", condition)
        _write_group_policy_workbook(path, scale=idx)

    _patch_processing_harmonic_inputs(
        rois=rois,
        max_frequency_hz=3.6,
        monkeypatch=monkeypatch,
    )

    try:
        harmonic_selection_qc.run_processing_harmonic_selection_qc(
            Project.load(project_root)
        )
        manifest_path = project_root / "project.json"
        before = json.loads(manifest_path.read_text(encoding="utf-8"))["tools"]["stats"][
            "group_significant_harmonics_cache"
        ]["entries"]
        monkeypatch.setattr(
            group_policy,
            "_build_grand_average_amplitude",
            lambda **_kwargs: (_ for _ in ()).throw(
                RuntimeError("forced recalculation failed")
            ),
        )

        with pytest.raises(RuntimeError, match="forced recalculation failed"):
            harmonic_selection_qc.run_processing_harmonic_selection_qc(
                Project.load(project_root),
                force_recalculate=True,
            )

        after = json.loads(manifest_path.read_text(encoding="utf-8"))["tools"]["stats"][
            "group_significant_harmonics_cache"
        ]["entries"]
    finally:
        group_policy.clear_group_significant_selection_cache()

    assert after == before


def test_group_significant_policy_uses_processing_metadata_without_fullfft(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    group_policy.clear_group_significant_selection_cache()
    dv_policies._DV_DATA_CACHE.clear()
    project_root = tmp_path / "project"
    _write_stats_project_manifest(project_root)
    subjects = ["S1"]
    conditions = ["C1", "C2"]
    rois = {"Posterior": ["O1", "O2"], "Central": ["FZ"]}
    subject_data = {"S1": {}}
    for idx, condition in enumerate(conditions, start=1):
        path = project_root / "1 - Excel Data Files" / condition / f"S1_{condition}.xlsx"
        _write_group_policy_workbook(path, scale=idx)
        subject_data["S1"][condition] = str(path)

    _patch_processing_harmonic_inputs(
        rois=rois,
        max_frequency_hz=3.6,
        monkeypatch=monkeypatch,
    )
    harmonic_selection_qc.run_processing_harmonic_selection_qc(Project.load(project_root))
    group_policy.clear_group_significant_selection_cache()
    dv_policies._DV_DATA_CACHE.clear()

    def _unexpected_fullfft_loader(*_args, **_kwargs):
        raise AssertionError("FullFFT should not be read when project cache matches")

    monkeypatch.setattr(
        group_policy,
        "_load_mean_amplitude_series",
        _unexpected_fullfft_loader,
    )
    messages: list[str] = []
    metadata: dict[str, object] = {}
    result = dv_policies.prepare_summed_bca_data(
        subjects=subjects,
        conditions=conditions,
        subject_data=subject_data,
        base_freq=6.0,
        log_func=messages.append,
        rois=rois,
        provenance_map={},
        dv_policy={"name": GROUP_SIGNIFICANT_POLICY_NAME},
        dv_metadata=metadata,
        max_freq=3.6,
        project_root=str(project_root),
    )

    assert result is not None
    group_meta = metadata["group_significant_harmonics"]
    assert group_meta["selection_cache_source"] == "saved_processing_metadata"
    assert group_meta["detected_significant_harmonics_hz"] == pytest.approx([1.2, 3.6])
    assert group_meta["selected_harmonics_hz"] == pytest.approx([1.2, 2.4, 3.6])
    assert any("Loaded processing-time significant harmonics" in message for message in messages)


def test_group_significant_policy_rejects_missing_project_authority() -> None:
    with pytest.raises(RuntimeError, match="processing-time project metadata"):
        dv_policies.prepare_summed_bca_data(
            subjects=["S1"],
            conditions=["C1"],
            subject_data={"S1": {"C1": "unused.xlsx"}},
            base_freq=6.0,
            log_func=lambda _message: None,
            rois={"Posterior": ["O1", "O2"]},
            provenance_map={},
            dv_policy={"name": GROUP_SIGNIFICANT_POLICY_NAME},
            dv_metadata={},
            max_freq=3.6,
        )


def test_group_significant_policy_rejects_offgrid_fullfft_frequency_grids(
    tmp_path: Path,
) -> None:
    group_policy.clear_group_significant_selection_cache()
    subjects = ["S1"]
    conditions = ["C1", "C2"]
    rois = {"Posterior": ["O1", "O2"], "Central": ["FZ"]}
    subject_data = {"S1": {}}
    for condition, frequency_step in [("C1", 0.0079365), ("C2", 0.0083333)]:
        path = tmp_path / f"mixed_grid_{condition}.xlsx"
        _write_group_policy_workbook(path, scale=1, frequency_step=frequency_step)
        subject_data["S1"][condition] = str(path)

    with pytest.raises(RuntimeError, match="requires exact nominal oddball harmonic columns"):
        build_group_significant_harmonic_selection(
            subjects=subjects,
            conditions=conditions,
            subject_data=subject_data,
            base_frequency_hz=6.0,
            log_func=lambda _message: None,
            rois=rois,
            settings=normalize_dv_policy({"name": GROUP_SIGNIFICANT_POLICY_NAME}),
            max_freq=3.6,
        )
    group_policy.clear_group_significant_selection_cache()


def test_group_significant_policy_rejects_commensurate_mixed_fullfft_grids_before_row_reads(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    group_policy.clear_group_significant_selection_cache()
    first_path = tmp_path / "coarse_grid.xlsx"
    second_path = tmp_path / "fine_grid.xlsx"
    _write_group_policy_workbook(first_path, scale=1, frequency_step=0.3)
    _write_group_policy_workbook(second_path, scale=1, frequency_step=0.15)
    subject_data = {
        "S1": {
            "C1": str(first_path),
            "C2": str(second_path),
        }
    }
    fullfft_row_reads: list[str] = []
    bca_reads: list[str] = []

    def _unexpected_fullfft_row_read(*_args, **_kwargs):
        fullfft_row_reads.append("called")
        raise AssertionError("FullFFT row loading must follow grid preflight")

    def _unexpected_selected_read(path, *, sheet_name, **_kwargs):
        bca_reads.append(f"{path}:{sheet_name}")
        raise AssertionError("BCA row loading must follow grid preflight")

    monkeypatch.setattr(
        group_policy,
        "_load_mean_amplitude_series",
        _unexpected_fullfft_row_read,
    )
    monkeypatch.setattr(
        group_policy,
        "read_xlsx_sheet_selected_columns",
        _unexpected_selected_read,
    )

    with pytest.raises(RuntimeError, match="one common locked FFT grid/bin spacing"):
        build_group_significant_harmonic_selection(
            subjects=["S1"],
            conditions=["C1", "C2"],
            subject_data=subject_data,
            base_frequency_hz=6.0,
            log_func=lambda _message: None,
            rois={"Posterior": ["O1", "O2"], "Central": ["FZ"]},
            settings=normalize_dv_policy({"name": GROUP_SIGNIFICANT_POLICY_NAME}),
            max_freq=3.6,
        )

    assert fullfft_row_reads == []
    assert bca_reads == []
    group_policy.clear_group_significant_selection_cache()


def test_group_significant_policy_fails_fast_when_any_workbook_lacks_exact_harmonic_columns(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    group_policy.clear_group_significant_selection_cache()
    subjects = ["S1"]
    conditions = ["C1", "C2"]
    rois = {"Posterior": ["O1", "O2"], "Central": ["FZ"]}
    first_path = tmp_path / "exact_grid.xlsx"
    second_path = tmp_path / "near_but_not_exact_grid.xlsx"
    _write_group_policy_workbook(first_path, scale=1, frequency_step=0.3)
    _write_group_policy_workbook(second_path, scale=1, frequency_step=0.300025)
    subject_data = {
        "S1": {
            "C1": str(first_path),
            "C2": str(second_path),
        }
    }
    fullfft_row_reads: list[str] = []
    bca_reads: list[str] = []

    def _unexpected_fullfft_row_read(*_args, **_kwargs):
        fullfft_row_reads.append("called")
        raise AssertionError("FullFFT row loading should not run before exact-column preflight fails")

    def _unexpected_selected_read(path, *, sheet_name, **_kwargs):
        bca_reads.append(f"{path}:{sheet_name}")
        raise AssertionError("Source rows should not be read before exact-column preflight fails")

    monkeypatch.setattr(
        group_policy,
        "_load_mean_amplitude_series",
        _unexpected_fullfft_row_read,
    )
    monkeypatch.setattr(
        group_policy,
        "read_xlsx_sheet_selected_columns",
        _unexpected_selected_read,
    )

    with pytest.raises(
        RuntimeError,
        match="requires exact nominal oddball harmonic columns in every included FullFFT sheet",
    ):
        build_group_significant_harmonic_selection(
            subjects=subjects,
            conditions=conditions,
            subject_data=subject_data,
            base_frequency_hz=6.0,
            log_func=lambda _message: None,
            rois=rois,
            settings=normalize_dv_policy({"name": GROUP_SIGNIFICANT_POLICY_NAME}),
            max_freq=3.6,
        )

    assert fullfft_row_reads == []
    assert bca_reads == []
    group_policy.clear_group_significant_selection_cache()


def test_group_significant_stats_worker_preflights_exact_columns_before_qc(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    group_policy.clear_group_significant_selection_cache()
    subjects = ["S1"]
    conditions = ["C1", "C2"]
    rois = {"Posterior": ["O1", "O2"]}
    first_path = tmp_path / "worker_exact_grid.xlsx"
    second_path = tmp_path / "worker_near_grid.xlsx"
    _write_group_policy_workbook(first_path, scale=1, frequency_step=0.3)
    _write_group_policy_workbook(second_path, scale=1, frequency_step=0.300025)
    subject_data = {
        "S1": {
            "C1": str(first_path),
            "C2": str(second_path),
        }
    }
    qc_calls: list[str] = []

    def _unexpected_qc_screening(**_kwargs):
        qc_calls.append("called")
        raise AssertionError("QC screening should not run before exact-column preflight fails")

    monkeypatch.setattr(stats_workers, "_apply_qc_screening", _unexpected_qc_screening)
    monkeypatch.setattr(stats_workers, "_resolve_max_freq", lambda _value: 3.6)

    with pytest.raises(
        RuntimeError,
        match="requires exact nominal oddball harmonic columns in every included FullFFT sheet",
    ):
        stats_workers._prepare_single_group_data(
            subjects=subjects,
            conditions=conditions,
            conditions_all=conditions,
            subject_data=subject_data,
            base_freq=6.0,
            rois=rois,
            rois_all=rois,
            dv_policy={"name": GROUP_SIGNIFICANT_POLICY_NAME},
            outlier_exclusion_enabled=False,
            outlier_abs_limit=50.0,
            qc_config={},
            qc_state={},
            manual_excluded_pids=[],
            message_cb=lambda _message: None,
        )

    assert qc_calls == []
    group_policy.clear_group_significant_selection_cache()


@pytest.mark.parametrize("dv_screen_enabled", [False, True])
def test_managed_stats_worker_cache_miss_does_not_rebuild_harmonic_domain(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    dv_screen_enabled: bool,
) -> None:
    (tmp_path / "project.json").write_text(json.dumps({
        "experimental_qc": {"stats_dv_screening_enabled": dv_screen_enabled},
    }), encoding="utf-8")
    messages: list[str] = []
    summed_calls: list[dict[str, object]] = []
    monkeypatch.setattr(
        stats_workers,
        "_has_valid_project_group_harmonic_cache",
        lambda **_kwargs: False,
    )
    monkeypatch.setattr(
        stats_workers,
        "preflight_group_significant_full_fft_columns",
        lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("managed project rebuilt an independent harmonic domain")
        ),
    )
    monkeypatch.setattr(
        stats_workers,
        "_apply_qc_screening",
        lambda *, subjects, subject_data, **_kwargs: (
            subjects,
            subject_data,
            None,
        ),
    )

    def _summed(**kwargs):
        summed_calls.append(kwargs)
        return {"S1": {"C1": {"Posterior": 500.0}}}

    monkeypatch.setattr(stats_workers, "prepare_summed_bca_data", _summed)

    result = stats_workers._prepare_single_group_data(
        subjects=["S1"],
        conditions=["C1"],
        conditions_all=["C1"],
        subject_data={"S1": {}},
        base_freq=10.0,
        rois={"Posterior": ["Oz"]},
        rois_all={"Posterior": ["Oz"]},
        dv_policy={"name": GROUP_SIGNIFICANT_POLICY_NAME},
        outlier_exclusion_enabled=False,
        outlier_abs_limit=50.0,
        qc_config={},
        qc_state={},
        manual_excluded_pids=[],
        message_cb=messages.append,
        max_freq=16.8,
        project_root=str(tmp_path),
    )

    assert result[0] == ["S1"]
    assert bool(result[6].participants) is dv_screen_enabled
    assert summed_calls[0]["max_freq"] is None
    assert any("no independent FullFFT target list" in message for message in messages)


def test_group_significant_policy_requires_exact_selected_bca_columns(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    group_policy.clear_group_significant_selection_cache()
    project_root = tmp_path / "project"
    _write_stats_project_manifest(project_root)
    path = _project_workbook_path(project_root, "S1", "C1")
    _write_group_policy_workbook(path, scale=1, frequency_step=0.3, bca_column_offset=0.0001)
    _persist_processing_harmonics(
        project_root,
        rois={"Posterior": ["O1", "O2"]},
        max_frequency_hz=3.6,
        monkeypatch=monkeypatch,
    )
    group_policy.clear_group_significant_selection_cache()
    dv_policies._DV_DATA_CACHE.clear()

    with pytest.raises(
        RuntimeError,
        match="requires exact selected BCA harmonic columns",
    ):
        dv_policies.prepare_summed_bca_data(
            subjects=["S1"],
            conditions=["C1"],
            subject_data={"S1": {"C1": str(path)}},
            base_freq=6.0,
            log_func=lambda _message: None,
            rois={"Posterior": ["O1", "O2"]},
            provenance_map={},
            dv_policy={"name": GROUP_SIGNIFICANT_POLICY_NAME},
            dv_metadata={},
            max_freq=3.6,
            project_root=str(project_root),
        )

    group_policy.clear_group_significant_selection_cache()


def test_managed_fixed_coverage_skips_whole_cell_and_blanks_only_affected_roi(
    tmp_path: Path,
) -> None:
    path = tmp_path / "S1_C1.xlsx"
    _write_workbook(path, subject_idx=1, condition_idx=1)
    rois = {"Excluded": ["O1"], "Available": ["O2"]}
    coverage = _managed_coverage_fixture(
        path=path,
        rois=rois,
        excluded_channels=("O1",),
    )

    result = fixed_policy._prepare_fixed_predefined_bca_data(
        subjects=["S1"],
        conditions=["C1", "C2"],
        subject_data={"S1": {"C1": str(path)}},
        base_freq=6.0,
        log_func=lambda _message: None,
        rois=rois,
        settings=normalize_dv_policy(
            {
                "name": FIXED_PREDEFINED_POLICY_NAME,
                "fixed_harmonic_frequencies_hz": "1.2",
            }
        ),
        oddball_frequency_hz=1.2,
        final_roi_coverage=coverage,
    )

    assert result is not None
    assert np.isnan(result["S1"]["C1"]["Excluded"])
    assert result["S1"]["C1"]["Available"] == pytest.approx(2.0)
    assert all(np.isnan(value) for value in result["S1"]["C2"].values())


def test_managed_group_coverage_skips_whole_cell_and_blanks_only_affected_roi(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from Main_App.processing import frequency_domain_qc, roi_coverage

    _write_stats_project_manifest(tmp_path)
    path = tmp_path / "S1_C1.xlsx"
    _write_workbook(path, subject_idx=1, condition_idx=1)
    rois = {"Excluded": ["O1"], "Available": ["O2"]}
    coverage = _managed_coverage_fixture(
        path=path,
        rois=rois,
        excluded_channels=("O1",),
    )
    monkeypatch.setattr(
        frequency_domain_qc,
        "filter_frequency_domain_subjects",
        lambda _root, subjects, subject_data: (subjects, subject_data, ()),
    )
    monkeypatch.setattr(
        frequency_domain_qc,
        "active_frequency_domain_exclusions",
        lambda _root: SimpleNamespace(
            auto_excluded_electrodes_by_participant={}
        ),
    )
    monkeypatch.setattr(
        roi_coverage,
        "require_project_final_release",
        lambda _root: (
            SimpleNamespace(),
            coverage,
            SimpleNamespace(),
        ),
    )
    monkeypatch.setattr(
        harmonic_selection_qc,
        "load_processing_harmonic_selection",
        lambda *_args, **_kwargs: SimpleNamespace(
            detected_significant_harmonics_hz=[1.2],
            selected_harmonics_hz=[1.2],
            selected_columns=["1.2000_Hz"],
            oddball_frequency_hz=1.2,
            to_metadata=lambda: {"included_harmonics_hz": [1.2]},
        ),
    )

    result = group_policy._prepare_group_significant_bca_data(
        subjects=["S1"],
        conditions=["C1", "C2"],
        subject_data={"S1": {"C1": str(path)}},
        base_freq=6.0,
        log_func=lambda _message: None,
        rois=rois,
        settings=normalize_dv_policy(
            {
                "name": GROUP_SIGNIFICANT_POLICY_NAME,
                "harmonic_selection_profile": "significant_only_exploratory",
            }
        ),
        project_root=tmp_path,
    )

    assert result is not None
    assert np.isnan(result["S1"]["C1"]["Excluded"])
    assert result["S1"]["C1"]["Available"] == pytest.approx(2.0)
    assert all(np.isnan(value) for value in result["S1"]["C2"].values())


def test_managed_stats_rejects_workbook_path_different_from_final_coverage(
    tmp_path: Path,
) -> None:
    released = tmp_path / "released.xlsx"
    supplied = tmp_path / "supplied.xlsx"
    released.write_bytes(b"released")
    supplied.write_bytes(b"supplied")
    cell = SimpleNamespace(
        recording_id="S1",
        condition_label="C1",
        workbook_path=str(released),
    )

    for helper, context in (
        (fixed_policy._require_matching_coverage_workbook, "Fixed Summed BCA"),
        (group_policy._require_matching_coverage_workbook, "Group Summed BCA"),
    ):
        with pytest.raises(RuntimeError, match="different from final QC-21"):
            helper(cell, supplied, context=context)


@pytest.mark.parametrize("policy", ["fixed", "group"])
@pytest.mark.parametrize(
    ("submitted_channels", "error"),
    [
        (["Fp1", "FCz", "Cz", "CPz"], None),
        ([" fp1 ", "FCZ", "cz", " CPZ "], None),
        (["Fp1", "FCz", "Cz", "Pz"], "ROI definitions differ"),
        (["Fp1", "FCz", "Cz"], "ROI definitions differ"),
        (["FCz", "Fp1", "Cz", "CPz"], "ROI definitions differ"),
        (["Fp1", "FCz", "Cz", "Cz"], "repeats electrode"),
    ],
)
def test_managed_stats_canonical_roi_snapshot_keeps_available_condition_values(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    policy: str,
    submitted_channels: list[str],
    error: str | None,
) -> None:
    from Main_App.processing import frequency_domain_qc, roi_coverage
    _write_stats_project_manifest(tmp_path)
    path = tmp_path / "S1_C1.xlsx"
    pd.DataFrame(
        {
            "Electrode": [" fp1 ", "FCZ", "cz", "CPz"],
            "1.2000_Hz": [1.0, 2.0, 3.0, 4.0],
        }
    ).to_excel(path, sheet_name="BCA (uV)", index=False)
    frozen_rois = {"Midline": ["Fp1", "FCz", "Cz", "CPz"]}
    coverage = _managed_coverage_fixture(
        path=path, rois=frozen_rois, excluded_channels=(),
    )
    # Use the production snapshot, whose BioSemi labels retain lower-case z/p.
    coverage.roi_snapshot = build_roi_definition_snapshot(frozen_rois)
    monkeypatch.setattr(
        frequency_domain_qc,
        "filter_frequency_domain_subjects",
        lambda _root, subjects, subject_data: (subjects, subject_data, ()),
    )
    monkeypatch.setattr(
        frequency_domain_qc,
        "active_frequency_domain_exclusions",
        lambda _root: SimpleNamespace(auto_excluded_electrodes_by_participant={}),
    )
    monkeypatch.setattr(
        roi_coverage,
        "require_project_final_release",
        lambda _root: (None, coverage, None),
    )
    monkeypatch.setattr(
        harmonic_selection_qc,
        "load_processing_harmonic_selection",
        lambda *_args, **_kwargs: SimpleNamespace(
            detected_significant_harmonics_hz=[1.2],
            selected_harmonics_hz=[1.2],
            selected_columns=["1.2000_Hz"],
            oddball_frequency_hz=1.2,
            to_metadata=lambda: {"included_harmonics_hz": [1.2]},
        ),
    )
    provenance = {}
    kwargs = {
        "subjects": ["S1"],
        "conditions": ["C1", "C2"],
        "subject_data": {"S1": {"C1": str(path)}},
        "base_freq": 6.0,
        "log_func": lambda _message: None,
        "rois": {"Midline": submitted_channels},
        "provenance_map": provenance,
    }
    if policy == "fixed":
        prepare = fixed_policy._prepare_fixed_predefined_bca_data
        kwargs.update(
            settings=normalize_dv_policy(
                {
                    "name": FIXED_PREDEFINED_POLICY_NAME,
                    "fixed_harmonic_frequencies_hz": "1.2",
                }
            ),
            oddball_frequency_hz=1.2,
            final_roi_coverage=coverage,
        )
    else:
        prepare = group_policy._prepare_group_significant_bca_data
        kwargs.update(
            settings=normalize_dv_policy({"name": GROUP_SIGNIFICANT_POLICY_NAME}),
            project_root=tmp_path,
        )

    if error is not None:
        with pytest.raises((RuntimeError, ValueError), match=error):
            prepare(**kwargs)
        return

    result = prepare(**kwargs)

    assert result["S1"]["C1"]["Midline"] == pytest.approx(2.5)
    assert np.isnan(result["S1"]["C2"]["Midline"])
    assert provenance[("S1", "C2", "Midline")]["roi_coverage_status"] == "unavailable"
    assert coverage.roi_snapshot.as_mapping() == frozen_rois


def test_managed_stats_propagates_unreadable_released_workbook(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "released.xlsx"
    path.write_bytes(b"malformed")

    for module, aggregate, message in (
        (
            fixed_policy,
            fixed_policy._aggregate_bca_sum_harmonics_for_all_rois,
            "Fixed Summed BCA could not read the released",
        ),
        (
            group_policy,
            group_policy._aggregate_bca_for_all_rois,
            "Group Summed BCA could not read the released",
        ),
    ):
        monkeypatch.setattr(
            module,
            "read_xlsx_sheet_selected_columns",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(
                OSError("synthetic unreadable workbook")
            ),
        )
        with pytest.raises(RuntimeError, match=message):
            aggregate(
                file_path=str(path),
                rois={"Posterior": ["O1"]},
                log_func=lambda _message: None,
                harmonic_freqs=[1.2],
                provenance_enabled=False,
                strict_source=True,
            )


def _project_workbook_path(project_root: Path, subject: str, condition: str) -> Path:
    return project_root / "1 - Excel Data Files" / condition / f"{subject}_{condition}.xlsx"


@pytest.mark.parametrize("policy", ["fixed", "group"])
@pytest.mark.parametrize("with_recorded_roi", [False, True])
def test_brain_products_stats_exports_only_qualified_roi_values(
    tmp_path, monkeypatch, policy, with_recorded_roi,
):
    import mne
    from Main_App.io.recorded_eeg_geometry import attach_raw_recorded_geometry
    from Main_App.processing import frequency_domain_qc, roi_coverage
    from Main_App.processing.recorded_scalp_identity import RecordedScalpIdentity
    from Tools.Stats.io.stats_ready_export import build_stats_ready_frames, write_stats_ready_workbook

    _write_stats_project_manifest(tmp_path)
    channels = ["E1", "E2", "E3", "E4", *(["O1", "O2"] if with_recorded_roi else [])]
    raw = mne.io.RawArray(np.zeros((len(channels), 10)), mne.create_info(channels, 100, "eeg"), verbose=False)
    identity = RecordedScalpIdentity.from_geometry(attach_raw_recorded_geometry(raw))
    frame = pd.DataFrame({"Electrode": channels, "1.2000_Hz": np.arange(1, len(channels) + 1, dtype=float)})
    path = tmp_path / "S1_C1.xlsx"
    frame.to_excel(path, sheet_name="BCA (uV)", index=False)
    rois = {"Configured posterior": ["O1", "O2"], "Template lateral": ["P7", "P9"]}
    snapshot = build_roi_definition_snapshot(rois)
    evidence = roi_coverage.validate_roi_source_rows(
        frame.to_dict(orient="records"), retained_scalp=identity, required_columns=["1.2000_Hz"],
    )
    coverage = _managed_coverage_fixture(path=path, rois=rois, excluded_channels=())
    coverage.roi_snapshot = snapshot
    cell = coverage.cell_for("S1", "C1")
    cell.source_evidence = evidence
    cell.roi_memberships = roi_coverage._roi_memberships(snapshot, evidence)
    monkeypatch.setattr(frequency_domain_qc, "filter_frequency_domain_subjects", lambda _root, subjects, data: (subjects, data, ()))
    monkeypatch.setattr(frequency_domain_qc, "active_frequency_domain_exclusions", lambda _: SimpleNamespace(auto_excluded_electrodes_by_participant={}))
    monkeypatch.setattr(roi_coverage, "require_project_final_release", lambda _: (None, coverage, None))
    monkeypatch.setattr(harmonic_selection_qc, "load_processing_harmonic_selection", lambda *_args, **_kwargs: SimpleNamespace(
        detected_significant_harmonics_hz=[1.2], selected_harmonics_hz=[1.2],
        selected_columns=["1.2000_Hz"], oddball_frequency_hz=1.2,
        to_metadata=lambda: {"included_harmonics_hz": [1.2]},
    ))
    provenance = {}
    subject_data = {"S1": {"C1": str(path)}}
    kwargs = dict(subjects=["S1"], conditions=["C1", "C2"], subject_data=subject_data,
                  base_freq=6.0, log_func=lambda _: None, rois=rois, provenance_map=provenance)
    if policy == "fixed":
        result = fixed_policy._prepare_fixed_predefined_bca_data(
            **kwargs, settings=normalize_dv_policy({"name": FIXED_PREDEFINED_POLICY_NAME, "fixed_harmonic_frequencies_hz": "1.2"}),
            oddball_frequency_hz=1.2, final_roi_coverage=coverage,
        )
    else:
        result = group_policy._prepare_group_significant_bca_data(
            **kwargs, settings=normalize_dv_policy({"name": GROUP_SIGNIFICANT_POLICY_NAME}), project_root=tmp_path,
        )
    assert np.isnan(result["S1"]["C1"]["Template lateral"])
    assert provenance[("S1", "C1", "Template lateral")]["decision_reason_codes"] == ["required_electrodes_not_recorded"]
    if with_recorded_roi:
        assert result["S1"]["C1"]["Configured posterior"] == pytest.approx(5.5)
    else:
        assert np.isnan(result["S1"]["C1"]["Configured posterior"])
    frames = build_stats_ready_frames(
        subjects=["S1"], conditions=["C1", "C2"], subject_data=subject_data,
        rois=rois, summed_bca=result, provenance_map=provenance, dv_metadata={},
    )
    assert set(frames["ROI_Availability"]["status"]) == {"unavailable"}
    assert len(frames["ROI_Availability"]) == (1 if with_recorded_roi else 2)
    assert frames["Long_Format"]["summed_bca_uv"].notna().sum() == int(with_recorded_roi)
    assert write_stats_ready_workbook(tmp_path / "Stats_Ready.xlsx", frames).is_file()
    if not with_recorded_roi:
        assert "No finite ROI values" in frames["Selection_Summary"].iloc[-1]["Value"]
        with pytest.raises(RuntimeError, match="no finite Summed BCA"):
            build_stats_ready_frames(
                subjects=["S1"], conditions=["C1", "C2"], subject_data=subject_data,
                rois=rois, summed_bca=result, provenance_map={}, dv_metadata={},
            )


def _managed_coverage_fixture(
    *,
    path: Path,
    rois: dict[str, list[str]],
    excluded_channels: tuple[str, ...],
):
    snapshot = SimpleNamespace(
        rois=tuple(
            SimpleNamespace(name=name, electrodes=tuple(channels))
            for name, channels in rois.items()
        )
    )

    def _memberships(*, unavailable: bool):
        return tuple(
            SimpleNamespace(
                roi_name=name,
                expected_channels=tuple(channels),
                excluded_channels=(
                    tuple(
                        channel
                        for channel in channels
                        if channel in excluded_channels
                    )
                    if not unavailable
                    else ()
                ),
            )
            for name, channels in rois.items()
        )

    available = SimpleNamespace(
        recording_id="S1",
        participant_id="S1",
        condition_label="C1",
        outcome_status="ready",
        workbook_path=str(path.resolve()),
        source_evidence=object(),
        downstream_cell_excluded=False,
        decision_reason_codes=(),
        roi_memberships=_memberships(unavailable=False),
        whole_scalp_normalization=SimpleNamespace(
            excluded_channels=excluded_channels,
        ),
    )
    unavailable = SimpleNamespace(
        recording_id="S1",
        participant_id="S1",
        condition_label="C2",
        outcome_status="excluded",
        workbook_path="",
        source_evidence=None,
        downstream_cell_excluded=True,
        decision_reason_codes=("reviewed_recording_condition_exclusion",),
        roi_memberships=_memberships(unavailable=True),
        whole_scalp_normalization=None,
    )
    by_key = {
        ("s1", "c1"): available,
        ("s1", "c2"): unavailable,
    }
    return SimpleNamespace(
        roi_snapshot=snapshot,
        cell_for=lambda identity, condition: by_key.get(
            (str(identity).casefold(), str(condition).casefold())
        ),
    )


def _persist_processing_harmonics(
    project_root: Path,
    *,
    rois: dict[str, list[str]],
    max_frequency_hz: float,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_processing_harmonic_inputs(
        rois=rois,
        max_frequency_hz=max_frequency_hz,
        monkeypatch=monkeypatch,
    )
    harmonic_selection_qc.run_processing_harmonic_selection_qc(Project.load(project_root))


def _patch_processing_harmonic_inputs(
    *,
    rois: dict[str, list[str]],
    max_frequency_hz: float,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(harmonic_selection_qc, "load_rois_from_settings", lambda: rois)
    snapshot = build_roi_definition_snapshot(rois)
    normalization = SimpleNamespace(excluded_channels=())
    coverage = SimpleNamespace(
        fingerprint="test-roi-coverage",
        decision_fingerprint="test-frequency-decisions",
        roi_snapshot=snapshot,
        cells=(),
        cell_for=lambda _identity, _condition: SimpleNamespace(
            source_evidence=object(),
            whole_scalp_normalization=normalization,
            downstream_cell_excluded=False,
            workbook_path="synthetic-test-workbook",
        ),
    )
    release_context = (
        SimpleNamespace(fingerprint="test-outcomes"),
        coverage,
        SimpleNamespace(fingerprint="test-final-release"),
    )
    monkeypatch.setattr(
        harmonic_selection_qc,
        "_current_final_release_context",
        lambda _root: release_context,
    )
    from Main_App.processing import roi_coverage

    monkeypatch.setattr(
        roi_coverage,
        "require_project_final_release",
        lambda _root: release_context,
    )
    for policy_module in (fixed_policy, group_policy):
        monkeypatch.setattr(
            policy_module,
            "_require_matching_coverage_workbook",
            lambda _cell, supplied_path, *, context: str(supplied_path),
        )
    protocol = FrequencyProtocol.from_recurrence(
        6,
        5,
        expected_analyzed_oddball_cycles=12,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )
    monkeypatch.setattr(
        harmonic_selection_qc,
        "_current_project_frequency_protocol",
        lambda _project, _root: protocol,
    )
    monkeypatch.setattr(
        harmonic_selection_qc,
        "_project_spectral_eligibility_domain",
        lambda **_kwargs: ((), "", ()),
    )
    original_inputs = harmonic_selection_qc._processing_harmonic_selection_inputs
    monkeypatch.setattr(
        harmonic_selection_qc,
        "_processing_harmonic_selection_inputs",
        lambda *args, **kwargs: replace(
            original_inputs(*args, **kwargs),
            max_frequency_hz=max_frequency_hz,
        ),
    )


def _write_stats_project_manifest(project_root: Path, *, high_pass: float = 0.1) -> None:
    project_root.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": "2.1.0",
        "input_folder": "Input",
        "results_folder": ".",
        "subfolders": {"excel": "1 - Excel Data Files"},
        "event_map": {"C1": 1, "C2": 2},
        "preprocessing": {
            "low_pass": 50.0,
            "high_pass": high_pass,
            "downsample": 256,
            "rejection_z": 5.0,
            "ref_chan1": "EXG1",
            "ref_chan2": "EXG2",
            "max_chan_idx_keep": 64,
            "max_bad_chans": 10,
            "max_parallel_workers_override": 0,
            "stim_channel": "Status",
        },
    }
    (project_root / "project.json").write_text(
        json.dumps(manifest, indent=2),
        encoding="utf-8",
    )


def _write_workbook(path: Path, *, subject_idx: int, condition_idx: int) -> None:
    scale = subject_idx + condition_idx - 1
    bca = pd.DataFrame(
        {
            "1.2000_Hz": [1.0 * scale, 2.0 * scale, 0.0],
            "2.4000_Hz": [0.5, -0.5, 0.0001],
            "3.6000_Hz": [0.0, 0.0, 0.0],
            "4.8000_Hz": [-1.0, -1.0, -0.0001],
            "6.0000_Hz": [100.0, 100.0, 100.0],
            "7.2000_Hz": [1.0, 1.0, 0.0001],
        },
        index=["O1", "O2", "FZ"],
    )
    bca.index.name = "Electrode"
    z_score = pd.DataFrame(
        {column: [-999.0, -999.0, -999.0] for column in bca.columns},
        index=bca.index,
    )
    z_score.index.name = "Electrode"
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        bca.to_excel(writer, sheet_name="BCA (uV)")
        z_score.to_excel(writer, sheet_name="Z Score")


def _write_group_policy_workbook(
    path: Path,
    *,
    scale: int,
    frequency_step: float = 0.3,
    peak_targets: set[float] | None = None,
    bca_column_offset: float = 0.0,
) -> None:
    if peak_targets is None:
        peak_targets = {1.2, 3.6, 7.2}
    path.parent.mkdir(parents=True, exist_ok=True)
    frequency_values = [
        round(frequency_step * idx, 4)
        for idx in range(0, int(round(10.2 / frequency_step)) + 1)
    ]
    fft_values = []
    for idx, freq in enumerate(frequency_values):
        base_noise = 1.2 if idx % 2 == 0 else 0.8
        if any(abs(freq - target) <= frequency_step / 2 for target in peak_targets):
            base_noise = 20.0
        fft_values.append(base_noise)
    full_fft = pd.DataFrame(
        {
            f"{freq:.4f}_Hz": [value, value, value]
            for freq, value in zip(frequency_values, fft_values)
        },
        index=["O1", "O2", "FZ"],
    )
    full_fft.index.name = "Electrode"

    bca = pd.DataFrame(
        {
            f"{1.2 + bca_column_offset:.4f}_Hz": [1.0 * scale, 2.0 * scale, 0.5],
            f"{2.4 + bca_column_offset:.4f}_Hz": [100.0, 100.0, 100.0],
            f"{3.6 + bca_column_offset:.4f}_Hz": [0.5, 0.5, 0.1],
            f"{4.8 + bca_column_offset:.4f}_Hz": [100.0, 100.0, 100.0],
            f"{6.0 + bca_column_offset:.4f}_Hz": [100.0, 100.0, 100.0],
            f"{7.2 + bca_column_offset:.4f}_Hz": [1.0, 1.0, 0.1],
        },
        index=["O1", "O2", "FZ"],
    )
    bca.index.name = "Electrode"
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        bca.to_excel(writer, sheet_name="BCA (uV)")
        full_fft.to_excel(writer, sheet_name="FullFFT Amplitude (uV)")


@pytest.mark.parametrize("base,every", [(6, 7), (8, 6), (7, 6), (12, 7), (5.15625, 5), (10, 6), (6, 11), (12, 11), (5.15625, 9)])
def test_recurring_harmonic_identity_follows_bin_index_not_display_precision(
    monkeypatch, base, every,
):
    from fractions import Fraction

    rate = Fraction(str(base)) / every
    cycles = 24
    width = 28 * cycles if every == 9 else 85
    header = ["Electrode", *(f"{float(i * rate / cycles):.4f}_Hz" for i in range(width))]
    monkeypatch.setattr(group_policy, "_find_first_full_fft_columns", lambda *_: header)
    kwargs = dict(
        subjects=["S"], conditions=["Faces"], subject_data={},
        base_frequency_hz=base, oddball_frequency_hz=float(rate),
        eligible_harmonic_orders=[1, 2, 3], log_func=lambda _: None, max_freq=None,
    )
    planned = group_policy._plan_required_full_fft_columns(**kwargs)
    assert list(planned.candidate_indices) == [24, 48, 72]
    full_fft_provenance._grid_identity(header, oddball_frequency_hz=float(rate))

    columns = [f"{float(rate * k):.4f}_Hz" for k in (1, 2, 3)]
    fixed = dict(
        base_frequency_hz=base, oddball_frequency_hz=float(rate),
        requested_values=None, input_mode="upper_harmonic_index",
        upper_harmonic_index=3, eligible_harmonic_orders=[1, 2, 3],
    )
    selected = build_fixed_harmonic_selection(bca_columns=columns, **fixed)
    assert selected.included_columns == columns
    assert selected.matched_frequencies_hz == [float(col[:-3]) for col in columns]
    assert selected.included_frequencies_hz == pytest.approx([float(rate * k) for k in (1, 2, 3)], abs=1e-12)
    for invalid in (columns[1:], columns + columns[:1], [f"{float(rate)+.0001:.4f}_Hz", *columns[1:]]):
        with pytest.raises(RuntimeError):
            build_fixed_harmonic_selection(bca_columns=invalid, **fixed)

    for altered in (
        header[:25] + header[26:],
        [*header[:25], f"{float(rate)+.0001:.4f}_Hz", *header[26:]],
        [*header[:25], header[26], header[25], *header[27:]],
        [*header[:25], header[25], *header[25:]],
    ):
        parsed = group_policy._parse_frequency_columns(altered)
        assert group_policy._locked_full_fft_grid_identity(parsed, oddball_frequency_hz=float(rate)) is None


@pytest.mark.parametrize("base,every,cycles,order,n", [
    (6.25, 8, 48, 5, 15360), (3.75, 8, 21, 1, 11200), (7.8125, 12, 39, 18, 14976),
    (8.75, 8, 49, 1, 11200),
])
def test_midpoint_full_fft_labels_preserve_bin_identity_and_nominal_bca(tmp_path, base, every, cycles, order, n):
    from fractions import Fraction

    rate = Fraction(str(base)) / every
    k = cycles * order
    bins = np.fft.rfftfreq(n, 1 / 250)[:k + 11]
    labels = [f"{v:.4f}_Hz" for v in bins]
    nominal = f"{float(order * rate):.4f}_Hz"
    full_fft_provenance._grid_identity(["Electrode", *labels], oddball_frequency_hz=float(rate))
    spectrum = np.random.default_rng(48).uniform(0.1, 0.3, len(labels))
    spectrum[k] = 10.0
    path = tmp_path / "midpoint.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        pd.DataFrame([spectrum], columns=labels, index=["Oz"]).to_excel(
            writer, sheet_name="FullFFT Amplitude (uV)", index_label="Electrode",
        )
        pd.DataFrame({"Electrode": ["Oz"], nominal: [9.8]}).to_excel(writer, sheet_name="BCA (uV)", index=False)
    selection = build_group_significant_harmonic_selection(
        subjects=["S"], conditions=["Faces"], subject_data={"S": {"Faces": str(path)}},
        base_frequency_hz=base, oddball_frequency_hz=float(rate), eligible_harmonic_orders=[order],
        rois={"Posterior": ["Oz"]}, log_func=lambda _: None,
        settings=normalize_dv_policy({"name": GROUP_SIGNIFICANT_POLICY_NAME}),
    )
    assert selection.selected_bin_indices == [k]
    assert selection.rows[0].matched_column == labels[k]
    assert selection.selected_columns == [nominal]
    assert group_policy._find_exact_frequency_column(
        group_policy._parse_frequency_columns(labels), float(order * rate), target_bin=k - 1,
    ) is None


@pytest.mark.parametrize("invalid", [True, np.bool_(True), 1.4, 0, np.inf])
def test_technical_orders_cannot_be_coerced_to_the_first_harmonic(invalid):
    fixed = dict(
        base_frequency_hz=6.0, oddball_frequency_hz=1.2, requested_values=None,
        bca_columns=["1.2000_Hz"], input_mode="upper_harmonic_index",
    )
    with pytest.raises(ValueError, match="positive upper"):
        build_fixed_harmonic_selection(**fixed, upper_harmonic_index=invalid)
    with pytest.raises(RuntimeError, match="positive integers"):
        build_fixed_harmonic_selection(**fixed, upper_harmonic_index=1, eligible_harmonic_orders=[invalid])
    with pytest.raises(RuntimeError, match="positive integers"):
        group_policy._normalize_eligible_harmonic_orders([invalid], allow_unspecified=True)
