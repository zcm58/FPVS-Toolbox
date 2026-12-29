from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

import pytest
from openpyxl import Workbook
import pandas as pd

from Main_App.projects.frequency_protocol import (
    EXPECTED_CYCLES_SOURCE_MANUAL,
    FrequencyProtocol,
)
from Main_App.projects.project import Project
from Tools.Stats.data import group_harmonic_cache as cache_mod
from Tools.Stats.analysis.dv_policy_settings import (
    GROUP_SIGNIFICANT_POLICY_NAME,
    normalize_dv_policy,
)
from Tools.Stats.data.group_harmonic_cache import (
    GROUP_HARMONIC_METHOD_VERSION,
    PREPROCESSING_ORDER_VERSION_LABEL,
    PROCESSING_FINGERPRINT_VERSION_LABEL,
    build_group_harmonic_cache_request,
    build_project_processing_signature,
    clear_cached_group_harmonic_selections,
    lookup_cached_group_harmonic_selection,
    save_cached_group_harmonic_selection,
)


def test_ledger_warning_uses_the_current_processing_version(tmp_path):
    from Main_App.processing.processing_fingerprint import PROCESSING_FINGERPRINT_VERSION

    ledger = tmp_path / ".fpvs_processing" / "processing_ledger.json"
    ledger.parent.mkdir()
    ledger.write_text(json.dumps({"entries": {
        "P01": {"status": "completed", "processing_fingerprint_version": PROCESSING_FINGERPRINT_VERSION},
        "P02": {"status": "completed", "processing_fingerprint_version": "processing_fingerprint_v8_fft_multinotch"},
    }}), encoding="utf-8")
    assert cache_mod._processing_ledger_warnings(tmp_path, ["P01"]) == ()
    warning, = cache_mod._processing_ledger_warnings(tmp_path, ["P01", "P02"])
    assert "P02" in warning and "P01" not in warning


def _write_cache_workbook(path: Path, value: str = "placeholder") -> None:
    workbook = Workbook()
    workbook.active.append([value])
    workbook.save(path)
    workbook.close()


def _write_companion_workbook(path: Path) -> dict[str, object]:
    from Main_App.io.spectral_data import (
        spectral_manifest_frame,
        write_spectral_companion,
    )

    frame = pd.DataFrame({"Electrode": ["Oz"], "0.0000_Hz": [1.0]})
    descriptor = write_spectral_companion(
        path, {"FullFFT Amplitude (uV)": frame}
    )
    with pd.ExcelWriter(path, engine="xlsxwriter") as writer:
        spectral_manifest_frame(descriptor).to_excel(
            writer, sheet_name="Spectral Data", index=False
        )
    return descriptor


def _write_manifest(project_root: Path, *, high_pass: float = 0.1) -> None:
    project_root.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": "2.1.0",
        "input_folder": "Input",
        "results_folder": ".",
        "subfolders": {"excel": "1 - Excel Data Files"},
        "event_map": {"Face": 1, "Object": 2},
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
        "groups": {
            "control": {
                "label": "Control",
                "folder_name": "Control",
                "raw_input_folder": "Input",
            }
        },
        "participants": {"S1": {"group_id": "control"}},
    }
    (project_root / "project.json").write_text(
        json.dumps(manifest, indent=2),
        encoding="utf-8",
    )


def _request(project_root: Path, workbook: Path):
    return build_group_harmonic_cache_request(
        project_root=project_root,
        subjects=["S1"],
        conditions=["Face"],
        subject_data={"S1": {"Face": str(workbook)}},
        base_frequency_hz=6.0,
        max_freq_hz=8.4,
        settings=normalize_dv_policy({"name": GROUP_SIGNIFICANT_POLICY_NAME}),
    )


def _multi_request(
    project_root: Path,
    *,
    subjects: list[str],
    conditions: list[str],
    subject_data: dict[str, dict[str, str]],
):
    return build_group_harmonic_cache_request(
        project_root=project_root,
        subjects=subjects,
        conditions=conditions,
        subject_data=subject_data,
        base_frequency_hz=6.0,
        max_freq_hz=8.4,
        settings=normalize_dv_policy({"name": GROUP_SIGNIFICANT_POLICY_NAME}),
    )


def test_memory_key_reuses_exact_managed_identities_in_caller_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from Main_App.io import condition_data, spectral_data
    from Tools.Stats.analysis import dv_policy_group_significant as policy

    root = tmp_path / "Study"
    _write_manifest(root)
    workbook = root / "S2_Face.xlsx"
    descriptor = _write_companion_workbook(workbook)
    external = tmp_path / "S1_Object.xlsx"
    _write_cache_workbook(external)
    monkeypatch.chdir(tmp_path)
    subjects = ["S2", "S1"]
    conditions = ["Object", "Face"]
    subject_data = {
        "S1": {"Object": str(external), "Face": str(root / "absent.xlsx")},
        "S2": {"Face": str(workbook.relative_to(tmp_path))},
    }
    request = _multi_request(
        root, subjects=subjects, conditions=conditions, subject_data=subject_data,
    )
    assert request is not None
    kwargs = dict(
        subjects=subjects, conditions=conditions, subject_data=subject_data,
        rois={}, base_frequency_hz=6.0, max_freq=8.4,
        settings=normalize_dv_policy({"name": GROUP_SIGNIFICANT_POLICY_NAME}),
    )
    independent = policy._group_significant_selection_cache_key(**kwargs)
    assert [(row.subject, row.condition) for row in independent.workbooks] == [
        ("S2", "Object"), ("S2", "Face"), ("S1", "Object"), ("S1", "Face"),
    ]
    assert json.loads(independent.workbooks[1].spectral_companion_json) == descriptor
    for module, name in (
        (condition_data, "condition_companion_identity"),
        (spectral_data, "spectral_companion_identity"),
    ):
        monkeypatch.setattr(module, name, lambda _path: pytest.fail("redundant companion read"))

    assert policy._group_significant_selection_cache_key(
        **kwargs, cache_request=request,
    ) == independent


def test_memory_key_revalidates_changed_anchor_and_lexical_companion_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os

    from Main_App.io import spectral_data
    from Tools.Stats.analysis import dv_policy_group_significant as policy

    root = tmp_path / "Study"
    _write_manifest(root)
    workbook = root / "S1_Face.xlsx"
    _write_companion_workbook(workbook)
    request = _request(root, workbook)
    assert request is not None
    validated = policy._validated_workbook_signatures(request)["S1", "Face"]
    alias = root / "subdir" / ".." / workbook.name
    (root / "subdir").mkdir()
    calls = []
    reader = spectral_data.spectral_companion_identity

    def observe(path):
        calls.append(path)
        return reader(path)

    monkeypatch.setattr(spectral_data, "spectral_companion_identity", observe)
    assert policy._workbook_signature(
        subject="S1", condition="Face", file_path=str(alias), validated=validated,
    ) == validated
    assert calls == [alias]

    stamp = workbook.stat()
    os.utime(workbook, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 2_000_000_000))
    after = policy._workbook_signature(
        subject="S1", condition="Face", file_path=str(workbook), validated=validated,
    )
    assert after.mtime_ns != validated.mtime_ns
    assert calls == [alias, workbook]


def test_memory_key_checks_companions_beside_symlinked_anchor(tmp_path: Path) -> None:
    from Main_App.io.spectral_data import SpectralDataError
    from Tools.Stats.analysis import dv_policy_group_significant as policy

    root = tmp_path / "Study"
    _write_manifest(root)
    workbook = root / "S1_Face.xlsx"
    _write_companion_workbook(workbook)
    alias = tmp_path / workbook.name
    try:
        alias.symlink_to(workbook)
    except OSError as exc:
        pytest.skip(f"File symlinks are unavailable: {exc}")
    request = _request(root, alias)
    assert request is not None
    validated = policy._validated_workbook_signatures(request)["S1", "Face"]
    with pytest.raises(SpectralDataError, match="missing or has changed"):
        policy._workbook_signature(
            subject="S1", condition="Face", file_path=str(alias), validated=validated,
        )


def test_processing_warning_callback_can_invalidate_a_validated_companion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from Main_App.io.spectral_data import SpectralDataError
    from Tools.Stats.analysis import dv_policy_group_significant as policy

    _write_manifest(tmp_path)
    workbook = tmp_path / "S1_Face.xlsx"
    descriptor = _write_companion_workbook(workbook)
    companion = tmp_path / descriptor["path"]
    monkeypatch.setattr(cache_mod, "_processing_ledger_warnings", lambda *_: ("check ledger",))
    requests = []

    def change_companion(message):
        if message == "Warning: check ledger":
            companion.unlink()

    with pytest.raises(SpectralDataError, match="missing or has changed"):
        policy.build_group_significant_harmonic_selection(
            subjects=["S1"], conditions=["Face"], subject_data={"S1": {"Face": str(workbook)}},
            rois={}, base_frequency_hz=6.0, project_root=tmp_path,
            log_func=change_companion, _on_cache_request=requests.append,
            settings=normalize_dv_policy({"name": GROUP_SIGNIFICANT_POLICY_NAME}),
        )
    assert len(requests) == 1
    row, = requests[0].fingerprint["source_workbooks"]
    assert row["spectral_companion"] == descriptor


def _write_frequency_domain_qc_state(
    project_root: Path,
    *,
    downstream_outputs_stale: bool,
    manual_participant_exclusions: list[str] | None = None,
) -> None:
    manifest_path = project_root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    tools = manifest.setdefault("tools", {})
    tools["frequency_domain_qc"] = {
        "method_version": "frequency_domain_qc_v1",
        "thresholds": {"absolute_z_threshold": 3.0},
        "auto_participant_electrode_exclusions": [],
        "auto_participant_exclusions": [],
        "manual_participant_exclusions": list(
            manual_participant_exclusions or []
        ),
        "downstream_outputs_stale": downstream_outputs_stale,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def _selection_metadata() -> dict[str, object]:
    return {
        "harmonic_policy": "group_level_significant_harmonics",
        "selected_harmonics_hz": [1.2, 3.6, 7.2],
        "highest_significant_harmonic_hz": 7.2,
        "highest_significant_harmonic_index": 6,
        "base_frequency_hz": 6.0,
        "oddball_frequency_hz": 1.2,
        "z_threshold": 1.64,
        "electrode_scope": "all_scalp_electrodes",
        "selection_scope": "group_level_all_scalp_electrodes_all_selected_conditions",
        "selection_conditions": ["Face"],
        "selection_subjects": ["S1"],
        "selection_spectra_count": 1,
        "selection_electrode_count": 3,
        "base_overlap_tolerance_hz": 0.01,
        "matching_tolerance_hz": 0.01,
        "noise_window_bins": 10,
        "selected_columns": ["1.2000_Hz", "3.6000_Hz", "7.2000_Hz"],
        "selected_bin_indices": [2, 6, 12],
        "selection_z_by_harmonic": {1.2: 5.0, 3.6: 4.0, 7.2: 3.0},
        "selection_rows": [],
    }


def test_group_harmonic_cache_roundtrip_and_settings_invalidation(tmp_path: Path) -> None:
    project_root = tmp_path / "project"
    _write_manifest(project_root, high_pass=0.1)
    workbook = project_root / "1 - Excel Data Files" / "S1_Face.xlsx"
    workbook.parent.mkdir(parents=True)
    _write_cache_workbook(workbook)

    request = _request(project_root, workbook)
    assert request is not None
    assert request.fingerprint["method_version"] == (
        "group_significant_harmonics_roi_union_through_highest_gap_guard_common_grid_v4"
    )
    assert request.fingerprint["method_version"] == GROUP_HARMONIC_METHOD_VERSION
    saved_at = save_cached_group_harmonic_selection(request, _selection_metadata())
    assert saved_at

    lookup = lookup_cached_group_harmonic_selection(_request(project_root, workbook))
    assert lookup.hit is not None
    assert lookup.hit.selection_metadata["selected_harmonics_hz"] == [1.2, 3.6, 7.2]

    manifest_path = project_root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["preprocessing"]["high_pass"] = 0.5
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    stale_lookup = lookup_cached_group_harmonic_selection(_request(project_root, workbook))
    assert stale_lookup.hit is None
    assert "preprocessing/settings changed" in stale_lookup.reason


def test_group_harmonic_cache_uses_ready_project_protocol_rates(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "project"
    _write_manifest(project_root)
    protocol = FrequencyProtocol.from_recurrence(
        10,
        5,
        expected_analyzed_oddball_cycles=120,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )
    manifest_path = project_root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["frequency_protocol"] = protocol.to_manifest()
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    workbook = project_root / "1 - Excel Data Files" / "S1_Face.xlsx"
    workbook.parent.mkdir(parents=True)
    _write_cache_workbook(workbook)

    request = build_group_harmonic_cache_request(
        project_root=project_root,
        subjects=["S1"],
        conditions=["Face"],
        subject_data={"S1": {"Face": str(workbook)}},
        base_frequency_hz=10.0,
        oddball_frequency_hz=2.0,
        max_freq_hz=None,
        settings=normalize_dv_policy({"name": GROUP_SIGNIFICANT_POLICY_NAME}),
    )

    assert request is not None
    assert request.fingerprint["stats_settings"]["base_frequency_hz"] == 10.0
    assert request.fingerprint["stats_settings"]["oddball_frequency_hz"] == 2.0
    assert request.fingerprint["frequency_protocol"] == protocol.to_manifest()
    assert str(request.fingerprint["method_version"]).endswith(
        cache_mod.SPECTRAL_DOMAIN_CACHE_METHOD_VERSION
    )


def test_group_harmonic_cache_rejects_rate_mismatch_with_project_protocol(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "project"
    _write_manifest(project_root)
    protocol = FrequencyProtocol.from_recurrence(
        10,
        5,
        expected_analyzed_oddball_cycles=120,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )
    manifest_path = project_root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["frequency_protocol"] = protocol.to_manifest()
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    with pytest.raises(ValueError, match="base frequency does not match"):
        build_group_harmonic_cache_request(
            project_root=project_root,
            subjects=["S1"],
            conditions=["Face"],
            subject_data={"S1": {}},
            base_frequency_hz=6.0,
            oddball_frequency_hz=2.0,
            max_freq_hz=None,
            settings=normalize_dv_policy({"name": GROUP_SIGNIFICANT_POLICY_NAME}),
        )

    with pytest.raises(ValueError, match="oddball frequency does not match"):
        build_group_harmonic_cache_request(
            project_root=project_root,
            subjects=["S1"],
            conditions=["Face"],
            subject_data={"S1": {}},
            base_frequency_hz=10.0,
            oddball_frequency_hz=1.2,
            max_freq_hz=None,
            settings=normalize_dv_policy({"name": GROUP_SIGNIFICANT_POLICY_NAME}),
        )


def test_group_harmonic_cache_protocol_edit_invalidates_saved_selection(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "project"
    _write_manifest(project_root)
    manifest_path = project_root / "project.json"
    workbook = project_root / "1 - Excel Data Files" / "S1_Face.xlsx"
    workbook.parent.mkdir(parents=True)
    _write_cache_workbook(workbook)

    def _set_protocol(cycles: int) -> None:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["frequency_protocol"] = FrequencyProtocol.from_recurrence(
            10,
            5,
            expected_analyzed_oddball_cycles=cycles,
            expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
        ).to_manifest()
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    def _protocol_request():
        return build_group_harmonic_cache_request(
            project_root=project_root,
            subjects=["S1"],
            conditions=["Face"],
            subject_data={"S1": {"Face": str(workbook)}},
            base_frequency_hz=10.0,
            oddball_frequency_hz=2.0,
            max_freq_hz=None,
            settings=normalize_dv_policy({"name": GROUP_SIGNIFICANT_POLICY_NAME}),
        )

    _set_protocol(120)
    original = _protocol_request()
    assert original is not None
    save_cached_group_harmonic_selection(original, _selection_metadata())
    _set_protocol(121)
    changed = _protocol_request()

    assert changed is not None
    assert changed.cache_key != original.cache_key
    assert lookup_cached_group_harmonic_selection(changed).hit is None


def test_group_harmonic_cache_identity_ignores_subject_and_condition_order(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "project"
    _write_manifest(project_root)
    subject_data: dict[str, dict[str, str]] = {}
    for subject in ("S1", "S2"):
        subject_data[subject] = {}
        for condition in ("Face", "Object"):
            workbook = (
                project_root
                / "1 - Excel Data Files"
                / condition
                / f"{subject}_{condition}.xlsx"
            )
            workbook.parent.mkdir(parents=True, exist_ok=True)
            _write_cache_workbook(workbook)
            subject_data[subject][condition] = str(workbook)

    forward = _multi_request(
        project_root,
        subjects=["S1", "S2"],
        conditions=["Face", "Object"],
        subject_data=subject_data,
    )
    subject_reordered = _multi_request(
        project_root,
        subjects=["S2", "S1"],
        conditions=["Face", "Object"],
        subject_data=subject_data,
    )
    condition_reordered = _multi_request(
        project_root,
        subjects=["S1", "S2"],
        conditions=["Object", "Face"],
        subject_data=subject_data,
    )
    both_reordered = _multi_request(
        project_root,
        subjects=["S2", "S1"],
        conditions=["Object", "Face"],
        subject_data=subject_data,
    )

    assert forward is not None
    for reordered in (
        subject_reordered,
        condition_reordered,
        both_reordered,
    ):
        assert reordered is not None
        assert reordered.cache_key == forward.cache_key
        assert reordered.fingerprint == forward.fingerprint


def test_reordered_cache_inputs_still_detect_changed_workbook(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "project"
    _write_manifest(project_root)
    subject_data: dict[str, dict[str, str]] = {}
    for subject in ("S1", "S2"):
        subject_data[subject] = {}
        for condition in ("Face", "Object"):
            workbook = (
                project_root
                / "1 - Excel Data Files"
                / condition
                / f"{subject}_{condition}.xlsx"
            )
            workbook.parent.mkdir(parents=True, exist_ok=True)
            _write_cache_workbook(workbook)
            subject_data[subject][condition] = str(workbook)

    saved_request = _multi_request(
        project_root,
        subjects=["S1", "S2"],
        conditions=["Face", "Object"],
        subject_data=subject_data,
    )
    assert saved_request is not None
    save_cached_group_harmonic_selection(saved_request, _selection_metadata())

    changed_workbook = Path(subject_data["S2"]["Object"])
    _write_cache_workbook(changed_workbook, "changed-placeholder")
    changed_request = _multi_request(
        project_root,
        subjects=["S2", "S1"],
        conditions=["Object", "Face"],
        subject_data=subject_data,
    )
    lookup = lookup_cached_group_harmonic_selection(changed_request)

    assert lookup.hit is None
    assert "Source workbook files changed" in lookup.reason


def test_lookup_accepts_legacy_cache_with_different_input_order(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "project"
    _write_manifest(project_root)
    subject_data: dict[str, dict[str, str]] = {}
    for subject in ("S1", "S2"):
        subject_data[subject] = {}
        for condition in ("Face", "Object"):
            workbook = (
                project_root
                / "1 - Excel Data Files"
                / condition
                / f"{subject}_{condition}.xlsx"
            )
            workbook.parent.mkdir(parents=True, exist_ok=True)
            _write_cache_workbook(workbook)
            subject_data[subject][condition] = str(workbook)

    request = _multi_request(
        project_root,
        subjects=["S1", "S2"],
        conditions=["Face", "Object"],
        subject_data=subject_data,
    )
    assert request is not None
    save_cached_group_harmonic_selection(request, _selection_metadata())

    manifest_path = project_root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = manifest["tools"]["stats"]["group_significant_harmonics_cache"][
        "entries"
    ]
    legacy_entry = entries.pop(request.cache_key)
    legacy_fingerprint = deepcopy(legacy_entry["fingerprint"])
    legacy_fingerprint["selection_inputs"]["subjects"].reverse()
    legacy_fingerprint["selection_inputs"]["conditions"].reverse()
    legacy_fingerprint["source_workbooks"].reverse()
    legacy_key = cache_mod._hash_payload(legacy_fingerprint)
    legacy_entry["cache_key"] = legacy_key
    legacy_entry["fingerprint"] = legacy_fingerprint
    entries[legacy_key] = legacy_entry
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    lookup = lookup_cached_group_harmonic_selection(request)

    assert lookup.hit is not None
    assert lookup.hit.cache_key == legacy_key
    assert "normalizing legacy cache ordering" in lookup.reason


def test_project_processing_signature_tracks_fft_multinotch_settings(tmp_path: Path) -> None:
    project_root = tmp_path / "project"
    _write_manifest(project_root)
    manifest_path = project_root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    enabled_60 = build_project_processing_signature(manifest)
    manifest["preprocessing"]["line_noise_frequency_hz"] = 50
    enabled_50 = build_project_processing_signature(manifest)
    manifest["preprocessing"]["line_noise_filter_enabled"] = False
    disabled = build_project_processing_signature(manifest)

    assert enabled_60["preprocessing_order_version"] == PREPROCESSING_ORDER_VERSION_LABEL
    assert enabled_60["processing_fingerprint_version"] == PROCESSING_FINGERPRINT_VERSION_LABEL
    assert enabled_60["preprocessing"]["line_noise_filter_enabled"] is True
    assert enabled_60["preprocessing"]["line_noise_frequency_hz"] == 60
    assert enabled_60 != enabled_50
    assert enabled_50 != disabled


def test_project_processing_signature_tracks_participant_condition_exclusions(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "project"
    _write_manifest(project_root)
    manifest = json.loads(
        (project_root / "project.json").read_text(encoding="utf-8")
    )

    included = build_project_processing_signature(manifest)
    manifest["preprocessing"]["manual_excluded_participant_conditions"] = {
        "P1": ["Negative Valence"]
    }
    excluded = build_project_processing_signature(manifest)

    assert included != excluded
    assert excluded["preprocessing"][
        "manual_excluded_participant_conditions"
    ] == {"P1": ["Negative Valence"]}


def test_source_map_cache_identity_uses_saved_semantics_not_profile_labels_or_defaults():
    maps = {
        "schema_version": "1.0", "canonical_conditions": {"faces": {"label": "Faces"}},
        "profiles": {"source": {"label": "Original source", "conditions": {
            "faces": {"onset_code": 21, "oddball_code": 55}}, "boundary_only_onset_codes": [22]}},
        "recording_assignments": {"ACRP1": "source"}, "registration_group_defaults": {},
    }
    protocol = FrequencyProtocol.from_recurrence(6, 5).with_condition_trigger_maps(maps)
    manifest = {"frequency_protocol": protocol.to_manifest(), "event_map": {}}
    before = build_project_processing_signature(manifest)
    maps["profiles"]["source"]["label"] = "Renamed source"
    maps["registration_group_defaults"]["adults"] = "source"
    manifest["frequency_protocol"] = protocol.with_condition_trigger_maps(maps).to_manifest()
    assert build_project_processing_signature(manifest) == before
    maps["profiles"]["source"]["conditions"]["faces"]["onset_code"] = 23
    manifest["frequency_protocol"] = protocol.with_condition_trigger_maps(maps).to_manifest()
    assert build_project_processing_signature(manifest) != before


def test_frequency_domain_workflow_status_does_not_invalidate_harmonics(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "project"
    _write_manifest(project_root)
    workbook = project_root / "1 - Excel Data Files" / "S1_Face.xlsx"
    workbook.parent.mkdir(parents=True)
    _write_cache_workbook(workbook)
    _write_frequency_domain_qc_state(
        project_root,
        downstream_outputs_stale=True,
        manual_participant_exclusions=["S2"],
    )

    stale_request = _request(project_root, workbook)
    assert stale_request is not None
    assert "downstream_outputs_stale" not in stale_request.project_processing_signature[
        "frequency_domain_qc"
    ]
    save_cached_group_harmonic_selection(stale_request, _selection_metadata())

    _write_frequency_domain_qc_state(
        project_root,
        downstream_outputs_stale=False,
        manual_participant_exclusions=["S2"],
    )
    current_request = _request(project_root, workbook)
    assert current_request is not None
    assert current_request.cache_key == stale_request.cache_key
    assert lookup_cached_group_harmonic_selection(current_request).hit is not None

    _write_frequency_domain_qc_state(
        project_root,
        downstream_outputs_stale=False,
        manual_participant_exclusions=["S2", "S3"],
    )
    changed_exclusions_request = _request(project_root, workbook)
    assert changed_exclusions_request is not None
    assert changed_exclusions_request.cache_key != current_request.cache_key
    assert lookup_cached_group_harmonic_selection(changed_exclusions_request).hit is None


def test_lookup_accepts_legacy_cache_differing_only_by_workflow_status(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "project"
    _write_manifest(project_root)
    workbook = project_root / "1 - Excel Data Files" / "S1_Face.xlsx"
    workbook.parent.mkdir(parents=True)
    _write_cache_workbook(workbook)
    _write_frequency_domain_qc_state(
        project_root,
        downstream_outputs_stale=False,
    )
    request = _request(project_root, workbook)
    assert request is not None
    save_cached_group_harmonic_selection(request, _selection_metadata())

    manifest_path = project_root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = manifest["tools"]["stats"]["group_significant_harmonics_cache"][
        "entries"
    ]
    legacy_entry = entries.pop(request.cache_key)
    legacy_fingerprint = deepcopy(legacy_entry["fingerprint"])
    legacy_signature = legacy_fingerprint["project_processing_signature"]
    legacy_signature["frequency_domain_qc"]["downstream_outputs_stale"] = True
    legacy_signature_hash = cache_mod._hash_payload(legacy_signature)
    legacy_fingerprint["project_processing_signature_hash"] = legacy_signature_hash
    legacy_key = cache_mod._hash_payload(legacy_fingerprint)
    legacy_entry["cache_key"] = legacy_key
    legacy_entry["fingerprint"] = legacy_fingerprint
    legacy_entry["project_processing_signature"] = legacy_signature
    legacy_entry["project_processing_signature_hash"] = legacy_signature_hash
    entries[legacy_key] = legacy_entry
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    lookup = lookup_cached_group_harmonic_selection(_request(project_root, workbook))

    assert lookup.hit is not None
    assert lookup.hit.cache_key == legacy_key
    assert lookup.hit.selection_metadata["selected_harmonics_hz"] == [1.2, 3.6, 7.2]
    assert "downstream-output workflow status" in lookup.reason


def test_cache_miss_reports_method_upgrade_before_older_workbook_drift(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "project"
    _write_manifest(project_root)
    workbook = project_root / "1 - Excel Data Files" / "S1_Face.xlsx"
    workbook.parent.mkdir(parents=True)
    _write_cache_workbook(workbook)
    request = _request(project_root, workbook)
    assert request is not None

    matching_legacy = deepcopy(request.fingerprint)
    matching_legacy["method_version"] = (
        "group_significant_harmonics_roi_union_through_highest_v2"
    )
    stale_legacy = deepcopy(matching_legacy)
    stale_workbooks = stale_legacy["source_workbooks"]
    assert isinstance(stale_workbooks, list)
    assert isinstance(stale_workbooks[0], dict)
    stale_workbooks[0]["size_bytes"] = int(stale_workbooks[0]["size_bytes"] or 0) + 1

    reason = cache_mod._cache_miss_reason(
        {
            "older-stale-entry": {"fingerprint": stale_legacy},
            "newer-workbook-matching-entry": {"fingerprint": matching_legacy},
        },
        request,
    )

    assert reason == "Harmonic-selection method version changed since saved harmonics."


def test_clear_group_harmonic_cache_preserves_manifest_shape(tmp_path: Path) -> None:
    project_root = tmp_path / "project"
    _write_manifest(project_root)
    workbook = project_root / "1 - Excel Data Files" / "S1_Face.xlsx"
    workbook.parent.mkdir(parents=True)
    _write_cache_workbook(workbook)
    request = _request(project_root, workbook)
    assert request is not None
    save_cached_group_harmonic_selection(request, _selection_metadata())

    assert clear_cached_group_harmonic_selections(project_root) == 1
    manifest = json.loads((project_root / "project.json").read_text(encoding="utf-8"))
    cache = manifest["tools"]["stats"]["group_significant_harmonics_cache"]
    assert cache["entries"] == {}
    assert manifest["groups"]["control"]["label"] == "Control"
    assert manifest["participants"]["S1"]["group_id"] == "control"


def test_project_save_preserves_stats_tools_metadata_written_to_disk(tmp_path: Path) -> None:
    project_root = tmp_path / "project"
    _write_manifest(project_root)
    project = Project.load(project_root)

    manifest_path = project_root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["tools"] = {
        "stats": {
            "group_significant_harmonics_cache": {
                "schema_version": 1,
                "entries": {"abc": {"saved_at": "2026-01-01T00:00:00Z"}},
            }
        }
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    project.name = "Renamed Project"
    project.save()

    saved = json.loads(manifest_path.read_text(encoding="utf-8"))
    cache = saved["tools"]["stats"]["group_significant_harmonics_cache"]
    assert cache["entries"]["abc"]["saved_at"] == "2026-01-01T00:00:00Z"
    assert saved["name"] == "Renamed Project"


@pytest.mark.parametrize("damage", ["missing", "altered"])
def test_every_stats_source_signature_binds_and_validates_companion(
    tmp_path: Path, damage: str,
) -> None:
    from Main_App.io.spectral_data import SpectralDataError
    from Tools.Stats.analysis.dv_policies import _source_workbook_identities
    from Tools.Stats.analysis.dv_policy_fixed_predefined import (
        _fixed_source_workbook_fingerprints,
    )
    from Tools.Stats.analysis.dv_policy_group_significant import (
        _selection_source_workbook_fingerprints,
        _workbook_signature,
    )

    root = tmp_path / "Project"
    _write_manifest(root)
    workbook = root / "S1_Face.xlsx"
    descriptor = _write_companion_workbook(workbook)
    sources = {"S1": {"Face": str(workbook)}}
    shared = dict(subjects=["S1"], conditions=["Face"], subject_data=sources)
    signature_kwargs = dict(subject="S1", condition="Face", file_path=str(workbook))
    factories = [
        lambda: _request(root, workbook),
        lambda: _workbook_signature(**signature_kwargs),
        lambda: _source_workbook_identities(**shared),
        lambda: _fixed_source_workbook_fingerprints(**shared, project_root=root),
        lambda: _selection_source_workbook_fingerprints(**shared, cache_request=None),
    ]
    request, signature, dv_identity, fixed_identity, group_identity = [
        factory() for factory in factories
    ]
    assert request.fingerprint["source_workbooks"][0]["spectral_companion"] == descriptor
    assert json.loads(signature.spectral_companion_json) == descriptor
    assert json.loads(dv_identity[0][-1]) == descriptor
    assert fixed_identity[0]["spectral_companion"] == descriptor
    assert group_identity[0]["spectral_companion"] == descriptor
    workbook_bytes = workbook.read_bytes()
    companion = workbook.with_name(str(descriptor["path"]))
    if damage == "missing":
        companion.unlink()
    else:
        content = bytearray(companion.read_bytes())
        content[len(content) // 2] ^= 1
        companion.write_bytes(content)
    assert workbook.read_bytes() == workbook_bytes
    for factory in factories:
        with pytest.raises(SpectralDataError):
            factory()
