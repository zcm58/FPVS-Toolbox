"""Compare saved project manifests and legacy QC policy decisions across checkouts."""

import hashlib
from itertools import product
import json
from pathlib import Path


def project_parity_outputs(work: Path) -> dict[str, str]:
    from Main_App.projects import (
        DatasetIndexError, ExperimentalQcSettings, Project, RawSpectralScreeningSettings,
        SummedBcaScreeningSettings, load_project_dataset_index, normalize_preprocessing_settings,
        removed_electrode_detection_choice_was_saved,
    )
    from tests.project_io.test_project_recording_dataset_index import _workbook, _write_repeated_project

    outputs = {}
    mode_key = "removed_electrode_detection_mode"
    prefix = "removed_electrode_detection_choice_"
    for status in (None, "ready", "confirmation_required", "malformed"):
        digest = hashlib.sha256()
        for mode, legacy, version, source in product(
            (None, "off", "manual", "auto", "invalid"), (None, True, False, "invalid"),
            (None, "1.0.0", "unknown"), (None, "legacy_missing", "user_confirmed", "invalid_saved_value", "unknown"),
        ):
            raw = {key: value for key, value in (
                (mode_key, mode), ("detect_removed_electrodes", legacy), (prefix + "schema_version", version),
                (prefix + "status", status), (prefix + "source", source),
            ) if value is not None}
            result = normalize_preprocessing_settings(raw), removed_electrode_detection_choice_was_saved(raw)
            digest.update(json.dumps(result, ensure_ascii=False).encode())
        outputs[f"detector-choice/{status}"] = digest.hexdigest()

    for screen in (RawSpectralScreeningSettings, SummedBcaScreeningSettings):
        digest = hashlib.sha256()
        for key, default in screen().to_manifest().items():
            for value in (default, str(default), None, False, 0, -1, "invalid", float("nan")):
                try:
                    result = screen.from_manifest({key: value}).to_manifest()
                except ValueError as exc:
                    result = (type(exc).__name__, str(exc))
                digest.update(json.dumps(result).encode())
        outputs[screen.__name__] = digest.hexdigest()

    for label, preprocessing in (("missing", {}), ("manual", {mode_key: "manual"}),
                                 ("legacy", {"detect_removed_electrodes": True})):
        project_root = work / label
        project_root.mkdir(parents=True)
        manifest = project_root / "project.json"
        manifest.write_text(json.dumps({
            "name": label, "preprocessing": preprocessing,
            "experimental_qc": {"schema_version": "1.0.0"},
            "tools": {"snr_plot": {"plot_settings": {"spectral_qc_enabled": False}}},
        }), encoding="utf-8")
        project = Project.load(project_root)
        project.save()
        outputs[f"{label}/saved"] = hashlib.sha256(manifest.read_bytes()).hexdigest()
        reopened = Project.load(project_root)
        reopened.update_experimental_qc_settings(ExperimentalQcSettings.for_new_project())
        reopened.save()
        outputs[f"{label}/updated"] = hashlib.sha256(manifest.read_bytes()).hexdigest()

    project_root = work / "index"
    excel_root = _write_repeated_project(project_root)
    _workbook(excel_root, condition="Faces", group_folder="Birth Control", recording_id="rec_p01_luteal")
    index = load_project_dataset_index(project_root)
    digest = hashlib.sha256()
    for group, recording, session, strict in product(
        (None, ["birth_CONTROL"], ["control"], ["unknown"]),
        (None, ["REC_p01_luteal"], ["rec_p02_luteal"], ["unknown"]),
        (None, ["Luteal"], ["follicular"], ["unknown"]), (False, True),
    ):
        try:
            records = index.select(group_ids=group, recording_ids=recording, session_ids=session,
                                   require_nonempty_groups=strict, require_nonempty_recordings=strict,
                                   require_nonempty_sessions=strict)
            result = [(row.recording_id, row.session_id, row.condition, row.path.name) for row in records]
        except DatasetIndexError as exc:
            result = (type(exc).__name__, str(exc))
        digest.update(json.dumps(result).encode())
    outputs["repeated-session-selection"] = digest.hexdigest()
    return outputs
