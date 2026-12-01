"""Published starting points preserve the participant's acquisition and review context."""
from copy import deepcopy
import json

import pytest

from Main_App.projects.frequency_protocol import FrequencyProtocol
from Main_App.projects.pipeline_presets import PIPELINE_PRESETS, run_preset_provenance, run_preset_provenance_by_recording
from Main_App.projects.pipeline_setup import PipelineSetupConflict, PipelineSetupDraft
from Main_App.projects.project import Project


@pytest.fixture
def project(tmp_path):
    project = Project.load(tmp_path)
    project.update_frequency_protocol(FrequencyProtocol.from_recurrence(
        6, 5, expected_analyzed_oddball_cycles=144, expected_analyzed_oddball_cycles_source="manual"))
    project.event_map = {"Faces": 17}
    project.save()
    return project


def test_legacy_no_preset_and_failed_apply_leave_draft_and_disk_unchanged(project):
    original = project.manifest_path.read_bytes()
    draft = PipelineSetupDraft.from_project(project)
    assert run_preset_provenance(project.manifest) is None
    assert draft.preset_provenance() is None
    assert len(PIPELINE_PRESETS) == len({p.id for p in PIPELINE_PRESETS})
    assert not draft.preset_unavailable_reason("barnes_methods")
    for unsupported in ("barnes_archive", "vandenheever", "unregistered"):
        with pytest.raises(ValueError):
            draft.apply_preset(unsupported)
    assert not draft.review_changes() and not draft.requires_reprocessing
    assert project.manifest_path.read_bytes() == original


def test_reverts_and_external_settings_edits_use_applied_version_baseline(project):
    draft = PipelineSetupDraft.from_project(project)
    draft.confirm_removed_electrode_choice("off")
    draft.apply_preset("barnes_methods")
    assert draft.preset_provenance()["changes"] == {}
    assert draft.preprocessing["downsample"] == 256
    assert draft.preprocessing["electrode_mapping_profile"] == "anatomical_labels"
    assert "onset_epoch" not in draft.preprocessing
    assert draft.frequency_protocol == project.frequency_protocol
    assert project.event_map == {"Faces": 17}
    draft.update_preprocessing({"low_pass": 91})
    draft.save(project)
    reopened = PipelineSetupDraft.from_project(Project.load(project.project_root))
    provenance = reopened.preset_provenance()
    assert provenance["version"] == 1 and provenance["label"].startswith("Customized from")
    assert provenance["changes"] == {"preprocessing.low_pass": {"from": 100., "to": 91.}}
    assert run_preset_provenance(project.manifest, {"downsample_rate": 250})["changes"] == {
        **provenance["changes"], "preprocessing.downsample": {"from": 256, "to": 250}}
    reopened.update_preprocessing({"low_pass": 100.})
    assert reopened.preset_provenance()["changes"] == {}


@pytest.mark.parametrize("hardware", ["biosemi", "unicorn", "biosemi_active_three", "brain_products"])
def test_hardware_defaults_reset_numerical_stages_only(project, hardware):
    draft = PipelineSetupDraft.from_project(project)
    draft.confirm_hardware(hardware, confirmed_change=True)
    if hardware == "biosemi":
        draft.update_preprocessing({"electrode_mapping_profile": "biosemi64_1020_ab_v1", "ref_chan1":"EXG3"})
    draft.update_preprocessing({"line_noise_frequency_hz": 50, "low_pass": 38, "rejection_z": 4.5})
    draft.select_method("spectrum", "fft_amplitude_undoubled_v1")
    old = deepcopy(draft.preprocessing)
    qc = draft.experimental_qc_settings
    draft.apply_preset("toolbox_defaults")
    assert draft.preprocessing["low_pass"] == 50 and draft.preprocessing["downsample"] == (250 if hardware == "unicorn" else 256)
    for k in ("hardware_platform","electrode_montage","electrode_mapping_profile","ref_chan1",
              "max_chan_idx_keep","line_noise_frequency_hz","rejection_z"):
        assert draft.preprocessing[k] == old[k]
    assert draft.experimental_qc_settings == qc
    assert draft.frequency_protocol == project.frequency_protocol
    assert draft.preprocessing["processing_pipeline"]["methods"]["spectrum"] == "fft_amplitude_v1"


@pytest.mark.parametrize(("preset","target"), [("baker_baseline","baker_side_max_v1"),
                                                ("derosa_baseline","derosa_pooled_minmax_v1"),
                                                ("rifon_spectra","fpvs_neighbor_noise_v1")])
def test_spectral_preset_keeps_project_specific_settings(project, preset, target):
    draft = PipelineSetupDraft.from_project(project)
    draft.update_preprocessing({"low_pass": 37, "ref_chan1": "EXG3"})
    draft.select_method("temporal_filter", "butterworth_order4_zero_phase_v1")
    draft.select_method("spectrum", "fft_amplitude_undoubled_v1")
    draft.apply_preset(preset)
    methods = draft.preprocessing["processing_pipeline"]["methods"]
    assert methods["target_metrics"] == target
    assert methods["spectrum"] == ("fft_amplitude_v1" if preset == "rifon_spectra" else "fft_amplitude_undoubled_v1")
    assert methods["temporal_filter"] == "butterworth_order4_zero_phase_v1"
    assert draft.preprocessing["ref_chan1"] == "EXG3" and draft.preprocessing["low_pass"] == 37


def test_concurrent_metadata_only_preset_selection_detects_conflict(project):
    a, b = (PipelineSetupDraft.from_project(project) for _ in range(2))
    a.apply_preset("rifon_spectra")
    b.apply_preset("toolbox_defaults")
    assert not a.requires_reprocessing and a.review_changes()
    a.save(project)
    with pytest.raises(PipelineSetupConflict):
        b.save(project)
    disk = json.loads(project.manifest_path.read_bytes())
    assert disk["tools"]["pipeline_preset"]["id"] == "rifon_spectra"
    assert "pipeline_setup_requirements" not in disk["tools"].get("processing",{})


def test_changing_live_event_map_during_preset_selection_requires_reopening(project):
    draft = PipelineSetupDraft.from_project(project)
    draft.apply_preset("toolbox_defaults")
    project.event_map = {"Other": 123}
    with pytest.raises(PipelineSetupConflict, match="Project inputs changed"):
        draft.save(project)
    assert run_preset_provenance(Project.load(project.project_root).manifest) is None


def test_barnes_portable_low_rate_and_archive_requires_curated_recordings(project):
    from Main_App.validation.barnes_release import BDF_SHA256

    draft = PipelineSetupDraft.from_project(project)
    draft.update_preprocessing({"downsample":128})
    with pytest.raises(ValueError, match="200 Hz"):
        draft.apply_preset("barnes_methods")
    assert draft.preprocessing["low_pass"] == 50.
    name, digest = next(iter(BDF_SHA256.items()))
    project.event_map = {}
    rows = [{"source_file":name, "onset_code":255, "expected_sha256":digest}]
    project.manifest.setdefault("tools", {})["trial_recordings"] = {"version":1, "rows":rows}
    project.save(updated_tool_namespaces=("trial_recordings",))
    draft = PipelineSetupDraft.from_project(project)
    assert not draft.preset_unavailable_reason("barnes_archive")
    draft.apply_preset("barnes_archive")
    assert draft.frequency_protocol.uses_trial_onsets and draft.preprocessing["onset_epoch"]["source_sample_offset"] == 1
    with pytest.raises(ValueError, match="require BioSemi hardware"):
        draft.confirm_hardware("brain_products", confirmed_change=True)
    draft.save(project)
    assert run_preset_provenance(project.manifest)["changes"] == {}
    draft.apply_preset("toolbox_defaults")
    assert draft.preprocessing["downsample"] == 250
    assert draft.preprocessing["onset_epoch"]["sample_count"] == 14999


def test_defaults_keep_project_grid_when_nominal_rate_breaks_epoch_duration(project):
    draft = PipelineSetupDraft.from_project(project)
    draft.update_preprocessing({"downsample": 250})
    draft.update_frequency_protocol(FrequencyProtocol.from_recurrence(
        10, 3, expected_analyzed_oddball_cycles=1, expected_analyzed_oddball_cycles_source="manual"))
    # 0.3 s is 75 samples at 250 Hz and 76.8 samples at the default 256 Hz.
    draft.apply_preset("toolbox_defaults")
    assert draft.preprocessing["downsample"] == 250
    draft.validate_page("epochs")


def test_archive_restores_even_optional_repetition_methods_and_acquisition_scope(project, monkeypatch):
    from Main_App.processing import pipeline_plan

    draft = PipelineSetupDraft.from_project(project)
    registry = pipeline_plan.get_pipeline_registry().with_methods(
        pipeline_plan.PipelineMethod("repetition_average", "alternate_average_v1", "Test average", lambda value: value))
    monkeypatch.setattr(pipeline_plan, "get_pipeline_registry", lambda: registry)
    draft.select_method("repetition_average", "alternate_average_v1")
    draft.update_preprocessing({"ref_chan1": "Pz", "stim_channel": "Custom"})
    draft.apply_barnes_preset()
    methods = draft.preprocessing["processing_pipeline"]["methods"]
    assert methods["repetition_average"] == "float64_repetition_mean_v1"
    assert draft.preprocessing["ref_chan1"] == "EXG1" and draft.preprocessing["stim_channel"] == "Status"


@pytest.mark.parametrize("saved", ["broken", {"id":"next_release","version":3},
                                  {"id":"rifon_spectra","version":4,"baseline":{"x":1}}])
def test_unreadable_receipt_can_be_replaced_without_reinterpreting_it(project, saved):
    project.manifest.setdefault("tools", {})["pipeline_preset"] = saved
    project.save(updated_tool_namespaces=("pipeline_preset",))
    draft = PipelineSetupDraft.from_project(project)
    assert draft.preset_provenance()["unavailable"]
    with pytest.raises(ValueError, match="Unsupported saved preset"):
        run_preset_provenance(project.manifest)
    draft.apply_preset("rifon_spectra")
    assert any(change.key == "pipeline_preset" for change in draft.review_changes())
    draft.save(project)
    assert run_preset_provenance(Project.load(project.project_root).manifest)["changes"] == {}


@pytest.mark.parametrize("invalid", [{"recordings": {"p01": {"trigger_profile": "missing"}}},
                                     {"recordings": {"p01": {"trigger_profile": ["invalid"]}}},
                                     {"recordings": {"p01": "unreadable"}},
                                     {"profiles": {"named": {"conditions": {"missing": {}}}}}])
def test_malformed_recording_receipt_detected_even_before_jobs_and_recoverable_in_setup(project, invalid):
    draft = PipelineSetupDraft.from_project(project)
    draft.apply_preset("rifon_spectra")
    draft.save(project)
    project.manifest["tools"]["pipeline_preset"]["baseline"].update(invalid)
    project.save(updated_tool_namespaces=("pipeline_preset",))
    draft = PipelineSetupDraft.from_project(project)
    assert draft.preset_provenance()["unavailable"]
    with pytest.raises(ValueError, match="Unsupported saved preset"):
        run_preset_provenance_by_recording(project.manifest, {}, {})
    draft.apply_preset("rifon_spectra")
    draft.save(project)
    assert run_preset_provenance(project.manifest)["changes"] == {}


def test_header_observations_do_not_turn_a_matching_duration_into_a_customized_preset(project):
    protocol = project.frequency_protocol.with_analyzed_duration(10, target_sampling_rate_hz=256)
    project.update_frequency_protocol(protocol)
    project.save()
    draft = PipelineSetupDraft.from_project(project)
    draft.apply_preset("rifon_spectra")
    draft.save(project)
    actual = protocol.resolve_analysis_window(target_sampling_rate_hz=256, source_sampling_rates_hz=(512, 1024))
    assert actual != protocol and actual.expected_analyzed_oddball_cycles == protocol.expected_analyzed_oddball_cycles
    assert not run_preset_provenance(project.manifest, {"frequency_protocol": actual})["changes"]
    shorter = actual.with_analyzed_duration(5, target_sampling_rate_hz=256, source_sampling_rates_hz=(512, 1024))
    assert run_preset_provenance(project.manifest, {"frequency_protocol": shorter})["changes"]


def test_reviews_and_oddball_overrides_are_scoped_to_the_processed_recording(project):
    from Main_App.processing.experimental_settings import ICA_KEY, MANUAL_REPAIR_KEY

    draft = PipelineSetupDraft.from_project(project)
    draft.apply_preset("rifon_spectra")
    draft.save(project)
    owners = {"P01_S1": "P01", "P01_S2": "P01", "P02_S1": "P02"}
    decision = {"channels": ["Pz"], "source_fingerprint": "a"*64, "coordinates_fingerprint": "b"*64}
    effective = {MANUAL_REPAIR_KEY: {"p01_s1": decision},
                 ICA_KEY: {"reviews": {"P01_S1": {"fit_id": "c"*64, "exclude": [1, 2]}}},
                 "frequency_protocol": project.frequency_protocol.with_recording_oddball_marker_codes({"P01_S1": {17: 83}}),
                 "manual_removed_electrodes": {"p01": ["C3"]},
                 "manual_removed_electrodes_by_recording": {"p01_s1": ["C4"]}}
    receipts = run_preset_provenance_by_recording(project.manifest, effective, owners)
    assert not receipts["P02_S1"]["changes"]
    assert receipts["P01_S2"]["changes"] == {"recording.removed_channels": {"from": None, "to": ["C3"]}}
    changes = receipts["P01_S1"]["changes"]
    assert changes["recording.manual_electrode_repair.channels"]["to"] == ["Pz"]
    assert changes["recording.ica_review.exclude"]["to"] == [1, 2]
    assert changes["recording.removed_channels"]["to"] == ["C4"]
    assert changes["recording.oddball_codes.17"]["to"] == 83
    assert all(key.startswith("recording.") for key in changes)
    assert run_preset_provenance(project.manifest, effective, recording_id="P01_S1", participant_id="P01") == receipts["P01_S1"]
    assert "recordings.p01_s1.ica_review.exclude" in run_preset_provenance(project.manifest, effective)["changes"]


def test_source_profile_changes_are_scoped_even_when_conditions_overlap(project):
    from Main_App.projects.pipeline_presets import preset_settings_snapshot

    payload = {"schema_version": "1.0", "canonical_conditions": {"faces": {"label": "Faces"}},
               "profiles": {key: {"label": key, "conditions": {"faces": {"onset_code": onset, "oddball_code": 55}},
                                  "boundary_only_onset_codes": []} for key, onset in (("adults", 11), ("children", 12))},
               "recording_assignments": {"P01": "adults", "P02": "children"}, "registration_group_defaults": {}}
    protocol = project.frequency_protocol.with_condition_trigger_maps(payload)
    manifest = {**project.manifest, "event_map": {}, "frequency_protocol": protocol.to_manifest()}
    manifest["tools"] = {"pipeline_preset": {"id": "rifon_spectra", "version": 1, "baseline": preset_settings_snapshot(manifest)}}
    payload["profiles"]["adults"]["conditions"]["faces"]["oddball_code"] = 99
    current = project.frequency_protocol.with_condition_trigger_maps(payload)
    receipts = run_preset_provenance_by_recording(manifest, {"frequency_protocol": current}, {"P01": "P01", "P02": "P02"})
    assert receipts["P01"]["changes"] == {"recording.triggers.conditions.faces.oddball_code": {"from": 55, "to": 99}}
    assert not receipts["P02"]["changes"]
