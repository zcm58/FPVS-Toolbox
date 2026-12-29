from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from Tools.Stats.analysis import dv_policy_group_significant as group_policy
from Tools.Stats.analysis.dv_policy_fixed_predefined import (
    build_fixed_harmonic_selection,
)
from Tools.Stats.analysis.dv_policy_group_significant import (
    build_group_significant_harmonic_selection,
)
from Tools.Stats.analysis.dv_policy_settings import (
    GROUP_SIGNIFICANT_ELECTRODE_SCOPE_ALL,
    FIXED_HARMONIC_INPUT_UPPER_FREQUENCY,
    FIXED_HARMONIC_INPUT_UPPER_HARMONIC,
    GROUP_SIGNIFICANT_ELECTRODE_SCOPE_FROZEN,
    GROUP_SIGNIFICANT_ELECTRODE_SCOPE_ROI_UNION,
    HARMONIC_PROFILE_FIXED_ID,
    HARMONIC_PROFILE_LEGACY_ID,
    HARMONIC_PROFILE_SIGNIFICANT_ONLY_ID,
    HARMONIC_PROFILE_TWO_CONSECUTIVE_FAILURES_ID,
    NEW_PROJECT_HARMONIC_PROFILE_ID,
    new_project_dv_policy_settings,
    normalize_dv_policy,
)
from Tools.Stats.analysis.harmonic_pooling import pool_group_condition_spectra
from Tools.Stats.data.group_harmonic_cache import build_group_harmonic_cache_request


def test_absent_settings_remain_legacy_but_new_project_default_is_explicit() -> None:
    assert normalize_dv_policy(None).harmonic_selection_profile == (
        HARMONIC_PROFILE_LEGACY_ID
    )
    new_settings = new_project_dv_policy_settings()
    assert NEW_PROJECT_HARMONIC_PROFILE_ID == (
        HARMONIC_PROFILE_TWO_CONSECUTIVE_FAILURES_ID
    )
    assert new_settings.harmonic_selection_profile == NEW_PROJECT_HARMONIC_PROFILE_ID
    assert new_settings.group_significant_electrode_scope == "all_scalp_electrodes"
    assert new_settings.group_significant_summation_method == "two_consecutive_failures"


def test_profile_version_and_frozen_mask_are_validated() -> None:
    with pytest.raises(ValueError, match="Unsupported harmonic-selection profile version"):
        normalize_dv_policy(
            {
                "harmonic_selection_profile": HARMONIC_PROFILE_SIGNIFICANT_ONLY_ID,
                "harmonic_selection_profile_version": "99",
            }
        )
    with pytest.raises(ValueError, match="cannot be empty"):
        normalize_dv_policy(
            {
                "harmonic_selection_profile": HARMONIC_PROFILE_SIGNIFICANT_ONLY_ID,
                "group_significant_electrode_scope": (
                    GROUP_SIGNIFICANT_ELECTRODE_SCOPE_FROZEN
                ),
            }
        )
    settings = normalize_dv_policy(
        {
            "harmonic_selection_profile": HARMONIC_PROFILE_SIGNIFICANT_ONLY_ID,
            "group_significant_electrode_scope": GROUP_SIGNIFICANT_ELECTRODE_SCOPE_FROZEN,
            "group_significant_selection_electrodes": "oz, O1;OZ, o2",
        }
    )
    assert settings.group_significant_selection_electrodes == ("O1", "O2", "OZ")


def test_fixed_profile_rejects_unknown_input_mode_and_mandates_base_exclusion() -> None:
    with pytest.raises(ValueError, match="Unsupported fixed harmonic input mode"):
        normalize_dv_policy(
            {
                "harmonic_selection_profile": HARMONIC_PROFILE_FIXED_ID,
                "fixed_harmonic_input_mode": "guess_nearest_harmonics",
            }
        )

    selection = build_fixed_harmonic_selection(
        requested_values="1.2, 6.0, 7.2",
        bca_columns=["1.2000_Hz", "6.0000_Hz", "7.2000_Hz"],
        base_frequency_hz=6.0,
        auto_exclude_base_overlaps=False,
    )
    metadata = selection.to_metadata()
    assert selection.included_frequencies_hz == pytest.approx([1.2, 7.2])
    assert selection.excluded_base_overlap_frequencies_hz == pytest.approx([6.0])
    assert metadata["base_overlap_exclusion_requested"] is False
    assert metadata["base_overlap_exclusion_enabled"] is True
    assert metadata["base_overlap_exclusion_rule"] == (
        "mandatory_dynamic_base_frequency_multiples_v1"
    )


def test_balanced_pooling_uses_equal_groups_and_exports_effective_weights() -> None:
    spectra = {
        ("A1", "C1"): pd.Series([2.0, 4.0], index=[1.2, 2.4]),
        ("A2", "C1"): pd.Series([4.0, 6.0], index=[1.2, 2.4]),
        ("B1", "C1"): pd.Series([9.0, 11.0], index=[1.2, 2.4]),
    }
    pool = pool_group_condition_spectra(
        spectra=spectra,
        subjects=["A1", "A2", "B1"],
        conditions=["C1"],
        participant_group_ids={"A1": "A", "A2": "A", "B1": "B"},
        declared_group_ids=["A", "B"],
    )

    # Group A mean is [3, 5], Group B mean is [9, 11], then groups are 50/50.
    assert pool.condition_spectra["C1"].tolist() == pytest.approx([6.0, 8.0])
    cells = {(cell.group_id, cell.condition): cell for cell in pool.cells}
    assert cells[("A", "C1")].participant_count == 2
    assert cells[("A", "C1")].effective_participant_weight == pytest.approx(0.25)
    assert cells[("B", "C1")].participant_count == 1
    assert cells[("B", "C1")].effective_participant_weight == pytest.approx(0.5)


def test_balanced_pooling_blocks_an_entirely_missing_declared_cell() -> None:
    with pytest.raises(RuntimeError, match="B x C2"):
        pool_group_condition_spectra(
            spectra={
                ("A1", "C1"): pd.Series([1.0], index=[1.2]),
                ("A1", "C2"): pd.Series([1.0], index=[1.2]),
                ("B1", "C1"): pd.Series([1.0], index=[1.2]),
            },
            subjects=["A1", "B1"],
            conditions=["C1", "C2"],
            participant_group_ids={"A1": "A", "B1": "B"},
            declared_group_ids=["A", "B"],
        )


def test_two_failure_profile_stops_before_a_distant_detection_and_records_cells(
    tmp_path: Path,
) -> None:
    subjects = ["A1", "A2", "B1"]
    conditions = ["C1", "C2"]
    subject_data = _profile_workbooks(tmp_path, subjects, conditions)
    settings = normalize_dv_policy(
        {"harmonic_selection_profile": HARMONIC_PROFILE_TWO_CONSECUTIVE_FAILURES_ID}
    )

    selection = build_group_significant_harmonic_selection(
        subjects=subjects,
        conditions=conditions,
        subject_data=subject_data,
        base_frequency_hz=6.0,
        rois={"Posterior": ["O1"]},
        log_func=lambda _message: None,
        settings=settings,
        max_freq=4.8,
        participant_group_ids={"A1": "A", "A2": "A", "B1": "B"},
        declared_group_ids=["A", "B"],
    )

    assert selection.detected_significant_harmonics_hz == pytest.approx([1.2])
    assert selection.selected_harmonics_hz == pytest.approx([1.2])
    assert selection.harmonic_domain_hz == pytest.approx([1.2, 2.4, 3.6])
    assert selection.stopping_harmonics_hz == pytest.approx((2.4, 3.6))
    assert selection.stopping_reason == (
        "two_consecutive_eligible_harmonics_at_or_below_threshold"
    )
    assert selection.z_by_harmonic[1.2] == pytest.approx(
        np.mean(
            [
                selection.condition_z_by_harmonic[condition][1.2]
                for condition in conditions
            ]
        )
    )
    assert selection.selection_electrode_mask == ("O1",)
    distant = next(row for row in selection.rows if row.harmonic_index == 4)
    assert distant.evaluated is False
    assert distant.selected is False
    metadata = selection.to_metadata()
    assert metadata["evaluated_harmonics_hz"] == pytest.approx([1.2, 2.4, 3.6])
    assert metadata["detected_significant_harmonics_hz"] == pytest.approx([1.2])
    assert metadata["included_harmonics_hz"] == pytest.approx([1.2])
    assert metadata["pooling_cell_sample_sizes"] == {
        "A::C1": 2,
        "B::C1": 1,
        "A::C2": 2,
        "B::C2": 1,
    }
    assert len(metadata["selection_fingerprint"]) == 64


def test_significant_only_profile_keeps_distant_detection_without_fill(
    tmp_path: Path,
) -> None:
    subject_data = _profile_workbooks(tmp_path, ["S1"], ["C1", "C2"])
    selection = build_group_significant_harmonic_selection(
        subjects=["S1"],
        conditions=["C1", "C2"],
        subject_data=subject_data,
        base_frequency_hz=6.0,
        rois={"Posterior": ["O1"]},
        log_func=lambda _message: None,
        settings=normalize_dv_policy(
            {"harmonic_selection_profile": HARMONIC_PROFILE_SIGNIFICANT_ONLY_ID}
        ),
        max_freq=4.8,
    )

    assert selection.detected_significant_harmonics_hz == pytest.approx([1.2, 4.8])
    assert selection.selected_harmonics_hz == pytest.approx([1.2, 4.8])
    assert all(row.evaluated for row in selection.rows)
    assert selection.to_metadata()["same_sample_adaptive"] is True


def test_two_failure_profile_blocks_when_search_ceiling_precedes_stopping_rule(
    tmp_path: Path,
) -> None:
    path = tmp_path / "alternating_peaks.xlsx"
    _write_profile_workbook(path, peak_harmonics=(1, 3))
    messages: list[str] = []
    with pytest.raises(RuntimeError, match="filter/Nyquist/neighbor-bin"):
        build_group_significant_harmonic_selection(
            subjects=["S1"],
            conditions=["C1"],
            subject_data={"S1": {"C1": str(path)}},
            base_frequency_hz=6.0,
            rois={"Posterior": ["O1"]},
            log_func=messages.append,
            settings=normalize_dv_policy(
                {
                    "harmonic_selection_profile": (
                        HARMONIC_PROFILE_TWO_CONSECUTIVE_FAILURES_ID
                    )
                }
            ),
            max_freq=3.6,
        )
    assert any("technical spectral support ended" in message for message in messages)


def test_two_failure_profile_skips_canonical_eligibility_hole(
    tmp_path: Path,
) -> None:
    path = tmp_path / "eligibility_hole.xlsx"
    frequencies = np.arange(0.0, 10.5 + 1e-9, 0.1)
    amplitudes = 1.0 + 0.05 * np.sin(np.arange(len(frequencies), dtype=float))
    amplitudes[12] = 10.0
    frame = pd.DataFrame(
        [["O1", *amplitudes]],
        columns=["Electrode", *[f"{frequency:.4f}_Hz" for frequency in frequencies]],
    )
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        frame.to_excel(writer, sheet_name="FullFFT Amplitude (uV)", index=False)

    selection = build_group_significant_harmonic_selection(
        subjects=["S1"],
        conditions=["C1"],
        subject_data={"S1": {"C1": str(path)}},
        base_frequency_hz=6.0,
        oddball_frequency_hz=1.2,
        eligible_harmonic_orders=[1, 3, 4],
        spectral_eligibility_fingerprint="eligibility-fixture",
        rois={"Posterior": ["O1"]},
        log_func=lambda _message: None,
        settings=normalize_dv_policy(
            {
                "harmonic_selection_profile": (
                    HARMONIC_PROFILE_TWO_CONSECUTIVE_FAILURES_ID
                )
            }
        ),
    )

    assert [row.harmonic_index for row in selection.rows if row.evaluated] == [1, 3, 4]
    assert selection.stopping_harmonics_hz == pytest.approx((3.6, 4.8))
    assert selection.eligible_harmonic_orders == (1, 3, 4)
    assert selection.spectral_eligibility_fingerprint == "eligibility-fixture"


def test_equal_noise_removes_two_distinct_extrema() -> None:
    result = group_policy._compute_noise_stats_for_planned_bin(
        dict.fromkeys(range(21), 0.1), 10, window_size=10,
        min_bins=4, require_complete_window=True,
    )
    assert len(result.candidate_bin_indices) == 18
    assert len(set(result.used_bin_indices)) == 16
    assert result.mean_uv == 0.1 and result.std_uv == 0.


def test_two_failure_profile_rejects_undefined_z_instead_of_counting_failure(
    tmp_path: Path,
) -> None:
    path = tmp_path / "flat_noise.xlsx"
    frequencies = np.arange(0.0, 10.5 + 1e-9, 0.3)
    frame = pd.DataFrame(
        [["O1", *np.ones(len(frequencies), dtype=float)]],
        columns=["Electrode", *[f"{frequency:.4f}_Hz" for frequency in frequencies]],
    )
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        frame.to_excel(writer, sheet_name="FullFFT Amplitude (uV)", index=False)

    with pytest.raises(RuntimeError, match="undefined; an undefined value is not"):
        build_group_significant_harmonic_selection(
            subjects=["S1"],
            conditions=["C1"],
            subject_data={"S1": {"C1": str(path)}},
            base_frequency_hz=6.0,
            rois={"Posterior": ["O1"]},
            log_func=lambda _message: None,
            settings=normalize_dv_policy(
                {
                    "harmonic_selection_profile": (
                        HARMONIC_PROFILE_TWO_CONSECUTIVE_FAILURES_ID
                    )
                }
            ),
            max_freq=3.6,
        )


def test_frozen_mask_requires_every_non_qc_excluded_channel_per_workbook(
    tmp_path: Path,
) -> None:
    path = tmp_path / "missing_frozen_channel.xlsx"
    _write_profile_workbook(path)
    settings = normalize_dv_policy(
        {
            "harmonic_selection_profile": HARMONIC_PROFILE_SIGNIFICANT_ONLY_ID,
            "group_significant_electrode_scope": (
                GROUP_SIGNIFICANT_ELECTRODE_SCOPE_FROZEN
            ),
            "group_significant_selection_electrodes": ["O1", "O2"],
        }
    )

    with pytest.raises(
        RuntimeError,
        match=r"missing before QC exclusions: O2",
    ):
        build_group_significant_harmonic_selection(
            subjects=["S1"],
            conditions=["C1"],
            subject_data={"S1": {"C1": str(path)}},
            base_frequency_hz=6.0,
            rois={"Posterior": ["O1"]},
            log_func=lambda _message: None,
            settings=settings,
            max_freq=4.8,
        )


def test_fullfft_source_membership_is_validated_before_scoped_exclusions(
    tmp_path: Path,
) -> None:
    path = tmp_path / "exact_source_rows.xlsx"
    frame = pd.DataFrame(
        {
            "Electrode": ["O1", "O2"],
            "0.0000_Hz": [1.0, 9.0],
            "0.3000_Hz": [2.0, 10.0],
        }
    )
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        frame.to_excel(writer, sheet_name="FullFFT Amplitude (uV)", index=False)

    used_electrodes: set[str] = set()
    series, columns, electrode_count = group_policy._load_mean_amplitude_series(
        str(path),
        rois={"Posterior": ["O1", "O2"]},
        electrode_scope=GROUP_SIGNIFICANT_ELECTRODE_SCOPE_ALL,
        reference_frequency_columns=[
            (0.0, "0.0000_Hz", 0),
            (0.3, "0.3000_Hz", 1),
        ],
        required_indices=[0, 1],
        expected_scalp_channels=["O1", "O2"],
        excluded_electrodes_upper={"O2"},
        used_electrodes_out=used_electrodes,
    )

    assert columns == ["0.0000_Hz", "0.3000_Hz"]
    assert series.to_dict() == pytest.approx({0.0: 1.0, 0.3: 2.0})
    assert electrode_count == 1
    assert used_electrodes == {"O1"}


@pytest.mark.parametrize("scope", [
    GROUP_SIGNIFICANT_ELECTRODE_SCOPE_ALL,
    GROUP_SIGNIFICANT_ELECTRODE_SCOPE_FROZEN,
    GROUP_SIGNIFICANT_ELECTRODE_SCOPE_ROI_UNION,
])
def test_fullfft_calculation_avoids_metadata_copies_and_preserves_exact_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scope: str,
) -> None:
    from Main_App.io import (
        spectral_companion_identity,
        spectral_manifest_frame,
        write_spectral_companion,
        xlsx_read_cache_scope,
    )

    path = tmp_path / "metadata_spectrum.xlsx"
    frequencies = np.arange(32, dtype=float) / 120.0
    columns = [f"{frequency:.4f}_Hz" for frequency in frequencies]
    electrodes = [" o1 ", "O2", "Oz", "P1", "P2", "Pz", "Cz", "Fp1"]
    values = np.random.default_rng(414).normal(size=(len(electrodes), len(columns)))
    values *= np.logspace(-9, 9, len(columns))
    values[0, :3] = [np.nextafter(1.0, 2.0), -0.0, np.nextafter(0.0, 1.0)]
    frame = pd.DataFrame(values, columns=columns)
    frame.insert(0, "Electrode", electrodes)
    descriptor = write_spectral_companion(
        path, {"FullFFT Amplitude (uV)": frame},
        metadata={"frequencies_hz": frequencies, "source_fingerprint": "fixture"},
    )
    spectral_manifest_frame(descriptor).to_excel(
        path, sheet_name="Spectral Data", index=False,
    )
    reader = group_policy.read_xlsx_sheet_selected_columns
    requested = {"sheet_name": "FullFFT Amplitude (uV)",
                 "required_columns": ["Electrode", *columns]}

    class NoMetadataCopy:
        def __deepcopy__(self, memo):
            raise AssertionError("The calculation copied unused spectral metadata.")

    def guarded_reader(*args, **kwargs):
        owned = reader(*args, **kwargs)
        owned.attrs["spectral_metadata"]["copy_guard"] = NoMetadataCopy()
        return owned

    with xlsx_read_cache_scope():
        source = reader(path, **requested)
        source_attrs = deepcopy(source.attrs)
        labels = source["Electrode"].astype(str).str.upper().str.strip()
        wanted = {"O1", "O2", "OZ"}
        mask = labels.ne("O2")
        if scope != GROUP_SIGNIFICANT_ELECTRODE_SCOPE_ALL:
            mask &= labels.isin(wanted)
        # The pre-change numeric path retains attrs through these pandas steps.
        reference = source.loc[mask].copy()
        block = reference.loc[:, columns].apply(pd.to_numeric, errors="coerce")
        reference.loc[:, columns] = block
        expected_means = np.asarray([
            pd.to_numeric(reference[column], errors="coerce")
            .to_numpy(dtype=float).mean()
            for column in columns
        ])
        used: set[str] = set()
        monkeypatch.setattr(
            group_policy, "read_xlsx_sheet_selected_columns", guarded_reader,
        )
        actual, actual_columns, count = group_policy._load_mean_amplitude_series(
            str(path), rois={"Posterior": sorted(wanted)}, electrode_scope=scope,
            selection_electrodes=sorted(wanted),
            reference_frequency_columns=[
                (float(frequency), column, index)
                for index, (frequency, column) in enumerate(zip(frequencies, columns))
            ],
            required_indices=list(range(len(columns))),
            expected_scalp_channels=labels.tolist(), excluded_electrodes_upper={"O2"},
            used_electrodes_out=used,
        )
        after = reader(path, **requested)
        assert spectral_companion_identity(path) == descriptor

    assert actual_columns == columns
    assert count == int(mask.sum())
    assert used == set(labels.loc[mask])
    np.testing.assert_array_equal(actual.index.to_numpy(), frequencies)
    np.testing.assert_array_equal(
        actual.to_numpy().view(np.uint64), expected_means.view(np.uint64),
    )
    assert source.attrs == after.attrs == source_attrs
    pd.testing.assert_frame_equal(source, after, check_exact=True)


@pytest.mark.parametrize("bad_value", [np.nan, np.inf, -np.inf, "invalid"])
def test_fullfft_metadata_optimization_preserves_nonfinite_rejection(
    monkeypatch: pytest.MonkeyPatch, bad_value: object,
) -> None:
    frame = pd.DataFrame({"Electrode": ["O1"], "0.0000_Hz": [bad_value]})
    frame.attrs["spectral_metadata"] = {"frequencies_hz": [0.0]}
    monkeypatch.setattr(
        group_policy, "read_xlsx_sheet_header", lambda *args, **kwargs: list(frame),
    )
    monkeypatch.setattr(
        group_policy, "read_xlsx_sheet_selected_columns",
        lambda *args, **kwargs: frame.copy(),
    )
    with pytest.raises(RuntimeError, match="requires finite FullFFT values"):
        group_policy._load_mean_amplitude_series(
            "synthetic.xlsx", rois={},
            electrode_scope=GROUP_SIGNIFICANT_ELECTRODE_SCOPE_ALL,
            reference_frequency_columns=[(0.0, "0.0000_Hz", 0)],
            required_indices=[0], expected_scalp_channels=["O1"],
        )
    assert frame.attrs == {"spectral_metadata": {"frequencies_hz": [0.0]}}


@pytest.mark.parametrize(
    ("electrodes", "expected", "excluded", "message"),
    [
        (["O1"], ["O1", "O2"], {"O2"}, "missing retained row\\(s\\): O2"),
        (
            ["O1", "O2", "UNKNOWN"],
            ["O1", "O2"],
            set(),
            "extra or unknown row\\(s\\): UNKNOWN",
        ),
        (["O1", "O1"], ["O1"], set(), "duplicate electrode rows"),
        (["O1", ""], ["O1"], set(), "blank electrode row\\(s\\): 1"),
    ],
)
def test_fullfft_source_membership_rejects_missing_or_extra_rows_before_exclusions(
    tmp_path: Path,
    electrodes: list[str],
    expected: list[str],
    excluded: set[str],
    message: str,
) -> None:
    path = tmp_path / "invalid_source_rows.xlsx"
    frame = pd.DataFrame(
        {
            "Electrode": electrodes,
            "0.0000_Hz": np.arange(1, len(electrodes) + 1, dtype=float),
        }
    )
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        frame.to_excel(writer, sheet_name="FullFFT Amplitude (uV)", index=False)

    with pytest.raises(RuntimeError, match=message):
        group_policy._load_mean_amplitude_series(
            str(path),
            rois={"Posterior": ["O1", "O2"]},
            electrode_scope=GROUP_SIGNIFICANT_ELECTRODE_SCOPE_ALL,
            reference_frequency_columns=[(0.0, "0.0000_Hz", 0)],
            required_indices=[0],
            expected_scalp_channels=expected,
            excluded_electrodes_upper=excluded,
        )


def test_balanced_selection_and_fingerprint_ignore_discovery_order(tmp_path: Path) -> None:
    subjects = ["S1", "S2"]
    conditions = ["C1", "C2"]
    subject_data = _profile_workbooks(tmp_path, subjects, conditions)
    settings = normalize_dv_policy(
        {"harmonic_selection_profile": HARMONIC_PROFILE_SIGNIFICANT_ONLY_ID}
    )

    def _build(subject_order: list[str], condition_order: list[str]):
        return build_group_significant_harmonic_selection(
            subjects=subject_order,
            conditions=condition_order,
            subject_data=subject_data,
            base_frequency_hz=6.0,
            rois={"Posterior": ["O1"]},
            log_func=lambda _message: None,
            settings=settings,
            max_freq=4.8,
        )

    forward = _build(subjects, conditions)
    reversed_order = _build(list(reversed(subjects)), list(reversed(conditions)))
    assert reversed_order.selected_harmonics_hz == pytest.approx(
        forward.selected_harmonics_hz
    )
    assert reversed_order.selection_fingerprint == forward.selection_fingerprint


def test_fixed_profile_supports_upper_harmonic_and_frequency_domains() -> None:
    columns = [f"{frequency:.4f}_Hz" for frequency in (1.2, 2.4, 3.6, 4.8, 6.0)]
    by_index = build_fixed_harmonic_selection(
        requested_values="",
        bca_columns=columns,
        base_frequency_hz=6.0,
        input_mode=FIXED_HARMONIC_INPUT_UPPER_HARMONIC,
        upper_harmonic_index=4,
    )
    by_frequency = build_fixed_harmonic_selection(
        requested_values="",
        bca_columns=columns,
        base_frequency_hz=6.0,
        input_mode=FIXED_HARMONIC_INPUT_UPPER_FREQUENCY,
        upper_frequency_hz=4.9,
    )
    assert by_index.included_frequencies_hz == pytest.approx([1.2, 2.4, 3.6, 4.8])
    assert by_frequency.included_frequencies_hz == pytest.approx([1.2, 2.4, 3.6, 4.8])
    assert by_index.to_metadata()["detected_significant_harmonics_hz"] == []
    assert by_index.to_metadata()["included_harmonics_hz"] == pytest.approx(
        [1.2, 2.4, 3.6, 4.8]
    )


def test_fixed_profile_preserves_declared_unavailable_harmonic_as_error() -> None:
    with pytest.raises(RuntimeError, match=r"4 Hz is unavailable.*was not reduced"):
        build_fixed_harmonic_selection(
            requested_values="2, 4, 6",
            bca_columns=["2_Hz", "4_Hz", "6_Hz"],
            base_frequency_hz=10.0,
            oddball_frequency_hz=2.0,
            eligible_harmonic_orders=[1, 3],
        )


def test_nonlegacy_cache_identity_records_profile_mask_and_canonical_groups(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "project"
    project_root.mkdir()
    (project_root / "project.json").write_text(
        json.dumps(
            {
                "schema_version": "2.1.0",
                "preprocessing": {},
                "groups": {"A": {"label": "A"}, "B": {"label": "B"}},
                "participants": {
                    "A1": {"group_id": "A"},
                    "B1": {"group_id": "B"},
                },
            }
        ),
        encoding="utf-8",
    )
    workbooks: dict[str, dict[str, str]] = {}
    for subject in ("A1", "B1"):
        path = project_root / f"{subject}_C1.xlsx"
        pd.DataFrame({"Electrode": ["Oz"]}).to_excel(path, index=False)
        workbooks[subject] = {"C1": str(path)}
    settings = normalize_dv_policy(
        {
            "harmonic_selection_profile": HARMONIC_PROFILE_SIGNIFICANT_ONLY_ID,
            "group_significant_electrode_scope": GROUP_SIGNIFICANT_ELECTRODE_SCOPE_FROZEN,
            "group_significant_selection_electrodes": ["O1", "O2"],
        }
    )
    request = build_group_harmonic_cache_request(
        project_root=project_root,
        subjects=["A1", "B1"],
        conditions=["C1"],
        subject_data=workbooks,
        base_frequency_hz=6.0,
        max_freq_hz=16.8,
        settings=settings,
        rois={"Posterior": ["O1"]},
    )
    changed_downstream_rois = build_group_harmonic_cache_request(
        project_root=project_root,
        subjects=["A1", "B1"],
        conditions=["C1"],
        subject_data=workbooks,
        base_frequency_hz=6.0,
        max_freq_hz=16.8,
        settings=settings,
        rois={"Different downstream ROI": ["FZ", "CZ"]},
    )

    assert request is not None
    assert changed_downstream_rois is not None
    assert changed_downstream_rois.cache_key == request.cache_key
    assert request.fingerprint["stats_settings"]["harmonic_selection_profile"] == (
        HARMONIC_PROFILE_SIGNIFICANT_ONLY_ID
    )
    assert request.fingerprint["stats_settings"]["selection_electrodes"] == [
        "O1",
        "O2",
    ]
    assert request.fingerprint["selection_inputs"]["declared_group_ids"] == ["A", "B"]


def test_explicit_legacy_profile_keeps_unversioned_legacy_cache_identity(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "project"
    project_root.mkdir()
    workbook = project_root / "S1_C1.xlsx"
    pd.DataFrame({"Electrode": ["Oz"]}).to_excel(workbook, index=False)
    manifest_path = project_root / "project.json"
    manifest = {
        "schema_version": "2.1.0",
        "preprocessing": {},
        "event_map": {"C1": 1},
    }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    request_kwargs = {
        "project_root": project_root,
        "subjects": ["S1"],
        "conditions": ["C1"],
        "subject_data": {"S1": {"C1": str(workbook)}},
        "base_frequency_hz": 6.0,
        "max_freq_hz": 16.8,
        "settings": normalize_dv_policy(None),
        "rois": {"Posterior": ["O1"]},
    }
    unversioned = build_group_harmonic_cache_request(**request_kwargs)
    manifest["preprocessing"] = {
        "harmonic_selection_profile": HARMONIC_PROFILE_LEGACY_ID,
        "harmonic_selection_profile_version": "1.0",
        "fixed_harmonic_input_mode": "frequency_list",
        "fixed_harmonic_upper_harmonic_index": 0,
        "fixed_harmonic_upper_frequency_hz": 0.0,
        "group_significant_selection_electrodes": "",
    }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    explicit = build_group_harmonic_cache_request(**request_kwargs)

    assert unversioned is not None
    assert explicit is not None
    assert explicit.cache_key == unversioned.cache_key


def _profile_workbooks(
    root: Path,
    subjects: list[str],
    conditions: list[str],
) -> dict[str, dict[str, str]]:
    subject_data: dict[str, dict[str, str]] = {}
    for subject in subjects:
        subject_data[subject] = {}
        for condition in conditions:
            path = root / f"{subject}_{condition}.xlsx"
            _write_profile_workbook(path)
            subject_data[subject][condition] = str(path)
    return subject_data


def _write_profile_workbook(
    path: Path,
    *,
    peak_harmonics: tuple[int, ...] = (1, 4),
) -> None:
    frequencies = np.arange(0.0, 10.5 + 1e-9, 0.3)
    amplitudes = 1.0 + 0.05 * np.sin(np.arange(len(frequencies), dtype=float))
    for peak_index, harmonic_index in enumerate(peak_harmonics):
        amplitudes[int(round((1.2 * harmonic_index) / 0.3))] = 10.0 - peak_index * 2.0
    frame = pd.DataFrame(
        [["O1", *amplitudes]],
        columns=["Electrode", *[f"{frequency:.4f}_Hz" for frequency in frequencies]],
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        frame.to_excel(writer, sheet_name="FullFFT Amplitude (uV)", index=False)


@pytest.mark.parametrize("profile", [
    HARMONIC_PROFILE_LEGACY_ID,
    HARMONIC_PROFILE_SIGNIFICANT_ONLY_ID,
    HARMONIC_PROFILE_TWO_CONSECUTIVE_FAILURES_ID,
])
def test_harmonic_math_is_identical_for_companion_and_legacy_spectrum(
    tmp_path: Path, profile: str,
) -> None:
    from Main_App.io.spectral_data import (
        read_spectral_sheet,
        spectral_manifest_frame,
        write_spectral_companion,
    )

    path = tmp_path / "S1_Faces.xlsx"
    _write_profile_workbook(path)
    kwargs = dict(
        subjects=["S1"], conditions=["Faces"],
        subject_data={"S1": {"Faces": str(path)}},
        base_frequency_hz=6.0, rois={"Posterior": ["O1"]},
        log_func=lambda _: None,
        settings=normalize_dv_policy({"harmonic_selection_profile": profile}),
        max_freq=4.8,
    )
    legacy = build_group_significant_harmonic_selection(**kwargs)
    original = read_spectral_sheet(path, sheet_name="FullFFT Amplitude (uV)")
    descriptor = write_spectral_companion(
        path, {"FullFFT Amplitude (uV)": original},
    )
    with pd.ExcelWriter(path, engine="xlsxwriter") as writer:
        spectral_manifest_frame(descriptor).to_excel(
            writer, sheet_name="Spectral Data", index=False,
        )
    companion = build_group_significant_harmonic_selection(**kwargs)
    assert companion.selected_harmonics_hz == legacy.selected_harmonics_hz
    assert companion.selected_columns == legacy.selected_columns
    assert companion.z_by_harmonic == legacy.z_by_harmonic
    assert companion.condition_z_by_harmonic == legacy.condition_z_by_harmonic
    assert companion.stopping_harmonics_hz == legacy.stopping_harmonics_hz
    assert companion.rows == legacy.rows
    assert companion.source_workbook_fingerprints[0]["spectral_companion"] == descriptor


def _two_lead_project(root: Path) -> dict[str, object]:
    """H1 passes on both leads. H2 passes only on O2 and the two-lead mean."""
    from Main_App.projects.frequency_protocol import FrequencyProtocol

    protocol = FrequencyProtocol.from_recurrence(
        6, 5, expected_analyzed_oddball_cycles=24,
        expected_analyzed_oddball_cycles_source="manual",
    )
    manifest = {
        "schema_version": "2.1.0", "event_map": {"X": 1},
        "frequency_protocol": protocol.to_manifest(), "preprocessing": {},
    }
    (root / "project.json").write_text(json.dumps(manifest), encoding="utf8")
    path = root / "A_X_Results.xlsx"
    amplitudes = np.full((2, 203), 50.0)
    for target in range(24, 193, 24):
        amplitudes[:, target - 10:target - 1] = 25.0
        amplitudes[:, target + 2:target + 11] = 75.0
    amplitudes[:, 24] = 110.0
    amplitudes[1, 48] = 200.0
    frame = pd.DataFrame(amplitudes, columns=[f"{i / 20:.4f}_Hz" for i in range(203)])
    frame.insert(0, "Electrode", ["O1", "O2"])
    frame.to_excel(path, sheet_name="FullFFT Amplitude (uV)", index=False)
    return dict(
        subjects=["A"], conditions=["X"], subject_data={"A": {"X": str(path)}},
        base_frequency_hz=6.0, oddball_frequency_hz=1.2, rois={"R": ["O1", "O2"]},
        expected_scalp_channels_by_subject_condition={("A", "X"): ["O1", "O2"]},
        eligible_harmonic_orders=list(range(1, 9)), log_func=lambda _: None,
    )


@pytest.mark.parametrize("profile", [
    HARMONIC_PROFILE_LEGACY_ID,
    HARMONIC_PROFILE_SIGNIFICANT_ONLY_ID,
    HARMONIC_PROFILE_TWO_CONSECUTIVE_FAILURES_ID,
])
def test_saved_mask_changes_require_fresh_selection(tmp_path: Path, profile: str) -> None:
    kwargs = _two_lead_project(tmp_path)
    manifest = tmp_path / "project.json"

    def read(electrode: str):
        settings = normalize_dv_policy({
            "harmonic_selection_profile": profile,
            "group_significant_electrode_scope": GROUP_SIGNIFICANT_ELECTRODE_SCOPE_FROZEN,
            "group_significant_selection_electrodes": [electrode],
        })
        group_policy.clear_group_significant_selection_cache()
        return build_group_significant_harmonic_selection(
            **kwargs, project_root=tmp_path, settings=settings,
        )

    initial = read("O2")
    assert initial.selected_harmonics_hz == [1.2, 2.4]
    assert read("o2").selection_cache_source == "saved_project_metadata"
    current = read("O1")
    assert current.selected_harmonics_hz == [1.2]
    assert current.selection_electrode_mask == ("O1",)
    assert current.selection_cache_key != initial.selection_cache_key
    assert read("O1").selection_cache_source == "saved_project_metadata"

    # Even a matching key cannot authorize contradictory saved evidence.
    saved = json.loads(manifest.read_text(encoding="utf8"))
    entries = saved["tools"]["stats"]["group_significant_harmonics_cache"]["entries"]
    entries[current.selection_cache_key]["selection_metadata"]["selection_electrode_mask"] = ["O2"]
    manifest.write_text(json.dumps(saved), encoding="utf8")
    assert read("O1").selection_electrode_mask == ("O1",)


@pytest.mark.parametrize("persisted", [False, True])
@pytest.mark.parametrize("profile", [
    HARMONIC_PROFILE_LEGACY_ID,
    HARMONIC_PROFILE_SIGNIFICANT_ONLY_ID,
    HARMONIC_PROFILE_TWO_CONSECUTIVE_FAILURES_ID,
])
def test_subject_exclusion_changes_selection_identity(
    tmp_path: Path, persisted: bool, profile: str,
) -> None:
    kwargs = _two_lead_project(tmp_path)
    kwargs.update(
        project_root=tmp_path if persisted else None,
        settings=normalize_dv_policy({"harmonic_selection_profile": profile}),
    )
    assert build_group_significant_harmonic_selection(**kwargs).selected_harmonics_hz == [1.2, 2.4]
    kwargs["electrode_exclusions_by_subject"] = {"A": frozenset({"O2"})}
    if persisted:
        group_policy.clear_group_significant_selection_cache()
    assert build_group_significant_harmonic_selection(**kwargs).selected_harmonics_hz == [1.2]
    assert build_group_significant_harmonic_selection(
        **kwargs, force_recalculate=True,
    ).selected_harmonics_hz == [1.2]


def test_repeated_visits_are_distinct_in_pooling_summary(tmp_path: Path) -> None:
    from dataclasses import replace

    from Tools.Stats.io import stats_ready_export as report

    settings = normalize_dv_policy({
        "harmonic_selection_profile": HARMONIC_PROFILE_TWO_CONSECUTIVE_FAILURES_ID,
    })
    selection = build_group_significant_harmonic_selection(
        **_two_lead_project(tmp_path), settings=settings,
    )
    cell, = selection.pooling_cells
    visits = (
        replace(cell, group_id="G", session_id="V1", session_weight=0.5),
        replace(cell, group_id="G", session_id="V2", session_weight=0.5),
    )
    repeated = replace(selection, pooling_cells=visits, declared_session_ids=("V1", "V2"))
    metadata = repeated.to_metadata()
    assert metadata["pooling_cell_sample_sizes"] == {"G::V1::X": 1, "G::V2::X": 1}
    assert report._pooling_cell_counts(metadata["pooling_cells"]) == "G::V1::X=1; G::V2::X=1"
    weights = report._pooling_cell_weights(metadata["pooling_cells"])
    assert "G::V1::X " in weights and "G::V2::X " in weights


@pytest.mark.parametrize("change", ["condition", "technical", "scalp", "empty scalp"])
def test_disk_cache_cannot_bypass_caller_supplied_constraints(tmp_path: Path, change: str) -> None:
    kwargs = _two_lead_project(tmp_path)
    kwargs.update(
        project_root=tmp_path, settings=normalize_dv_policy(None),
    )
    assert build_group_significant_harmonic_selection(**kwargs).selected_harmonics_hz == [1.2, 2.4]
    group_policy.clear_group_significant_selection_cache()
    if change == "condition":
        kwargs["electrode_exclusions_by_subject_condition"] = {("A", "X"): frozenset({"O2"})}
    elif change == "technical":
        kwargs["eligible_harmonic_orders"] = [1, 3, 4, 5, 6, 7, 8]
    else:
        kwargs["expected_scalp_channels_by_subject_condition"] = (
            {("A", "X"): ["O1", "O2", "Oz"]} if change == "scalp" else {}
        )
        with pytest.raises(RuntimeError, match="missing|lacks"):
            build_group_significant_harmonic_selection(**kwargs)
        return
    assert build_group_significant_harmonic_selection(**kwargs).selected_harmonics_hz == [1.2]


def test_canonical_frozen_mask_validation_rejects_saved_different_electrodes() -> None:
    from Main_App.processing.harmonic_selection_qc import _check_frozen_mask

    scope = GROUP_SIGNIFICANT_ELECTRODE_SCOPE_FROZEN
    settings = normalize_dv_policy({
        "group_significant_electrode_scope": scope,
        "group_significant_selection_electrodes": ["O1", "O2"],
    })
    evidence = {"electrode_scope": scope, "selection_electrode_mask": ["O2", "o1"]}
    _check_frozen_mask(settings, evidence)
    with pytest.raises(RuntimeError, match="frozen electrode mask"):
        _check_frozen_mask(settings, {**evidence, "selection_electrode_mask": ["O2"]})


@pytest.mark.parametrize("change", [
    "harmonics", "columns", "bins", "mask", "missing fingerprint", "saved inputs", "summary",
])
def test_saved_selection_cannot_contradict_its_evidence(tmp_path: Path, change: str) -> None:
    kwargs = _two_lead_project(tmp_path)
    kwargs.update(project_root=tmp_path, settings=normalize_dv_policy(None))
    original = build_group_significant_harmonic_selection(**kwargs)
    group_policy.clear_group_significant_selection_cache()
    path = tmp_path / "project.json"
    saved = json.loads(path.read_text(encoding="utf8"))
    entries = saved["tools"]["stats"]["group_significant_harmonics_cache"]["entries"]
    entry = entries[original.selection_cache_key]
    metadata = entry["selection_metadata"]
    if change == "saved inputs":
        entry["fingerprint"]["stats_settings"]["base_frequency_hz"] = 5
    elif change == "summary":
        entry["selected_harmonics_hz"] = [3.6]
    elif change == "missing fingerprint":
        del metadata["selection_fingerprint"]
    else:
        metadata.update({
            "harmonics": {"selected_harmonics_hz": [3.6]},
            "columns": {"selected_columns": ["3.6000_Hz"]},
            "bins": {"selected_bin_indices": [72]},
            "mask": {"selection_electrode_mask": ["O2"]},
        }[change])
    path.write_text(json.dumps(saved), encoding="utf8")
    repaired = build_group_significant_harmonic_selection(**kwargs)
    assert repaired.selection_cache_source == "computed_this_run_saved_project_metadata"
    assert repaired.selected_harmonics_hz == [1.2, 2.4]
    assert repaired.selection_fingerprint == original.selection_fingerprint
    group_policy.clear_group_significant_selection_cache()
    assert build_group_significant_harmonic_selection(**kwargs).selection_cache_source == (
        "saved_project_metadata"
    )


@pytest.mark.parametrize("managed", [False, True])
def test_eligibility_method_change_invalidates_cached_selection(tmp_path: Path, managed: bool) -> None:
    from Main_App.processing.baker_noise_domain import BAKER_ELIGIBILITY_VERSION

    kwargs = _two_lead_project(tmp_path)
    kwargs.update(project_root=tmp_path if managed else None, settings=normalize_dv_policy(None))
    original = build_group_significant_harmonic_selection(**kwargs)
    if managed:
        group_policy.clear_group_significant_selection_cache()
    kwargs["spectral_eligibility_method_version"] = BAKER_ELIGIBILITY_VERSION
    changed = build_group_significant_harmonic_selection(**kwargs)
    assert changed.spectral_eligibility_method_version == BAKER_ELIGIBILITY_VERSION
    assert changed.selection_fingerprint != original.selection_fingerprint
    fresh = build_group_significant_harmonic_selection(**kwargs, force_recalculate=True)
    assert changed.selection_fingerprint == fresh.selection_fingerprint


@pytest.mark.parametrize("managed", [False, True])
def test_empty_technical_domain_cannot_reuse_unbounded_results(
    tmp_path: Path, managed: bool,
) -> None:
    kwargs = _two_lead_project(tmp_path)
    kwargs.update(
        project_root=tmp_path if managed else None,
        settings=normalize_dv_policy(None),
        eligible_harmonic_orders=None,
    )
    assert build_group_significant_harmonic_selection(**kwargs).selected_harmonics_hz == [1.2, 2.4]
    kwargs["eligible_harmonic_orders"] = []
    for forced in (False, True):
        with pytest.raises(RuntimeError, match="contains no harmonics"):
            build_group_significant_harmonic_selection(**kwargs, force_recalculate=forced)
