"""Versioned, application-owned starting points and their descriptive run receipts."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PureWindowsPath

from Main_App.processing.experimental_settings import ICA_KEY, MANUAL_REPAIR_KEY
from Main_App.processing.ica_settings import ICA_DEFAULTS
from Main_App.processing.pipeline_plan import default_pipeline_config, resolve_pipeline_plan
from .experimental_qc_settings import normalize_experimental_qc_settings, normalize_project_experimental_qc_settings
from .frequency_protocol import FrequencyProtocol, FrequencyProtocolError, normalize_frequency_protocol
from .hardware import brain_products_qc_defaults, hardware_supports_calibrated_qc, resolve_hardware
from .preprocessing_settings import normalize_preprocessing_settings


@dataclass(frozen=True)
class PipelinePreset:
    id: str
    name: str
    evidence: str
    inputs: str
    links: tuple[tuple[str, str], ...] = ()
    version: int = 1


_BARNES = (("Barnes et al. (2021)", "https://doi.org/10.3389/fnins.2021.602798"),)
PIPELINE_PRESETS = (
    PipelinePreset("toolbox_defaults", "Toolbox processing defaults",
                   "Toolbox FIR filtering, sampling and standard FFT response measures.",
                   "Uses the selected hardware. Keeps the project's recording, timing, mains frequency and review choices."),
    PipelinePreset("barnes_methods", "Barnes · filter and spectrum",
                   "The Barnes archive validated the 0.1–100 Hz Letswave filter and undoubled FFT within its full workflow.",
                   "Keeps this project's reference, markers, sampling rate and epoch timing. Requires a rate of at least 200 Hz.", _BARNES),
    PipelinePreset("barnes_archive", "Barnes · original trial recordings",
                   "Verified from raw BDF through ordinary Guided Setup and the regional SNR export.",
                   "Released BioSemi trials with marker 255, A/B mapping, 250 Hz sampling and the archive's one-sample correction.", _BARNES),
    PipelinePreset("rifon_spectra", "Rifon Experiment 2 · standard spectrum",
                   "The dedicated replay reproduced 38 spectra using saved ICA and repair decisions. This option applies doubled FFT and standard neighboring-bin metrics.",
                   "Uses your project's timing and artifact decisions. Full Guided Setup replication is pending.",
                   (("Rifon et al.", "https://doi.org/10.1016/j.cortex.2026.01.011"),)),
    PipelinePreset("baker_baseline", "Baker · target-frequency baseline",
                   "The Baker comparison started with reviewed EEG epochs and verified the spectral analysis.",
                   "Applies the Baker neighboring-bin rule to this project's target frequencies.",
                   (("Baker et al.", "https://doi.org/10.1037/emo0001514"),)),
    PipelinePreset("derosa_baseline", "De Rosa · target-frequency baseline",
                   "The De Rosa comparison verified noise subtraction from deposited amplitude spectra.",
                   "Applies the pooled trimmed-noise rule to this project's target frequencies.",
                   (("De Rosa et al.", "https://doi.org/10.1016/j.cortex.2022.01.005"),)),
    PipelinePreset("vandenheever", "Vandenheever · facial expressions",
                   "Candidate for validation against the two 2025 papers.",
                   "Original recordings, review decisions and author reference outputs are needed to qualify a shared recipe.",
                   (("Diverse stimuli", "https://doi.org/10.1016/j.bandc.2025.106338"),
                    ("Anxiety", "https://doi.org/10.1016/j.ijpsycho.2025.113212"))),
)
_BY_ID = {p.id: p for p in PIPELINE_PRESETS}
PRESET_KEY = "pipeline_preset"


def get_preset(preset_id):
    try:
        return _BY_ID[preset_id]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"Unknown processing preset: {preset_id}.") from exc


def has_barnes_sources(manifest):
    from Main_App.validation.barnes_release import BDF_SHA256

    roster = manifest.get("tools", {}).get("trial_recordings") or {}
    if not isinstance(roster, Mapping) or roster.get("version") != 1:
        return False
    rows = roster.get("rows")
    return isinstance(rows, list) and bool(rows) and all(
        isinstance(row, Mapping) and row.get("onset_code") == 255 and isinstance(row.get("source_file"), str)
        and row.get("expected_sha256") and BDF_SHA256.get(PureWindowsPath(row["source_file"]).name.lower()) == row["expected_sha256"]
        for row in rows)


_SCIENTIFIC_FIELDS = (
    "hardware_platform", "electrode_montage", "electrode_mapping_profile", "channel_types", "stim_channel",
    "acquisition_profile", "recording_event_policy",
    "initial_reference", "initial_reference_channels", "drop_reference_channels", "ref_chan1", "ref_chan2",
    "max_chan_idx_keep", "downsample", "high_pass", "low_pass", "line_noise_filter_enabled",
    "line_noise_frequency_hz", "rejection_z", "max_bad_chans", "removed_electrode_detection_mode",
    "manual_removed_electrodes_enabled", "kurtosis_auto_interpolate_all", "onset_epoch", ICA_KEY,
)
_ALIASES = {"downsample": "downsample_rate", "ref_chan1": "ref_channel1", "ref_chan2": "ref_channel2",
            "max_chan_idx_keep": "max_idx_keep", "rejection_z": "reject_thresh", "max_bad_chans": "max_bad_channels_alert_thresh"}
_PIPELINE_QC_FIELDS = ("raw_spectral_screening", "raw_signal_screening_enabled", "kurtosis_screening_enabled",
                       "kurtosis_review_auto_interpolate_extreme", "condition_specific_interpolation_enabled",
                       "interpolation_burden_review_enabled")


def _leaves(fields, prefix=""):
    for key, value in fields.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, Mapping) and value:
            yield from _leaves(value, path)
        else:
            yield path, value


def preset_settings_snapshot(manifest, effective_settings=None):
    """Capture project choices separately from recording-bound decisions and observed file metadata."""
    effective = effective_settings or {}
    merged = dict(manifest.get("preprocessing") or {})
    for key in (*_SCIENTIFIC_FIELDS, "processing_pipeline", MANUAL_REPAIR_KEY,
                "manual_removed_electrodes_by_recording", "manual_removed_electrodes"):
        if key in effective:
            merged[key] = effective[key]
        elif key in _ALIASES and _ALIASES[key] in effective:
            merged[key] = effective[_ALIASES[key]]
    normalized = normalize_preprocessing_settings(merged, allow_legacy_inversion=True)
    settings = {key: normalized[key] for key in _SCIENTIFIC_FIELDS if key in normalized}
    settings["hardware_platform"] = resolve_hardware(normalized).platform
    if "acquisition_profile" in settings:
        # A reviewer may cite a local evidence file. Only the chosen acquisition policy belongs in a result.
        settings["acquisition_profile"] = {key: value for key, value in settings["acquisition_profile"].items()
                                           if key != "label_mapping_evidence"}
    ica = settings.get(ICA_KEY, ICA_DEFAULTS)
    settings[ICA_KEY] = {key: value for key, value in ica.items() if key != "reviews"}
    settings["processing_pipeline"] = resolve_pipeline_plan(normalized).to_config()
    qc = normalize_project_experimental_qc_settings(manifest)
    if "experimental_qc" not in manifest and not hardware_supports_calibrated_qc(normalized):
        qc = brain_products_qc_defaults(qc)
    qc = qc.to_manifest()
    qc.update({key: effective[key] for key in _PIPELINE_QC_FIELDS if key in effective})
    qc = normalize_experimental_qc_settings(qc).to_manifest()
    raw_protocol = effective.get("frequency_protocol", manifest.get("frequency_protocol"))
    protocol = normalize_frequency_protocol(raw_protocol) if raw_protocol is not None else FrequencyProtocol.confirmation_required()
    protocol_data = protocol.canonical_payload()
    # The schema and provenance of an input are distinct from the operator's choices.
    for key in ("version", "expected_analyzed_oddball_cycles_source", "oddball_marker_code_source"):
        protocol_data.pop(key)
    if window := protocol_data.get("analysis_window"):
        window.pop("source_sampling_rates_hz")
        window.pop("target_sampling_rate_hz")  # Already tracked by the effective downsample setting.
    recording = {}
    maps = protocol_data.pop("condition_trigger_maps", {})
    for field, owners in (
        ("manual_electrode_repair", normalized.get(MANUAL_REPAIR_KEY, {})),
        ("ica_review", ica.get("reviews", {})),
        ("oddball_codes", protocol_data.pop("recording_oddball_marker_codes", {})),
        ("trigger_profile", maps.get("recording_assignments", {})),
        ("removed_channels", normalized.get("manual_removed_electrodes_by_recording", {})),
    ):
        for owner, value in owners.items():
            recording.setdefault(owner.casefold(), {})[field] = value
    if protocol.uses_trial_onsets:
        event_map = {}
    else:
        event_map = effective.get("event_id_map", manifest.get("event_map")) or {}
    state = {"preprocessing": settings, "frequency_protocol": protocol_data, "event_map": event_map,
             "experimental_qc": {key: qc[key] for key in _PIPELINE_QC_FIELDS}}
    return {"shared": dict(_leaves(state)), "recordings": recording,
            "participants": {key.casefold(): channels for key, channels in normalized["manual_removed_electrodes"].items()},
            "profiles": maps.get("profiles", {}), "conditions": maps.get("canonical_conditions", {})}


class UnsupportedPipelinePreset(ValueError):
    """The current Toolbox cannot interpret the preset recorded in this project."""


def _valid_baseline(baseline):
    sections = ("shared", "recordings", "participants", "profiles", "conditions")
    if not isinstance(baseline, Mapping) or not all(isinstance(baseline.get(key), Mapping) for key in sections):
        return False
    if "preprocessing.hardware_platform" not in baseline["shared"]:
        return False
    profiles = baseline["profiles"]
    for profile in profiles.values():
        if not isinstance(profile, Mapping) or not isinstance(profile.get("conditions"), Mapping):
            return False
        if not profile["conditions"].keys() <= baseline["conditions"].keys():
            return False
    for recording in baseline["recordings"].values():
        if not isinstance(recording, Mapping):
            return False
        if "trigger_profile" in recording:
            key = recording["trigger_profile"]
            if not isinstance(key, str) or key not in profiles:
                return False
    return True


def _read_receipt(manifest):
    receipt = (manifest.get("tools") or {}).get(PRESET_KEY)
    if receipt is None:
        return None
    preset_id = receipt.get("id") if isinstance(receipt, Mapping) else None
    preset = _BY_ID.get(preset_id) if isinstance(preset_id, str) else None
    if (preset is None or preset_id == "vandenheever" or type(receipt.get("version")) is not int
            or receipt["version"] != preset.version or not _valid_baseline(receipt.get("baseline"))):
        raise UnsupportedPipelinePreset("Unsupported saved preset. Select and apply a new starting point in Guided Setup.")
    return preset, receipt["baseline"]


def _changes(before, after):
    return {key: {"from": before.get(key), "to": after.get(key)} for key in sorted(before.keys() | after.keys())
            if before.get(key) != after.get(key)}


def _recording_choices(snapshot, recording_id, participant_id):
    recording = dict(snapshot["recordings"].get(recording_id.casefold(), {}))
    if "removed_channels" not in recording and participant_id:
        channels = snapshot["participants"].get(participant_id.casefold())
        if channels:
            recording["removed_channels"] = channels
    if profile_id := recording.get("trigger_profile"):
        profile = snapshot["profiles"][profile_id]
        recording["conditions"] = {key: snapshot["conditions"][key] for key in profile["conditions"]}
        recording["triggers"] = profile
    return dict(_leaves(recording, "recording"))


def _provenance(preset, changes):
    return {"id": preset.id, "version": preset.version, "name": preset.name,
            "label": f"Customized from {preset.name}" if changes else preset.name, "changes": changes}


def run_preset_provenance_by_recording(manifest, effective_settings, recording_owners):
    """Compare only a recording's reviews and source markers; normalize shared run settings once per batch."""
    receipt = _read_receipt(manifest)
    if receipt is None:
        return {}
    preset, baseline = receipt
    current = preset_settings_snapshot(manifest, effective_settings)
    shared = _changes(baseline["shared"], current["shared"])
    return {owner: _provenance(preset, {**shared, **_changes(_recording_choices(baseline, owner, participant),
                                                            _recording_choices(current, owner, participant))})
            for owner, participant in recording_owners.items()}


def run_preset_provenance(manifest, effective_settings=None, *, recording_id=None, participant_id=None):
    """Summarize the project's setup, or the choices applicable to a single output."""
    if recording_id is not None:
        return run_preset_provenance_by_recording(manifest, effective_settings,
                                                  {recording_id: participant_id}).get(recording_id)
    receipt = _read_receipt(manifest)
    if receipt is None:
        return None
    preset, baseline = receipt
    current = preset_settings_snapshot(manifest, effective_settings)
    changes = _changes(baseline["shared"], current["shared"])
    for key in ("recordings", "participants", "profiles", "conditions"):
        changes.update(_changes(dict(_leaves(baseline[key], key)), dict(_leaves(current[key], key))))
    return _provenance(preset, changes)


def apply_method_choices(draft, preset_id):
    """Apply the stated stages to a detached draft; project acquisition choices stay in the draft."""
    from Main_App.processing.amplitude_spectrum import UNDOUBLED_SPECTRUM_METHOD
    from Main_App.processing.baker_noise_domain import BAKER_TARGET_METRICS_METHOD
    from Main_App.processing.temporal_filters import FFT_HANN_METHOD
    from Main_App.processing.trimmed_spectral_baseline import DEROSA_TARGET_METRICS_METHOD

    defaults = default_pipeline_config()["methods"]
    if preset_id == "barnes_archive":
        draft.apply_barnes_preset()
        return
    if preset_id == "toolbox_defaults":
        platform = resolve_hardware(draft.preprocessing).platform
        settings = normalize_preprocessing_settings({"hardware_platform": platform})
        fields = ("high_pass", "low_pass", "downsample", "line_noise_filter_enabled")
        protocol = draft.frequency_protocol
        if protocol.uses_trial_onsets:
            # Changing the rate would change the duration of the saved fixed-sample epoch.
            settings["downsample"] = draft.preprocessing["downsample"]
        elif protocol.is_ready and settings["downsample"] != draft.preprocessing["downsample"]:
            try:
                window = protocol.resolve_analysis_window(target_sampling_rate_hz=settings["downsample"],
                                                          source_sampling_rates_hz=())
                window.expected_analyzed_samples(settings["downsample"])
            except FrequencyProtocolError:
                # Respect an existing grid when the nominal default cannot express the selected window.
                settings["downsample"] = draft.preprocessing["downsample"]
        draft.update_preprocessing({field: settings[field] for field in fields})
        stages = {stage: defaults[stage] for stage in ("temporal_filter", "spectrum", "target_metrics")}
    elif preset_id == "barnes_methods":
        draft.update_preprocessing({"high_pass": 0.1, "low_pass": 100.0})
        stages = {"temporal_filter": FFT_HANN_METHOD, "spectrum": UNDOUBLED_SPECTRUM_METHOD}
    elif preset_id == "rifon_spectra":
        stages = {stage: defaults[stage] for stage in ("spectrum", "target_metrics")}
    elif preset_id == "baker_baseline":
        stages = {"target_metrics": BAKER_TARGET_METRICS_METHOD}
    elif preset_id == "derosa_baseline":
        stages = {"target_metrics": DEROSA_TARGET_METRICS_METHOD}
    else:
        raise ValueError("This study does not have a qualified Guided Setup recipe.")
    for stage, method in stages.items():
        draft.select_method(stage, method)
    if preset_id in {"barnes_methods", "toolbox_defaults"}:
        draft.validate_page("filtering")
        draft.validate_page("resampling")
