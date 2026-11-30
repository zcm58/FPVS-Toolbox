"""Read and validate workbooks, cache participant results and prepare ordered grid inputs."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import hashlib
import logging
import traceback
from typing import Callable, Mapping, Sequence, TYPE_CHECKING

from Main_App.io.atomic_write import atomic_write
from Main_App.io.spectral_data import spectral_companion_identity
from .conditions import ConditionInfo, DetectabilitySettings, parse_participant_id, participant_sort_key
from .workbook_signals import (
    participant_snr_spectrum, participant_summed_z, read_workbook_spectra, require_managed_noise_support,
    topomap_vector,
)
from .project_coverage import (
    ManagedWorkbookCoverage,
    require_managed_workbook_coverage as lookup_managed_workbook_coverage,
)

if TYPE_CHECKING:
    import numpy as np


logger = logging.getLogger(__name__)
_PARALLEL_WORKERS = 3

# Disk cache (persists next to the Excel inputs)
_CACHE_DIRNAME = "_individual_detectability_cache"
_CACHE_VERSION = "v2_summed_harmonic_z"  # bump if cache format changes


@dataclass(frozen=True)
class _ParticipantResult:
    pid: str
    ok: bool
    n_sig: int = 0
    z_topo: "np.ndarray | None" = None
    snr_x: "np.ndarray | None" = None
    snr_y: "np.ndarray | None" = None
    err: str | None = None
    tb: str | None = None
    fatal_integrity_error: bool = False


class ManagedDetectabilityInputError(ValueError):
    """A released managed workbook cannot safely contribute to a figure."""


def _settings_fingerprint(
    settings: DetectabilitySettings,
    managed_coverage: ManagedWorkbookCoverage | None = None,
) -> str:
    # Stable, explicit token (don’t rely on Python hash randomization)
    parts = [
        _CACHE_VERSION,
        f"source={settings.harmonic_source}",
        "harm=" + ",".join([f"{float(h):.4f}" for h in settings.oddball_harmonics_hz]),
        "fp=" + str(settings.harmonic_fingerprint or ""),
        f"zthr={float(settings.z_threshold):.6f}",
        f"bh={int(bool(settings.use_bh_fdr))}",
        f"alpha={float(settings.fdr_alpha):.6f}",
        f"hw={float(settings.half_window_hz):.6f}",
        "coverage=" + (
            managed_coverage.cache_fingerprint
            if managed_coverage is not None
            else "projectless"
        ),
    ]
    s = "|".join(parts).encode("utf-8")
    return hashlib.sha1(s).hexdigest()[:16]


def _source_fingerprint(path: Path) -> str:
    st = path.stat()
    token = f"{st.st_mtime_ns}-{st.st_size}".encode("utf-8")
    companion = spectral_companion_identity(path)
    if companion is not None:
        token += companion["sha256"].encode("ascii")
    return hashlib.sha1(token).hexdigest()[:16]


def _cache_path_for(
    excel_path: Path,
    settings: DetectabilitySettings,
    cache_dir: Path,
    managed_coverage: ManagedWorkbookCoverage | None = None,
) -> Path:
    key = (
        f"{excel_path.stem}__{_source_fingerprint(excel_path)}__"
        f"{_settings_fingerprint(settings, managed_coverage)}.npz"
    )
    return cache_dir / key


def _managed_workbook_coverage_or_input_error(
    excel_path: Path,
    coverage_by_workbook: Mapping[Path, ManagedWorkbookCoverage],
) -> ManagedWorkbookCoverage:
    """Translate a managed release lookup failure into concise tool feedback."""

    from Main_App.processing.roi_coverage import RoiCoverageGateError

    try:
        return lookup_managed_workbook_coverage(
            excel_path,
            coverage_by_workbook,
        )
    except RoiCoverageGateError as error:
        raise ManagedDetectabilityInputError(str(error)) from error


def _load_cache_npz(cache_path: Path) -> _ParticipantResult:
    import numpy as np

    with np.load(cache_path, allow_pickle=False) as data:
        pid = str(data["pid"])
        n_sig = int(data["n_sig"])
        z_topo = data["z_topo"].astype(float)
        has_snr = int(data["has_snr"]) == 1
        if has_snr:
            snr_x = data["snr_x"].astype(float)
            snr_y = data["snr_y"].astype(float)
        else:
            snr_x = None
            snr_y = None

    return _ParticipantResult(
        pid=pid,
        ok=True,
        n_sig=n_sig,
        z_topo=z_topo,
        snr_x=snr_x,
        snr_y=snr_y,
    )


def _cached_participant(cache_path: Path) -> _ParticipantResult | None:
    """Treat an unreadable optional NumPy archive as a miss and recover from its source."""
    try:
        return _load_cache_npz(cache_path)
    except FileNotFoundError:
        return None
    except Exception as error:
        # NumPy, ZIP codecs and array conversions can each raise their own errors.
        # The original workbook remains authoritative for a broken cache.
        logger.debug("Ignoring unreadable detectability cache %s: %s", cache_path, error)
        try:
            cache_path.unlink(missing_ok=True)
        except OSError as cleanup_error:
            logger.debug("Could not remove detectability cache %s: %s", cache_path, cleanup_error)
        return None


def _save_cache_npz(
    cache_path: Path,
    *,
    pid: str,
    n_sig: int,
    z_topo,
    snr_x,
    snr_y,
) -> None:
    import numpy as np

    cache_path.parent.mkdir(parents=True, exist_ok=True)

    has_snr = 1 if (snr_x is not None and snr_y is not None) else 0
    if has_snr == 0:
        snr_x_arr = np.asarray([], dtype=float)
        snr_y_arr = np.asarray([], dtype=float)
    else:
        snr_x_arr = np.asarray(snr_x, dtype=float)
        snr_y_arr = np.asarray(snr_y, dtype=float)

    with atomic_write(cache_path, binary=True) as stream:
        np.savez_compressed(
            stream,
            pid=np.asarray(pid),
            n_sig=np.asarray(int(n_sig)),
            z_topo=np.asarray(z_topo, dtype=float),
            has_snr=np.asarray(int(has_snr)),
            snr_x=snr_x_arr,
            snr_y=snr_y_arr,
        )


# -----------------------------------------------------------------------------
# Minimal Excel I/O (read only needed columns)
# -----------------------------------------------------------------------------
def prevalidate_managed_conditions(
    conditions: Sequence[ConditionInfo],
    settings: DetectabilitySettings,
    coverage_by_workbook: Mapping[Path, ManagedWorkbookCoverage],
) -> None:
    """Validate every selected managed source before a run writes outputs."""

    for condition in conditions:
        for excel_path in condition.files:
            coverage = _managed_workbook_coverage_or_input_error(
                excel_path,
                coverage_by_workbook,
            )
            try:
                require_managed_noise_support(
                    excel_path,
                    settings,
                    coverage,
                )
            except Exception as error:
                raise ManagedDetectabilityInputError(
                    "Managed Individual Detectability cannot validate "
                    f"{excel_path.name}: {error}"
                ) from error


def _process_one_participant(
    excel_path_str: str,
    pid: str,
    settings: DetectabilitySettings,
    cache_dir_str: str,
    managed_coverage: ManagedWorkbookCoverage | None = None,
) -> _ParticipantResult:
    import numpy as np

    excel_path = Path(excel_path_str)
    cache_dir = Path(cache_dir_str)
    try:
        cache_path = _cache_path_for(
            excel_path,
            settings,
            cache_dir,
            managed_coverage,
        )
    except (OSError, ValueError) as error:
        return _ParticipantResult(
            pid=pid, ok=False, err=str(error), tb=traceback.format_exc(),
            fatal_integrity_error=managed_coverage is not None,
        )

    if managed_coverage is not None:
        try:
            require_managed_noise_support(
                excel_path,
                settings,
                managed_coverage,
            )
        except Exception as error:
            return _ParticipantResult(
                pid=pid,
                ok=False,
                err=str(error),
                tb=traceback.format_exc(),
                fatal_integrity_error=True,
            )

    cached = _cached_participant(cache_path)
    if cached is not None:
        return cached

    try:
        df_fft, df_snr, plan = read_workbook_spectra(excel_path, settings)
        electrodes_raw, z_sum, sig_mask = participant_summed_z(df_fft, plan, settings)
        n_sig = int(np.sum(sig_mask))

        z_topo = topomap_vector(
            electrodes_raw=electrodes_raw,
            z_comb=z_sum,
            sig_mask=sig_mask,
            z_threshold=float(settings.z_threshold),
        )

        snr_x, snr_y = participant_snr_spectrum(
            df=df_snr,
            settings=settings,
            sig_mask=sig_mask,
            electrodes_raw=electrodes_raw,
        )

        try:
            _save_cache_npz(
                cache_path,
                pid=pid,
                n_sig=n_sig,
                z_topo=z_topo,
                snr_x=snr_x,
                snr_y=snr_y,
            )
        except Exception as error:
            # Return the completed calculation even if NumPy compression or the cache writer fails.
            logger.debug("Could not write optional detectability cache %s: %s", cache_path, error)

        return _ParticipantResult(
            pid=pid,
            ok=True,
            n_sig=n_sig,
            z_topo=z_topo,
            snr_x=snr_x,
            snr_y=snr_y,
        )
    except Exception as e:
        return _ParticipantResult(
            pid=pid,
            ok=False,
            err=str(e),
            tb=traceback.format_exc(),
            fatal_integrity_error=managed_coverage is not None,
        )


def prepare_participant_records(
    condition: ConditionInfo,
    output_dir: Path,
    excluded: set[str],
    settings: DetectabilitySettings,
    log: Callable[[str], None],
    managed_coverage_by_workbook: Mapping[Path, ManagedWorkbookCoverage] | None,
) -> list[tuple[str, int, np.ndarray, np.ndarray | None, np.ndarray | None]]:
    """Collect every usable participant once, in the grid's published order."""
    cache_dir = condition.path / _CACHE_DIRNAME
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        cache_dir = output_dir / _CACHE_DIRNAME
        cache_dir.mkdir(parents=True, exist_ok=True)

    tasks: list[tuple[Path, str, ManagedWorkbookCoverage | None]] = []
    records: list[tuple[str, int, np.ndarray, np.ndarray | None, np.ndarray | None]] = []

    for excel_path in condition.files:
        managed_coverage = None
        if managed_coverage_by_workbook is not None:
            managed_coverage = managed_coverage_by_workbook.get(
                excel_path.expanduser().resolve(strict=False)
            )
        pid = (
            managed_coverage.participant_id
            if managed_coverage is not None and managed_coverage.participant_id
            else parse_participant_id(excel_path.stem)
        )
        if not pid:
            log(f"Skipping {excel_path.name}: could not parse participant ID.")
            continue
        if pid in excluded:
            log(f"Skipping {excel_path.name}: excluded participant {pid}.")
            continue

        if managed_coverage_by_workbook is not None and managed_coverage is None:
            managed_coverage = _managed_workbook_coverage_or_input_error(
                excel_path,
                managed_coverage_by_workbook,
            )
        if managed_coverage is None:
            try:
                cache_path = _cache_path_for(excel_path, settings, cache_dir)
            except (OSError, ValueError) as error:
                log(f"Skipping {excel_path.name}: {error}")
                continue
            cached = _cached_participant(cache_path)
            if cached is not None and cached.ok and cached.z_topo is not None:
                records.append((cached.pid, cached.n_sig, cached.z_topo, cached.snr_x, cached.snr_y))
                continue

        tasks.append((excel_path, pid, managed_coverage))

    if tasks:
        def collect(res: _ParticipantResult) -> None:
            if res.fatal_integrity_error:
                raise ManagedDetectabilityInputError(res.err)
            if not res.ok or res.z_topo is None:
                log(f"Error processing participant file: {res.pid} | {res.err or 'Missing z_topo'}")
                return
            records.append((res.pid, res.n_sig, res.z_topo, res.snr_x, res.snr_y))

        completed: set[int] = set()
        try:
            from concurrent.futures import ProcessPoolExecutor, as_completed

            max_workers = max(1, int(_PARALLEL_WORKERS))
            max_workers = min(max_workers, 3)  # hard cap requested

            with ProcessPoolExecutor(max_workers=max_workers) as ex:
                futs = {
                    ex.submit(
                        _process_one_participant,
                        str(path),
                        pid,
                        settings,
                        str(cache_dir),
                        managed_coverage,
                    ): index
                    for index, (path, pid, managed_coverage) in enumerate(tasks)
                }
                for fut in as_completed(futs):
                    collect(fut.result())
                    completed.add(futs[fut])
        except ManagedDetectabilityInputError:
            raise
        except Exception as e:
            log(f"Parallel processing unavailable; falling back to sequential. Reason: {e}")
            for index, (path, pid, managed_coverage) in enumerate(tasks):
                if index in completed:
                    continue
                res = _process_one_participant(
                    str(path),
                    pid,
                    settings,
                    str(cache_dir),
                    managed_coverage,
                )
                collect(res)

    records.sort(key=lambda record: participant_sort_key(record[0]))
    return records
