"""Deterministic harmonic-selection and frequency-QC cases for checkout comparison."""

import hashlib
import json
import os
from dataclasses import asdict
from datetime import datetime
from pathlib import Path


def policy_parity_outputs(work: Path) -> dict:
    import numpy as np
    import xlsxwriter
    from Main_App.processing import frequency_domain_qc as qc
    from Tools.Stats.analysis import dv_policy_group_significant as adaptive
    from Tools.Stats.analysis.dv_policy_fixed_predefined import build_fixed_harmonic_selection
    from Tools.Stats.analysis.dv_policy_settings import (
        HARMONIC_PROFILE_FIXED_ID, HARMONIC_PROFILE_LEGACY_ID,
        HARMONIC_PROFILE_SIGNIFICANT_ONLY_ID, HARMONIC_PROFILE_TWO_CONSECUTIVE_FAILURES_ID,
        normalize_dv_policy,
    )

    work.mkdir(parents=True, exist_ok=True)
    (work / "project.json").write_text('{"schema_version":"2.1.0"}', encoding="utf-8")
    workbook = work / "P01_Faces.xlsx"
    with xlsxwriter.Workbook(workbook) as book:
        book.set_properties({"created": datetime(2020, 1, 1)})
        sheet = book.add_worksheet("FullFFT Amplitude (uV)")
        frequencies = np.arange(36) * 0.3
        amplitudes = 1 + 0.05 * np.sin(np.arange(36))
        amplitudes[[4, 16]] = [10, 8]
        sheet.write_row(0, 0, ["Electrode", *(f"{f:.4f}_Hz" for f in frequencies)])
        sheet.write_row(1, 0, ["O1", *amplitudes])
    os.utime(workbook, (1_700_000_000, 1_700_000_000))
    outputs = {}

    def record_metadata(name, metadata):
        # Wall time is the only nondeterministic field with these project-relative inputs.
        payload = {k: v for k, v in metadata.items() if k != "selection_cache_saved_at"}
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        outputs[name] = hashlib.sha256(encoded).hexdigest()

    for profile in (HARMONIC_PROFILE_LEGACY_ID, HARMONIC_PROFILE_SIGNIFICANT_ONLY_ID,
                    HARMONIC_PROFILE_TWO_CONSECUTIVE_FAILURES_ID):
        selected = adaptive.build_group_significant_harmonic_selection(
            subjects=["P01"], conditions=["Faces"], subject_data={"P01": {"Faces": str(workbook)}},
            project_root=work, rois={"Posterior": ["O1"]}, base_frequency_hz=6.0,
            oddball_frequency_hz=1.2, max_freq=4.8, log_func=lambda _: None,
            settings=normalize_dv_policy({"harmonic_selection_profile": profile}),
        )
        metadata = selected.to_metadata()
        record_metadata(f"{profile}/computed", metadata)
        record_metadata(f"{profile}/restored", adaptive.group_significant_selection_from_metadata(metadata).to_metadata())
        outputs[f"{profile}/fingerprint"] = metadata["selection_fingerprint"]
    fixed = build_fixed_harmonic_selection(
        requested_values="1.2, 6.0, 7.2", bca_columns=["1.2000_Hz", "6.0000_Hz", "7.2000_Hz"],
        base_frequency_hz=6.0,
    )
    record_metadata(HARMONIC_PROFILE_FIXED_ID, fixed.to_metadata())
    legacy = adaptive.group_significant_selection_from_metadata({"included_harmonics_hz": [1.2]})
    record_metadata("legacy-included-only", legacy.to_metadata())

    def decision(action, **scope):
        row = dict(version=qc.FREQUENCY_DOMAIN_QC_DECISION_VERSION, decision=action, **scope)
        return {**row, "decision_fingerprint": qc._hash_payload(row)}

    decisions = [
        decision(qc.DECISION_EXCLUDE_CONDITION, participant_id="P1", condition="Faces"),
        decision(qc.DECISION_EXCLUDE_CONDITION, recording_id="P1_V2", participant_id="P1", condition="Objects"),
        decision(qc.DECISION_EXCLUDE_PARTICIPANT, participant_id="P4", roi="Retired"),
        {**decision(qc.DECISION_EXCLUDE_RECORDING, recording_id="P5_V1"), "recording_id": "P6_V1"},
    ]
    for complete in (False, True):
        exclusions = qc.frequency_domain_exclusions_from_state({
            "review_complete": complete, "downstream_outputs_stale": True, "review_decisions": decisions,
            "manual_participant_exclusions": [{"participant_id": " p2 "}],
            "manual_recording_exclusions": [{"participant_id": "P3", "recording_id": "p3_v2"}],
            "auto_participant_exclusions": [{"participant_id": "P7"}],
        })
        outputs[f"review-complete-{complete}"] = {
            field: sorted(value) if isinstance(value, frozenset) else value
            for field, value in asdict(exclusions).items()
        }
    return outputs
