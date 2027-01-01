"""Review a versioned Studio cohort before changing project or recording membership."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from copy import deepcopy
import hashlib
import json
import logging
import math
from pathlib import Path
import re
import tempfile
from typing import Any
from uuid import UUID

from Main_App.io.file_filters import is_eeg_recording_file
from Main_App.io.recording_sources import bdf_change_identity, companion_identity, recording_content_identity, source_hashes_by_file
from Main_App.io.studio_acquisition_evidence import (
    studio_continuation_parent, unique_studio_json_fields, validate_session_markers,
)
from Main_App.projects.raw_identity import infer_raw_participant_id
from Main_App.projects.studio_archive import archive_reviewed_result, studio_evidence_path
from Main_App.projects.studio_handoff import (
    STUDIO_MARKER_DIAGNOSTICS, STUDIO_RECORDER_PLATFORMS, StudioRecordingSelection, studio_recording_selection,
    StudioCadenceDifference, studio_completed_frame_count, studio_visit_cadence_difference,
    validate_studio_image_markers, validate_studio_marker_code_map, validate_studio_run_order,
)

FORMAT = "fpvs-study-handoff"
NAMESPACE = "studio_cohort"
_SHA = re.compile("[0-9a-f]{64}")
logger = logging.getLogger(__name__)


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value: object) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def _valid_manual_version_assignment(visit: Mapping[str, Any]) -> bool:
    assignment = visit["manual_version_assignment"]
    fields = {"version_id", "version_label", "reason", "assigned_at"}
    if (visit.get("protocol_version_id") is not None or "missing_as_run_protocol" not in visit["issues"]
            or not isinstance(assignment, dict) or set(assignment) != fields
            or any(not isinstance(value, str) or not value.strip() for value in assignment.values())
            or len(assignment["reason"]) > 500):
        return False
    try:
        return (str(UUID(assignment["version_id"])) == assignment["version_id"]
                and datetime.fromisoformat(assignment["assigned_at"]).utcoffset() == timedelta(0))
    except ValueError:
        return False


def validate_study_handoff(source: Mapping[str, Any], config_path: Path, source_bytes: bytes):
    return import_study_handoff(source, config_path, source_sha256=hashlib.sha256(source_bytes).hexdigest())


def import_study_handoff(source: Mapping[str, Any], config_path: Path, *, source_sha256: str):
    from Main_App.projects.fpvs_config_import import FPVSConfigImportError, with_study_roster

    if source.get("format") != FORMAT or type(source.get("format_version")) is not int or source["format_version"] != 1:
        raise FPVSConfigImportError("Unsupported whole-study handoff format. Export a supported version from Studio.")
    try:
        if str(UUID(source["study_id"])) != source["study_id"]:
            raise ValueError
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise FPVSConfigImportError("Missing or invalid Studio source-study UUID.") from exc
    visits, setups = source.get("visits"), source.get("setups")
    if (not isinstance(visits, list) or not visits or not isinstance(setups, dict)
            or not isinstance(source.get("project_id"), str) or not source["project_id"].strip()
            or not isinstance(source.get("project_title"), str) or not source["project_title"].strip()
            or source.get("collection_complete") is not True
            or type(source.get("roster_sequence")) is not int or source["roster_sequence"] < 1
            or digest(visits) != source.get("roster_revision")):
        raise FPVSConfigImportError("Studio cohort has invalid collection status, roster revision, sequence or title.")
    identifiers = set()
    for visit in visits:
        if not isinstance(visit, dict) or not all(isinstance(visit.get(k), str) and visit[k].strip()
                                                  for k in ("visit_id", "participant_number", "state")):
            raise FPVSConfigImportError("A Studio visit lacks its source identity.")
        key = visit["visit_id"]
        if key in identifiers or visit.get("setup_id") is not None and visit["setup_id"] not in setups:
            raise FPVSConfigImportError("Duplicate Studio visit or missing referenced setup.")
        if visit.get("execution_id") is not None and key != visit["execution_id"]:
            raise FPVSConfigImportError("Studio visit and execution identity disagree.")
        number = visit.get("participant_session_number")
        if number is not None and (type(number) is not int or number < 1):
            raise FPVSConfigImportError("Invalid participant visit number.")
        if not isinstance(visit.get("issues"), list) or not isinstance(visit.get("runs"), list):
            raise FPVSConfigImportError("Studio visit is missing recorded evidence or review issues.")
        if any(not isinstance(reason, str) for reason in visit["issues"]):
            raise FPVSConfigImportError("Invalid Studio visit review issue.")
        if visit.get("protocol_version_id") is not None:
            try:
                UUID(visit["protocol_version_id"])
            except (ValueError, TypeError, AttributeError) as exc:
                raise FPVSConfigImportError("Invalid as-run protocol version identifier.") from exc
        if "manual_version_assignment" in visit and not _valid_manual_version_assignment(visit):
            raise FPVSConfigImportError("Invalid manual version assignment in Studio visit.")
        electrodes = visit.get("manual_removed_electrodes")
        if electrodes is not None and (not isinstance(electrodes, list) or
                                      any(not isinstance(e, str) or not e.strip() for e in electrodes)):
            raise FPVSConfigImportError("Invalid electrode review in Studio visit.")
        if visit.get("recording") is not None and not isinstance(visit["recording"], dict):
            raise FPVSConfigImportError("Invalid Studio recording declaration.")
        if "session_markers" in visit:
            setup = setups.get(visit.get("setup_id"), {})
            try:
                validate_session_markers(visit, [
                    (setup.get("triggers") or {}).get("oddball_trigger_code", 55),
                    *(condition.get("trigger_code") for condition in setup.get("conditions", ())),
                ])
            except (ValueError, AttributeError, TypeError) as exc:
                raise FPVSConfigImportError(f"Invalid Studio session marker evidence for {key}: {exc}") from exc
        if visit["state"] == "completed" and not visit["issues"]:
            if not visit.get("execution_id") or not visit.get("protocol_version_id") or not visit.get("recording") or not visit.get("setup_id"):
                raise FPVSConfigImportError("Completed visit lacks the evidence needed for a recording match.")
            runs = visit["runs"]
            setup_conditions = {c["condition_id"]: c["name"] for c in setups[visit["setup_id"]]["conditions"]}
            if (not runs or any(not isinstance(run, dict) or run.get("state") != "completed"
                                or not isinstance(run.get("run_id"), str) or not run["run_id"].strip()
                                or run.get("condition_id") not in setup_conditions
                                or setup_conditions.get(run.get("condition_id")) != run.get("condition_name") for run in runs)
                    or len({run["run_id"] for run in runs}) != len(runs)):
                raise FPVSConfigImportError("Completed visit lacks a consistent recorded condition order.")
        identifiers.add(key)
    if any(not isinstance(s, dict) or digest(s) != key or s.get("project", {}).get("project_id") != source.get("project_id")
           for key, s in setups.items()):
        raise FPVSConfigImportError("A captured study setup has a conflicting fingerprint or project.")
    recorded = {(visit.get("recording") or {}).get("selected_backend") for visit in visits
                if visit["state"] == "completed" and not visit["issues"]}
    if recorded and recorded.issubset(STUDIO_MARKER_DIAGNOSTICS):
        raise FPVSConfigImportError(" ".join(STUDIO_MARKER_DIAGNOSTICS[backend] for backend in sorted(recorded)))
    scope = source.get("website_study")
    if scope is not None:
        fields = {"project_id", "experiment_id", "experiment_version", "protocol_sha256"}
        if (not isinstance(scope, dict) or set(scope) != fields or not all(isinstance(v, str) and v for v in scope.values())
                or not _SHA.fullmatch(scope["protocol_sha256"])):
            raise FPVSConfigImportError("Invalid website study identity.")
        try:
            UUID(scope["project_id"])
        except ValueError as exc:
            raise FPVSConfigImportError("Invalid website study UUID.") from exc
        for visit in visits:
            snapshot = setups.get(visit.get("setup_id"), {}).get("toolbox", {})
            if any(snapshot.get("study_id" if k == "project_id" else k) != v for k, v in scope.items()):
                raise FPVSConfigImportError("Website study destination conflicts with captured visit provenance.")
    # Studio shares a setup across recorders. Only the visit identifies the sampling grid.
    platforms = {}
    for visit in visits:
        if visit["state"] == "completed" and not visit["issues"]:
            platforms.setdefault(visit.get("setup_id"), {})[_hardware(visit)] = None
    errors = []
    for key, setup in setups.items():
        for platform in platforms.get(key, (None,)):
            try:
                imported = _study_setup(setup, platform, config_path, source_sha256)
                return with_study_roster(imported, source)
            except FPVSConfigImportError as exc:
                errors.append(str(exc))
    raise FPVSConfigImportError("No supported as-run setup can seed this project. " + " ".join(errors))


def _study_setup(setup, platform, config_path, source_sha256):
    from Main_App.projects.fpvs_config_import import FPVSConfigImportError, _import_setup

    result = _import_setup(setup, config_path, source_sha256, platform=platform)
    if result.frequency_protocol is None:
        raise FPVSConfigImportError("A captured study setup must include its frequency protocol.")
    return result


def _method(setup: dict, platform: str | None) -> tuple:
    result = _study_setup(setup, platform, Path("study.fpvsconfig"), hashlib.sha256(b"").hexdigest())
    return (result.event_map, result.frequency_protocol.to_manifest(), result.oddball_marker_code)


def _prior_unicorn_method(method, hardware, prior):
    """Recognize only approvals of the same setup calculated on the former 256 Hz grid."""
    from Main_App.projects.frequency_protocol import FrequencyProtocol, FrequencyProtocolError

    if hardware != "unicorn" or not prior or prior.get("method_sha256") == digest(method):
        return None
    event_map, protocol, code = method
    try:
        former = FrequencyProtocol.from_manifest(protocol).resolve_analysis_window(
            target_sampling_rate_hz=256, source_sampling_rates_hz=(),
        )
    except FrequencyProtocolError:
        return None  # Too short at 256 Hz, so no earlier approval was possible.
    legacy = event_map, former.to_manifest(), code
    return legacy if digest(legacy) == prior.get("method_sha256") else None


def _visit_selection(source, visit) -> StudioRecordingSelection | None:
    return studio_recording_selection(source["setups"][visit["setup_id"]], as_run=visit.get("recording") or {})


def _validate_run_evidence(run, condition_code, oddball_code, condition, compiled_refresh):
    """Reconcile occurrence completion and compact markers for a candidate recording."""
    identity = f"{run['condition_name']} ({run['run_id']})"
    # Playback can finish before a required task is interrupted.
    if "completion_status" in run and run["completion_status"] != "completed":
        raise ValueError(f"Studio did not confirm completion of {identity} and its required tasks.")
    for key in ("presentation_number", "attempt_number"):
        if key in run and (type(run[key]) is not int or run[key] < 1):
            raise ValueError(f"Studio run {identity} has an invalid {key}.")
    expected = {"condition_start": condition_code, "oddball_onset": oddball_code}
    problem = f"Studio marker evidence for {identity}"
    display = run.get("display")
    if display is not None and not isinstance(display, dict):
        raise ValueError(f"{problem} has invalid compiled display evidence.")
    display = display or {}
    limit = studio_completed_frame_count(run.get("completed_frames"), problem, planned=display.get("total_frames"))
    # The authored target may differ from the compiled rate. Compare only actual plan snapshots.
    run_refresh = display.get("refresh_hz")
    for rate in (compiled_refresh, run_refresh):
        if rate is not None and (type(rate) not in (int, float) or rate <= 0
                                 or (isinstance(rate, float) and not math.isfinite(rate))):
            raise ValueError(f"{problem} has an invalid compiled refresh rate.")
    if compiled_refresh is not None and run_refresh is not None and run_refresh != compiled_refresh:
        raise ValueError(f"{problem} has a refresh rate inconsistent with the compiled visit.")
    sequences, repeats = condition.get("sequence_count"), condition.get("oddball_cycle_repeats_per_sequence")
    expected_count = 1 + sequences * repeats if type(sequences) is int and type(repeats) is int else None
    for key in ("planned_event_count", "sent_events", "error_events"):
        if key in run and (type(run[key]) is not int or run[key] < 0):
            raise ValueError(f"{problem} has an invalid {key}.")
    if expected_count is not None and any(
        run[k] != expected_count for k in ("planned_event_count", "sent_events") if k in run
    ):
        raise ValueError(f"{problem} has a marker count that conflicts with the captured condition.")
    if run.get("error_events") or ("sent_events" in run and "planned_event_count" in run
                                  and run["sent_events"] != run["planned_event_count"]):
        raise ValueError(f"{problem} reports missing or failed sends.")
    declared = validate_studio_marker_code_map(run["code_map"], expected, problem) if "code_map" in run else None
    for key in ("planned_markers", "attempted_markers"):
        if key not in run:
            continue
        markers = run[key]
        if (not isinstance(markers, list) or not markers
                or (expected_count is not None and len(markers) != expected_count)
                or any(len(markers) != run[k] for k in ("planned_event_count", "sent_events") if k in run)):
            raise ValueError(f"{problem} has an incomplete {key} list.")
        if declared is not None and ("condition_start" not in declared
                                     or (len(markers) > 1 and "oddball_onset" not in declared)):
            raise ValueError(f"{problem} has a {key} entry inconsistent with the captured condition.")
        attempted = key == "attempted_markers"
        planned = run.get("planned_markers") if attempted else None
        if planned is not None and len(planned) != len(markers):
            raise ValueError(f"{problem} has sends that differ from its planned marker sequence.")
        width = 6 if attempted else 3
        last_frame, last_time = -1, 0
        last_index = None
        for i, marker in enumerate(markers):
            if not isinstance(marker, list) or len(marker) != width:
                raise ValueError(f"{problem} has an invalid {key} entry.")
            if attempted:
                index, frame, code, label, elapsed, status = marker
                if (type(index) is not int or index < 0 or (last_index is not None and index != last_index + 1)
                        or status != "sent"):
                    raise ValueError(f"{problem} has a failed or out-of-order marker attempt.")
                last_index = index
                if elapsed is not None:
                    valid_time = type(elapsed) is float and math.isfinite(elapsed) or type(elapsed) is int
                    if not valid_time or elapsed < last_time:
                        raise ValueError(f"{problem} has an invalid or out-of-order callback time.")
                    last_time = elapsed
            else:
                frame, code, label = marker
            # Both sequences must use the captured role and code at each position.
            if (type(frame) is not int or frame <= last_frame or type(code) is not int
                    or (i == 0 and frame != 0)
                    or label != ("oddball_onset" if i else "condition_start")
                    or code != (oddball_code if i else condition_code)):
                raise ValueError(f"{problem} has a {key} entry inconsistent with the captured condition.")
            if planned is not None and frame != planned[i][0]:
                raise ValueError(f"{problem} has sends that differ from its planned marker sequence.")
            last_frame = frame
        if limit is not None and last_frame >= limit:
            raise ValueError(f"{problem} has a {key} entry outside the completed frame range.")


def study_recording_consensus(source) -> tuple[str | None, StudioRecordingSelection | None]:
    """Resolve recorder and montage agreement independently across captured visits."""
    selections = set()
    for visit in source["visits"]:
        if visit["state"] == "completed" and not visit["issues"] and visit.get("setup_id"):
            try:
                selection = _visit_selection(source, visit)
            except ValueError:
                return None, None  # The review row reports the conflicting capture.
            if selection is None:
                return None, None
            selections.add(selection)
    platforms = {selection.platform for selection in selections}
    return (platforms.pop() if len(platforms) == 1 else None,
            selections.pop() if len(selections) == 1 else None)


def _visit_method(source, visit, methods: dict[tuple, tuple]):
    # Only the protocol is shared. Check each visit's acquisition and montage independently.
    setup_id = visit["setup_id"]
    platform = _hardware(visit)
    key = setup_id, platform
    if key not in methods:
        methods[key] = _method(source["setups"][setup_id], platform)
    recording = visit["recording"] or {}
    method = (methods[key], recording.get("selected_backend"), recording.get("acquisition_profile"))
    selection = _visit_selection(source, visit)
    # Retained visits from historical rosters already use the three-field digest.
    return (*method, selection.montage) if selection else method


def version_key(visit: Mapping[str, Any]) -> str:
    return visit.get("protocol_version_id") or "Unrecorded version"


def _pid(value: str) -> str:
    match = re.fullmatch(r"(?:p|sub|s)?(\d+)", value, re.I)
    return str(int(match[1])) if match else value.casefold()


@dataclass(frozen=True)
class ReviewRow:
    visit: dict
    previous: dict
    candidates: tuple[str, ...]
    status: str
    change: str
    problem: str
    cadence_difference: StudioCadenceDifference | None = None
    window_notice: str = ""


@dataclass(frozen=True)
class StudyReview:
    rows: tuple[ReviewRow, ...]
    files: dict[str, dict]
    omitted: dict[str, dict]
    folder: Path
    baseline: str | None
    prior: dict
    unreadable: dict[str, str] = field(default_factory=dict)
    source_sha256: str = ""
    existing_root: Path | None = None
    signal_ids: dict = field(default_factory=dict)
    header_sha256: str = ""
    sampling_rates: dict[str, float] = field(default_factory=dict)
    check_rates: bool = False

    def rate_warning(self, visit: Mapping, name: str) -> str:
        return _rate_warning(visit, name, self.sampling_rates)


def _configured_rate(visit):
    if _hardware(visit) == "brain_products":
        return visit["recording"].get("brainproducts_sampling_rate_hz")
    return None


def _rate_warning(visit, name, rates):
    configured, saved = _configured_rate(visit), rates.get(name)
    if configured is None or saved is None or math.isclose(configured, saved, rel_tol=1e-9):
        return ""
    return (f"Studio was configured for {configured:g} Hz. {name} records {saved:g} Hz. "
            "Check the recording and any resampling before matching this visit.")


def _review_header_digest(source: Mapping) -> str:
    # Includes the validated roster_revision that binds the ordered list of visits.
    return digest({key: value for key, value in source.items() if key != "visits"})


def _reviewed_visit_hashes(rows: tuple[ReviewRow, ...], visits: list, revision: str) -> list[str]:
    """Verify the list digest with the same canonical bytes needed for the per-visit receipts."""
    roster = hashlib.sha256(b"[")
    hashes = []
    for index, row in enumerate(rows):
        data = _canonical_bytes(row.visit)
        # A reloaded copy must match the reviewed bytes. Python equality
        # alone treats a JSON boolean and the integer 1 as interchangeable.
        if visits[index] is not row.visit and _canonical_bytes(visits[index]) != data:
            raise ValueError("Studio visit evidence changed after review. Reopen the roster before confirming.")
        if index:
            roster.update(b",")
        roster.update(data)
        hashes.append(hashlib.sha256(data).hexdigest())
    roster.update(b"]")
    if roster.hexdigest() != revision:
        raise ValueError("Studio visit evidence changed after review. Reopen the roster before confirming.")
    return hashes


def _recording_inventory(folder: Path, *, check_rates: bool, hash_names: set[str] | None = None):
    files, unreadable, signal_ids, rates = {}, {}, {}, {}
    for path in sorted(folder.rglob("*")):
        if not is_eeg_recording_file(path) or not path.is_file():
            continue
        if not path.resolve().is_relative_to(folder):
            raise ValueError(f"Recording resolves outside the selected folder: {path.name}")
        name = path.relative_to(folder).as_posix()
        try:
            if path.suffix.lower() in {".vhdr", ".bvrh"} and (hash_names is None or name in hash_names):
                members = recording_content_identity(path)
                components = {
                    "recording_sources": [{k: v for k, v in row.items() if k != "sha256"} for row in members],
                    "source_sha256_by_file": source_hashes_by_file(members),
                }
            else:
                components = companion_identity(path)
            if components:
                if check_rates and path.suffix.lower() in {".vhdr", ".bvrh"}:
                    from Main_App.io.brain_products import read_sampling_rate
                    rates[name] = read_sampling_rate(path)
                header = components["recording_sources"][0]
                identity = [header["size"], header["mtime_ns"]]
                signal = Path(components["recording_sources"][1]["path"])
                stat = signal.stat()
            else:
                signal = path
                stat = path.stat()
                identity = [stat.st_size, stat.st_mtime_ns]
                if hash_names is None or name in hash_names:
                    components["bdf_change_identity"] = bdf_change_identity(path, stat)
            signal_ids[name] = (stat.st_dev, stat.st_ino) if stat.st_ino else signal.resolve()
        except (OSError, ValueError) as exc:
            unreadable[name] = str(exc)
            continue
        files[name] = {"file_identity": identity, **components}
    return files, unreadable, signal_ids, rates


def _same_reviewed_recording(visit: Mapping, files: Mapping) -> bool:
    current = files.get(visit.get("raw_file"))
    return current is not None and all(visit.get(k) == v for k, v in current.items())


def _retained_recording_needs_review(visit: Mapping, files: Mapping, same_folder: bool) -> bool:
    return visit.get("decision") == "matched" and (not same_folder or not _same_reviewed_recording(visit, files))


def _compatible_recording(name: str, platform: str | None) -> bool:
    suffix = Path(name).suffix.casefold()
    return suffix in {".vhdr", ".bvrh"} if platform == "brain_products" else (
        platform in {"biosemi", "biosemi_active_three", "unicorn"} and suffix == ".bdf"
    )


def _accepted_project_id(previous, imported, root):
    if "project_id" in previous:
        return previous["project_id"]
    # Projects created before the manifest kept this field still retain the source export.
    original = next(iter(previous.get("history", ())), previous)
    if original["source_sha256"] == imported.source_sha256:
        return imported.provenance["project_id"]
    try:
        evidence = json.loads(studio_evidence_path(root, original["source_sha256"]).read_bytes())
        if (evidence["source_sha256"] == original["source_sha256"]
                and evidence["handoff"]["study_id"] == previous["study_id"]):
            return evidence["handoff"]["project_id"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    raise ValueError("Restore the accepted Studio study export before reviewing a different handoff.")


def _retry_plan(run: Mapping, conflict: str) -> dict:
    """Only immutable observations. Playback and sender attempts belong to each visit."""
    plan = {k: run[k] for k in ("run_id", "condition_id", "condition_name", "presentation_number",
                                "random_seed", "randomization", "display", "pre_stream_fixation_frames")
            if k in run}
    full = run.get("image_marker_evidence", run)
    if not isinstance(full, Mapping):
        raise ValueError("Invalid Studio continuation marker evidence.")
    if full is not run and "planned_markers" in run:
        plan["analysis_markers"] = run["planned_markers"]
        if not isinstance(full.get("planned_markers"), list):
            raise ValueError("Missing full Studio continuation marker plan.")
    # A receipt can survive a missing prelaunch snapshot. Empty historical
    # summaries establish neither a marker count nor a code map.
    mapping = full.get("code_map")
    if "planned_event_count" in full:
        count = full["planned_event_count"]
        if type(count) is not int or count < 0:
            raise ValueError(conflict)
        if count or mapping:
            plan["planned_event_count"] = count
    if mapping:
        if not isinstance(mapping, list) or any(
            not isinstance(m, Mapping) or not isinstance(m.get("label"), str) or type(m.get("code")) is not int
            for m in mapping
        ):
            raise ValueError("Invalid Studio continuation marker map.")
        plan["code_map"] = {
            ("oddball_onset" if m["label"] == "oddball" else m["label"]): m["code"] for m in mapping
        }
        if len(plan["code_map"]) != len(mapping):
            raise ValueError("Duplicate role in the retained Studio marker map.")
    # A schedule and a receipt can survive in different visits. Compare their
    # shared facts here only, without backfilling either exported record.
    if "planned_markers" in full:
        markers = full["planned_markers"]
        if not isinstance(markers, list) or plan.get("planned_event_count", len(markers)) != len(markers):
            raise ValueError(conflict)
        codes: dict[str, int] = {}
        for marker in markers:
            if (not isinstance(marker, list) or len(marker) != 3 or type(marker[0]) is not int
                    or type(marker[1]) is not int or not isinstance(marker[2], str)):
                raise ValueError(conflict)
            _, code, label = marker
            if codes.setdefault(label, code) != code:
                raise ValueError(conflict)
        if plan.get("code_map", codes) != codes:
            raise ValueError(conflict)
        plan.update(planned_markers=markers, planned_event_count=len(markers), code_map=codes)
    return plan


def _same_retry_plan(previous: Mapping, current: Mapping) -> bool:
    for key in previous.keys() & current.keys():
        left, right = previous[key], current[key]
        if type(left) is not type(right) or left != right:
            return False
        if key == "analysis_markers":
            # Compare directly on long plans, but never equate True with code 1.
            if not isinstance(left, list) or any(
                not isinstance(m, list) or len(m) != 3 or type(m[0]) is not int
                or type(m[1]) is not int or not isinstance(m[2], str)
                for markers in (left, right) for m in markers
            ):
                return False
        elif isinstance(left, (dict, list)) and key not in ("code_map", "planned_markers"):
            if _canonical_bytes(left) != _canonical_bytes(right):
                return False
    return True


def _check_continuation(visit: Mapping, executions: Mapping, parents: Mapping, successors: Counter) -> None:
    """Verify the retained restart chain without inferring missing history."""
    child_id = visit["visit_id"]
    seen = {child_id}
    protocol = visit.get("protocol_version_id")
    retained = {}
    next_attempts = {}
    runs = visit["runs"]
    while parent_id := parents.get(visit["visit_id"]):
        if successors[parent_id] > 1:
            raise ValueError(f"Studio visit {parent_id} has multiple continuations.")
        parent = executions.get(parent_id)
        if parent is None:
            return
        conflict = f"Studio continuation {child_id} conflicts with parent visit history at {parent_id}."
        before, after = parent.get("participant_session_number"), visit.get("participant_session_number")
        if (parent_id in seen or parent["state"] == "completed"
                or parent["participant_number"] != visit["participant_number"]
                or (before is not None and after is not None and before >= after)
                or (parent.get("protocol_version_id") and protocol and parent["protocol_version_id"] != protocol)):
            raise ValueError(conflict)
        seen.add(parent_id)
        protocol = protocol or parent.get("protocol_version_id")
        session = parent.get("session_id")
        original = isinstance(session, str) and session and not session.startswith(("continuation-", "recovery-"))
        prior = parent["runs"]
        if not prior:
            # A history-only visit can hide completed runs or another attempt.
            # Keep the known suffix for comparison, never infer its attempt count.
            next_attempts.clear()
        else:
            adjacent = bool(visit["runs"])
            offset = len(prior) - len(runs)
            if (offset < 0 or any(not isinstance(r, dict) for r in prior)
                    or (adjacent and any(r.get(k) not in (None, "completed") for r in prior[:offset]
                                         for k in ("state", "completion_status")))):
                raise ValueError(conflict)
            # A continuation is a suffix. Positions from the end stay fixed
            # even if a middle visit lacks the original schedule.
            for index, retry in enumerate(runs, -len(runs)):
                earlier = prior[index]
                attempt = earlier.get("attempt_number")
                status = earlier.get("completion_status")
                following = next_attempts.pop(index, retry.get("attempt_number")) if adjacent else None
                if status == "completed":
                    raise ValueError(conflict)
                if status == "not_started":
                    # Stopping before this occurrence consumes no attempt.
                    if attempt is not None or (original and following not in (None, 1)):
                        raise ValueError(conflict)
                    next_attempts[index] = following
                elif attempt is not None and (
                    type(attempt) is not int or attempt < 1 or (original and attempt != 1)
                    or (following is not None and following != attempt + 1)
                ):
                    raise ValueError(conflict)
                previous = _retry_plan(earlier, conflict)
                current = retained.get(index) or _retry_plan(retry, conflict)
                if not _same_retry_plan(previous, current):
                    raise ValueError(conflict)
                retained[index] = previous | current
            runs = prior
        visit = parent


def review_study(imported, folder: Path, existing=None, *, hardware: str | None = None) -> StudyReview:
    """Compare visits, reviewed matches and currently present files without writing."""
    from Main_App.processing.spectral_eligibility import short_window_notice

    source = imported.provenance
    folder = Path(folder).resolve(strict=True)
    if not folder.is_dir():
        raise ValueError("Choose the folder containing the lab's EEG recordings.")
    previous = {}
    baseline = None
    if existing is not None:
        saved = (existing.project_root / "project.json").read_bytes()
        previous = json.loads(saved).get("tools", {}).get(NAMESPACE)
        if not previous:
            raise ValueError("The existing project has no verified Studio study identity.")
        baseline = hashlib.sha256(saved).hexdigest()
    if previous:
        if previous["study_id"] != source["study_id"]:
            raise ValueError("This analysis project belongs to a different Studio study.")
        if _accepted_project_id(previous, imported, existing.project_root) != source["project_id"]:
            raise ValueError("The revised study names a different Studio project.")
        if (source["roster_sequence"] < previous["roster_sequence"] or
                source["roster_sequence"] == previous["roster_sequence"] and source["roster_revision"] != previous["roster_revision"]):
            raise ValueError("This handoff predates or conflicts with the accepted roster. Export the latest study.")
    visits = source["visits"]
    executions = {v["execution_id"]: v for v in visits if v.get("execution_id")}
    parents = {key: parent for key, v in executions.items()
               if (parent := studio_continuation_parent(v.get("session_id")))}
    successors = Counter(parents.values())
    check_rates = any(_configured_rate(visit) is not None for visit in visits)
    files, unreadable, signal_ids, rates = _recording_inventory(folder, check_rates=check_rates)
    signal_counts = Counter(signal_ids.values())
    by_pid: dict[str, list[str]] = {}
    for name in files:
        by_pid.setdefault(_pid(infer_raw_participant_id(name)), []).append(name)
    counts = Counter(_pid(v["participant_number"]) for v in visits)
    prior_visits = previous.get("visits", {})
    matched_signals = Counter(signal_ids[v["raw_file"]] for v in prior_visits.values()
                              if v["decision"] == "matched" and v.get("raw_file") in signal_ids)
    overlapping = {key for key, v in prior_visits.items() if v["decision"] == "matched"
                   and matched_signals[signal_ids.get(v.get("raw_file"))] > 1}
    same_folder = bool(previous) and Path(previous["raw_folder"]) == folder
    prior_people = {v["participant_number"] for v in prior_visits.values()}
    methods = {}
    rows = []
    for visit in visits:
        key = visit["visit_id"]
        prior = prior_visits.get(key, {})
        if prior.get("execution_id") and prior["execution_id"] != visit.get("execution_id"):
            raise ValueError(f"Studio visit {key} lost its execution identity. Check the source roster.")
        if prior and any(
            prior.get(field) is not None and prior[field] != visit.get(field)
            for field in ("participant_number", "participant_session_number")
        ):
            raise ValueError(f"Studio execution {key} changed participant or visit number. Check the source roster.")
        pid = _pid(visit["participant_number"])
        platform = _hardware(visit)
        candidates = tuple(name for name in by_pid.get(pid, ()) if _compatible_recording(name, platform))
        change = "new" if not prior else "unchanged" if digest(visit) == prior["evidence_sha256"] else "changed"
        if change == "new" and previous:
            change = "additional visit" if visit["participant_number"] in prior_people else "new participant"
        reason = ""
        notice = ""
        if "timing_qc_strict_violation" in visit["issues"]:
            reason = (
                "Studio flagged a strict timing violation. Review the affected run "
                "in the session summary or session_condition_history.csv."
            )
        elif not visit.get("setup_id") or not visit.get("participant_session_number") or visit["state"] != "completed" or visit["issues"]:
            reason = "Incomplete or unverified as-run evidence"
        elif not re.fullmatch("[A-Za-z0-9][A-Za-z0-9_-]*", visit["participant_number"]):
            reason = "Unsupported participant identifier"
        else:
            try:
                _check_continuation(visit, executions, parents, successors)
                setup_id = visit["setup_id"]
                method_key = setup_id, platform
                if method_key not in methods:
                    setup = source["setups"][setup_id]
                    methods[method_key] = _method(setup, platform), {c["condition_id"]: c for c in setup["conditions"]}
                (event_map, protocol, oddball), conditions = methods[method_key]
                notice = short_window_notice(protocol["expected_analyzed_oddball_cycles"], planned=True)
                selection = _visit_selection(source, visit)
                configured = _configured_rate(visit)
                if configured is not None and (type(configured) is not int or configured <= 0):
                    raise ValueError("Invalid Brain Products sampling rate in the Studio visit.")
                next_trigger = None
                for run in visit["runs"]:
                    _validate_run_evidence(
                        run, event_map[run["condition_name"].strip()], oddball, conditions[run["condition_id"]],
                        visit.get("compiled_refresh_hz"),
                    )
                    next_trigger = validate_studio_image_markers(
                        source["setups"][setup_id], run, conditions[run["condition_id"]],
                        compiled_refresh=visit.get("compiled_refresh_hz"), next_trigger=next_trigger,
                    )
                summary = visit.get("session_randomization", {})
                validate_studio_run_order(visit["runs"], summary, session_id=visit.get("session_id"))
                if ("manual_removed_electrodes" in summary and "manual_removed_electrodes" in visit
                        and summary["manual_removed_electrodes"] != visit["manual_removed_electrodes"]):
                    raise ValueError("Studio visit and completed session disagree on removed electrodes.")
                if hardware and platform != hardware:
                    reason = f"Recorded hardware {platform or 'unknown'} differs from project hardware {hardware}"
                elif selection and existing and not selection.matches(existing.preprocessing):
                    reason = f"Studio montage {selection.label} conflicts with the current project recording settings."
            except ValueError as exc:
                reason = str(exc)
        stable_match = same_folder and _same_reviewed_recording(prior, files)
        if key in overlapping and not reason:
            status = "ambiguous"
        elif change == "unchanged" and ((stable_match and not reason) or prior.get("decision") in {"awaiting_eeg", "excluded"}):
            status = prior["decision"]
        elif reason:
            status = "exception"
        elif prior.get("decision") == "matched" and not stable_match:
            status = "reconfirm_recording"
        elif len(candidates) == 1 and counts[pid] == 1 and signal_counts[signal_ids[candidates[0]]] == 1:
            status = "check_rate" if _rate_warning(visit, candidates[0], rates) else "clear"
        else:
            status = "ambiguous" if candidates else "missing"
        difference = None if reason else studio_visit_cadence_difference(source["setups"][visit["setup_id"]], visit)
        rows.append(ReviewRow(visit, prior, candidates, status, change, reason, difference, notice))
    ids = {row.visit["visit_id"] for row in rows}
    omitted = {key: row for key, row in prior_visits.items() if key not in ids and (
        row.get("in_source_roster", True) or key in overlapping or _retained_recording_needs_review(row, files, same_folder))}
    return StudyReview(tuple(rows), files, omitted, folder, baseline, previous, unreadable,
                       imported.source_sha256, existing.project_root if existing is not None else None, signal_ids,
                       _review_header_digest(source), rates, check_rates)


def _hardware(visit):
    selected = (visit.get("recording") or {}).get("selected_backend")
    return STUDIO_RECORDER_PLATFORMS.get(selected) if isinstance(selected, str) else None


def find_study_project(projects_root: Path, study_id: str, *, warnings: list[str] | None = None):
    from Main_App.projects.project import Project

    matches = []
    failures = []
    root = Path(projects_root)
    if not root.exists():
        return None
    for sibling in root.iterdir():
        if sibling.name.startswith("."):
            continue
        path = sibling / "project.json"
        try:
            if not sibling.is_dir():
                continue
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
            tools = payload.get("tools", {}) if isinstance(payload, dict) else None
            cohort = tools.get(NAMESPACE, {}) if isinstance(tools, dict) else None
            if not isinstance(cohort, dict):
                raise ValueError("Invalid project or Studio cohort metadata.")
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as exc:
            message = f"Could not check Studio study identity in {path}: {exc}"
            logger.warning("%s", message)
            failures.append(message)
            continue
        if cohort.get("study_id") == study_id:
            matches.append(path.parent)
    if len(matches) > 1:
        raise ValueError("Several Toolbox projects reference this study. Open the intended project before importing.")
    if warnings is not None:
        warnings.extend(failures)
    return Project.load(matches[0]) if matches else None


def _studio_recording_id(visit_id: str) -> str:
    return "studio_" + hashlib.sha256(visit_id.encode()).hexdigest()[:20]


def _reviewed_state(imported, review, decisions, omissions, versions, warnings, hardware):
    source = imported.provenance
    visits = source.get("visits")
    if (_review_header_digest(source) != review.header_sha256
            or not isinstance(visits, list) or len(visits) != len(review.rows)):
        raise ValueError("The Studio roster changed after review. Reopen the roster before confirming.")
    hashes = _reviewed_visit_hashes(review.rows, visits, source["roster_revision"])
    if not versions or set(versions) - {version_key(r.visit) for r in review.rows}:
        raise ValueError("Select an experiment version present in the roster.")
    confirmations = []
    if len(versions) > 1:
        confirmations = list(warnings)
        if len(confirmations) != 2 or any(value is not True for value in confirmations):
            raise ValueError("Mixing versions requires both comparability confirmations.")
    if set(omissions) != set(review.omitted) or any(v not in {"retain", "archive"} for v in omissions.values()):
        raise ValueError("Explicitly resolve each omitted visit before changing project membership.")
    matches = {}
    used = set()
    methods: dict[tuple, tuple] = {}
    selection = signature = None
    for row, evidence_sha256 in zip(review.rows, hashes, strict=True):
        visit, key = row.visit, row.visit["visit_id"]
        decision, name = decisions.get(key, (None, None))
        if decision not in {"matched", "awaiting_eeg", "excluded"}:
            raise ValueError(f"Confirm a recording or explicitly defer visit {key}.")
        if decision == "excluded" and row.previous.get("decision") != "excluded":
            raise ValueError("Scientific exclusion is recorded during QC. Defer an unavailable recording.")
        entry = {
            "execution_id": visit.get("execution_id"), "participant_number": visit["participant_number"],
            "participant_session_number": visit.get("participant_session_number"),
            "protocol_version_id": visit.get("protocol_version_id"), "setup_id": visit.get("setup_id"),
            "manual_removed_electrodes": visit.get("manual_removed_electrodes"),
            "evidence_sha256": evidence_sha256, "decision": decision, "in_source_roster": True,
        }
        if visit.get("session_markers"):
            entry["session_markers"] = deepcopy(visit["session_markers"])
        if "manual_version_assignment" in visit:
            entry["manual_version_assignment"] = deepcopy(visit["manual_version_assignment"])
        if decision == "matched":
            if row.problem or not name or name not in review.files or name in used:
                raise ValueError(f"Visit {key} requires a distinct reviewed recording and compatible evidence.")
            path = (review.folder / name).resolve(strict=True)
            if not path.is_relative_to(review.folder):
                raise ValueError("An EEG file changed after review. Review the roster again.")
            used.add(name)
            entry.update(raw_file=name, **review.files[name], recording_id=_studio_recording_id(key))
            method = _visit_method(source, visit, methods)
            entry["method_sha256"] = digest(method)
            # Preserve an identical historical receipt on a formatting-only re-export.
            if entry != row.previous:
                event_map = method[0][0]
                entry["condition_start_codes"] = [event_map[r["condition_name"].strip()] for r in visit["runs"]]
            platform = _hardware(visit)
            if not _compatible_recording(name, platform):
                raise ValueError(f"Recording hardware for {key} conflicts with the EEG file format.")
            if version_key(visit) in versions:
                if platform != hardware:
                    raise ValueError(f"Recording hardware for {key} conflicts with the selected hardware.")
                if signature is not None and method != signature:
                    raise ValueError("Selected versions have incompatible frequency, duration, marker or acquisition settings.")
                signature = method
                selection = _visit_selection(source, visit)
        matches[key] = entry
    if signature is None:
        for row in review.rows:
            if version_key(row.visit) in versions and not row.problem and row.visit.get("setup_id"):
                if _hardware(row.visit) != hardware:
                    raise ValueError("Selected visit hardware conflicts with the project recording system.")
                method = _visit_method(source, row.visit, methods)
                if signature is None:
                    selection = _visit_selection(source, row.visit)
                    signature = method
                elif method != signature:
                    raise ValueError("Selected visits have incompatible frequency, duration, marker or acquisition settings.")
        if signature is None:
            raise ValueError("The selected version has no supported as-run setup for this project.")
    for key, entry in review.prior.get("visits", {}).items():
        if key not in matches and not entry.get("in_source_roster", True):
            matches[key] = deepcopy(entry)
    for key, decision in omissions.items():
        prior = deepcopy(review.omitted[key])
        prior["in_source_roster"] = False
        if decision == "archive":
            prior["decision"] = "archived"
        elif _retained_recording_needs_review(prior, review.files, Path(review.prior["raw_folder"]) == review.folder):
            raise ValueError(f"The recording for omitted visit {key} differs from its approval. "
                             "Archive the previous membership or import a roster that includes the visit for review.")
        matches[key] = prior
    signature_digest = digest(signature)
    legacy = _prior_unicorn_method(signature[0], hardware, review.prior)
    legacy_digest = digest((legacy, *signature[1:])) if legacy else None
    for entry in matches.values():
        if entry["decision"] == "matched" and version_key(entry) in versions:
            if legacy_digest and entry.get("method_sha256") == legacy_digest:
                entry["method_sha256"] = signature_digest
            if entry.get("method_sha256") != signature_digest:
                raise ValueError("Retained visits use a method incompatible with the selected analysis.")
    selected_signals = [review.signal_ids[r["raw_file"]] for r in matches.values() if r["decision"] == "matched"]
    if len(selected_signals) != len(set(selected_signals)):
        raise ValueError("The same EEG signal cannot be matched to multiple Studio visits, including retained visits.")
    state = {
        **({"website_study": dict(source["website_study"])} if source.get("website_study") else {}),
        "study_id": source["study_id"], "project_id": source["project_id"], "roster_revision": source["roster_revision"],
        "roster_sequence": source["roster_sequence"], "raw_folder": str(review.folder),
        "versions": sorted(versions), "mixed_version_confirmations": confirmations,
        "visits": matches, "source_sha256": imported.source_sha256, "method_sha256": digest(signature[0]),
    }
    return state, signature[0], selection


@dataclass(frozen=True)
class StudioVisitOrder:
    evidence_sha256: str
    codes: tuple[int, ...]
    archive: str | None = None
    linked_restart: bool = False

    def check_session_markers(self, plan: Mapping | None) -> None:
        """A completed continuation starts a new recording with one restart."""
        if not isinstance(plan, Mapping):
            raise ValueError("Check the Studio recording in preflight again. Its marker plan is missing.")
        markers = plan.get("session_markers", ())
        if self.linked_restart:
            if (len(markers) != 1 or markers[0]["code"] != 59 or not plan.get("occurrences")
                    or markers[0]["sample"] >= plan["occurrences"][0]["onset_sample"]):
                raise ValueError("Expected one Studio restart (59) before the first condition. Check the visit assignment.")
        elif markers:
            raise ValueError("Unexpected Studio stop or restart in a completed visit. Check the recording assignment.")


def reviewed_visit_order(state: Mapping, key: str) -> StudioVisitOrder:
    """Collect only receipt metadata during recording discovery."""
    row = state["visits"][key]
    evidence = row.get("evidence_sha256")
    if not isinstance(evidence, str) or not _SHA.fullmatch(evidence):
        raise ValueError("Invalid Studio visit fingerprint. Review the study handoff again.")
    markers = row.get("session_markers", [])
    if not isinstance(markers, list) or (markers and (
        len(markers) != 1 or not isinstance(markers[0], Mapping)
        or markers[0].get("code") != 59 or markers[0].get("status") != "sent"
    )):
        raise ValueError("Invalid Studio session markers for a completed visit. Review the study handoff again.")
    if "condition_start_codes" in row:
        codes = row["condition_start_codes"]
        if not isinstance(codes, list) or not codes or any(type(c) is not int or c <= 0 for c in codes):
            raise ValueError("Invalid Studio condition order. Review the study handoff again.")
        return StudioVisitOrder(evidence, tuple(codes), linked_restart=bool(markers))
    # A retained visit may only be present in a previous roster.
    for receipt in (state, *reversed(state.get("history", ()))):
        original = receipt["visits"].get(key, {})
        source = receipt.get("source_sha256")
        if (original.get("in_source_roster", True) and original.get("evidence_sha256") == evidence
                and isinstance(source, str) and _SHA.fullmatch(source)):
            return StudioVisitOrder(evidence, (), source, linked_restart=bool(markers))
    raise ValueError("Cannot locate the approved Studio visit. Review the study handoff again.")


def archived_visit_orders(root: Path, source: str, requested: set[str]) -> dict[str, tuple[int, ...]]:
    """Recover orders from older receipts once per archive during background preflight."""
    path = studio_evidence_path(root, source)
    try:
        saved = json.loads(path.read_bytes(), object_pairs_hook=unique_studio_json_fields)
        if saved["source_sha256"] != source:
            raise ValueError("Mismatched Studio handoff receipt.")
        handoff = saved["handoff"]
        orders = {}
        methods = {}
        for visit in handoff["visits"]:
            signature = digest(visit)
            if signature not in requested:
                continue
            setup_id = visit["setup_id"]
            platform = _hardware(visit)
            if (setup_id, platform) not in methods:
                setup = handoff["setups"][setup_id]
                if digest(setup) != setup_id:
                    raise ValueError("The archived Studio setup changed after review.")
                methods[setup_id, platform] = _method(setup, platform)[0]
            codes = methods[setup_id, platform]
            orders[signature] = tuple(codes[r["condition_name"].strip()] for r in visit["runs"])
    except (OSError, KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ValueError(f"Cannot verify the approved Studio condition order. Review the study again. {exc}") from exc
    if orders.keys() != requested:
        raise ValueError("Archived Studio visits differ from the approved roster. Review the study again.")
    return orders


def selected_recording_visits(manifest: Mapping[str, Any] | None) -> dict[str, str] | None:
    """Map each active recording to its one approved visit."""
    cohort = (manifest or {}).get("tools", {}).get(NAMESPACE)
    if cohort is None:
        return None
    visits = {}
    for key, row in cohort["visits"].items():
        if row["decision"] == "matched" and version_key(row) in cohort["versions"]:
            recording = row["recording_id"]
            if recording in visits:
                raise ValueError("Two approved Studio visits share a recording. Review the study handoff again.")
            visits[recording] = key
    return visits


def selected_recording_ids(manifest: Mapping[str, Any] | None) -> set[str] | None:
    visits = selected_recording_visits(manifest)
    return None if visits is None else set(visits)


def commit_study_review(projects_root, imported, review, *, decisions, omissions, versions,
                        warnings=(), hardware=None, existing=None, group_assignments=None, accepted_unreadable=()):
    """Publish exactly the reviewed change, preserving source files and older receipts."""
    from Main_App.io.atomic_write import rename_with_retry
    from Main_App.projects.fpvs_config_import import _create_imported_project, _unique_project_root
    from Main_App.projects.project import Project

    if review.source_sha256 != imported.source_sha256 or review.existing_root != (
        existing.project_root if existing is not None else None
    ):
        raise ValueError("This review belongs to a different Studio export or Toolbox project. Reopen the roster.")
    if hardware is None:
        if existing:
            hardware = existing.preprocessing["hardware_platform"]
        elif imported.study_recording_platform:
            hardware = imported.study_recording_platform
        else:
            raise ValueError("Select the project recording system for this study.")
    hash_names = {name for decision, name in decisions.values() if decision == "matched"}
    present = {row.visit.get("visit_id") for row in review.rows}
    hash_names.update(visit["raw_file"] for key, visit in review.prior.get("visits", {}).items()
                      if key not in present and visit["decision"] == "matched" and omissions.get(key) != "archive")
    # Repeat the preview's checks without interpreting unverified, mutable visits.
    files, _, signal_ids, rates = _recording_inventory(
        review.folder, check_rates=review.check_rates, hash_names=hash_names,
    )
    if rates != review.sampling_rates or files.keys() != review.files.keys() or any(
        signal_ids.get(k) != review.signal_ids.get(k) for k in hash_names
    ) or any(
        any(review.files[name].get(k) != v for k, v in current.items()) for name, current in files.items()
    ):
        raise ValueError("The EEG folder changed after review. Reopen the roster to check its matches.")
    state, method, selection = _reviewed_state(imported, review, decisions, omissions, versions, warnings, hardware)
    if existing:
        return _publish(existing.project_root, imported, review, state, method, hardware, group_assignments or {}, selection)
    root = Path(projects_root).resolve()
    root.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(prefix=".studio-import-", dir=root) as staging:
        work = Path(staging) / "project"
        work.mkdir()
        _create_imported_project(work, replace(imported, recording_selection=selection))
        _publish(work, imported, review, state, method, hardware, {}, selection)
        from Main_App.projects.manifest_store import project_manifest_transaction
        with project_manifest_transaction(root / f".studio-import-{state['study_id']}"):
            unreadable = []
            if find_study_project(root, state["study_id"], warnings=unreadable) is not None:
                raise ValueError("This study was imported during review. Reopen it to update the existing project.")
            unreviewed = sorted(set(unreadable).difference(accepted_unreadable))
            if unreviewed:
                raise ValueError("Reopen the Studio import to review projects whose study identity could not be "
                                 "checked before creating a new project.\n" + "\n".join(unreviewed))
            destination = _unique_project_root(root, imported.project_title)
            rename_with_retry(work, destination)
    return Project.load(destination)


def _register_reviewed_visits(manifest, current, state, folder, group_assignments):
    from Main_App.projects.repeated_session_setup import make_session_id

    groups = manifest["groups"]
    sessions = manifest.setdefault("sessions", {})
    sources = manifest.setdefault("recording_sources", {})
    recordings = manifest.setdefault("recordings", {})
    participants = manifest.setdefault("participants", {})
    session_ids = {info["visit_index"]: key for key, info in sessions.items()}
    source_ids = {(info["group_id"], info["session_id"]): key for key, info in sources.items()}
    used_sessions = {key.casefold() for key in sessions}
    used_sources = {key.casefold() for key in sources}
    previous = current.manifest.get("tools", {}).get(NAMESPACE) or {}
    previous_visits = previous.get("visits", {})
    if previous and Path(previous["raw_folder"]) != folder:
        _relocate_study_sources(current, manifest, folder, previous)
    for key, visit in state["visits"].items():
        index = visit["participant_session_number"]
        if index is None:
            continue
        session = session_ids.get(index)
        if session is None:
            session = f"visit{index}"
            if session in used_sessions:
                session = make_session_id(session, used_sessions)
            used_sessions.add(session)
            sessions[session] = {"label": f"Visit {index}", "visit_index": index}
            session_ids[index] = session
        if visit["decision"] != "matched":
            continue
        existing_recording = current.recordings.get(visit["recording_id"], {})
        pid = visit["participant_number"]
        if previous_visits.get(key, {}).get("participant_number") == pid:
            pid = existing_recording.get("participant_id", pid)
        participant = participants.setdefault(pid, {})
        group = current.participants.get(pid, {}).get("group_id") or group_assignments.get(pid)
        if not group and len(groups) == 1:
            group = next(iter(groups))
        if group not in groups:
            raise ValueError(f"Select a canonical project group for participant {pid}.")
        participant["group_id"] = group
        source = source_ids.get((group, session))
        if not source:
            source = session
            source_key = source.casefold()
            if source_key in used_sources:
                source = f"{group}__{session}"
                source_key = source.casefold()
                if source_key in used_sources:
                    raise ValueError(f"Recording source ID {source} already identifies another group or session.")
            used_sources.add(source_key)
            source_ids[group, session] = source
            sources[source] = {"session_id": session, "group_id": group, "raw_input_folder": str(folder),
                               "reviewed_files_only": True}
        recording = recordings.setdefault(visit["recording_id"], {})
        recording.update(participant_id=pid, visit_index=index, session_id=session,
                         source_id=source, raw_file=str(folder / visit["raw_file"]))


def _relocate_study_sources(current, manifest, folder, previous):
    """Rebase cohort-owned registrations after the analyst chooses the moved EEG folder."""
    old_folder = Path(previous["raw_folder"])
    # Deferral drops the active recording_id, but the retained registration
    # must still agree with the latest match. A mismatch cannot be authorized
    # by a superseded approval for the same recording.
    ownership = {}
    for receipt in (previous, *reversed(previous.get("history", ()))):
        if len(ownership) == len(current.recordings):
            break
        if receipt.get("study_id") != previous["study_id"]:
            continue
        for key, visit in receipt.get("visits", {}).items():
            if visit.get("decision") != "matched":
                continue
            recording_id = visit.get("recording_id")
            row = current.recordings.get(recording_id)
            if not row or recording_id in ownership:
                continue
            # Inventory names retain subfolders. Compare the full reviewed
            # relative path, including for a deferred visit moved previously.
            path = Path(row["raw_file"])
            ownership[recording_id] = (
                recording_id == _studio_recording_id(key)
                and row["visit_index"] == visit.get("participant_session_number")
                and path.is_relative_to(old_folder)
                and path.relative_to(old_folder).as_posix() == visit.get("raw_file")
            )
    expected_groups = deepcopy(current.groups)
    for source_id, source in current.recording_sources.items():
        if not source.get("reviewed_files_only") or Path(source["raw_input_folder"]) != old_folder:
            continue
        members = {key: row for key, row in current.recordings.items() if row["source_id"] == source_id}
        if any(not ownership.get(key) for key in members):
            raise ValueError(f"Recording source {source_id} also contains registrations outside this Studio cohort. "
                             "Review its source folder in the project before relocating the study.")
        manifest["recording_sources"][source_id]["raw_input_folder"] = str(folder)
        for key, row in members.items():
            relative = Path(row["raw_file"]).relative_to(old_folder)
            manifest["recordings"][key]["raw_file"] = str(folder / relative)
        group = manifest["groups"][source["group_id"]]
        if group.get("raw_input_folder") and Path(group["raw_input_folder"]) == old_folder:
            group["raw_input_folder"] = str(folder)
            expected_groups[source["group_id"]]["raw_input_folder"] = str(folder)
    if current.groups_locked:
        # Project() has verified the original graph inside the transaction.
        # Authorize only this exact path substitution. The amended candidate
        # must match the independently derived groups before either lock is saved.
        from Main_App.projects.project import _group_lock_fingerprint

        manifest["groups_lock_fingerprint"] = _group_lock_fingerprint(expected_groups)


def _publish(root, imported, review, state, method, hardware, group_assignments, selection):
    from Main_App.io.atomic_write import atomic_write, replace_with_retry
    from Main_App.processing.raw_registration_state import registration_tool_updates
    from Main_App.projects.hardware import confirm_hardware_selection
    from Main_App.projects.manifest_store import project_manifest_transaction
    from Main_App.projects.project import Project, REPEATED_SESSION_PROJECT_SCHEMA_VERSION, _recordings_lock_fingerprint

    path = root / "project.json"
    with project_manifest_transaction(path) as transaction:
        current_bytes = path.read_bytes()
        if review.baseline and hashlib.sha256(current_bytes).hexdigest() != review.baseline:
            raise ValueError("Project changed after review. Reopen the whole-study handoff.")
        manifest = json.loads(current_bytes)
        previous = manifest.get("tools", {}).get(NAMESPACE, {})
        current = Project(root, manifest)
        if selection and (selection.platform != hardware or previous and not selection.matches(current.preprocessing)):
            raise ValueError(f"Studio montage {selection.label} conflicts with the project recording settings.")
        # A fresh export may serialize the same accepted roster differently.
        # Source project identity was checked in review, including for historical receipts.
        if (previous and previous.get("website_study") == state.get("website_study")
                and all(previous.get(key) == value for key, value in state.items() if key not in {"source_sha256", "project_id"})):
            return current
        registry = manifest.setdefault("tools", {})
        history = list(previous.get("history", ()))
        if previous:
            receipt = {k: v for k, v in previous.items() if k != "history"}
            history.append(receipt)
            state["previous_processing_run"] = previous.get("current_result", {}).get(
                "processing_run_id", previous.get("previous_processing_run"))
        state["history"] = history
        if not previous:
            manifest["groups"] = {"cohort": {"label": "Study cohort", "folder_name": "Cohort",
                                              "raw_input_folder": str(review.folder)}}
            manifest["preprocessing"] = (selection.apply(current.preprocessing) if selection else
                                         confirm_hardware_selection(current.preprocessing, hardware, confirmed_change=True))
        legacy = _prior_unicorn_method(method, hardware, previous)
        if legacy:
            if current.frequency_protocol.to_manifest() == legacy[1]:
                manifest["frequency_protocol"] = method[1]
        elif previous.get("method_sha256") != state["method_sha256"]:
            if previous and current.frequency_protocol.condition_trigger_maps is not None:
                raise ValueError("The revised method requires review of this project's source-specific trigger maps.")
            manifest.update(event_map=method[0], frequency_protocol=method[1])
        _register_reviewed_visits(manifest, current, state, review.folder, group_assignments)
        registry[NAMESPACE] = state
        manifest["schema_version"] = REPEATED_SESSION_PROJECT_SCHEMA_VERSION
        # The original locked graph was validated above. Validate the amended graph in canonical path form.
        candidate = deepcopy(manifest)
        candidate.pop("recordings_lock_fingerprint", None)
        registered = Project(root, candidate)
        if not previous:
            # Use the same canonical settings before and after the first processing lock.
            manifest["preprocessing"] = registered.manifest["preprocessing"]
        if current.groups_locked:
            manifest["recordings_lock_fingerprint"] = _recordings_lock_fingerprint(
                registered.sessions, registered.recording_sources, registered.recordings)
        active = sorted(selected_recording_ids(manifest))
        if previous:
            registry.update(registration_tool_updates(root, active, revised_cohort=True))
            prior_result = _preserve_reviewed_result(root, previous)
            if prior_result:
                history[-1]["previous_result"], history[-1]["previous_result_sha256"] = prior_result
        evidence = studio_evidence_path(root, imported.source_sha256)
        if not evidence.exists():
            evidence.parent.mkdir(parents=True, exist_ok=True)
            with atomic_write(evidence, replace=replace_with_retry) as stream:
                json.dump({"source_filename": imported.source_filename, "source_sha256": imported.source_sha256,
                           "handoff": imported.provenance}, stream, ensure_ascii=False, allow_nan=False)
        transaction.write(manifest)
    return Project.load(root)


def _preserve_reviewed_result(root: Path, previous: Mapping[str, Any]) -> tuple[str, str] | None:
    from Main_App.processing.artifact_freshness import (
        ANALYSIS_READY_FULL_AUDIT_ARTIFACT, StalePostProcessingArtifactError,
        canonical_artifact_path, require_current_artifact,
    )
    original = canonical_artifact_path(root, ANALYSIS_READY_FULL_AUDIT_ARTIFACT)
    try:
        require_current_artifact(root, ANALYSIS_READY_FULL_AUDIT_ARTIFACT, original)
    except StalePostProcessingArtifactError:
        return None
    coverage = digest({k: v for k, v in previous.items() if k != "history"})
    return archive_reviewed_result(root, original, coverage, previous.get("current_result", {}).get("workbook_sha256"))


def _released_result(root, workbook_path, manifest):
    from Main_App.processing.artifact_freshness import (
        ANALYSIS_READY_FULL_AUDIT_ARTIFACT, require_current_artifact,
    )
    from Main_App.processing.roi_coverage import require_project_final_release
    from Main_App.processing.recording_condition_outcomes import CELL_EXCLUDED
    state = manifest["tools"][NAMESPACE]
    workbook = Path(workbook_path).resolve(strict=True)
    require_current_artifact(root, ANALYSIS_READY_FULL_AUDIT_ARTIFACT, workbook)
    outcome, coverage, release = require_project_final_release(root)
    selected = selected_recording_ids(manifest)
    if {c.recording_id for c in coverage.cells} != selected or outcome.expected_plan_run_id == state.get("previous_processing_run"):
        raise ValueError("Run Processing and analysis for this reviewed cohort before releasing the new result.")
    included_ids = {cell.recording_id for cell in coverage.cells if cell.source_evidence is not None
                    and not cell.downstream_cell_excluded}
    unavailable_ids = {cell.recording_id for cell in coverage.cells if cell.source_evidence is None
                       and cell.outcome_status != CELL_EXCLUDED and not cell.downstream_cell_excluded}
    accepted = {key: r for key, r in state["visits"].items() if r.get("recording_id") in selected}
    with workbook.open("rb") as stream:
        fingerprint = hashlib.file_digest(stream, "sha256").hexdigest()
    return {
        "roster_revision": state["roster_revision"], "roster_sequence": state["roster_sequence"],
        "versions": state["versions"], "mixed_version_confirmations": state["mixed_version_confirmations"],
        "included": sorted(k for k, r in accepted.items() if r["recording_id"] in included_ids),
        "excluded": sorted(k for k, r in accepted.items() if r["recording_id"] not in included_ids | unavailable_ids),
        "unavailable": sorted(k for k, r in accepted.items() if r["recording_id"] in unavailable_ids - included_ids),
        "awaiting_eeg": sorted(k for k, r in state["visits"].items() if r["decision"] == "awaiting_eeg"),
        "processing_run_id": outcome.expected_plan_run_id, "release_fingerprint": release.fingerprint,
        "workbook": workbook.relative_to(root.resolve()).as_posix(), "workbook_sha256": fingerprint,
    }


def require_current_study_result(root: Path, workbook: Path, manifest: Mapping | None) -> None:
    """Check a downstream workbook against the reviewed cohort and still-active release."""
    state = (manifest or {}).get("tools", {}).get(NAMESPACE)
    if state is not None and (not state.get("current_result") or
                              state["current_result"] != _released_result(root, workbook, manifest)):
        raise ValueError("Run Processing and analysis for the reviewed cohort before using these results.")


def record_current_result(project_root: Path, workbook_path: Path) -> None:
    """Bind a verified released workbook to the exact reviewed study and processing run."""
    from Main_App.projects.manifest_store import project_manifest_transaction
    root = Path(project_root)
    manifest_path = root / "project.json"
    with project_manifest_transaction(manifest_path) as tx:
        manifest = json.loads(manifest_path.read_bytes())
        state = manifest.get("tools", {}).get(NAMESPACE)
        if state is None:
            return
        verified = _released_result(root, workbook_path, manifest)
        if verified != state.get("current_result"):
            state["current_result"] = verified
            tx.write(manifest)
