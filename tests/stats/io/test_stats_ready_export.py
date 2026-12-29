from __future__ import annotations

import pandas as pd
import pytest
from openpyxl import load_workbook

from Tools.Stats.io import stats_ready_export as export_mod
from Tools.Stats.io.stats_ready_export import (
    HARMONIC_SELECTION_COLUMNS,
    HARMONIC_SELECTION_SHEET,
    LONG_FORMAT_SHEET,
    SELECTION_SUMMARY_SHEET,
    WIDE_FORMAT_SHEET,
    build_stats_ready_frames,
    prepare_stats_ready_export,
    write_stats_ready_workbook,
)
from Tools.LORETA_Visualizer.source_producers.project_inputs import (
    _read_selected_harmonics,
)
from Tools.Stats.analysis.dv_policy_settings import (
    FIXED_PREDEFINED_POLICY_ID,
    FIXED_PREDEFINED_POLICY_NAME,
    GROUP_SIGNIFICANT_POLICY_ID,
    GROUP_SIGNIFICANT_POLICY_NAME,
)


def _summary_map(summary_df: pd.DataFrame) -> dict[str, object]:
    return dict(zip(summary_df["Summary Item"], summary_df["Value"]))


def test_studio_labels_remain_literal_in_stats_headers_and_values(tmp_path):
    labels = ["=Contrast", "#NUM!", "01", "1e3"]
    path = write_stats_ready_workbook(tmp_path / "text.xlsx", {
        LONG_FORMAT_SHEET: pd.DataFrame({"Condition": labels, "Amplitude": [1.25] * len(labels)}),
        WIDE_FORMAT_SHEET: pd.DataFrame([[1.25] * len(labels)], columns=labels),
    })
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = list(book[LONG_FORMAT_SHEET].iter_rows(min_row=2))
        header = next(book[WIDE_FORMAT_SHEET].iter_rows())
        assert [cell.value for cell in header] == [row[0].value for row in rows] == labels
        assert all(cell.data_type == "s" for cell in header)
        assert all(row[0].data_type == "s" and row[1].data_type == "n" for row in rows)
    finally:
        book.close()


def test_selection_summary_keeps_semicolons_in_paths_and_identifies_missing_sources():
    first = {"subject": "S1", "condition": "Faces", "path": "a" * 32600}
    second = {"subject": "S2", "condition": "Faces", "path": "Study; " + "b" * 200}
    missing = {"subject": "S3", "condition": "Faces", "path": "", "size_bytes": None}
    rows = export_mod._canonical_method_provenance_rows({
        "source_workbook_fingerprints": [first, second, missing],
    })
    key = "Selection source workbook identities"
    chunks = [row["Value"] for row in rows if row["Summary Item"].startswith(key)]
    assert chunks == [
        export_mod._source_workbook_identities([first]),
        export_mod._source_workbook_identities([second]) + "; S3::Faces (no source workbook)",
    ]
    with pytest.raises(ValueError, match="Excel cell length"):
        export_mod._canonical_method_provenance_rows({
            "source_workbook_fingerprints": [{**first, "path": "a" * 32768}],
        })


def test_long_selection_summary_preserves_every_source_and_weight_in_excel(tmp_path):
    sources = [
        {"subject": f"studio_{i:020d}", "condition": "Émotions 🧠",
         "path": f"Visit 2/Results {i}.fpvs", "size_bytes": 123, "mtime_ns": 456}
        for i in range(700)
    ]
    cells = [{"group_id": "cohort", "session_id": f"visit{i}", "condition": "Émotions",
              "participant_count": 2, "effective_participant_weight": 0.5} for i in range(1500)]
    rows = export_mod._canonical_method_provenance_rows({
        "source_workbook_fingerprints": sources, "pooling_cells": cells,
    })
    path = write_stats_ready_workbook(
        tmp_path / "selection.xlsx", {SELECTION_SUMMARY_SHEET: pd.DataFrame(rows)},
    )
    summary = pd.read_excel(path, sheet_name=SELECTION_SUMMARY_SHEET, keep_default_na=False)
    assert summary["Summary Item"].is_unique
    for label, text in (
        ("Selection source workbook identities", export_mod._source_workbook_identities(sources)),
        ("Pooling cell participant counts", export_mod._pooling_cell_counts(cells)),
        ("Pooling cell weights", export_mod._pooling_cell_weights(cells)),
    ):
        chunks = summary.loc[summary["Summary Item"].str.startswith(label), "Value"]
        assert len(chunks) > 1
        assert all(len(chunk.encode("utf-16-le")) <= 2 * 32767 for chunk in chunks)
        assert "; ".join(chunks) == text


def _assert_slim_harmonic_selection_columns(selection_df: pd.DataFrame) -> None:
    assert list(selection_df.columns) == HARMONIC_SELECTION_COLUMNS
    assert "harmonic_policy" not in selection_df.columns
    assert "selection_scope" not in selection_df.columns
    assert "base_frequency_hz" not in selection_df.columns
    assert "oddball_frequency_hz" not in selection_df.columns
    assert "z_threshold" not in selection_df.columns
    assert "harmonic_hz" not in selection_df.columns
    assert "matched_column" not in selection_df.columns
    assert "matched_bin_index" not in selection_df.columns
    assert "noise_bin_indices" not in selection_df.columns
    assert "noise_frequencies_hz" not in selection_df.columns
    assert "noise_amplitudes_uv" not in selection_df.columns
    assert "noise_used_bin_indices" not in selection_df.columns
    assert "noise_used_frequencies_hz" not in selection_df.columns
    assert "noise_used_amplitudes_uv" not in selection_df.columns


def _fixture_inputs():
    subjects = ["S1", "S2"]
    conditions = ["Face", "Object"]
    rois = {"Occipital": ["Oz"], "Frontal": ["Fz"]}
    subject_data = {
        "S1": {"Face": "S1_Face.xlsx", "Object": "S1_Object.xlsx"},
        "S2": {"Face": "S2_Face.xlsx", "Object": "S2_Object.xlsx"},
    }
    summed_bca = {
        "S1": {
            "Face": {"Occipital": 1.0, "Frontal": 0.5},
            "Object": {"Occipital": 2.0, "Frontal": 1.5},
        },
        "S2": {
            "Face": {"Occipital": 3.0, "Frontal": 2.5},
            "Object": {"Occipital": 4.0, "Frontal": 3.5},
        },
    }
    provenance = {
        (subject, condition, roi): {
            "source_file": subject_data[subject][condition],
            "col_label": ["6_Hz", "12_Hz"],
        }
        for subject in subjects
        for condition in conditions
        for roi in rois
    }
    dv_metadata = {
        "policy_name": FIXED_PREDEFINED_POLICY_NAME,
        "fixed_predefined_harmonics": {
            "harmonic_policy": FIXED_PREDEFINED_POLICY_ID,
            "harmonic_policy_label": (
                "Fixed predefined harmonic list applied uniformly across participants, "
                "conditions, and ROIs"
            ),
            "fixed_harmonic_included_frequencies_hz": [6.0, 12.0],
            "excluded_base_overlap_frequencies_hz": [],
            "selection_rows": [],
            "snr_used_for_statistics": False,
            "applied_uniformly_across_participants": True,
            "applied_uniformly_across_conditions": True,
            "applied_uniformly_across_rois": True,
        },
    }
    return subjects, conditions, rois, subject_data, summed_bca, provenance, dv_metadata


def test_build_stats_ready_frames_preserves_canonical_long_and_group_data():
    subjects, conditions, rois, subject_data, summed_bca, provenance, dv_metadata = _fixture_inputs()

    frames = build_stats_ready_frames(
        subjects=subjects,
        conditions=conditions,
        subject_data=subject_data,
        rois=rois,
        summed_bca=summed_bca,
        provenance_map=provenance,
        dv_metadata=dv_metadata,
        dv_policy={"name": FIXED_PREDEFINED_POLICY_NAME},
        group_map={"S1": "Control", "S2": "Clinical"},
    )

    long_df = frames[LONG_FORMAT_SHEET]
    assert len(long_df) == 8
    row = long_df[
        (long_df["subject_id"] == "S2")
        & (long_df["condition"] == "Object")
        & (long_df["roi"] == "Frontal")
    ].iloc[0]
    assert row["group_id"] == "Clinical"
    assert row["summed_bca_uv"] == pytest.approx(3.5)
    assert list(long_df.columns) == [
        "subject_id",
        "group_id",
        "condition",
        "roi",
        "summed_bca_uv",
    ]

    wide_df = frames[WIDE_FORMAT_SHEET]
    assert list(wide_df.columns) == [
        "subject_id",
        "group_id",
        "Face__Occipital",
        "Face__Frontal",
        "Object__Occipital",
        "Object__Frontal",
    ]
    s1_wide = wide_df[wide_df["subject_id"] == "S1"].iloc[0]
    assert s1_wide["Object__Occipital"] == pytest.approx(2.0)
    assert set(frames) == {
        LONG_FORMAT_SHEET,
        WIDE_FORMAT_SHEET,
        SELECTION_SUMMARY_SHEET,
        HARMONIC_SELECTION_SHEET,
    }
    summary_df = frames[SELECTION_SUMMARY_SHEET]
    summary = _summary_map(summary_df)
    assert summary["Selected harmonics (Hz)"] == "6; 12"
    assert summary["Highest selected harmonic (Hz)"] == pytest.approx(12.0)


def test_stats_ready_keeps_canonical_group_ids_when_display_labels_duplicate():
    subjects, conditions, rois, subject_data, summed_bca, provenance, dv_metadata = (
        _fixture_inputs()
    )
    frames = build_stats_ready_frames(
        subjects=subjects,
        conditions=conditions,
        subject_data=subject_data,
        rois=rois,
        summed_bca=summed_bca,
        provenance_map=provenance,
        dv_metadata=dv_metadata,
        dv_policy={"name": FIXED_PREDEFINED_POLICY_NAME},
        group_map={"S1": "group_a", "S2": "group_b"},
        group_label_map={"S1": "Shared label", "S2": "Shared label"},
    )

    long_df = frames[LONG_FORMAT_SHEET]
    assert set(long_df["group_id"]) == {"group_a", "group_b"}
    assert set(long_df["group_label"]) == {"Shared label"}
    wide_df = frames[WIDE_FORMAT_SHEET]
    assert set(wide_df["group_id"]) == {"group_a", "group_b"}
    assert set(wide_df["group_label"]) == {"Shared label"}


def test_build_stats_ready_frames_requires_complete_group_labels_when_groups_exist():
    subjects, conditions, rois, subject_data, summed_bca, provenance, dv_metadata = _fixture_inputs()

    with pytest.raises(RuntimeError, match="Group labels are missing"):
        build_stats_ready_frames(
            subjects=subjects,
            conditions=conditions,
            subject_data=subject_data,
            rois=rois,
            summed_bca=summed_bca,
            provenance_map=provenance,
            dv_metadata=dv_metadata,
            dv_policy={"name": FIXED_PREDEFINED_POLICY_NAME},
            group_map={"S1": "Control"},
        )


def test_build_stats_ready_frames_exports_fixed_predefined_metadata(tmp_path):
    subjects, conditions, rois, subject_data, summed_bca, provenance, _dv_metadata = _fixture_inputs()
    fixed_meta = {
        "harmonic_policy": FIXED_PREDEFINED_POLICY_ID,
        "harmonic_policy_label": "Fixed predefined harmonic list applied uniformly across participants, conditions, and ROIs",
        "harmonic_selection_profile": "fixed_preregistered_domain",
        "harmonic_selection_profile_version": "1.0",
        "selection_fingerprint": "a" * 64,
        "fixed_harmonic_included_frequencies_hz": [1.2, 2.4, 3.6, 4.8, 7.2],
        "excluded_base_overlap_frequencies_hz": [6.0],
        "base_frequency_hz": 6.0,
        "oddball_frequency_hz": 1.2,
        "base_overlap_exclusion_enabled": True,
        "base_overlap_tolerance_hz": 0.01,
        "matching_tolerance_hz": 0.01,
        "frequency_resolution_hz": 1.2,
        "applied_uniformly_across_participants": True,
        "applied_uniformly_across_conditions": True,
        "applied_uniformly_across_rois": True,
        "snr_used_for_statistics": False,
        "bca_negative_values_retained": True,
        "bca_near_zero_values_retained": True,
        "detected_significant_harmonics_hz": [],
        "included_harmonics_hz": [1.2, 2.4, 3.6, 4.8, 7.2],
        "source_workbook_fingerprints": [
            {
                "subject": "S1",
                "condition": "Face",
                "path": "1 - Excel Data Files/Face/S1_Face.xlsx",
                "size_bytes": 123,
                "mtime_ns": 456,
            }
        ],
        "selection_rows": [
            *[
                {
                    "requested_frequency_hz": frequency,
                    "matched_frequency_hz": frequency,
                    "matched_column": f"{frequency:.4f}_Hz",
                    "matched_bin_index": index,
                    "included": True,
                    "exclusion_reason": "",
                    "warning": "",
                }
                for index, frequency in enumerate(
                    [1.2, 2.4, 3.6, 4.8, 7.2],
                    start=1,
                )
            ],
            {
                "requested_frequency_hz": 6.0,
                "matched_frequency_hz": None,
                "matched_column": None,
                "matched_bin_index": None,
                "included": False,
                "exclusion_reason": "base_rate_overlap",
                "warning": "Base-rate overlap excluded.",
            },
        ],
    }
    frames = build_stats_ready_frames(
        subjects=subjects,
        conditions=conditions,
        subject_data=subject_data,
        rois=rois,
        summed_bca=summed_bca,
        provenance_map=provenance,
        dv_metadata={
            "policy_name": FIXED_PREDEFINED_POLICY_NAME,
            # Regression: even a stale/wrong wrapper cannot make canonical fixed
            # metadata use the group-significant row converter.
            "group_significant_harmonics": fixed_meta,
        },
        dv_policy={"name": FIXED_PREDEFINED_POLICY_NAME},
        group_map={},
    )

    long_df = frames[LONG_FORMAT_SHEET]
    assert "selected_harmonics_hz" not in long_df.columns
    assert "selection_scope" not in long_df.columns
    assert "selection_z_scores" not in long_df.columns
    assert "source_workbook" not in long_df.columns

    selection_df = frames[HARMONIC_SELECTION_SHEET]
    _assert_slim_harmonic_selection_columns(selection_df)
    selected_row = selection_df[selection_df["requested_harmonic_hz"] == 1.2].iloc[0]
    excluded_row = selection_df[selection_df["requested_harmonic_hz"] == 6.0].iloc[0]
    assert bool(selected_row["selected"]) is True
    assert bool(selected_row["included_in_summation"]) is True
    assert bool(excluded_row["excluded_base_rate"]) is True
    assert excluded_row["exclusion_reason"] == "base_rate_overlap"
    assert selection_df.loc[
        selection_df["included_in_summation"],
        "requested_harmonic_hz",
    ].tolist() == pytest.approx([1.2, 2.4, 3.6, 4.8, 7.2])

    summary = _summary_map(frames[SELECTION_SUMMARY_SHEET])
    assert summary["Harmonic selection profile ID"] == "fixed_preregistered_domain"
    assert summary["Harmonic selection profile version"] == "1.0"
    assert summary["Selection fingerprint"] == "a" * 64
    assert summary["Canonical detected harmonic frequencies (Hz)"] == ""
    assert summary["Canonical included harmonic frequencies (Hz)"] == (
        "1.2; 2.4; 3.6; 4.8; 7.2"
    )
    assert "S1::Face" in summary["Selection source workbook identities"]

    target = tmp_path / "Stats_Ready_Summed_BCA.xlsx"
    write_stats_ready_workbook(target, frames)
    assert _read_selected_harmonics(target) == (1.2, 2.4, 3.6, 4.8, 7.2)


def test_build_stats_ready_frames_exports_group_significant_metadata():
    subjects, conditions, rois, subject_data, summed_bca, provenance, _dv_metadata = _fixture_inputs()
    group_meta = {
        "harmonic_policy": GROUP_SIGNIFICANT_POLICY_ID,
        "harmonic_policy_label": "Group-level significant oddball harmonics from a grand-averaged amplitude spectrum",
        "harmonic_selection_profile": "significant_only_exploratory",
        "harmonic_selection_profile_version": "1.0",
        "selection_fingerprint": "b" * 64,
        "selection_electrode_mask": ["O1", "O2"],
        "pooling_method": "balanced_group_condition_then_equal_condition_z",
        "pooling_cells": [
            {
                "group_id": "all_participants",
                "condition": "Face",
                "participant_count": 2,
                "participant_weight_within_cell": 0.5,
                "group_weight_within_condition": 1.0,
                "condition_weight": 0.5,
                "effective_participant_weight": 0.25,
            }
        ],
        "source_workbook_fingerprints": [
            {
                "subject": "S1",
                "condition": "Face",
                "path": "1 - Excel Data Files/Face/S1_Face.xlsx",
                "size_bytes": 123,
                "mtime_ns": 456,
            }
        ],
        "selected_harmonics_hz": [1.2, 3.6, 7.2],
        "highest_significant_harmonic_hz": 7.2,
        "highest_significant_harmonic_index": 6,
        "highest_included_harmonic_hz": 7.2,
        "summation_gap_guard_enabled": True,
        "summation_gap_guard_max_intervening_nonbase_harmonics": 10,
        "summation_gap_guard_intervening_nonbase_harmonic_count": 1,
        "summation_gap_guard_applied": False,
        "summation_gap_guard_dropped_highest_significant_harmonic_hz": None,
        "selection_z_by_harmonic": {1.2: 5.1, 2.4: 0.4, 3.6: 4.2, 6.0: 9.0, 7.2: 3.1},
        "excluded_base_harmonics_hz": [6.0],
        "selection_scope": "group_level_all_scalp_electrodes_all_selected_conditions",
        "selection_source_sheet": "FullFFT Amplitude (uV)",
        "selection_amplitude_summary": "grand_average_raw_amplitude_spectrum",
        "z_threshold": 1.64,
        "z_score_source": "computed_from_grand_averaged_amplitude_spectrum",
        "noise_window_bins": 10,
        "base_frequency_hz": 6.0,
        "oddball_frequency_hz": 1.2,
        "base_overlap_exclusion_enabled": True,
        "base_overlap_tolerance_hz": 0.01,
        "matching_tolerance_hz": 0.01,
        "frequency_resolution_hz": 0.6,
        "selection_conditions": ["Face", "Object"],
        "selection_spectra_count": 4,
        "selection_electrode_count": 3,
        "applied_uniformly_across_participants": True,
        "applied_uniformly_across_conditions": True,
        "applied_uniformly_across_rois": True,
        "snr_used_for_statistics": False,
        "bca_negative_values_retained": True,
        "bca_near_zero_values_retained": True,
        "selection_rows": [
            {
                "harmonic_index": 1,
                "target_frequency_hz": 1.2,
                "matched_frequency_hz": 1.2,
                "matched_column": "1.2000_Hz",
                "matched_bin_index": 2,
                "z_score": 5.1,
                "target_amplitude_uv": 4.2,
                "noise_mean_uv": 1.0,
                "noise_std_uv": 0.627451,
                "noise_bin_indices": [0, 4],
                "noise_frequencies_hz": [0.0, 2.4],
                "noise_amplitudes_uv": [0.8, 1.2],
                "noise_used_bin_indices": [0, 4],
                "noise_used_frequencies_hz": [0.0, 2.4],
                "noise_used_amplitudes_uv": [0.8, 1.2],
                "selected": True,
                "excluded_base_rate": False,
                "exclusion_reason": "",
                "warning": "",
            },
            {
                "harmonic_index": 5,
                "target_frequency_hz": 6.0,
                "matched_frequency_hz": 6.0,
                "matched_column": "6.0000_Hz",
                "matched_bin_index": 10,
                "z_score": None,
                "selected": False,
                "excluded_base_rate": True,
                "exclusion_reason": "base_rate_overlap",
                "warning": "Base-rate overlap excluded from oddball summation.",
            },
        ],
    }
    frames = build_stats_ready_frames(
        subjects=subjects,
        conditions=conditions,
        subject_data=subject_data,
        rois=rois,
        summed_bca=summed_bca,
        provenance_map=provenance,
        dv_metadata={
            "policy_name": GROUP_SIGNIFICANT_POLICY_NAME,
            "group_significant_harmonics": group_meta,
        },
        dv_policy={"name": GROUP_SIGNIFICANT_POLICY_NAME},
        group_map={},
    )

    long_df = frames[LONG_FORMAT_SHEET]
    assert list(long_df.columns) == [
        "subject_id",
        "group_id",
        "condition",
        "roi",
        "summed_bca_uv",
    ]
    assert "highest_significant_harmonic_hz" not in long_df.columns
    assert "highest_significant_harmonic_index" not in long_df.columns

    summary_df = frames[SELECTION_SUMMARY_SHEET]
    summary = _summary_map(summary_df)
    assert summary["Significant harmonic frequencies (Hz)"] == "1.2; 3.6; 7.2"
    assert summary["Highest significant harmonic (Hz)"] == pytest.approx(7.2)
    assert summary["Highest significant harmonic index"] == 6
    assert summary["Highest included harmonic (Hz)"] == pytest.approx(7.2)
    assert summary["Highest-harmonic gap guard enabled?"] == "Yes"
    assert summary["Maximum intervening eligible non-base harmonics"] == 10
    assert summary[
        "Intervening eligible non-base harmonics between top peaks"
    ] == 1
    assert summary["Highest-harmonic gap guard applied?"] == "No"
    assert summary["Harmonic 1 (1.2 Hz) significant?"] == "Yes"
    assert summary["All harmonics 1 through highest index significant?"] == "No"
    assert summary["Non-significant harmonic indices within 1..highest"] == "2"
    assert summary["Base-rate overlaps within 1..highest"] == "5"
    assert summary["Unavailable or unevaluated indices within 1..highest"] == "4"
    assert summary["Significant harmonic indices"] == "1; 3; 6"
    assert summary["Harmonic selection profile ID"] == (
        "significant_only_exploratory"
    )
    assert summary["Harmonic selection profile version"] == "1.0"
    assert summary["Selection fingerprint"] == "b" * 64
    assert summary["Frozen/effective selection electrode mask"] == "O1; O2"
    assert summary["Pooling cell participant counts"] == (
        "all_participants::Face=2"
    )
    assert "effective=0.25" in summary["Pooling cell weights"]
    assert "S1::Face" in summary["Selection source workbook identities"]

    selection_df = frames[HARMONIC_SELECTION_SHEET]
    _assert_slim_harmonic_selection_columns(selection_df)
    selected_row = selection_df[selection_df["requested_harmonic_hz"] == 1.2].iloc[0]
    excluded_row = selection_df[selection_df["requested_harmonic_hz"] == 6.0].iloc[0]
    assert bool(selected_row["selected"]) is True
    assert bool(selected_row["included_in_summation"]) is True
    assert selected_row["target_amplitude_uv"] == pytest.approx(4.2)
    assert selected_row["noise_mean_uv"] == pytest.approx(1.0)
    assert selected_row["noise_std_uv"] == pytest.approx(0.627451)
    assert bool(excluded_row["included_in_summation"]) is False
    assert bool(excluded_row["excluded_base_rate"]) is True
    assert excluded_row["exclusion_reason"] == "base_rate_overlap"


def test_group_significant_summary_reports_an_applied_highest_gap_guard() -> None:
    summary = _summary_map(
        pd.DataFrame(
            export_mod._group_significant_summary_rows(
                {
                    "selected_harmonics_hz": [1.2, 2.4, 3.6, 20.4],
                    "detected_significant_harmonics_hz": [1.2, 20.4, 46.8],
                    "oddball_frequency_hz": 1.2,
                    "highest_significant_harmonic_hz": 46.8,
                    "highest_significant_harmonic_index": 39,
                    "highest_included_harmonic_hz": 20.4,
                    "summation_gap_guard_enabled": True,
                    "summation_gap_guard_max_intervening_nonbase_harmonics": 10,
                    "summation_gap_guard_intervening_nonbase_harmonic_count": 17,
                    "summation_gap_guard_applied": True,
                    "summation_gap_guard_dropped_highest_significant_harmonic_hz": 46.8,
                }
            )
        )
    )

    assert summary["Highest significant harmonic (Hz)"] == pytest.approx(46.8)
    assert summary["Highest included harmonic (Hz)"] == pytest.approx(20.4)
    assert summary["Highest-harmonic gap guard applied?"] == "Yes"
    assert summary[
        "Intervening eligible non-base harmonics between top peaks"
    ] == 17
    assert summary["Gap-guard excluded highest harmonic (Hz)"] == pytest.approx(46.8)


def test_prepare_stats_ready_export_reuses_summed_bca_facade_and_writes_workbook(
    tmp_path,
    monkeypatch,
):
    subjects, conditions, rois, subject_data, summed_bca, provenance, dv_metadata = _fixture_inputs()
    captured: dict[str, object] = {}

    def fake_prepare_summed_bca_data(**kwargs):
        captured.update(kwargs)
        kwargs["provenance_map"].update(provenance)
        kwargs["dv_metadata"].update(dv_metadata)
        return summed_bca

    monkeypatch.setattr(
        export_mod,
        "prepare_summed_bca_data",
        fake_prepare_summed_bca_data,
    )

    target = tmp_path / "Stats_Ready_Summed_BCA.xlsx"
    result = prepare_stats_ready_export(
        subjects=subjects,
        conditions=conditions,
        subject_data=subject_data,
        base_freq=6.0,
        rois=rois,
        dv_policy={"name": FIXED_PREDEFINED_POLICY_NAME},
        group_map={},
        log_func=lambda _message: None,
        save_path=target,
        max_freq=16.8,
    )

    assert captured["base_freq"] == 6.0
    assert captured["max_freq"] == 16.8
    assert result.workbook_path == target
    assert result.row_count == 8

    with pd.ExcelFile(target, engine="openpyxl") as workbook:
        assert workbook.sheet_names == [
            LONG_FORMAT_SHEET,
            WIDE_FORMAT_SHEET,
            SELECTION_SUMMARY_SHEET,
            HARMONIC_SELECTION_SHEET,
        ]
        assert WIDE_FORMAT_SHEET in workbook.sheet_names
        roundtrip = pd.read_excel(workbook, sheet_name=LONG_FORMAT_SHEET)

    workbook = load_workbook(target)
    long_sheet = workbook[LONG_FORMAT_SHEET]
    wide_sheet = workbook[WIDE_FORMAT_SHEET]
    summary_sheet = workbook[SELECTION_SUMMARY_SHEET]
    selection_sheet = workbook[HARMONIC_SELECTION_SHEET]
    assert long_sheet.auto_filter.ref == long_sheet.dimensions
    assert wide_sheet.auto_filter.ref == wide_sheet.dimensions
    assert summary_sheet.auto_filter.ref == summary_sheet.dimensions
    assert selection_sheet.auto_filter.ref == selection_sheet.dimensions
    assert long_sheet.column_dimensions["A"].width >= 14
    assert summary_sheet["A1"].alignment.horizontal == "center"
    assert summary_sheet["B2"].alignment.horizontal == "center"
    assert summary_sheet["A1"].font.bold is True
    assert summary_sheet.freeze_panes == "A2"

    assert len(roundtrip) == 8
    assert set(roundtrip["group_id"]) == {"single_group"}


def test_stats_ready_reuses_initial_policy_and_rechecks_live_selection(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from zipfile import ZipFile

    from Main_App.processing import canonical_harmonics, frequency_domain_qc
    from Tools.Stats.analysis import dv_policies

    subjects, conditions, rois, subject_data, summed_bca, provenance, dv_metadata = _fixture_inputs()
    initial = {
        "base_frequency_hz": 6.0, "oddball_frequency_hz": 1.2,
        "harmonic_policy": GROUP_SIGNIFICANT_POLICY_ID,
        "included_harmonics_hz": [1.2, 2.4],
        "selection_fingerprint": "a" * 64,
    }
    observed = dict(initial)
    calls = []

    def load_live_selection(**_kwargs):
        calls.append("prepare")
        return SimpleNamespace(metadata=observed)

    def load_initial_policy(**_kwargs):
        calls.append("policy")
        return SimpleNamespace(metadata=observed)

    def sum_from_verified_selection(*, dv_metadata, provenance_map, **_kwargs):
        dv_metadata.update(
            policy_name=GROUP_SIGNIFICANT_POLICY_NAME,
            group_significant_harmonics=observed,
        )
        provenance_map.update(provenance)
        return summed_bca

    monkeypatch.setattr(canonical_harmonics, "load_project_processing_harmonics", load_initial_policy)
    monkeypatch.setattr(dv_policies, "load_project_processing_harmonics", load_live_selection)
    monkeypatch.setattr(dv_policies, "_prepare_group_significant_bca_data", sum_from_verified_selection)
    monkeypatch.setattr(
        frequency_domain_qc, "filter_frequency_domain_subjects",
        lambda _root, subjects, data: (subjects, data, []),
    )

    arguments = dict(
        subjects=subjects, conditions=conditions, rois=rois, subject_data=subject_data,
        base_freq=6.0, dv_policy=None, group_map=None, log_func=lambda _message: None,
        project_root=str(tmp_path),
    )
    independent = prepare_stats_ready_export(**arguments, save_path=tmp_path / "independent.xlsx")
    assert calls == ["policy", "prepare"]
    calls.clear()
    target = tmp_path / "shared-step.xlsx"
    shared = prepare_stats_ready_export(**arguments, save_path=target, initial_selection_metadata=initial)
    assert calls == ["prepare"]
    assert list(shared.frames) == list(independent.frames)
    for sheet_name in shared.frames:
        pd.testing.assert_frame_equal(shared.frames[sheet_name], independent.frames[sheet_name], check_exact=True)
    with ZipFile(independent.workbook_path) as before, ZipFile(target) as after:
        assert before.namelist() == after.namelist()
        for name in before.namelist():
            if name != "docProps/core.xml":
                assert before.read(name) == after.read(name)

    published = target.read_bytes()
    omitted_cell = dict(initial, spectral_eligibility_workbooks=[{"subject": "S1", "condition": "01"}])
    with pytest.raises(RuntimeError, match="S1/01"):
        prepare_stats_ready_export(**arguments, save_path=target, initial_selection_metadata=omitted_cell)
    assert target.read_bytes() == published

    observed["selection_fingerprint"] = "b" * 64
    with pytest.raises(RuntimeError, match="harmonic selection changed"):
        prepare_stats_ready_export(**arguments, save_path=target, initial_selection_metadata=initial)
    assert target.read_bytes() == published

    def reject_stale_sources(**_kwargs):
        raise canonical_harmonics.CanonicalHarmonicSelectionError(
            "Current FullFFT source bytes changed.", reason="stale_full_fft_provenance",
        )

    monkeypatch.setattr(dv_policies, "load_project_processing_harmonics", reject_stale_sources)
    with pytest.raises(canonical_harmonics.CanonicalHarmonicSelectionError, match="source bytes changed"):
        prepare_stats_ready_export(**arguments, save_path=target, initial_selection_metadata=initial)
    assert target.read_bytes() == published


def test_harmonic_summary_distinguishes_shared_and_unavailable_bins() -> None:
    from Tools.Stats.io import stats_ready_export as report

    def summary(included, **extra):
        metadata = dict(
            oddball_frequency_hz=1.2,
            base_frequency_hz=6.0,
            detected_significant_harmonics_hz=[1.2, 3.6, 7.2],
            selected_harmonics_hz=included,
            excluded_base_harmonics_hz=[6.0],
            selection_z_by_harmonic={1.2: 1.7, 2.4: 1.64, 3.6: 2.0, 7.2: 2.6},
        )
        metadata.update(extra)
        return {r["Summary Item"]: r["Value"] for r in report._group_significant_summary_rows(metadata)}

    full = summary([1.2, 2.4, 3.6, 4.8, 7.2])
    assert full["All non-base harmonics 1 through highest included?"] == "Yes"
    assert full["Non-significant harmonic indices included in summation"] == "2"
    assert full["Unavailable or unevaluated indices within 1..highest"] == "4"
    gap = summary([1.2, 2.4, 3.6, 7.2], eligible_harmonic_orders=[1, 2, 3, 5, 6])
    assert gap["All non-base harmonics 1 through highest included?"] == "No"
    assert gap["All eligible non-base harmonics through highest included?"] == "Yes"
    assert gap["Non-significant harmonic indices within 1..highest"] == "2"
    assert gap["Base-rate overlaps within 1..highest"] == "5"
