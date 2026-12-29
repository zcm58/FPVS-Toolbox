"""Stable Studio handoff boundary for Toolbox's supported scientific subset.

Application releases are provenance, not format revisions. Historical envelopes
are admitted here once; numerical protocol validation stays with its owner.
Authoring/runtime details are retained as evidence, never interpreted as EEG.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from functools import lru_cache
from math import ceil, floor, isclose, isfinite
from typing import Any

from Main_App.io.studio_acquisition_evidence import STUDIO_SESSION_MARKERS, validate_session_markers
from Main_App.projects.hardware import (
    ACTICAP_GACS_64, ACTICAP_GACS_128, BIOSEMI128_MONTAGE, UNICORN_FACTORY_MAPPING_PROFILE,
    confirm_hardware_selection, supported_electrode_montages, unicorn_acquisition_profile,
)

HANDOFF_FORMAT = "fpvs-handoff"
HANDOFF_FORMAT_VERSION = 2
LEGACY_CONFIG_VERSIONS = tuple(f"1.{minor}.0" for minor in range(16))

_TOP_FIELDS = frozenset({
    "format", "format_version", "kind", "metadata", "producer", "experiment_category",
    "project", "conditions", "condition_defaults", "stimulus_sets", "task_modules",
    "condition_modifiers", "task_assets", "display", "presentation", "recording",
    "protocol", "session", "triggers", "toolbox", "stimulus_provenance", "completed_session",
})
_CONDITION_FIELDS = frozenset({
    "condition_id", "name", "trigger_code", "base_stimulus_set_id", "oddball_stimulus_set_id",
    "t2_stimulus_set_id", "isi_stimulus_set_id", "attentional_blink", "stimulus_variant",
    "sequence_count", "oddball_cycle_repeats_per_sequence", "base_hz", "stream_duration_seconds",
    "presentation_count", "duty_cycle_mode", "order_index", "instructions", "presentation",
    "pre_task_bindings", "post_task_bindings", "masking_catch",
})
_TRIGGER_FIELDS = frozenset({
    "backend", "enabled", "serial_port", "baudrate", "oddball_trigger_code",
    "allow_nonstandard_oddball_trigger_code", "pulse_width_ms", "reset_code", "reset_delay_ms",
})
_DEFAULT_FIELDS = frozenset({
    "duty_cycle_mode", "sequence_count", "oddball_cycle_repeats_per_sequence",
    "stream_duration_seconds", "presentation_count", "target_repeats_per_image",
})
_COMPLETED_FIELDS = frozenset({
    "session_id", "session_seed", "randomization_mode", "randomization_modes",
    "randomization_seeds", "randomization_algorithm_version", "ordering_policy", "refresh_hz",
    "block_orders", "source_run_dir", "ordered_runs", "execution_id", "participant_number",
    "participant_session_number", "acquisition_evidence", "manual_removed_electrodes",
})
_PROJECT_FIELDS = frozenset({
    "project_id", "name", "template_id", "description", "allow_repeated_participant_sessions",
    "demographics_questions",
})
_SESSION_FIELDS = frozenset({
    "block_count", "session_seed", "randomization_mode", "randomization_modes", "stimulus_seed",
    "fixation_seed", "saved_condition_order", "condition_ordering", "randomize_conditions_per_block",
    "randomize_across_blocks", "inter_condition_mode", "inter_condition_break_seconds",
    "continue_key", "show_condition_title_on_screen",
})
_RECORDING_FIELDS = frozenset({
    "recording_backend", "unicorn_udp_port", "brainproducts_serial_port", "brainproducts_parallel_address",
    "brainproducts_pulse_width_ms", "brainproducts_amplifier", "brainproducts_sampling_rate_hz",
    "egi_parallel_address", "egi_pulse_width_ms",
    "ant_parallel_address", "ant_pulse_width_ms", "ant_sampling_rate_hz",
    "acquisition_profile", "electrode_montage",
})
STUDIO_RECORDER_PLATFORMS = {
    "serial": "biosemi", "biosemi_active_three": "biosemi_active_three",
    "brainproducts_triggerbox": "brain_products", "brainproducts_parallel": "brain_products",
    "unicorn_udp": "unicorn",
}
STUDIO_MARKER_DIAGNOSTICS = {
    "ant_mylab_ttl": (
        "To verify ANT wired TTL markers, open the original eego .cnt with the source diagnostic. "
        "Run python -m Main_App.io.verify_ant_ttl --help in the Toolbox source environment."
    ),
    "egi_din": (
        "EGI wired DIN supports marker verification only. To inspect the saved Net Station .mff, "
        "run python -m Main_App.io.verify_egi_din --help in the Toolbox source environment."
    ),
}
_STUDIO_MONTAGES = {
    "biosemi": ("biosemi64",), "biosemi_active_three": ("recorded", BIOSEMI128_MONTAGE),
    "brain_products": ("recorded", ACTICAP_GACS_64, ACTICAP_GACS_128), "unicorn": ("unicorn8",),
}
_EFFECTIVE_BACKENDS = {
    "serial": "serial", "biosemi_active_three": "serial",
    "brainproducts_triggerbox": "brainproducts_triggerbox",
    "brainproducts_parallel": "brainproducts_parallel", "unicorn_udp": "unicorn_udp",
}


@dataclass(frozen=True)
class StudioRecordingSelection:
    platform: str
    montage: str

    @property
    def label(self) -> str:
        return dict(supported_electrode_montages(self.platform))[self.montage]

    def apply(self, settings: Mapping[str, Any]) -> dict[str, Any]:
        result = confirm_hardware_selection(settings, self.platform, confirmed_change=True, source="fpvs_studio_import")
        result["electrode_montage"] = self.montage
        if self.platform == "unicorn":
            result["electrode_mapping_profile"] = UNICORN_FACTORY_MAPPING_PROFILE
            result["acquisition_profile"] = unicorn_acquisition_profile(result)
        return result

    def matches(self, settings: Mapping[str, Any]) -> bool:
        return (settings.get("hardware_platform") == self.platform and settings.get("electrode_montage") == self.montage
                and (self.platform != "unicorn" or settings.get("electrode_mapping_profile") == UNICORN_FACTORY_MAPPING_PROFILE))


def _explicit_recording(recording: Mapping[str, Any], backend_key: str) -> StudioRecordingSelection | None:
    recording = _object(recording, "recording declaration")
    montage = recording.get("electrode_montage")
    profile = recording.get("acquisition_profile")
    if montage is None and profile is None:
        return None
    backend = _recording_backend(recording.get(backend_key), backend_key)
    platform = STUDIO_RECORDER_PLATFORMS[backend]
    _validate_selected_profile(backend, profile)
    if montage is None:
        return None  # A profile cannot stand in for an explicit cap selection.
    if montage not in _STUDIO_MONTAGES[platform]:
        raise ValueError(f"Unsupported Studio electrode montage {montage!r} for recorder {backend!r}.")
    return StudioRecordingSelection(platform, montage)


@lru_cache(maxsize=16)
def _registered_contract(identity: tuple[tuple[str, str], ...]):
    """Reuse only the frozen registry definitions, never a visit's wiring or review."""
    from Main_App.io.acquisition_profiles import resolve_acquisition_contract

    return resolve_acquisition_contract({"acquisition_profile": dict(identity)})


def _validate_selected_profile(backend: str, value: Any) -> None:
    if value is None:
        return
    from Main_App.io.acquisition_profiles import UNICORN_FACTORY_RECORDED_LABEL_MAP

    profile = _object(value, "acquisition_profile")
    if profile.get("montage_id") not in _STUDIO_MONTAGES[STUDIO_RECORDER_PLATFORMS[backend]]:
        raise ValueError("Studio electrode montage conflicts with its acquisition profile.")
    # Studio records declared wiring. Keep that evidence separate from the
    # verified label policy that Toolbox applies to an explicit selection.
    identity = {k: v for k, v in profile.items() if k not in ("source_to_canonical", "label_mapping_evidence")}
    try:
        if not all(isinstance(k, str) and isinstance(v, str) for k, v in identity.items()):
            raise ValueError("Acquisition profile identifiers must be text.")
        contract = _registered_contract(tuple(sorted(identity.items())))
    except ValueError as exc:
        raise ValueError(f"Invalid Studio acquisition profile. {exc}") from exc
    if backend == "unicorn_udp" and contract.event_decoder.id != "unicorn_sample":
        raise ValueError("Studio's Unicorn profile requires the sample-wise decoder.")
    mapping = profile.get("source_to_canonical")
    if mapping is not None:
        expected = UNICORN_FACTORY_RECORDED_LABEL_MAP if backend == "unicorn_udp" else dict(contract.source_to_canonical_items)
        if mapping != expected:
            raise ValueError("Studio channel mapping conflicts with the recorder's factory montage.")


def _validate_brain_products_capture(
    selected: str, declared: Mapping[str, Any], captured: Mapping[str, Any],
) -> None:
    """Compare launch settings only. A saved EEG file can have a different sample rate."""
    if selected not in ("brainproducts_triggerbox", "brainproducts_parallel"):
        return
    parallel = selected == "brainproducts_parallel"
    amplifier = declared.get("brainproducts_amplifier")
    actual = captured.get("brainproducts_amplifier")
    supported = ("actichamp",) if parallel else ("actichamp", "brainamp", "liveamp")
    if (any(a is not None and a not in supported for a in (amplifier, actual))
            or (amplifier is not None and actual is not None and amplifier != actual)):
        raise ValueError("Studio Brain Products amplifier conflicts with the recording snapshot.")
    # The 10 ms Studio default applies to a recording declaration, never to
    # the protocol-only setup shared across different visits in a study.
    checks = [
        ("sampling rate", declared.get("brainproducts_sampling_rate_hz"),
         captured.get("brainproducts_sampling_rate_hz"), None),
        ("pulse width", declared.get("brainproducts_pulse_width_ms", 10 if declared else None),
         captured.get("trigger_pulse_width_ms"), 1000),
    ]
    if parallel:
        checks.append(("parallel address", declared.get("brainproducts_parallel_address"),
                       captured.get("parallel_port_address"), 65535))
    for field, saved, observed, maximum in checks:
        for value in (saved, observed):
            if value is not None and (type(value) is not int or value < 1 or (maximum and value > maximum)):
                raise ValueError(f"Invalid Brain Products {field} in Studio recording evidence.")
        if saved is not None and observed is not None and saved != observed:
            raise ValueError(f"Studio Brain Products {field} conflicts with the recording snapshot.")


def studio_recording_selection(
    setup: Mapping[str, Any], *, as_run: Mapping[str, Any] | None = None,
) -> StudioRecordingSelection | None:
    """Use explicit pairs only; a completed visit needs its captured recording declaration."""
    if setup.get("format") != HANDOFF_FORMAT:
        return None
    recording = _object(setup.get("recording") or {}, "recording")
    declared = _explicit_recording(recording, "recording_backend")
    summary_profile = _object(setup.get("toolbox") or {}, "toolbox").get("acquisition_profile")
    if recording and summary_profile != recording.get("acquisition_profile"):
        _validate_selected_profile(recording["recording_backend"], summary_profile)
    if (recording.get("acquisition_profile") is not None and summary_profile is not None
            and recording["acquisition_profile"] != summary_profile):
        raise ValueError("Studio acquisition profiles conflict between recording and toolbox declarations.")
    if as_run is not None:
        # Study exports capture the recorder per visit. The referenced setup
        # often contains only the protocol and has no recording declaration.
        selected = _recording_backend(as_run.get("selected_backend"), "recording.selected_backend")
        if "schema_version" in as_run and (type(as_run["schema_version"]) is not int or as_run["schema_version"] != 1):
            raise ValueError("Unsupported Studio recording snapshot revision.")
        if ("effective_backend" in as_run or "schema_version" in as_run) and (
            as_run.get("effective_backend") != _EFFECTIVE_BACKENDS[selected]
        ):
            raise ValueError("Studio selected and effective recording backends conflict in this visit.")
        _validate_brain_products_capture(selected, recording, as_run)
        captured = _explicit_recording(as_run, "selected_backend")
        if ((declared and declared != captured) or (recording and recording["recording_backend"] != selected)):
            raise ValueError("Studio recorder or electrode montage conflicts between the captured setup and recording.")
        if not recording:
            _validate_selected_profile(selected, summary_profile)
        return captured
    if setup.get("kind") != "completed_session":
        return declared
    evidence = (setup.get("completed_session") or {}).get("acquisition_evidence") or {}
    as_run = evidence.get("recording") or {}
    captured = _explicit_recording(as_run, "selected_backend")
    if declared != captured or (captured and setup["recording"]["recording_backend"] != as_run["selected_backend"]):
        raise ValueError("Studio recorder or electrode montage conflicts between the captured setup and recording.")
    return captured


def _object(value: Any, field: str) -> Mapping[str, Any]:
    if type(value) is not dict and not isinstance(value, Mapping):
        raise ValueError(f"{field} must be an object.")
    return value


def _known_fields(value: Mapping[str, Any], fields: frozenset[str], field: str) -> None:
    unknown = set(value) - fields
    if unknown:
        names = ", ".join(sorted(str(key) for key in unknown))
        raise ValueError(f"Unsupported Studio fields in {field}: {names}.")


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be non-empty text.")
    return value


def _positive_int(value: Any, field: str) -> None:
    if type(value) is not int or value < 1:
        raise ValueError(f"{field} must be a positive integer.")


def _marker_code(value: Any, field: str) -> None:
    if type(value) is not int or not 1 <= value <= 255:
        raise ValueError(f"{field} must be an integer marker code from 1 to 255.")


@lru_cache(maxsize=32)
def _positive_rate(text: str) -> Fraction:
    """Runs in the same visit repeatedly supply the same two display rates."""
    rate = Fraction(text)
    if rate <= 0:
        raise ValueError
    return rate


def _rate(value: Any, field: str) -> Fraction:
    try:
        if isinstance(value, bool):
            raise ValueError
        return _positive_rate(str(value))
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"{field} must be a finite positive frequency.") from exc


def normalize_studio_handoff(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Validate an envelope and return detached content without guessing identities.

    Legacy version identity is retained for the existing 1.0/1.1 protocol-default
    adapter. Current handoffs require their explicit contract and provenance.
    """
    data = deepcopy(dict(_object(payload, "FPVS config")))
    validate_studio_handoff(data)
    return data


def validate_studio_handoff(data: Mapping[str, Any]) -> StudioRecordingSelection | None:
    """Validate a parsed envelope in place without copying or modifying its marker lists."""
    _object(data, "FPVS config")
    current = any(key in data for key in ("format", "format_version", "kind"))
    if current:
        if "schema_version" in data:
            raise ValueError("Studio config cannot mix schema_version with the handoff envelope.")
        if data.get("format") != HANDOFF_FORMAT:
            raise ValueError(f"Unsupported Studio handoff format: {data.get('format')!r}.")
        if type(data.get("format_version")) is not int or data["format_version"] != HANDOFF_FORMAT_VERSION:
            raise ValueError(f"Unsupported Studio handoff format revision: {data.get('format_version')!r}.")
        if data.get("kind") not in ("setup", "completed_session"):
            raise ValueError(f"Unsupported Studio handoff kind: {data.get('kind')!r}.")
        _known_fields(data, _TOP_FIELDS, "handoff")
        _object(data.get("metadata", {}), "metadata")
        producer = _object(data.get("producer"), "producer")
        _known_fields(producer, frozenset({"application", "version", "exported_at"}), "producer")
        _text(producer.get("application"), "producer.application")
        _text(producer.get("version"), "producer.version")
        project = _object(data.get("project"), "project")
        _known_fields(project, _PROJECT_FIELDS, "project")
        _text(project.get("project_id"), "project.project_id")
        _text(project.get("name"), "project.name")
        _object(data.get("protocol"), "protocol")
        if "session" in data:
            _known_fields(_object(data["session"], "session"), _SESSION_FIELDS, "session")
    elif data.get("schema_version") not in LEGACY_CONFIG_VERSIONS:
        raise ValueError(f"Unsupported FPVS config schema version: {data.get('schema_version')!r}.")

    if data.get("recording") is not None:
        recording = _object(data["recording"], "recording")
        if current:
            _known_fields(recording, _RECORDING_FIELDS, "recording")
        if current or "recording_backend" in recording:
            _recording_backend(recording.get("recording_backend"), "recording.recording_backend")

    category = data.get("experiment_category", "fpvs_oddball")
    if category not in ("fpvs_oddball", "cognitive_load_fpvs"):
        raise ValueError(f"Unsupported Studio experiment category for FPVS processing: {category!r}.")
    _validate_protocol_semantics(data, strict=current)
    _validate_toolbox_summary(data)
    _validate_completion(data, strict=current)
    return studio_recording_selection(data)


def studio_presentation_cadence(data: Mapping[str, Any]) -> dict[str, Any]:
    """Derive configured and compiled cadence without interpreting callback or EEG time."""

    cadence: dict[str, Any] = {}
    display = data.get("display")
    configured_refresh = (
        _optional_cadence_rate(display.get("preferred_refresh_hz"))
        if isinstance(display, Mapping) else None
    )
    if configured_refresh is not None:
        cadence["configured_refresh_hz"] = float(configured_refresh)
    completed = data.get("completed_session")
    compiled_refresh = (
        _optional_cadence_rate(completed.get("refresh_hz"))
        if isinstance(completed, Mapping) else None
    )
    if compiled_refresh is not None:
        cadence["compiled_refresh_hz"] = float(compiled_refresh)

    protocol = data.get("protocol")
    if not isinstance(protocol, Mapping):
        return cadence
    base = _optional_cadence_rate(protocol.get("base_hz"))
    every = protocol.get("oddball_every_n")
    if base is None or type(every) is not int or every < 1:
        return cadence

    cadence.update({
        "requested_base_hz": float(base),
        "requested_oddball_hz": float(base / every),
    })
    if configured_refresh is not None:
        frames = _studio_frames_per_stimulus(configured_refresh, base)
        if frames is not None:
            cadence["configured_schedule"] = _cadence_for_frames(configured_refresh, frames, every)

    if compiled_refresh is None or not isinstance(completed, Mapping):
        return cadence
    expected_frames = _studio_frames_per_stimulus(compiled_refresh, base)
    runs = completed.get("ordered_runs")
    if expected_frames is None or not isinstance(runs, list):
        return cadence

    conditions = {
        condition.get("condition_id"): condition
        for condition in data["conditions"]
        if isinstance(condition.get("condition_id"), str)
    }
    triggers = data.get("triggers", {})
    if not isinstance(triggers, Mapping):
        return cadence
    oddball_code = triggers.get("oddball_trigger_code", 55)
    compiled_schedule = _cadence_for_frames(compiled_refresh, expected_frames, every)
    run_ids = Counter(
        run["run_id"] for run in runs
        if isinstance(run, Mapping) and isinstance(run.get("run_id"), str)
    )
    compiled_runs = []
    for run in runs:
        if not isinstance(run, Mapping):
            continue
        run_id, condition_id = run.get("run_id"), run.get("condition_id")
        if not isinstance(run_id, str) or not run_id or run_ids[run_id] != 1:
            continue
        condition = conditions.get(condition_id) if isinstance(condition_id, str) else None
        if condition is None or run.get("condition_name") != condition.get("name"):
            continue
        if _has_regular_studio_oddballs(run, condition, oddball_code, expected_frames, every):
            compiled_runs.append({
                "run_id": run_id,
                "condition_id": condition_id,
                "condition_name": condition["name"],
                **compiled_schedule,
            })
    if compiled_runs:
        cadence["completed_run_count"] = len(runs)
        cadence["compiled_runs"] = compiled_runs
    return cadence


def _optional_cadence_rate(value: Any) -> Fraction | None:
    if value is None:
        return None
    try:
        rate = _rate(value, "Studio cadence")
        as_float = float(rate)
        return rate if isfinite(as_float) and as_float > 0 else None
    except (ValueError, OverflowError):
        return None


def _studio_frames_per_stimulus(refresh: Fraction, base: Fraction) -> int | None:
    # Studio's frame_validation.frames_per_stimulus divides binary floats
    # before rounding. At 59.94 / 3.24 the compiler produces 18 frames.
    # Only the display calculation uses this convention, never the FFT grid.
    try:
        ratio = float(refresh) / float(base)
    except (OverflowError, ZeroDivisionError):
        return None
    if not isfinite(ratio) or (ratio < 1 and not isclose(ratio, 1, abs_tol=1e-6)):
        return None
    return floor(ratio + 0.5)


def _cadence_for_frames(refresh: Fraction, frames: int, every: int) -> dict[str, Any]:
    oddball_frames = frames * every
    return {
        "frames_per_stimulus": frames,
        "frames_per_oddball": oddball_frames,
        "base_hz": float(refresh / frames),
        "oddball_hz": float(refresh / oddball_frames),
    }


def _matches_planned_count(condition: Mapping, count: int) -> bool:
    sequences, repeats = condition.get("sequence_count"), condition.get("oddball_cycle_repeats_per_sequence")
    return (type(sequences) is int and sequences > 0 and type(repeats) is int and repeats > 0
            and count == 1 + sequences * repeats)


def _has_regular_studio_oddballs(
    run: Mapping[str, Any],
    condition: Mapping[str, Any],
    oddball_code: Any,
    frames: int,
    every: int,
) -> bool:
    events = run.get("trigger_events")
    if not isinstance(events, list) or not _matches_planned_count(condition, len(events)):
        return False
    oddballs = []
    for index, event in enumerate(events):
        if type(event) is not dict and not isinstance(event, Mapping):
            return False
        frame, code = event.get("frame_index"), event.get("code")
        if type(frame) is not int or type(code) is not int:
            return False
        if index == 0:
            if frame != 0 or event.get("label") != "condition_start" or code != condition.get("trigger_code"):
                return False
        elif code != oddball_code or event.get("label") != "oddball_onset":
            return False
        else:
            oddballs.append(frame)
    return _regular_oddball_frames(oddballs, frames, every)


def _regular_oddball_frames(oddballs: list[int], frames: int, every: int) -> bool:
    start = (every - 1) * frames
    if len(oddballs) < 2 or oddballs[0] != start:
        return False
    gap = every * frames
    # Bound the expected sequence by the supplied markers, never the frame count.
    return oddballs == list(range(start, start + gap * len(oddballs), gap))


@dataclass(frozen=True)
class StudioCadenceDifference:
    requested_base: float
    requested_oddball: float
    planned_base: float
    planned_oddball: float
    verified_runs: int


def studio_visit_cadence_difference(setup: Mapping, visit: Mapping) -> StudioCadenceDifference | None:
    """Compare validated compact run schedules to the captured protocol, never to EEG time."""
    protocol = setup.get("protocol")
    if not isinstance(protocol, Mapping) or visit.get("compiled_refresh_hz") is None:
        return None
    base = _optional_cadence_rate(protocol.get("base_hz"))
    refresh = _optional_cadence_rate(visit["compiled_refresh_hz"])
    every = protocol.get("oddball_every_n")
    if base is None or refresh is None or type(every) is not int or every < 1:
        return None
    frames = _studio_frames_per_stimulus(refresh, base)
    if frames is None or base * frames == refresh:
        return None
    conditions = {c["condition_id"]: c for c in setup["conditions"]}
    verified = 0
    for run in visit["runs"]:
        # The caller checked the role, code and ordering of each compact marker.
        markers = run.get("planned_markers")
        display = run.get("display") or {}
        step = display.get("frames_per_stimulus")
        if not markers or (step is not None and (type(step) is not int or step != frames)):
            continue
        if not run.get("attempted_markers"):
            # Older plans lack the independent sender check below.
            limit = run.get("completed_frames") or display.get("total_frames")
            if limit is not None and limit != (len(markers) - 1) * every * frames:
                continue
            if not _matches_duty_cycle(conditions[run["condition_id"]], display, frames):
                continue
        if _regular_oddball_frames([m[0] for m in markers[1:]], frames, every):
            verified += 1
    if not verified:
        return None
    planned = _cadence_for_frames(refresh, frames, every)
    return StudioCadenceDifference(
        float(base), float(base / every), planned["base_hz"], planned["oddball_hz"], verified,
    )


def _validate_protocol_semantics(data: Mapping[str, Any], *, strict: bool) -> None:
    protocol = data.get("protocol")
    if protocol is not None:
        protocol = _object(protocol, "protocol")
        _known_fields(protocol, frozenset({"base_hz", "oddball_every_n"}), "protocol")
    defaults = data.get("condition_defaults")
    if defaults is not None:
        defaults = _object(defaults, "condition_defaults")
        _known_fields(defaults, _DEFAULT_FIELDS, "condition_defaults")
        _validate_duration_and_count(defaults, "condition_defaults")
    conditions = data.get("conditions")
    if not isinstance(conditions, list) or not conditions:
        raise ValueError("FPVS config must contain at least one condition.")
    condition_ids: set[str] = set()
    for index, raw in enumerate(conditions):
        field = f"conditions[{index}]"
        condition = _object(raw, field)
        if strict:
            _known_fields(condition, _CONDITION_FIELDS, field)
            condition_id = _text(condition.get("condition_id"), f"{field}.condition_id")
            _text(condition.get("name"), f"{field}.name")
            _marker_code(condition.get("trigger_code"), f"{field}.trigger_code")
            if condition_id in condition_ids:
                raise ValueError(f"Duplicate Studio condition_id: {condition_id!r}.")
            condition_ids.add(condition_id)
        _validate_duration_and_count(condition, field)
        if condition.get("base_hz") is not None:
            if protocol is None or _rate(condition["base_hz"], f"{field}.base_hz") != _rate(protocol.get("base_hz"), "protocol.base_hz"):
                raise ValueError("Toolbox does not support condition-specific frequencies; all conditions must use the shared protocol rate.")
        if condition.get("attentional_blink") is not None:
            raise ValueError("Toolbox does not support Attentional-Blink condition semantics.")
        if condition.get("masking_catch", False) is not False:
            raise ValueError("Toolbox does not support masking/catch condition semantics.")
    modifiers = data.get("condition_modifiers", [])
    if not isinstance(modifiers, list):
        raise ValueError("condition_modifiers must be an array.")
    for modifier in modifiers:
        if _object(modifier, "condition modifier").get("masking") is not None:
            raise ValueError("Toolbox does not support masking/catch condition semantics.")
    if strict:
        triggers = _object(data.get("triggers"), "triggers")
        _known_fields(triggers, _TRIGGER_FIELDS, "triggers")
        _marker_code(triggers.get("oddball_trigger_code", 55), "triggers.oddball_trigger_code")


def _validate_duration_and_count(value: Mapping[str, Any], field: str) -> None:
    if value.get("stream_duration_seconds") is not None:
        raise ValueError("Toolbox does not support Studio stream-duration overrides; use a shared sequence/repeat protocol.")
    if value.get("presentation_count") is not None:
        _positive_int(value["presentation_count"], f"{field}.presentation_count")
    if "duty_cycle_mode" in value and value["duty_cycle_mode"] not in (
        "continuous", "blank_50", "sinusoidal",
    ):
        raise ValueError(f"Unsupported Studio duty-cycle mode in {field}.")


def _validate_toolbox_summary(data: Mapping[str, Any]) -> None:
    summary = data.get("toolbox")
    if summary is None:
        return
    summary = _object(summary, "toolbox")
    project = _object(data.get("project"), "project")
    if "project_title" in summary and summary["project_title"] != project.get("name"):
        raise ValueError("toolbox.project_title conflicts with project.name.")
    if "event_map" in summary:
        event_map = {
            _text(item.get("name"), "condition.name"): item.get("trigger_code")
            for item in data["conditions"]
        }
        if summary["event_map"] != event_map or any(type(code) is not int for code in summary["event_map"].values()):
            raise ValueError("toolbox.event_map conflicts with the condition trigger map.")
    triggers = _object(data.get("triggers", {}), "triggers")
    if "oddball_trigger_code" in summary and (
        type(summary["oddball_trigger_code"]) is not int or summary["oddball_trigger_code"] != triggers.get("oddball_trigger_code", 55)
    ):
        raise ValueError("toolbox.oddball_trigger_code conflicts with triggers.oddball_trigger_code.")
    if "image_markers" in summary:
        markers = _object(summary["image_markers"], "toolbox.image_markers")
        if (type(markers.get("schema_version")) is not int or markers["schema_version"] != 1
                or markers.get("mode") not in ("standard", "every_image")):
            raise ValueError("Unsupported Studio image marker settings.")
        bases = _object(markers.get("base_codes", {}), "image marker base_codes")
        if not bases.keys() <= {c.get("condition_id") for c in data["conditions"]}:
            raise ValueError("Studio image marker refers to an unknown condition.")
        for code in bases.values():
            _marker_code(code, "Studio base marker")
        taken = {55, *STUDIO_SESSION_MARKERS, triggers.get("oddball_trigger_code", 55),
                 *(c.get("trigger_code") for c in data["conditions"])}
        active = list(bases.values()) if markers["mode"] == "every_image" else []
        if markers.get("fixation_lead_in_code") is not None:
            _marker_code(markers["fixation_lead_in_code"], "Studio fixation marker")
            active.append(markers["fixation_lead_in_code"])
        if len(set(active)) != len(active) or taken.intersection(active):
            raise ValueError("Studio image marker codes are shared or reserved.")


# Studio v1 uses the same compact JSON settings for every seed in the roster.
_SCHEDULE_JSON = json.JSONEncoder(separators=(",", ":"))


def _check_studio_schedule_seeds(run: Mapping, saved: Mapping, index: int) -> None:
    """Check Studio's v1 seed derivation, including a stand-alone prelaunch snapshot."""
    seeds = _object(saved.get("seeds"), "Studio run randomization seeds")
    if (type(saved.get("algorithm_version")) is not int or saved["algorithm_version"] != 1
            or not {"condition_order_seed", "stimulus_seed", "fixation_seed"} <= seeds.keys()
            or any(type(value) is not int or not 0 <= value < 2**31 for value in seeds.values())
            or type(run.get("random_seed")) is not int
            or run["random_seed"] != saved.get("stimulus_order_seed")):
        raise ValueError("Invalid Studio run randomization version or seeds.")
    condition = _text(run.get("condition_id"), "Studio run condition")
    for domain, root in (
        ("stimulus-order", seeds["stimulus_seed"]),
        ("fixation-count", seeds["fixation_seed"]),
        ("fixation-onset", seeds["fixation_seed"]),
    ):
        encoded = _SCHEDULE_JSON.encode(
            ["fpvs-independent-randomization", 1, domain, root, condition, index],
        ).encode("utf-8")
        expected = int.from_bytes(hashlib.sha256(encoded).digest()[:8], "big") % (2**31)
        actual = saved.get(domain.replace("-", "_") + "_seed")
        if type(actual) is not int or actual != expected:
            raise ValueError(f"Studio {domain} seed conflicts with {condition} presentation {index}.")


def _condition_order_mode(mode, modes) -> str:
    """Studio permits a fixed order alongside new stimulus or fixation schedules."""
    if mode not in ("fixed", "new"):
        raise ValueError("Invalid Studio randomization mode.")
    if modes is None:
        return mode
    modes = _object(modes, "Studio randomization modes")
    if (modes.keys() != {"condition_order", "stimulus", "fixation"}
            or modes["condition_order"] not in ("fixed", "new")
            or modes["stimulus"] not in ("fixed", "new", "sequential")
            or modes["fixation"] not in ("fixed", "new")
            or (mode == "new") != ("new" in modes.values())):
        raise ValueError("Studio per-category randomization conflicts with the overall mode.")
    return modes["condition_order"]


def validate_studio_run_order(
    runs: list, summary: Mapping, *, check_positions: bool = False, session_id: str | None = None,
) -> None:
    """Reconcile saved block order and repeated presentations without replaying the RNG."""
    summary = _object(summary, "Studio session randomization")
    ordering = summary.get("ordering_policy")
    blocked = ordering in ("randomized_blocks", "saved_randomized_blocks")
    if ordering is not None and not blocked and ordering not in ("pooled_no_adjacent", "saved_no_adjacent"):
        raise ValueError("Invalid Studio condition ordering policy.")
    blocks = summary.get("block_orders", [])
    if not isinstance(blocks, list) or any(not isinstance(block, list) or not block for block in blocks):
        raise ValueError("Invalid Studio block order.")
    if blocks or ordering is not None:
        if not blocks or sum(map(len, blocks)) != len(runs):
            raise ValueError("Studio block order and completed run count disagree.")
        if ordering is not None and not blocked and len(blocks) != 1:
            raise ValueError("A pooled Studio order requires a single block.")
        position = 0
        previous = None
        resumed = str(session_id or summary.get("session_id") or "").startswith("continuation-")
        for block_index, block in enumerate(blocks):
            for within, condition in enumerate(block):
                run = _object(runs[position], "Studio completed run")
                if _text(condition, "Studio block condition") != run.get("condition_id") or (
                    check_positions and any(type(run.get(k)) is not int or run[k] != v for k, v in (
                        ("global_order_index", position), ("block_index", block_index), ("index_within_block", within),
                    ))
                ):
                    raise ValueError(f"Studio run {position + 1} conflicts with the saved block order.")
                position += 1
            if blocked:
                members = set(block)
                if len(members) != len(block) or (previous is not None and not members <= previous):
                    raise ValueError("Studio blocks must present each remaining condition once.")
                # The first recorded block of a continuation may be only a suffix.
                if block_index or not resumed:
                    previous = members
        if ordering is not None:
            order = [run["condition_id"] for run in runs]
            if len(set(order)) > 1 and any(a == b for a, b in zip(order, order[1:], strict=False)):
                raise ValueError("Studio condition ordering forbids adjacent repeats.")

    session_seed = summary.get("session_seed")
    if "session_seed" in summary and (type(session_seed) is not int or session_seed < 0):
        raise ValueError("Studio session seed must be a nonnegative integer.")
    seeds = summary.get("randomization_seeds")
    mode, modes = summary.get("randomization_mode"), summary.get("randomization_modes")
    version = summary.get("randomization_algorithm_version")
    shared = None
    order_mode = None
    if seeds is not None or mode is not None or modes is not None or version is not None:
        seeds = _object(seeds, "Studio randomization seeds")
        if (not {"condition_order_seed", "stimulus_seed", "fixation_seed"} <= seeds.keys()
                or session_seed != seeds["condition_order_seed"]
                or type(version) is not int or version != 1
                or any(type(value) is not int or not 0 <= value < 2**31 for value in seeds.values())):
            raise ValueError("Studio session randomization or its seeds are inconsistent.")
        order_mode = _condition_order_mode(mode, modes)
        shared = seeds, mode, modes, version
    if ordering in ("saved_no_adjacent", "saved_randomized_blocks") and order_mode != "fixed":
        raise ValueError("Studio saved condition ordering requires a fixed condition order.")
    last = {}
    for entry in runs:
        run = _object(entry, "Studio completed run")
        number = run.get("presentation_number")
        if run.get("randomization") is not None or seeds is not None:
            randomization = _object(run.get("randomization"), "Studio run randomization")
            index = randomization.get("condition_presentation_index")
            _positive_int(index, "Studio randomized presentation index")
            if number is not None and number != index:
                raise ValueError("Studio presentation number conflicts with the randomized run.")
            number = index
            policy = (randomization.get("seeds"), randomization.get("mode"),
                      randomization.get("modes"), randomization.get("algorithm_version"))
            if shared is None:
                # A prelaunch snapshot may retain the run policies without the session summary.
                _condition_order_mode(policy[1], policy[2])
                shared = policy
            elif policy != shared:
                raise ValueError("Studio run randomization conflicts with the saved session seeds.")
            _check_studio_schedule_seeds(run, randomization, index)
        if number is not None:
            _positive_int(number, "Studio presentation number")
            condition = _text(run.get("condition_id"), "Studio run condition")
            # Continuations and recovered runs retain their original occurrence numbers.
            if condition in last and number != last[condition] + 1:
                raise ValueError("Studio presentation numbers must be consecutive within each condition.")
            last[condition] = number
    if seeds is None and shared is not None and session_seed is not None:
        if session_seed != shared[0]["condition_order_seed"]:
            raise ValueError("Studio session seed conflicts with the captured condition-order seed.")


def _validate_completion(data: Mapping[str, Any], *, strict: bool) -> None:
    completed = data.get("completed_session")
    if strict and (data["kind"] == "completed_session") != (completed is not None):
        raise ValueError("Studio handoff kind must agree with its completed_session content.")
    if completed is None:
        return
    completed = _object(completed, "completed_session")
    if strict:
        _known_fields(completed, _COMPLETED_FIELDS, "completed_session")
        _text(completed.get("session_id"), "completed_session.session_id")
    for field in ("participant_number", "execution_id"):
        if completed.get(field) is not None:
            _text(completed[field], f"completed_session.{field}")
    if completed.get("participant_session_number") is not None:
        _positive_int(completed["participant_session_number"], "completed_session.participant_session_number")
    electrodes = completed.get("manual_removed_electrodes")
    if electrodes is not None:
        if not isinstance(electrodes, list):
            raise ValueError("completed_session.manual_removed_electrodes must be an array or null.")
        for electrode in electrodes:
            _text(electrode, "completed_session.manual_removed_electrodes entry")
        if completed.get("participant_number") is None:
            raise ValueError("Completed removed electrodes require the Studio participant_number.")
    runs = completed.get("ordered_runs", [])
    if not isinstance(runs, list):
        raise ValueError("Studio completed_session.ordered_runs must be an array.")
    validate_studio_run_order(runs, completed, check_positions=strict)
    evidence = completed.get("acquisition_evidence")
    if evidence is not None:
        _validate_acquisition_identity(data, completed, _object(evidence, "acquisition_evidence"))
    elif isinstance(completed.get("ordered_runs"), list):
        for planned in completed["ordered_runs"]:
            if isinstance(planned, Mapping) and "image_marker_evidence" in planned:
                _check_image_plan(data, planned, completed.get("refresh_hz"))


def _validate_acquisition_identity(
    data: Mapping[str, Any], completed: Mapping[str, Any], evidence: Mapping[str, Any],
) -> None:
    if evidence.get("schema_version") != "1.0":
        raise ValueError("Unsupported Studio acquisition-evidence revision.")
    if evidence.get("contract_status") != "candidate_receiver_validation_pending":
        raise ValueError("Unsupported Studio acquisition-evidence status.")
    if evidence.get("state") != "completed" or evidence.get("export_error"):
        raise ValueError("Completed Studio handoff requires successfully finalized acquisition evidence.")
    project = _object(data.get("project"), "project")
    if evidence.get("project_id") != project.get("project_id") or not evidence.get("project_id"):
        raise ValueError("Studio acquisition evidence belongs to a different project.")
    for field in ("session_id", "execution_id", "participant_number", "participant_session_number"):
        if type(completed.get(field)) is not type(evidence.get(field)) or completed.get(field) != evidence.get(field):
            raise ValueError(f"Studio acquisition evidence conflicts with completed_session.{field}.")
    for field in ("session_id", "execution_id", "participant_number"):
        _text(evidence.get(field), f"acquisition_evidence.{field}")
    recording = _object(evidence.get("recording"), "acquisition_evidence.recording")
    if type(recording.get("schema_version")) is not int or recording["schema_version"] != 1:
        raise ValueError("Unsupported Studio recording snapshot revision.")
    if recording.get("effective_backend") == "null":
        raise ValueError("Test/Pilot evidence cannot establish a completed recording handoff.")
    selected = _recording_backend(recording.get("selected_backend"), "recording.selected_backend")
    if recording.get("effective_backend") not in (
        "serial", "brainproducts_triggerbox", "brainproducts_parallel", "unicorn_udp",
    ):
        raise ValueError("Unsupported Studio recording backend.")
    if recording["effective_backend"] != _EFFECTIVE_BACKENDS[selected]:
        raise ValueError("Studio selected and effective recording backends conflict.")
    declared = data.get("recording")
    if declared is not None:
        declared = _object(declared, "recording")
        if declared.get("recording_backend") != selected:
            raise ValueError("Studio acquisition recording backend conflicts with its project declaration.")
    _validate_brain_products_capture(selected, declared or {}, recording)
    profiles = []
    for owner, field in (
        (declared, "recording"), (data.get("toolbox"), "toolbox"),
        (evidence, "acquisition_evidence"), (recording, "recording snapshot"),
    ):
        if owner is not None:
            profile = _object(owner, field).get("acquisition_profile")
            if profile is not None:
                profiles.append(_object(profile, f"{field}.acquisition_profile"))
    if profiles and any(profile != profiles[0] for profile in profiles[1:]):
        raise ValueError("Studio acquisition profiles conflict across the handoff.")
    # Older envelopes have no explicit recorder-selection step.
    if profiles and (data.get("format") != HANDOFF_FORMAT or recording.get("acquisition_profile") is None):
        _validate_selected_profile(selected, profiles[0])
    runs = evidence.get("runs")
    planned = completed.get("ordered_runs")
    if not isinstance(runs, list) or not runs or not isinstance(planned, list):
        raise ValueError("Completed acquisition evidence requires ordered runs.")
    run_ids = []
    for raw in runs:
        run = _object(raw, "acquisition run")
        if run.get("state") != "completed":
            raise ValueError("Completed acquisition evidence contains an unfinished run.")
        run_ids.append(_text(run.get("run_id"), "acquisition run_id"))
    planned_ids = [_object(run, "completed run").get("run_id") for run in planned]
    if run_ids != planned_ids or len(set(run_ids)) != len(run_ids):
        raise ValueError("Studio acquisition run order does not match completed_session.ordered_runs.")
    conditions = {
        _text(item.get("condition_id"), "condition.condition_id"): item
        for item in data["conditions"]
    }
    validate_session_markers(evidence, [
        (data.get("triggers") or {}).get("oddball_trigger_code", 55),
        *(item.get("trigger_code") for item in conditions.values()),
    ])
    next_trigger = None
    for actual, expected in zip(runs, planned):
        condition_id = _text(expected.get("condition_id"), "completed run.condition_id")
        if condition_id not in conditions or any(
            actual.get(field) != expected.get(field) for field in ("condition_id", "condition_name")
        ) or expected.get("condition_name") != conditions[condition_id].get("name"):
            raise ValueError("Studio acquisition run condition does not match the project condition.")
        _validate_completed_markers(
            actual, expected.get("trigger_events"), recording["effective_backend"],
            conditions[condition_id], (data.get("triggers") or {}).get("oddball_trigger_code", 55),
        )
        next_trigger = validate_studio_image_markers(
            data, actual, conditions[condition_id], compiled_refresh=completed.get("refresh_hz"),
            planned=expected, backend=recording["effective_backend"], next_trigger=next_trigger,
        )


def studio_completed_frame_count(
    completed: Any, problem: str, *, planned: Any = None,
) -> int | None:
    """Get the exclusive end of a completed run when the receipt records it."""
    for count in (completed, planned):
        if count is not None and (type(count) is not int or count <= 0):
            raise ValueError(f"{problem} has an invalid frame count.")
    if completed is not None and planned is not None and completed != planned:
        raise ValueError(f"{problem} disagrees with the compiled frame count.")
    return completed if completed is not None else planned


def validate_studio_marker_code_map(code_map: Any, expected: Mapping[str, int], problem: str) -> set[str]:
    """Read either producer spelling of the oddball role in a recorded run's code map."""
    declared: set[str] = set()
    if not isinstance(code_map, list) or not code_map:
        raise ValueError(f"{problem} has an invalid code map.")
    for raw in code_map:
        entry = _object(raw, "Studio marker code map entry")
        label = entry.get("label")
        role = "oddball_onset" if label == "oddball" else label
        if (not isinstance(role, str) or role not in expected or role in declared
                or type(entry.get("code")) is not int or entry["code"] != expected[role]):
            raise ValueError(f"{problem} has a code map inconsistent with the captured setup.")
        declared.add(role)
    return declared


def _validate_completed_markers(
    run: Mapping[str, Any], schedule: Any, backend: str, condition: Mapping[str, Any], oddball_code: int,
) -> None:
    """Check local submission evidence when the Studio run carries it."""
    limit = studio_completed_frame_count(run.get("completed_frames"), "Studio marker evidence")
    attempts = run.get("attempted_events")
    count = run.get("planned_event_count")
    # Studio serializes a historical summary with explicit empty defaults.
    # A separate compiled schedule is not a record of sent markers.
    if type(count) is int and count == 0 and attempts == [] and run.get("code_map") == []:
        return
    codes = {"condition_start": condition.get("trigger_code"), "oddball_onset": oddball_code}
    declared = None
    if "code_map" in run:
        declared = validate_studio_marker_code_map(run["code_map"], codes, "Studio marker evidence")
    if "attempted_events" not in run and "planned_event_count" not in run:
        return  # Historical summary-only evidence.
    if not isinstance(attempts, list) or type(count) is not int or len(attempts) != count or not attempts:
        raise ValueError("Studio marker attempts do not cover the completed run's planned events.")
    sequences, repeats = condition.get("sequence_count"), condition.get("oddball_cycle_repeats_per_sequence")
    if type(sequences) is int and type(repeats) is int and count != 1 + sequences * repeats:
        raise ValueError("Studio marker count conflicts with the captured condition's sequence and repeat counts.")
    # Older exports can omit the frame schedule even when attempts exist.
    if schedule is not None and (not isinstance(schedule, list) or (schedule and len(schedule) != count)):
        raise ValueError("Studio marker schedule length conflicts with the completed run.")
    previous_index = None
    previous_frame = -1
    last_callback = 0.0
    for position, raw in enumerate(attempts):
        event = _object(raw, "Studio marker attempt")
        if event.get("status") != "sent" or event.get("backend_name") != backend:
            raise ValueError("A Studio marker was not sent through the selected recording transport.")
        index, frame = event.get("trigger_index"), event.get("frame_index")
        if (type(index) is not int or index < 0 or (previous_index is not None and index != previous_index + 1)
                or type(frame) is not int or frame <= previous_frame):
            raise ValueError("Studio marker indices or frames are out of order.")
        if position == 0 and frame != 0:
            raise ValueError("The Studio condition start marker must be on stream frame zero.")
        if limit is not None and frame >= limit:
            raise ValueError("A Studio marker is outside the completed run's frame range.")
        previous_index, previous_frame = index, frame
        callback = event.get("time_s")
        if callback is not None:
            if (type(callback) not in (int, float) or (type(callback) is float and not isfinite(callback))
                    or callback < last_callback):
                raise ValueError("Studio marker callback times are invalid or out of order.")
            last_callback = callback
        label = "condition_start" if position == 0 else "oddball_onset"
        code = codes[label]
        if (type(event.get("code")) is not int or event["code"] != code or event.get("label") != label
                or (declared is not None and label not in declared)):
            raise ValueError("A Studio marker code or label conflicts with its condition or oddball assignment.")
        if schedule:
            planned = _object(schedule[position], "Studio planned marker")
            if (type(planned.get("frame_index")) is not int or type(planned.get("code")) is not int
                    or (planned["frame_index"], planned["code"], planned.get("label")) != (frame, code, label)):
                raise ValueError("A Studio marker attempt conflicts with the compiled frame, code or label.")


def _image_extension(planned: Mapping, problem: str) -> Mapping:
    ext = _object(planned["image_marker_evidence"], problem)
    if (type(ext.get("format_version")) is not int or ext["format_version"] not in (1, 2)
            or ext.get("analysis_view") != "condition_starts_and_oddballs"):
        raise ValueError(f"{problem} has an unsupported revision or analysis view.")
    return ext


def _image_event(value: Any, problem: str) -> list:
    item = _object(value, problem)
    if type(item.get("frame_index")) is not int or type(item.get("code")) is not int:
        raise ValueError(f"{problem} requires integer marker frames and codes.")
    return [item["frame_index"], item["code"], _text(item.get("label"), problem)]


def _check_fixation_frame(setup: Mapping, condition: Mapping, refresh: Any, frame: Any, problem: str) -> None:
    if type(frame) is not int or frame >= 0:
        raise ValueError(f"{problem} has an invalid fixation lead-in frame.")
    local = _object(condition.get("presentation", {}), "condition presentation")
    seconds = local.get("pre_stream_fixation_seconds")
    if seconds is None:
        project = _object(setup.get("presentation", {}), "project presentation")
        if "pre_stream_fixation_seconds" not in project:
            return  # Historical compact studies lack a configured duration.
        seconds = project["pre_stream_fixation_seconds"]
    # Match Studio's seconds_to_frames, including fractional display rates.
    if (type(seconds) not in (int, float) or seconds <= 0 or (type(seconds) is float and not isfinite(seconds))
            or type(refresh) not in (int, float) or refresh <= 0 or (type(refresh) is float and not isfinite(refresh))
            or frame != -ceil(Decimal(str(seconds)) * Decimal(str(refresh)))):
        raise ValueError(f"{problem} disagrees with the recorded fixation lead-in duration.")


def _image_role(position: int, every: int, base: int | None) -> str:
    if position < 0:
        return "fixation_lead_in"
    if position == 0:
        return "condition_start"
    if base is not None and (position + 1) % every:
        return "base_onset"
    return "oddball_onset"


def _check_image_plan(setup: Mapping, planned: Mapping, refresh: Any) -> None:
    """Check archived image assignments against the setup, without inferring any sends."""
    problem = "Studio image marker schedule"
    ext = _image_extension(planned, problem)
    full, sparse = ext.get("trigger_events"), planned.get("trigger_events")
    if "acquisition_run" in ext or not isinstance(full, list) or not isinstance(sparse, list) or not sparse:
        raise ValueError(f"{problem} conflicts with the plan-only handoff.")
    condition_id = _text(planned.get("condition_id"), problem)
    condition = next((c for c in setup["conditions"] if c.get("condition_id") == condition_id), None)
    settings = (setup.get("toolbox") or {}).get("image_markers") or {}
    base = settings.get("base_codes", {}).get(condition_id) if settings.get("mode") == "every_image" else None
    protocol = setup.get("protocol") or {}
    every = protocol.get("oddball_every_n")
    lead = int(ext["format_version"] == 2)
    if (condition is None or condition.get("name") != planned.get("condition_name")
            or not _matches_planned_count(condition, len(sparse))
            or type(every) is not int or every < 2 or (not lead and base is None)):
        raise ValueError(f"{problem} conflicts with the setup.")
    count = lead + ((len(sparse) - 1) * every if base is not None else len(sparse))
    if len(full) != count or count == len(sparse):
        raise ValueError(f"{problem} has inconsistent supplemental markers.")
    step = None
    if refresh is not None:
        step = _studio_frames_per_stimulus(_rate(refresh, problem), _rate(protocol.get("base_hz"), problem))
        if step is None:
            raise ValueError(f"{problem} conflicts with the compiled refresh and base rate.")
    codes = {"condition_start": condition.get("trigger_code"), "base_onset": base,
             "oddball_onset": (setup.get("triggers") or {}).get("oddball_trigger_code", 55),
             "fixation_lead_in": settings.get("fixation_lead_in_code")}
    previous = None
    retained = 0
    for position, item in enumerate(full, -lead):
        event = _image_event(item, problem)
        frame, code, role = event
        expected = _image_role(position, every, base)
        if position < 0:
            _check_fixation_frame(setup, condition, refresh, frame, problem)
        elif step is not None:
            image = position if base is not None or position == 0 else position * every - 1
            if frame != image * step:
                raise ValueError(f"{problem} conflicts with the compiled stimulus grid.")
        if (role != expected or code != codes[expected] or (position == 0 and frame != 0)
                or (previous is not None and frame <= previous)):
            raise ValueError(f"{problem} has an inconsistent {expected}.")
        previous = frame
        if role in ("condition_start", "oddball_onset"):
            if event != _image_event(sparse[retained], problem):
                raise ValueError(f"{problem} conflicts with the analysis markers.")
            retained += 1


def _image_attempts(receipt: Mapping, backend: str | None) -> list:
    """Use the cohort row layout for both forms of the Studio sender log."""
    events = receipt.get("attempted_events" if backend else "attempted_markers")
    if not isinstance(events, list) or not events:
        raise ValueError("Studio image marker receipt is incomplete.")
    if not backend:
        return events
    rows = []
    for event in events:
        if not isinstance(event, dict) or event.get("backend_name") != backend:
            raise ValueError("Studio image marker has a conflicting transport.")
        rows.append([event.get(k) for k in ("trigger_index", "frame_index", "code", "label", "time_s", "status")])
    return rows


def _matches_duty_cycle(condition: Mapping, display: Mapping, step: int) -> bool:
    mode = condition.get("duty_cycle_mode", display.get("duty_cycle_mode"))
    if mode is None:
        return True
    on = step // 2 if mode == "blank_50" else step
    recorded_on = display.get("on_frames", on)
    recorded_off = display.get("off_frames", step - on)
    duty = display.get("duty_cycle", on / step)
    return (
        display.get("duty_cycle_mode", mode) == mode
        and (mode != "blank_50" or step % 2 == 0)
        and (mode != "sinusoidal" or step >= 4)
        and type(recorded_on) is int and recorded_on == on
        and type(recorded_off) is int and recorded_off == step - on
        and type(duty) in (int, float) and duty == on / step
    )


def _recorded_image_step(setup, run, condition, refresh, backend) -> int | None:
    """Compare actual submissions with Studio's whole-frame clock, independently of the planned list."""
    attempts = run.get("attempted_events" if backend else "attempted_markers")
    protocol = setup.get("protocol")
    if not attempts or not protocol:
        return None  # A plan or historical summary alone cannot establish a send.
    display = {} if backend else run.get("display") or {}
    if refresh is None:
        refresh = display.get("refresh_hz")
    problem = f"Studio marker evidence for {run['condition_name']} ({run['run_id']})"
    step = display.get("frames_per_stimulus")
    if "frames_per_stimulus" in display:
        _positive_int(step, f"{problem} frames_per_stimulus")
    if refresh is not None:
        expected = _studio_frames_per_stimulus(_rate(refresh, problem), _rate(protocol.get("base_hz"), problem))
        if expected is None or (step is not None and step != expected):
            raise ValueError(f"{problem} disagrees with the compiled refresh and base rate.")
        step = expected
    if step is None:
        return None
    every = protocol.get("oddball_every_n")
    _positive_int(every, f"{problem} oddball_every_n")
    limit = studio_completed_frame_count(run.get("completed_frames"), problem, planned=display.get("total_frames"))
    if limit is not None and limit != (len(attempts) - 1) * every * step:
        raise ValueError(f"{problem} does not cover the full stimulus stream.")
    for n, event in enumerate(attempts):
        if n and (event["frame_index"] if backend else event[1]) != (n * every - 1) * step:
            raise ValueError(f"{problem} places an oddball outside the compiled stimulus grid.")
    if not _matches_duty_cycle(condition, display, step):
        raise ValueError(f"{problem} conflicts with the captured duty cycle.")
    return step


def validate_studio_image_markers(
    setup: Mapping, run: Mapping, condition: Mapping, *, compiled_refresh: Any,
    planned: Mapping | None = None, backend: str | None = None, next_trigger: int | None = None,
) -> int | None:
    """Check full sender evidence and return the next session-wide submission index."""
    def after_run(first: int, count: int) -> int:
        if next_trigger is not None and first != next_trigger:
            raise ValueError(f"Studio marker indices for {run['condition_name']} ({run['run_id']}) "
                             "do not follow the previous run.")
        return first + count

    step = _recorded_image_step(setup, run, condition, compiled_refresh, backend)
    settings = (setup.get("toolbox") or {}).get("image_markers") or {}
    base = settings.get("base_codes", {}).get(run["condition_id"]) if settings.get("mode") == "every_image" else None
    if planned is None:
        planned = run  # Cohorts keep the plan and attempts in a single row.
    problem = f"Studio image marker evidence for {run['run_id']}"
    every = (setup.get("protocol") or {}).get("oddball_every_n")
    lead_frames = run.get("pre_stream_fixation_frames")
    if "pre_stream_fixation_frames" in run:
        _positive_int(lead_frames, f"{problem} pre_stream_fixation_frames")
        if "image_marker_evidence" not in planned:
            raise ValueError(f"{problem} lacks the recorded fixation lead-in.")
    if "image_marker_evidence" not in planned:
        if base is not None and (run.get("attempted_events") or run.get("attempted_markers")):
            # A single two-image cycle has only the condition and oddball codes.
            if every != 2 or run.get("planned_event_count") != 2:
                raise ValueError(f"{problem} is missing.")
        attempts = run.get("attempted_events" if backend else "attempted_markers")
        if not attempts:
            return None  # An older plan alone cannot establish where the sender log ends.
        return after_run(attempts[0]["trigger_index"] if backend else attempts[0][0], len(attempts))
    ext = _image_extension(planned, problem)
    version = ext["format_version"]
    if ((version == 1 and base is None) or (version == 2 and not settings.get("fixation_lead_in_code"))
            or (lead_frames is not None and version != 2)
            or type(every) is not int or every < 2):
        raise ValueError(f"{problem} conflicts with the setup.")
    full = _object(ext.get("acquisition_run"), problem) if backend else ext
    plan = ext.get("trigger_events" if backend else "planned_markers")
    if backend:
        studio_completed_frame_count(full.get("completed_frames"), problem)
        if not planned.get("trigger_events"):
            raise ValueError(f"{problem} lacks its analysis schedule.")
        identity = ("run_id", "condition_id", "condition_name", "state", "completed_frames")
        if any(full.get(k) != run.get(k) for k in identity):
            raise ValueError(f"{problem} refers to a different run.")
    rows = _image_attempts(full, backend)
    anchors = _image_attempts(run, backend)
    lead = int(version == 2)
    count = lead + ((len(anchors) - 1) * every if base is not None else len(anchors))
    if (len(rows) != count or type(full.get("planned_event_count")) is not int or full["planned_event_count"] != count
            or (not backend and (type(full.get("sent_events")) is not int or full["sent_events"] != count
                                 or type(full.get("error_events")) is not int or full["error_events"] != 0))):
        raise ValueError(f"{problem} has incomplete or failed sends.")
    if (plan is not None or backend or "planned_markers" in planned) and (
        not isinstance(plan, list) or len(plan) != count
    ):
        raise ValueError(f"{problem} has an incomplete schedule.")
    codes = {"condition_start": anchors[0][2], "oddball_onset": anchors[-1][2]}
    if base is not None:
        codes["base_onset"] = base
    if lead:
        codes["fixation_lead_in"] = settings["fixation_lead_in_code"]
    declared = validate_studio_marker_code_map(full.get("code_map"), codes, problem)
    last_frame, last_time = None, 0.0
    # Studio renumbers the retained anchors consecutively from the first
    # non-supplemental index. The full log preserves all original indices.
    offset = anchors[0][0] - lead
    retained = 0
    for i, row in enumerate(rows):
        if not isinstance(row, list) or len(row) != 6:
            raise ValueError(f"{problem} has a malformed attempt.")
        index, frame, code, role, elapsed, status = row
        position = i - lead
        expected = _image_role(position, every, base)
        if position < 0:
            _check_fixation_frame(setup, condition, compiled_refresh, frame, problem)
            if lead_frames is not None and frame != -lead_frames:
                raise ValueError(f"{problem} conflicts with the compiled fixation lead-in.")
        if (type(index) is not int or index < 0 or index != offset + i or status != "sent"
                or type(frame) is not int or (last_frame is not None and frame <= last_frame)
                or (base is not None and position >= 0 and step is not None and frame != position * step)
                or type(code) is not int or role != expected or role not in declared or code != codes[role]):
            raise ValueError(f"{problem} has an inconsistent {expected} attempt.")
        last_frame = frame
        if elapsed is not None:
            if (type(elapsed) not in (float, int) or (type(elapsed) is float and not isfinite(elapsed))
                    or elapsed < last_time):
                raise ValueError(f"{problem} has an invalid callback time.")
            last_time = elapsed
        if plan is not None:
            item = _image_event(plan[i], problem) if backend else plan[i]
            if (not isinstance(item, list) or item != [frame, code, role]
                    or type(item[0]) is not int or type(item[1]) is not int):
                raise ValueError(f"{problem} conflicts with its schedule.")
        if role in ("condition_start", "oddball_onset"):
            if row[1:] != anchors[retained][1:]:
                raise ValueError(f"{problem} conflicts with the analysis markers.")
            retained += 1
    return after_run(offset, count)


def _recording_backend(value: Any, field: str) -> str:
    backend = _text(value, field)
    if backend in STUDIO_MARKER_DIAGNOSTICS:
        raise ValueError(STUDIO_MARKER_DIAGNOSTICS[backend])
    if backend not in _EFFECTIVE_BACKENDS:
        raise ValueError(f"Unsupported Studio recording backend in {field}: {backend!r}.")
    return backend
