"""Register separate, onset-marked BioSemi repetitions without copying raw data."""
from __future__ import annotations

import csv
from collections.abc import Sequence
from copy import copy, deepcopy
from dataclasses import dataclass
from pathlib import Path

from .grouping import validate_condition_output_names, validate_group_folder_name
from .manifest_roster import _relativize
from .manifest_store import project_manifest_transaction


@dataclass(frozen=True)
class TrialRecording:
    participant: str
    condition: str
    repetition: int
    path: Path
    onset_code: int
    expected_sha256: str = ""
    scalp_banks: str = ""


@dataclass(frozen=True)
class TrialImport(Sequence):
    rows: tuple[TrialRecording, ...]
    coverage_notes: tuple[str, ...]

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, index):
        return self.rows[index]


def _release_scalp_banks(expected_sha256):
    from Main_App.validation.barnes_release import BDF_SHA256

    # The nine P06 source files contain all eight BioSemi amplifier banks.
    if expected_sha256 and any(expected_sha256 == digest and filename.startswith("p06_")
                               for filename, digest in BDF_SHA256.items()):
        return "A+B"
    return ""


BARNES_BANK_NOTE = ("P06: the nine public BDFs expose 256 bank channels. Read A1-A32 and B1-B32 "
                    "as the 64 scalp electrodes for this setup.")


def _positive_integer(value, label, *, maximum=None):
    if isinstance(value, bool) or not str(value).isascii() or not str(value).isdigit():
        raise ValueError(f"{label} must be a positive integer.")
    result = int(value)
    if result <= 0 or (maximum is not None and result > maximum):
        raise ValueError(f"Invalid {label}: {result}.")
    return result


def _validate(rows):
    checked = []
    keys, files = set(), set()
    participants, conditions = {}, {}
    for row in rows:
        for label, seen in ((row.participant, participants), (row.condition, conditions)):
            if validate_group_folder_name(label) != label or seen.setdefault(label.casefold(), label) != label:
                raise ValueError(f"Ambiguous trial label: {label!r}.")
        repetition = _positive_integer(row.repetition, "repetition")
        onset_code = _positive_integer(row.onset_code, "onset code", maximum=65535)
        path = Path(row.path).resolve(strict=True)
        if not path.is_file() or path.suffix.lower() != ".bdf":
            raise ValueError(f"Expected a BioSemi BDF file: {path.name}.")
        key = row.participant, row.condition, repetition
        if key in keys or path in files:
            raise ValueError(f"Duplicate trial or recording: {path.name} ({key}).")
        keys.add(key)
        files.add(path)
        if row.scalp_banks not in ("", "A+B"):
            raise ValueError(f"Unknown scalp bank selection {row.scalp_banks!r}. Leave blank or specify A+B.")
        checked.append(TrialRecording(*key, path, onset_code, row.expected_sha256, row.scalp_banks))
    if not checked:
        raise ValueError("No trial recordings were selected.")
    validate_condition_output_names(conditions.values())
    return sorted(checked, key=lambda r: (r.participant, r.condition, r.repetition))


def barnes_trial_rows(folder):
    from Main_App.validation.barnes_release import BDF_SHA256, COHORT, _input_trials

    rows = []
    for (pid, condition, rep), path in _input_trials(Path(folder), COHORT).items():
        digest = BDF_SHA256.get(path.name.lower())
        if digest is None:
            raise ValueError(f"Unexpected filename in the Barnes release: {path.name}.")
        rows.append(TrialRecording(f"P{pid:02d}", condition, rep, path, 255, digest, _release_scalp_banks(digest)))
    return TrialImport(tuple(_validate(rows)), (
        BARNES_BANK_NOTE,
        "P02 faces: the public archive contains no repetitions.",
        "P07 original words, repetition 2: the released 02real replacement is used; the aborted first take is excluded.",
    ))


def read_trial_table(csv_path):
    path = Path(csv_path).resolve()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"source_file", "participant", "condition", "repetition", "onset_code"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError("CSV requires columns: " + ", ".join(sorted(required)))
        if len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError("Trial table contains duplicate column headers.")
        rows = []
        for line, row in enumerate(reader, start=2):
            if None in row or any(not row.get(key) for key in required):
                raise ValueError(f"Trial table row {line} contains a missing or extra field.")
            rows.append(TrialRecording(row["participant"], row["condition"], row["repetition"],
                                       path.parent / row["source_file"], row["onset_code"], scalp_banks=row.get("scalp_banks") or ""))
        return _validate(rows)


def save_trial_recordings(project, rows):
    from .project import Project

    coverage_notes = list(getattr(rows, "coverage_notes", ()))
    rows = _validate(rows)
    entries = []
    for row in rows:
        stat = row.path.stat()
        entries.append(dict(participant=row.participant, condition=row.condition, repetition=row.repetition,
                            source_file=_relativize(project.project_root, row.path), onset_code=row.onset_code,
                            size_bytes=stat.st_size, modified_ns=stat.st_mtime_ns, expected_sha256=row.expected_sha256,
                            scalp_banks=row.scalp_banks))
    with project_manifest_transaction(project.manifest_path):
        current = Project.load(project.project_root)
        if len(current.groups) > 1 or current.recordings or current.recording_sources:
            raise ValueError("Import trial recordings into a single-group project without registered recording sessions.")
        previous = current.manifest.get("tools", {}).get("trial_recordings")
        previous_rows = [{**row, "scalp_banks": row.get("scalp_banks", _release_scalp_banks(row.get("expected_sha256")))}
                         for row in previous["rows"]] if previous else []
        if previous and previous_rows != entries:
            raise ValueError("This project already has a different trial map. Use a new project for these trials.")
        participant_ids = {row.participant for row in rows}
        if set(current.participants) - participant_ids or any(p.get("raw_file") for p in current.participants.values()):
            raise ValueError("Trial recordings require a project without conflicting participant recordings.")
        staged = copy(current)
        staged.manifest = deepcopy(current.manifest)
        staged.manifest.setdefault("tools", {})["trial_recordings"] = {"version": 1, "rows": entries, "coverage_notes": coverage_notes}
        group_id = next(iter(current.groups), None)
        staged.participants = {pid: current.participants.get(pid) or ({"group_id": group_id} if group_id else {"display_label": pid})
                               for pid in sorted(participant_ids)}
        staged.save(updated_tool_namespaces=("trial_recordings",))
        vars(project).update(vars(staged))


def trial_rows_for_project(project):
    mapping = project.manifest.get("tools", {}).get("trial_recordings", {})
    if mapping.get("version") != 1:
        raise ValueError("Missing or unsupported trial map.")
    rows = []
    for item in mapping["rows"]:
        path = project.project_root / item["source_file"]
        stat = path.stat()
        if stat.st_size != item["size_bytes"] or stat.st_mtime_ns != item["modified_ns"]:
            raise ValueError(f"Trial recording changed after import: {path.name}.")
        digest = item.get("expected_sha256", "")
        banks = item.get("scalp_banks", _release_scalp_banks(digest))
        rows.append(TrialRecording(item["participant"], item["condition"], item["repetition"],
                                   path, item["onset_code"], digest, banks))
    return _validate(rows)
