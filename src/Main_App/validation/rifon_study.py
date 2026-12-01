"""Read a pinned Rifon XP2 release, replay reviewed trials, and report spectral agreement."""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path

from .archive_manifest import REFERENCE_NAMES
from .rifon_manifest import RIFON_XP2


def selection(participant, condition):
    ids = tuple(RIFON_XP2) if participant == "all" else (str(participant if participant is not None else 301),)
    conditions = tuple(REFERENCE_NAMES) if condition == "both" else (str(condition),)
    if any(pid not in RIFON_XP2 for pid in ids) or any(code not in REFERENCE_NAMES for code in conditions):
        raise ValueError("Select Rifon XP2 participants 301–320 or all, and condition 50, 51 or both.")
    return ids, conditions


def archive_files(source, requested, checkpoint, checksum):
    """Identify inputs by OSF digest, retaining OSF names, alternate paths, and DOS 8.3 file names."""
    pending = {entry[2]: key for key, entry in requested.items()}
    candidates = {(Path(key[1]).suffix, length) for key, (_, length, _) in requested.items()}
    found = {}
    for directory, _, filenames in os.walk(source):
        checkpoint()
        for filename in filenames:
            path = Path(directory) / filename
            if path.suffix.lower() not in {".lw5", ".lw6", ".mat"}:
                continue
            if (path.suffix.lower(), path.stat().st_size) not in candidates:
                continue
            key = pending.pop(checksum(path, checkpoint), None)
            if key:
                found[key] = path
                if not pending:
                    return found
    pid, name = next(iter(pending.values()))
    ident = requested[(pid, name)][0]
    raise ValueError(f"Missing or changed Rifon release files ({len(pending)}). Check {pid} {name} (OSF {ident}).")


def run_study(source, out, ids, conditions, *, notify, checkpoint, checksum):
    from scipy.io import loadmat
    from .rifon import UnreadablePublishedRecording, compute_native, compare_to_archive, read_array
    from .rifon_results import CONDITIONS, regional_sums, write_group_effects, write_responses

    requested = {}
    for pid in ids:
        for role, entry in RIFON_XP2[pid].items():
            if role.startswith("raw_") or role.split("_")[1] in conditions:
                requested[pid, role] = entry
    total = len(ids) * len(conditions) + 1
    notify(0, total, "Checking the selected Rifon archive files")
    files = archive_files(source, requested, checkpoint, checksum)
    rows = []
    single = len(ids) == len(conditions) == 1
    responses = {}
    unavailable = {}
    for position, pid in enumerate(ids):
        native = {}
        for i, code in enumerate(conditions):
            notify(1 + position * len(conditions) + i, total, f"Replaying the saved decisions for Rifon {pid}, condition {code}")
            try:
                native[code] = compute_native(files[pid, "raw_header.lw5"], files[pid, "raw_signal.mat"],
                                              files[pid, f"reference_{code}_header.lw6"], condition=code,
                                              checkpoint=checkpoint)
            except UnreadablePublishedRecording as exc:
                if len(ids) == 1:
                    raise
                unavailable[pid] = str(exc)
                break
        if pid in unavailable:
            continue
        for code in conditions:
            responses[pid, code] = native[code].regional_sums
            header_name, spectrum_name = REFERENCE_NAMES[code]
            roles = {
                "raw_header.lw5": "raw_header.lw5", "raw_signal.mat": "raw_signal.mat",
                header_name: f"reference_{code}_header.lw6", spectrum_name: f"reference_{code}_spectrum.mat",
            }
            selected = {key: files[pid, role] for key, role in roles.items()}
            hashes = {key: requested[pid, role][2] for key, role in roles.items()}
            folder = out if single else out / pid / code
            folder.mkdir(exist_ok=True, parents=True)
            checkpoint()
            metrics = compare_to_archive(native.pop(code), selected[spectrum_name], folder, hashes,
                                         checkpoint=checkpoint, export_tables=single)
            archive = metrics["archive_precision"]
            harmonic = metrics["archive_precision_six_oddball_harmonics_plus_base"]
            rows.append({
                "participant": pid, "condition": code, "averaged_trials": metrics["review"]["averaged_trials"],
                "compared_values": archive["values"], "exact_at_archive_precision": archive["exact"],
                "max_abs_error_uV": metrics["all"]["max_abs_error_uV"],
                "values_within_1e-6_uV": metrics["all"]["within_1e-6_uV"],
                "max_archive_precision_error_uV": archive["max_abs_error_uV"],
                "exact_tagged_values": harmonic["exact"], "compared_tagged_values": harmonic["values"],
            })
    if not single:
        with (out / "participant_conditions.csv").open("w", encoding="utf8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    write_responses(out, responses)
    if unavailable:
        (out / "unavailable_raw.json").write_text(json.dumps(unavailable, indent=2), encoding="utf8")
    if len(ids) == 20 and set(conditions) == set(CONDITIONS):
        # A complete-case native group can have df=18. Keep its endpoints and results
        # separate from the supplemental published-N comparison using source derivatives.
        write_group_effects(out, responses)
        if unavailable:
            mixed = responses.copy()
            for pid in unavailable:
                for code in conditions:
                    checkpoint()
                    header = loadmat(files[pid, f"reference_{code}_header.lw6"], simplify_cells=True)["header"]
                    levels = read_array(files[pid, f"reference_{code}_spectrum.mat"], header)
                    labels = [c["labels"] for c in header["chanlocs"]]
                    mixed[pid, code] = regional_sums(levels.astype("float64"), labels)
            supplement = out / "mixed_input_group"
            supplement.mkdir()
            write_responses(supplement, mixed, deposited_participants=tuple(unavailable))
            write_group_effects(supplement, mixed, deposited_participants=tuple(unavailable))
    notify(total, total, "Finalizing study results")
    summary = {
        "participants": sorted({pid for pid, _ in responses}), "requested_participants": list(ids),
        "unavailable_raw_participants": unavailable, "conditions": list(conditions),
        "input_stage": "Published continuous EEG plus released Letswave processing history",
        "filter_width_evidence": "Reconstructed on five 301 condition-50 channels, then frozen",
        "max_abs_error_uV": max(row["max_abs_error_uV"] for row in rows),
        "compared_values": sum(row["compared_values"] for row in rows),
        "values_within_1e-6_uV": sum(row["values_within_1e-6_uV"] for row in rows),
        "exact_tagged_values": sum(row["exact_tagged_values"] for row in rows),
        "compared_tagged_values": sum(row["compared_tagged_values"] for row in rows),
    }
    if (out / "mixed_input_group").is_dir():
        summary["supplemental_mixed_input_group"] = "mixed_input_group/group_effects.json"
    if single:
        summary.update(source_sha256=hashes, archive_precision=archive)
    return summary
