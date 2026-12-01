"""Replay archived analyses into a new, self-contained folder in an active project.

The replay consumes immutable study inputs separately from standard project recording
admission. Inputs are verified against the published release before numerical processing.
"""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import CancelledError
from datetime import datetime, timezone
from hashlib import sha256
from importlib.metadata import version
import json
import platform
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .archive_manifest import BAKER_FILES


def _sha256(path: Path, checkpoint: Callable[[], None]) -> str:
    digest = sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            checkpoint()
            digest.update(chunk)
    return digest.hexdigest()


def _baker_ids(participant):
    from .baker import COHORT

    if participant is None:
        return COHORT
    raw = str(participant)
    if raw.isascii() and raw.isdecimal() and len(raw) <= 3 and raw.zfill(3) in COHORT:
        return (raw.zfill(3),)
    raise ValueError("Select one participant in Baker’s published 47-person cohort.")


def run_published_replay(
    study_id: str,
    input_dir: str | Path,
    project_root: str | Path,
    *,
    participant: int | str | None = None,
    condition: str = "50",
    recipe: str = "released_code",
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> Path:
    """Run one supported published study and return the completed directory.

    Baker takes the extracted reviewed EEGLAB folder; Rifon takes an extracted folder
    containing its four published input files. No network or MATLAB process is used.
    Cancellation raises concurrent.futures.CancelledError and discards the unfinished run.
    """
    def checkpoint():
        if cancelled is not None and cancelled():
            raise CancelledError("Study replay cancelled.")

    def notify(completed, total, message):
        checkpoint()
        if progress is not None:
            progress(completed, total, message)

    checkpoint()
    if recipe != "released_code" and (study_id != "mazancieux_2026" or recipe != "paper_order_100hz"):
        raise ValueError("The alternative filter order is available only for Mazancieux.")
    if study_id != "rifon_2026" and str(condition) != "50":
        raise ValueError("Only the Rifon study accepts a condition selection.")
    if not input_dir or not project_root:
        raise ValueError("Select an input folder and an active Toolbox project.")
    source = Path(input_dir).resolve(strict=True)
    root = Path(project_root).resolve(strict=True)
    if not source.is_dir() or not (root / "project.json").is_file():
        raise ValueError("Select an extracted archive folder and a project containing project.json.")
    if study_id == "baker_2025":
        ids = _baker_ids(participant)
        if str(condition) != "50":
            raise ValueError("Baker always replays the four published conditions together.")
        names = [name for name in BAKER_FILES if name[:3] in ids]
        missing = [name for name in names if not (source / name).is_file()]
        if missing:
            raise ValueError(f"Missing {len(missing)} reviewed Baker file(s), including {missing[0]}.")
        run_label = ids[0] if len(ids) == 1 else "cohort"
    elif study_id == "rifon_2026":
        from .rifon_study import selection

        ids, codes = selection(participant, condition)
        run_label = f"{ids[0] if len(ids) == 1 else 'cohort'}-{'-'.join(codes)}"
    elif study_id in {"barnes_2021", "derosa_2022", "mazancieux_2026"}:
        # Participants may have study-specific naming schemes. Never use user input
        # as a destination path component; the study service validates selections.
        run_label = "cohort" if participant is None else "participant"
    else:
        raise ValueError(f"Unknown published study: {study_id}")

    parent = root / "Study Replications"
    if parent.resolve().parent != root or parent.is_symlink() or parent.is_junction():
        raise ValueError("Study Replications must be a directory inside the active project.")
    parent.mkdir(exist_ok=True)
    # A private sibling stage ensures that failed, concurrent and repeated runs never
    # overwrite previous results or expose an incomplete report as a successful run.
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")
    dest = parent / f"{study_id}-{run_label}-{stamp}-{uuid4().hex[:8]}"
    with TemporaryDirectory(dir=parent, prefix=".replay-") as temporary:
        out = Path(temporary) / "results"
        out.mkdir()
        if study_id == "baker_2025":
            from .baker import CONDITIONS, method_provenance, replay
            from .baker_results import write_baker_results

            hashes = {}
            outputs = {}
            for i, pid in enumerate(ids):
                notify(i, len(ids), f"Checking and replaying Baker participant {pid}")
                for name in names:
                    if name[:3] == pid:
                        if _sha256(source / name, checkpoint) != BAKER_FILES[name]:
                            raise ValueError(f"{name} differs from the published Baker release.")
                        hashes[name] = BAKER_FILES[name]
                outputs[pid] = replay(source, out, pid, checkpoint=checkpoint)
            checkpoint()
            write_baker_results(out, outputs)
            detail = {
                "participants": list(ids),
                "conditions": list(CONDITIONS),
                "input_stage": "Author-reviewed, ICA-pruned and interpolated EEGLAB epochs",
                **method_provenance(),
                "source_sha256": hashes,
            }
            total = len(ids)
        elif study_id == "rifon_2026":
            from .rifon_study import run_study

            detail = run_study(source, out, ids, codes, notify=notify, checkpoint=checkpoint, checksum=_sha256)
        else:
            options = {}
            if study_id == "barnes_2021":
                from .barnes import run_study
            elif study_id == "derosa_2022":
                from .derosa import run_study
            else:
                from .mazancieux import run_study
                options.update(recipe=recipe, completed_runs_root=parent)
            detail = run_study(source, out, participant=participant, progress=progress, cancelled=cancelled, **options)
        runtime = {pkg: version(pkg) for pkg in ("numpy", "scipy", "mne")}
        runtime["python"] = platform.python_version()
        (out / "report.json").write_text(
            json.dumps({**detail, "study": study_id, "runtime": runtime,
                        "completed_utc": datetime.now(timezone.utc).isoformat()}, indent=2, allow_nan=False),
            encoding="utf-8",
        )
        if study_id == "baker_2025":
            notify(total, total, "Finalizing study results")
        checkpoint()
        out.rename(dest)
    return dest
