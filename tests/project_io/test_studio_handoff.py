"""Scientific compatibility is independent of the producer application version."""

from copy import deepcopy
import json

import pytest

from Main_App.projects.fpvs_config_import import FPVSConfigImportError, create_project_from_fpvs_config
from Main_App.projects.studio_handoff import normalize_studio_handoff


@pytest.fixture
def handoff():
    return {
        "format": "fpvs-handoff", "format_version": 2, "kind": "setup",
        "producer": {"application": "FPVS Studio", "version": "2.8.2"},
        "project": {"project_id": "example", "name": "Example"},
        "conditions": [{"condition_id": "faces", "name": "Faces", "trigger_code": 1,
                        "sequence_count": 1, "oddball_cycle_repeats_per_sequence": 146}],
        "protocol": {"base_hz": 6, "oddball_every_n": 5},
        "triggers": {"oddball_trigger_code": 55},
    }


def test_optional_metadata_and_app_releases_do_not_select_new_format(handoff):
    handoff["producer"]["version"] = "99.0.1"
    handoff["metadata"] = {"future_note": {"text": "descriptive only"}}
    original = deepcopy(handoff)
    result = normalize_studio_handoff(handoff)
    assert result == original
    result["metadata"]["future_note"]["text"] = "changed"
    assert handoff == original


@pytest.mark.parametrize("version", [True, "2", 2.0, 1, 3, None])
def test_revision_requires_exact_supported_integer(handoff, version):
    handoff["format_version"] = version
    with pytest.raises(ValueError, match="format revision"):
        normalize_studio_handoff(handoff)


@pytest.mark.parametrize("key", ["format", "kind", "producer", "protocol"])
def test_current_required_envelope_fields_cannot_default(handoff, key):
    del handoff[key]
    with pytest.raises(ValueError):
        normalize_studio_handoff(handoff)


def test_mixed_envelope_rejected(handoff):
    handoff["schema_version"] = "1.2.0"
    with pytest.raises(ValueError, match="cannot mix"):
        normalize_studio_handoff(handoff)


@pytest.mark.parametrize("version", [f"1.{minor}.0" for minor in range(16)])
def test_historical_revision_is_preserved_for_protocol_default_adapter(handoff, version):
    for key in ("format", "format_version", "kind", "producer"):
        del handoff[key]
    handoff["schema_version"] = version
    handoff["participants"] = {"P01": {"removed_electrodes": ["Oz"]}}
    assert normalize_studio_handoff(handoff) == handoff


@pytest.mark.parametrize("version", ["1.16.0", "2.0.0", None, {"version": "1.2.0"}])
def test_unknown_historical_revision_rejected(version):
    with pytest.raises(ValueError, match="Unsupported FPVS config schema"):
        normalize_studio_handoff({"schema_version": version})


@pytest.mark.parametrize("location", ["top", "protocol", "condition", "defaults", "triggers", "project", "session"])
def test_unknown_scientific_fields_rejected(handoff, location):
    target = {"top": handoff, "protocol": handoff["protocol"],
              "condition": handoff["conditions"][0],
              "defaults": handoff.setdefault("condition_defaults", {}),
              "triggers": handoff["triggers"], "project": handoff["project"],
              "session": handoff.setdefault("session", {})}[location]
    target["new_scientific_rule"] = "different"
    with pytest.raises(ValueError, match="Unsupported Studio fields"):
        normalize_studio_handoff(handoff)


def test_equal_condition_rate_is_compatible(handoff):
    handoff["conditions"][0]["base_hz"] = 6.0
    handoff["conditions"][0]["presentation_count"] = 3
    assert normalize_studio_handoff(handoff) == handoff


@pytest.mark.parametrize("identity", [None, "", [], 12])
def test_current_condition_identity_is_required_text(handoff, identity):
    handoff["conditions"][0]["condition_id"] = identity
    with pytest.raises(ValueError, match="condition_id"):
        normalize_studio_handoff(handoff)


def test_current_condition_id_cannot_identify_two_conditions(handoff):
    handoff["conditions"].append({**handoff["conditions"][0], "name": "Other", "trigger_code": 2})
    with pytest.raises(ValueError, match="Duplicate Studio condition_id"):
        normalize_studio_handoff(handoff)


def test_canonical_condition_defaults_and_known_duty_cycles_remain_compatible(handoff):
    handoff["condition_defaults"] = {
        "duty_cycle_mode": "blank_50", "sequence_count": 1,
        "oddball_cycle_repeats_per_sequence": 146, "target_repeats_per_image": 7,
        "presentation_count": 3,
    }
    handoff["conditions"][0]["duty_cycle_mode"] = "sinusoidal"
    assert normalize_studio_handoff(handoff) == handoff


def test_unknown_duty_cycle_cannot_be_silently_ignored(handoff):
    handoff["conditions"][0]["duty_cycle_mode"] = "new-timing"
    with pytest.raises(ValueError, match="duty-cycle"):
        normalize_studio_handoff(handoff)


@pytest.mark.parametrize("value", [3, float("nan"), float("inf"), True])
def test_changed_or_malformed_condition_rate_rejected(handoff, value):
    handoff["conditions"][0]["base_hz"] = value
    with pytest.raises(ValueError, match="frequenc"):
        normalize_studio_handoff(handoff)


@pytest.mark.parametrize("location", ["conditions", "condition_defaults"])
def test_explicit_duration_requires_supported_window_semantics(handoff, location):
    target = handoff[location][0] if location == "conditions" else handoff.setdefault(location, {})
    target["stream_duration_seconds"] = 120
    with pytest.raises(ValueError, match="stream-duration overrides"):
        normalize_studio_handoff(handoff)


@pytest.mark.parametrize("value", [0, True, 1.5, "3"])
def test_occurrence_counts_are_strict(handoff, value):
    handoff["conditions"][0]["presentation_count"] = value
    with pytest.raises(ValueError, match="positive integer"):
        normalize_studio_handoff(handoff)


@pytest.mark.parametrize("kind", ["masking", "catch", "ab"])
def test_unsupported_scientific_designs_have_specific_errors(handoff, kind):
    if kind == "masking":
        handoff["condition_modifiers"] = [{"masking": {"variant": "forward"}}]
    elif kind == "catch":
        handoff["conditions"][0]["masking_catch"] = True
    else:
        handoff["experiment_category"] = "attentional_blink"
    with pytest.raises(ValueError, match="masking/catch|experiment category"):
        normalize_studio_handoff(handoff)


@pytest.mark.parametrize("field,value", [("project_title", "Other"), ("event_map", {"Faces": 2}),
                                        ("event_map", {"Faces": True}), ("event_map", {"Faces": 1.0}),
                                        ("oddball_trigger_code", 88), ("oddball_trigger_code", 55.0)])
def test_redundant_toolbox_summary_cannot_disagree(handoff, field, value):
    handoff["toolbox"] = {field: value}
    with pytest.raises(ValueError, match="conflicts"):
        normalize_studio_handoff(handoff)


@pytest.mark.parametrize("policy,blocks,resumed,valid", [
    ("unknown", [["a", "b"]], False, False),
    ("pooled_no_adjacent", [["a", "a"]], False, True),
    ("pooled_no_adjacent", [["a", "b"], ["a"]], False, False),
    ("pooled_no_adjacent", [["a", "b", "b"]], False, False),
    ("randomized_blocks", [["a"], ["a"]], False, True),
    ("randomized_blocks", [["a", "b"], ["a"]], False, True),
    ("randomized_blocks", [["a", "b", "a"]], False, False),
    ("randomized_blocks", [["a", "b"], ["b", "a"]], False, False),
    ("randomized_blocks", [["a"], ["b", "a"], ["b"]], False, False),
    ("randomized_blocks", [["a"], ["b", "a"], ["b"]], True, True),
    ("randomized_blocks", [["a"], ["b"], ["a"]], True, False),
])
def test_completed_order_respects_block_boundaries_and_partial_restarts(policy, blocks, resumed, valid):
    from Main_App.projects.studio_handoff import validate_studio_run_order

    runs = []
    for block, order in enumerate(blocks):
        for within, key in enumerate(order):
            runs.append(dict(global_order_index=len(runs), block_index=block, index_within_block=within,
                             run_id=f"r{len(runs)}", condition_id=key, condition_name=key, random_seed=1))
    payload = dict(session_id="continuation-test" if resumed else "session-1", session_seed=1,
                   source_run_dir="runs/one", refresh_hz=60.0, ordering_policy=policy,
                   block_orders=blocks, ordered_runs=runs)
    if valid:
        validate_studio_run_order(runs, payload, check_positions=True)
    else:
        with pytest.raises(ValueError, match="block|adjacent|ordering"):
            validate_studio_run_order(runs, payload, check_positions=True)


def _completion(handoff):
    handoff["kind"] = "completed_session"
    completed = {
        "session_id": "session-1", "execution_id": "execution-1", "participant_number": "007",
        "participant_session_number": 2, "manual_removed_electrodes": ["Oz"],
        "ordered_runs": [{"run_id": "run-1", "condition_id": "faces", "condition_name": "Faces"}],
    }
    completed["acquisition_evidence"] = {
        "schema_version": "1.0", "state": "completed", "project_id": "example",
        "contract_status": "candidate_receiver_validation_pending",
        "session_id": "session-1", "execution_id": "execution-1", "participant_number": "007",
        "participant_session_number": 2,
        "recording": {"schema_version": 1, "selected_backend": "serial", "effective_backend": "serial"},
        "runs": [{"run_id": "run-1", "state": "completed", "condition_id": "faces", "condition_name": "Faces"}],
    }
    handoff["completed_session"] = completed
    return completed


@pytest.mark.parametrize("change", [
    "condition", "position", "boolean", "missing", "truncated", "structure", "visit_bool",
])
def test_completed_run_order_must_agree_with_saved_blocks(handoff, change):
    completed = _completion(handoff)
    completed.update(block_orders=[["faces"]], ordering_policy="pooled_no_adjacent")
    run = completed["ordered_runs"][0]
    run.update(global_order_index=0, block_index=0, index_within_block=0)
    normalize_studio_handoff(handoff)
    if change == "condition":
        completed["block_orders"] = [["other"]]
    elif change == "position":
        run["index_within_block"] = 1
    elif change == "boolean":
        run["block_index"] = False
    elif change == "missing":
        del completed["block_orders"]
    elif change == "truncated":
        completed["block_orders"].append(["faces"])
    elif change == "structure":
        completed["block_orders"] = ["faces"]
    else:
        completed["participant_session_number"] = 1
        completed["acquisition_evidence"]["participant_session_number"] = True
    with pytest.raises(ValueError, match="block|participant_session_number"):
        normalize_studio_handoff(handoff)


@pytest.mark.parametrize("electrodes", [None, [], ["Oz", "P9"]])
def test_completed_identity_and_electrode_states_are_preserved_unbound(handoff, electrodes):
    completed = _completion(handoff)
    completed["manual_removed_electrodes"] = electrodes
    result = normalize_studio_handoff(handoff)
    assert result["completed_session"]["participant_number"] == "007"
    assert result["completed_session"]["manual_removed_electrodes"] == electrodes
    assert "participants" not in result


def test_studio_summary_without_a_marker_log_keeps_the_plan_unbound(handoff):
    completed = _completion(handoff)
    completed["ordered_runs"][0]["trigger_events"] = [
        {"frame_index": 0, "code": 1, "label": "condition_start"},
        {"frame_index": 40, "code": 55, "label": "oddball_onset"},
    ]
    run = completed["acquisition_evidence"]["runs"][0]
    run.update(code_map=[], planned_event_count=0, attempted_events=[])
    assert normalize_studio_handoff(handoff) == handoff


def test_image_marker_plans_still_have_to_match_without_a_sender_log(handoff):
    handoff["conditions"][0]["oddball_cycle_repeats_per_sequence"] = 1
    handoff["toolbox"] = {"image_markers": {"schema_version": 1, "mode": "standard", "fixation_lead_in_code": 101}}
    completed = _completion(handoff)
    del completed["acquisition_evidence"]
    planned = completed["ordered_runs"][0]
    events = planned["trigger_events"] = [
        {"frame_index": 0, "code": 1, "label": "condition_start"},
        {"frame_index": 40, "code": 55, "label": "oddball_onset"},
    ]
    planned["image_marker_evidence"] = {
        "format_version": 2, "analysis_view": "condition_starts_and_oddballs",
        "trigger_events": [{"frame_index": -120, "code": 101, "label": "fixation_lead_in"}, *deepcopy(events)],
    }
    assert normalize_studio_handoff(handoff) == handoff
    completed["refresh_hz"] = 60
    handoff["presentation"] = {"pre_stream_fixation_seconds": 2}
    assert normalize_studio_handoff(handoff) == handoff
    handoff["conditions"][0]["presentation"] = {"pre_stream_fixation_seconds": 0.01}
    with pytest.raises(ValueError, match="fixation lead-in"):
        normalize_studio_handoff(handoff)
    planned["image_marker_evidence"]["trigger_events"][0]["frame_index"] = -1
    assert normalize_studio_handoff(handoff) == handoff
    events[-1]["frame_index"] += 1
    with pytest.raises(ValueError, match="marker"):
        normalize_studio_handoff(handoff)


@pytest.mark.parametrize("fault", [
    None, "failed", "order", "transport", "count", "projection", "boolean frame", "unknown version",
    "code map", "missing extension", "missing base", "setup code", "callback", "identity", "missing plan",
    "shifted base", "next offset", "next gap", "next overlap",
    "plan only", "plan base code", "plan missing base", "plan shifted base", "plan short",
    "plan wrong start", "plan wrong oddball", "plan wrong mode", "plan reversed", "plan condition",
])
def test_completed_image_markers_must_support_the_analysis_list(handoff, fault):
    handoff["conditions"][0]["oddball_cycle_repeats_per_sequence"] = 2
    settings = {"schema_version": 1, "mode": "every_image", "base_codes": {"faces": 20}}
    handoff["toolbox"] = {"image_markers": settings}
    completed = _completion(handoff)
    completed["refresh_hz"] = 60.02
    planned, run = completed["ordered_runs"][0], completed["acquisition_evidence"]["runs"][0]
    codes = {"condition_start": 1, "base_onset": 20, "oddball_onset": 55}
    plan = []
    for i in range(10):
        role = "condition_start" if not i else "oddball_onset" if (i + 1) % 5 == 0 else "base_onset"
        plan.append({"frame_index": 10 * i, "code": codes[role], "label": role})
    attempts = [dict(row, trigger_index=i + 11, backend_name="serial", status="sent", time_s=i / 6)
                for i, row in enumerate(plan)]
    mapping = [{"label": k, "code": v} for k, v in codes.items()]
    full = dict(run, code_map=mapping, attempted_events=attempts, planned_event_count=10)
    ext = {"format_version": 1, "analysis_view": "condition_starts_and_oddballs",
           "trigger_events": plan, "acquisition_run": full}
    planned.update(image_marker_evidence=ext, trigger_events=[dict(plan[i]) for i in (0, 4, 9)])
    run.update(code_map=mapping[::2], planned_event_count=3, attempted_events=[
        dict(attempts[i], trigger_index=n + 11) for n, i in enumerate((0, 4, 9))
    ])
    if fault is None:
        assert normalize_studio_handoff(handoff) == handoff
        return
    if fault.startswith("plan "):
        del completed["acquisition_evidence"]
        del ext["acquisition_run"]
        if fault == "plan only":
            assert normalize_studio_handoff(handoff) == handoff
            return
        if fault == "plan base code":
            plan[1]["code"] = 55
        elif fault == "plan missing base":
            plan.pop(2)
        elif fault == "plan shifted base":
            plan[1]["frame_index"] += 1
        elif fault == "plan short":
            del plan[-5:]
            planned["trigger_events"].pop()
        elif fault == "plan wrong start":
            plan[0]["code"] = planned["trigger_events"][0]["code"] = 20
        elif fault == "plan wrong oddball":
            plan[4]["frame_index"] = planned["trigger_events"][1]["frame_index"] = 41
        elif fault == "plan wrong mode":
            settings["mode"] = "standard"
        elif fault == "plan reversed":
            del completed["refresh_hz"]
            plan[1], plan[2] = plan[2], plan[1]
        elif fault == "plan condition":
            planned["condition_name"] = "Different"
    elif fault.startswith("next"):
        other = deepcopy(planned)
        receipt = deepcopy(run)
        other_full = other["image_marker_evidence"]["acquisition_run"]
        other["run_id"] = receipt["run_id"] = other_full["run_id"] = "next"
        # The complete run had ten submissions, only three are analysis anchors.
        for event in receipt["attempted_events"] + other_full["attempted_events"]:
            event["trigger_index"] += {"next offset": 10, "next gap": 11, "next overlap": 3}[fault]
        completed["ordered_runs"].append(other)
        completed["acquisition_evidence"]["runs"].append(receipt)
        if fault == "next offset":
            assert normalize_studio_handoff(handoff) == handoff
            return
    elif fault == "failed":
        attempts[1]["status"] = "error"
    elif fault == "order":
        attempts[2]["trigger_index"] -= 1
    elif fault == "transport":
        attempts[1]["backend_name"] = "unicorn_udp"
    elif fault == "count":
        full["planned_event_count"] = 9
    elif fault == "projection":
        plan[4]["frame_index"] = attempts[4]["frame_index"] = 41
    elif fault == "shifted base":
        plan[1]["frame_index"] = attempts[1]["frame_index"] = 11
    elif fault == "boolean frame":
        plan[0]["frame_index"] = False
    elif fault == "unknown version":
        ext["format_version"] = True
    elif fault == "code map":
        mapping[1]["code"] = 55
    elif fault == "missing extension":
        del planned["image_marker_evidence"]
    elif fault == "missing plan":
        del planned["trigger_events"]
    elif fault == "missing base":
        plan.pop(2)
        attempts.pop(2)
        for event in attempts[2:]:
            event["trigger_index"] -= 1
        full["planned_event_count"] -= 1
    elif fault == "setup code":
        settings["base_codes"]["faces"] = 1
    elif fault == "callback":
        attempts[4]["time_s"] += 0.01
    else:
        full["run_id"] = "other"
    with pytest.raises(ValueError, match="marker"):
        normalize_studio_handoff(handoff)


@pytest.mark.parametrize("partial", [
    {"planned_event_count": False}, {"planned_event_count": 2}, {"attempted_events": [{}]},
    {"code_map": [{"code": 1, "label": "condition_start"}]}, {"completed_frames": 0},
])
def test_partial_marker_logs_are_not_historical_summaries(handoff, partial):
    run = _completion(handoff)["acquisition_evidence"]["runs"][0]
    run.update(code_map=[], planned_event_count=0, attempted_events=[])
    run.update(partial)
    with pytest.raises(ValueError, match="marker"):
        normalize_studio_handoff(handoff)


def test_active_three_retains_its_serial_transport(handoff):
    completed = _completion(handoff)
    handoff["recording"] = {"recording_backend": "biosemi_active_three"}
    completed["acquisition_evidence"]["recording"]["selected_backend"] = "biosemi_active_three"
    assert normalize_studio_handoff(handoff) == handoff


@pytest.mark.parametrize("field", ["name", "trigger_code"])
def test_completed_condition_with_missing_metadata_is_a_compatibility_error(handoff, field):
    _completion(handoff)
    del handoff["conditions"][0][field]
    with pytest.raises(ValueError, match=field):
        normalize_studio_handoff(handoff)


@pytest.mark.parametrize("value", [0, 256, "2", True])
def test_current_setup_requires_byte_codes_for_condition_and_oddball(handoff, value):
    for row, field in ((handoff["conditions"][0], "trigger_code"), (handoff["triggers"], "oddball_trigger_code")):
        original = row[field]
        row[field] = value
        with pytest.raises(ValueError, match="1 to 255"):
            normalize_studio_handoff(handoff)
        row[field] = original


@pytest.mark.parametrize("source", ["setup", "completed", "completed_snapshot_only"])
@pytest.mark.parametrize(("backend", "settings", "diagnostic"), [
    ("egi_din", {"egi_parallel_address": 0x378, "egi_pulse_width_ms": 10}, "verify_egi_din"),
    ("ant_mylab_ttl", {"ant_parallel_address": 0x378, "ant_pulse_width_ms": 8, "ant_sampling_rate_hz": 512},
     "verify_ant_ttl"),
])
def test_wired_handoff_directs_operator_to_marker_inspection_before_project_creation(
    handoff, tmp_path, source, backend, settings, diagnostic,
):
    if source != "completed_snapshot_only":
        handoff["recording"] = {"recording_backend": backend, **settings}
    if source != "setup":
        snapshot = _completion(handoff)["acquisition_evidence"]["recording"]
        snapshot.update(selected_backend=backend, effective_backend=backend)
    path = tmp_path / "session.fpvsconfig"
    path.write_text(json.dumps(handoff), encoding="utf-8")
    projects = tmp_path / "projects"
    with pytest.raises(FPVSConfigImportError, match=rf"Main_App\.io\.{diagnostic} --help"):
        create_project_from_fpvs_config(projects, path)
    assert not projects.exists()


def test_saved_egi_transport_choices_do_not_override_active_recorder(handoff):
    from Main_App.projects.studio_handoff import studio_recording_selection

    handoff["recording"] = {
        "recording_backend": "serial", "electrode_montage": "biosemi64",
        "egi_parallel_address": 0x378, "egi_pulse_width_ms": 10,
    }
    selection = studio_recording_selection(normalize_studio_handoff(handoff))
    assert (selection.platform, selection.montage) == ("biosemi", "biosemi64")


@pytest.mark.parametrize("selected,field,changed", [
    ("brainproducts_triggerbox", "brainproducts_sampling_rate_hz", 1000),
    ("brainproducts_triggerbox", "brainproducts_sampling_rate_hz", 500.0),
    ("brainproducts_triggerbox", "brainproducts_amplifier", "liveamp"),
    ("brainproducts_triggerbox", "trigger_pulse_width_ms", 7),
    ("brainproducts_parallel", "trigger_pulse_width_ms", True),
    ("brainproducts_parallel", "parallel_port_address", 0xD010),
    ("brainproducts_parallel", "brainproducts_amplifier", "brainamp"),
])
def test_brain_products_capture_must_match_launch_settings(handoff, selected, field, changed):
    from Main_App.projects.studio_handoff import studio_recording_selection

    handoff["recording"] = {
        "recording_backend": selected, "brainproducts_sampling_rate_hz": 500,
        "brainproducts_amplifier": "actichamp", "brainproducts_parallel_address": 0x378,
    }
    captured = _completion(handoff)["acquisition_evidence"]["recording"]
    captured.update(selected_backend=selected, effective_backend=selected)
    normalize_studio_handoff(handoff)  # Historical captures can omit hardware details.
    captured[field] = changed
    with pytest.raises(ValueError, match="Brain Products"):
        normalize_studio_handoff(handoff)
    with pytest.raises(ValueError, match="Brain Products"):
        studio_recording_selection(handoff, as_run=captured)


@pytest.mark.parametrize("run_montage", [None, "brainproducts_acticap_gacs_64"])
def test_named_cap_requires_matching_recorded_session_evidence(handoff, run_montage):
    completed = _completion(handoff)
    backend = "brainproducts_triggerbox"
    handoff["recording"] = {"recording_backend": backend, "electrode_montage": "brainproducts_acticap_gacs_128"}
    captured = completed["acquisition_evidence"]["recording"]
    captured.update(selected_backend=backend, effective_backend=backend, electrode_montage=run_montage)
    with pytest.raises(ValueError, match="montage conflicts"):
        normalize_studio_handoff(handoff)


def test_explicit_unicorn_selection_uses_factory_mapping_and_retains_native_policy(handoff):
    from Main_App.projects.studio_handoff import studio_recording_selection

    handoff["recording"] = {"recording_backend": "unicorn_udp", "electrode_montage": "unicorn8"}
    choice = studio_recording_selection(normalize_studio_handoff(handoff))
    settings = choice.apply({})
    assert settings["hardware_platform"] == "unicorn" and settings["hardware_confirmed"]
    assert settings["hardware_selection_source"] == "fpvs_studio_import"
    assert settings["electrode_mapping_profile"] == "unicorn_factory_v1"
    assert settings["acquisition_profile"]["source_to_canonical"]["EEG 8"] == "PO8"
    assert settings["downsample"] == 250
    del handoff["recording"]["electrode_montage"]
    assert studio_recording_selection(normalize_studio_handoff(handoff)) is None


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("field, value", [
    ("event_decoder_id", "biosemi_edge"), ("event_decoder_id", "explicit_annotations"),
    ("reference_policy", "biosemi_exg_pair_then_average"), ("id", "biosemi_active_two_64"),
    ("montage_id", "biosemi64"), ("montage_version", "9.0"), ("source_to_canonical", None),
])
def test_matching_profiles_cannot_mislabel_a_historical_unicorn_capture(field, value, legacy):
    from pathlib import Path

    source = Path(__file__).parents[1] / "fixtures/studio_handoff/v2-completed-unicorn.fpvsconfig"
    data = json.loads(source.read_bytes())
    if legacy:
        for key in ("format", "format_version", "kind", "metadata"):
            data.pop(key)
        data["schema_version"] = "1.13.0"
    evidence = data["completed_session"]["acquisition_evidence"]
    for owner in (data["recording"], data["toolbox"], evidence, evidence["recording"]):
        profile = owner["acquisition_profile"]
        if field == "source_to_canonical":
            mapping = profile[field]
            mapping["EEG 2"], mapping["EEG 7"] = mapping["EEG 7"], mapping["EEG 2"]
        else:
            profile[field] = value
    with pytest.raises(ValueError, match="profile|mapping|montage"):
        normalize_studio_handoff(data)


@pytest.mark.parametrize("include_recording_profile", [True, False])
def test_unicorn_setup_rejects_conflicting_channels_in_toolbox_summary(tmp_path, include_recording_profile):
    from pathlib import Path

    source = Path(__file__).parents[1] / "fixtures/studio_handoff/v2-completed-unicorn.fpvsconfig"
    setup = json.loads(source.read_bytes())
    setup["kind"] = "setup"
    del setup["completed_session"]
    setup["recording"]["electrode_montage"] = "unicorn8"
    if not include_recording_profile:
        del setup["recording"]["acquisition_profile"]
    mapping = setup["toolbox"]["acquisition_profile"]["source_to_canonical"]
    mapping["EEG 1"], mapping["EEG 7"] = mapping["EEG 7"], mapping["EEG 1"]
    file = tmp_path / "study.fpvsconfig"
    file.write_text(json.dumps(setup), encoding="utf-8")
    with pytest.raises(FPVSConfigImportError, match="channel mapping conflicts"):
        create_project_from_fpvs_config(tmp_path / "projects", file)
    assert not (tmp_path / "projects").exists()


@pytest.mark.parametrize("backend,platform", [
    ("biosemi_active_three", "biosemi_active_three"),
    ("brainproducts_triggerbox", "brain_products"),
    ("brainproducts_parallel", "brain_products"),
])
def test_operator_selected_recorded_coordinates_carry_recorder_without_substituting_a_cap(handoff, backend, platform):
    from Main_App.projects.studio_handoff import studio_recording_selection

    handoff["recording"] = {"recording_backend": backend, "electrode_montage": "recorded"}
    settings = studio_recording_selection(normalize_studio_handoff(handoff)).apply({})
    assert (settings["hardware_platform"], settings["electrode_montage"]) == (platform, "recorded")


@pytest.mark.parametrize("failure", ["project_backend", "transport", "profile"])
def test_acquisition_hardware_declarations_must_agree(handoff, failure):
    evidence = _completion(handoff)["acquisition_evidence"]
    if failure == "project_backend":
        handoff["recording"] = {"recording_backend": "unicorn_udp"}
    elif failure == "transport":
        evidence["recording"]["effective_backend"] = "unicorn_udp"
    else:
        evidence["acquisition_profile"] = {"id": "first"}
        evidence["recording"]["acquisition_profile"] = {"id": "second"}
    with pytest.raises(ValueError, match="conflict"):
        normalize_studio_handoff(handoff)


@pytest.mark.parametrize("field,value", [("session_id", "wrong"), ("execution_id", "wrong"),
    ("participant_number", "P007"), ("participant_session_number", 1), ("project_id", "other"),
    ("state", "interrupted"), ("export_error", "failed"), ("schema_version", "2.0")])
def test_completed_acquisition_mismatches_rejected(handoff, field, value):
    completed = _completion(handoff)
    completed["acquisition_evidence"][field] = value
    with pytest.raises(ValueError):
        normalize_studio_handoff(handoff)


@pytest.mark.parametrize("field,value", [("participant_number", 7), ("participant_session_number", True),
    ("manual_removed_electrodes", "Oz"), ("manual_removed_electrodes", [""])])
def test_malformed_completed_identity_and_electrodes_rejected(handoff, field, value):
    completed = _completion(handoff)
    completed[field] = value
    with pytest.raises(ValueError):
        normalize_studio_handoff(handoff)


@pytest.mark.parametrize("failure", ["missing", "unfinished", "wrong_order", "wrong_condition", "pilot"])
def test_completed_run_evidence_must_agree(handoff, failure):
    completed = _completion(handoff)
    evidence = completed["acquisition_evidence"]
    if failure == "missing":
        evidence["runs"] = []
    elif failure == "unfinished":
        evidence["runs"][0]["state"] = "started"
    elif failure == "wrong_order":
        completed["ordered_runs"][0]["run_id"] = "other"
    elif failure == "wrong_condition":
        evidence["runs"][0]["condition_name"] = "Other"
    else:
        evidence["recording"]["effective_backend"] = "null"
    with pytest.raises(ValueError):
        normalize_studio_handoff(handoff)


def test_setup_and_completed_kinds_require_matching_content(handoff):
    handoff["kind"] = "completed_session"
    with pytest.raises(ValueError, match="kind must agree"):
        normalize_studio_handoff(handoff)
    _completion(handoff)
    handoff["kind"] = "setup"
    with pytest.raises(ValueError, match="kind must agree"):
        normalize_studio_handoff(handoff)
