"""Process-local numerical resources shared by recording and kurtosis-review workers."""
from __future__ import annotations

import atexit
from contextlib import AbstractContextManager
import logging
import os
from typing import TYPE_CHECKING

from Main_App.io.memmap_paths import process_memmap_directory
from Main_App.workers.mp_env import set_worker_thread_limits

if TYPE_CHECKING:
    from Main_App.processing.prepared_fir import PreparedFirCache

logger = logging.getLogger("Main_App.Performance.process_runner")
_WORKER_FIR_CACHE: PreparedFirCache | None = None


def initialize_eeg_worker() -> None:
    """Set numerical limits and allocate one private FIR cache per worker batch."""
    global _WORKER_FIR_CACHE
    logger.debug("[MP STAGE] worker_init_start pid=%d", os.getpid())
    set_worker_thread_limits()
    from Main_App.processing.prepared_fir import PreparedFirCache

    # Each pool belongs to one batch. Retain coefficients between its files,
    # never EEG data or a cache attached to the caller's serialized settings.
    if _WORKER_FIR_CACHE is not None:
        _WORKER_FIR_CACHE.close()
    _WORKER_FIR_CACHE = PreparedFirCache()
    atexit.register(_WORKER_FIR_CACHE.close)

    # The shared directory owner registers cleanup for every allocated namespace.
    pid_dir = process_memmap_directory()
    logger.debug("[MP STAGE] worker_init_done pid=%d memmap_dir=%s", os.getpid(), pid_dir)


def worker_fir_scope() -> AbstractContextManager[None]:
    """Activate this process's prepared FIR cache for one recording."""
    from Main_App.processing.prepared_fir import prepared_fir_scope

    return prepared_fir_scope(_WORKER_FIR_CACHE)
