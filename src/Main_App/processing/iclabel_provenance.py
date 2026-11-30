"""Scientific cache identity for the bundled CPU ICLabel classifier."""
from __future__ import annotations

from functools import lru_cache
import hashlib
from importlib import metadata
from pathlib import Path


class ICLabelInstallationError(ValueError):
    """The installed package, runtime metadata or model asset is unavailable."""


@lru_cache(maxsize=1)
def _installation():
    distribution = metadata.distribution("mne-icalabel")
    asset = distribution.locate_file("mne_icalabel/iclabel/network/assets/ICLabelNet.onnx")
    return distribution.version, metadata.version("onnxruntime"), Path(asset)


@lru_cache(maxsize=1)
def _model_digest(path, mtime_ns, ctime_ns, size, inode):
    # A changed file revision invalidates this cache even with the same package version.
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def classifier_provenance():
    """Read the on-disk weights once per revision without importing MNE or an inference runtime."""
    try:
        package, runtime, path = _installation()
        stat = path.stat()
        model_hash = _model_digest(path, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino)
    except (ImportError, OSError) as exc:
        raise ICLabelInstallationError("ICLabel requires MNE-ICALabel, its ONNX model and the ONNX Runtime. "
                                      "Repair the Toolbox installation or choose manual ICA.") from exc
    return {"recipe": "iclabel_car_epochs_v1", "mne_icalabel": package, "onnxruntime": runtime,
            "model_sha256": model_hash, "backend": "onnx", "reference": "fitted_scalp_average",
            "bandpass_hz": [1., 100.], "epoch_seconds": 2, "max_training_hz": 256.}
