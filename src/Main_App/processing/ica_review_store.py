"""Project-local, non-executable ICA fit and human-review evidence artifacts."""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from Main_App.io.atomic_write import atomic_write, replace_with_retry
from Main_App.processing.ica_settings import ICLABEL_METHOD, SHA256
from Main_App.processing.interpolation_methods import source_revision


logger = logging.getLogger(__name__)


def _digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def cache_root(project_root):
    root = Path(project_root).resolve(strict=True)
    folder = root / ".fpvs_cache" / "ica_review_v1"
    if not folder.resolve().is_relative_to(root):
        raise ValueError("ICA cache must be inside the active project.")
    return folder


def child(folder, name):
    path = folder / name
    if path.resolve().parent != folder.resolve() or path.is_symlink():
        raise ValueError("Invalid path in the ICA review cache.")
    return path


def source_folder(project_root, source_key):
    folder = child(cache_root(project_root), source_key)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def recording_source_key(project_root, source):
    root = Path(project_root).resolve()
    source = Path(source).resolve()
    locator = source.relative_to(root).as_posix() if source.is_relative_to(root) else str(source)
    return hashlib.sha256(locator.encode()).hexdigest()


def _identity(index):
    payload = {key: val for key, val in index.items() if key != "fit_id"}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def read_index(folder):
    path = child(folder, "index.json")
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(index, dict) or index.get("fit_id") != _identity(index):
            return None
        if not all(SHA256.fullmatch(index[k]) for k in ("input_id", "model_hash", "evidence_hash")):
            return None
        return index
    except (FileNotFoundError, UnicodeError, KeyError, TypeError, ValueError):
        return None


def _recorded_source_revision(folder, fit_id):
    try:
        return child(folder, fit_id + ".source").read_text(encoding="ascii")
    except (FileNotFoundError, UnicodeError):
        return None


def confirm_source_revision(folder, fit_id, source, observed_revision):
    """Bind UI freshness to this fit without changing its scientific identity."""
    if source_revision(source) != observed_revision:
        raise ValueError("The recording changed during ICA preparation. Run Processing again.")
    if _recorded_source_revision(folder, fit_id) != observed_revision:
        with atomic_write(child(folder, fit_id + ".source"), replace=replace_with_retry) as stream:
            stream.write(observed_revision)


def available_reviews(project_root, fit_settings, *, current_sources=None):
    root = cache_root(project_root)
    if not root.exists():
        return []
    reviews = []
    if fit_settings.get("method") == ICLABEL_METHOD:
        from Main_App.processing.iclabel_provenance import classifier_provenance

        classifier = classifier_provenance()
    else:
        classifier = None
    folders = root.iterdir() if current_sources is None else (child(root, key) for key in current_sources)
    for folder in folders:
        if not SHA256.fullmatch(folder.name) or not folder.is_dir() or folder.resolve().parent != root.resolve():
            continue
        index = read_index(folder)
        if not index or index["settings"] != fit_settings or index.get("iclabel") != classifier:
            continue
        if current_sources is not None:
            owner, path = current_sources[folder.name]
            revision = _recorded_source_revision(folder, index["fit_id"])
            if not revision or index["recording_id"].casefold() != owner:
                continue
            try:
                current_revision = source_revision(path)
            except (OSError, ValueError) as exc:
                logger.warning("Cannot verify ICA source %s: %s", path, exc)
                continue
            if current_revision != revision:
                continue
        reviews.append((folder, index))
    return sorted(reviews, key=lambda item: (item[1]["recording_id"], item[1]["label"]))


def available_project_reviews(project, fit_settings):
    from Main_App.processing.recording_discovery import prepare_batch_file_infos

    if not cache_root(project.project_root).exists():
        return []
    sources = {}
    for info in prepare_batch_file_infos(project):
        key = recording_source_key(project.project_root, info.path)
        sources[key] = ((info.recording_id or info.subject_id or key).casefold(), info.path)
    return available_reviews(project.project_root, fit_settings, current_sources=sources)


def load_evidence(folder, index):
    path = child(folder, index["evidence_hash"] + ".npz")
    if _digest(path) != index["evidence_hash"]:
        raise ValueError("ICA review evidence changed. Run processing again to refit.")
    with np.load(path, allow_pickle=False) as archive:
        arrays = {name: archive[name] for name in ("weights", "xy", "trace", "times", "psd", "freq")}
        if index["settings"]["method"] == ICLABEL_METHOD:
            from Main_App.processing.iclabel_policy import validated_iclabel_probabilities

            if "iclabel_probabilities" not in archive or not index.get("iclabel"):
                raise ValueError("ICLabel evidence is missing for this fit. Run processing again to refit.")
            arrays["iclabel_probabilities"] = validated_iclabel_probabilities(archive["iclabel_probabilities"],
                                                                              index["n_components"])
        return arrays


def load_model(folder, index):
    from mne.preprocessing import read_ica

    path = child(folder, index["model_hash"] + "-ica.fif")
    if _digest(path) != index["model_hash"]:
        raise ValueError("The saved ICA decomposition changed. Run processing again to refit.")
    return read_ica(path, verbose=False)


def publish_fit(folder, model, arrays, metadata):
    with TemporaryDirectory(dir=folder) as scratch:
        scratch = Path(scratch)
        model_path, evidence_path = scratch / "fit-ica.fif", scratch / "evidence.npz"
        model.save(model_path, verbose=False)
        np.savez_compressed(evidence_path, **arrays)
        index = {**metadata, "model_hash": _digest(model_path), "evidence_hash": _digest(evidence_path)}
        replace_with_retry(model_path, child(folder, index["model_hash"] + "-ica.fif"))
        replace_with_retry(evidence_path, child(folder, index["evidence_hash"] + ".npz"))
    index["fit_id"] = _identity(index)
    with atomic_write(child(folder, "index.json"), replace=replace_with_retry) as handle:
        json.dump(index, handle, allow_nan=False)
    return index
