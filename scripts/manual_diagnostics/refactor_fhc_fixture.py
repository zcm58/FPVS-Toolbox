"""Compare complete FHC publication bundles with deterministic sources and clocks."""

import datetime
import hashlib
import json
import os
from pathlib import Path
import time
from types import SimpleNamespace
import zipfile


def fhc_publication_outputs(work: Path) -> dict[str, str]:
    """Exercise the single-contrast, repeated-session and frozen-plan exporters."""
    from openpyxl.packaging import core
    from openpyxl.writer import excel
    from pytest import MonkeyPatch

    from Tools.Free_Harmonic_Clustering import exports, planned_exports
    from tests.free_harmonic_clustering.test_exports import _prepared_and_result, _stub_map_figures
    from tests.free_harmonic_clustering.test_planned_exports import planned_result
    from tests.free_harmonic_clustering.test_repeated_session_batch_inference import _batch_fixture

    stamp = 1704067200

    class PublicationClock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(stamp, tz=tz)

    hashes = {}
    with MonkeyPatch.context() as patch:
        for module in (exports, planned_exports):
            patch.setattr(module, "datetime", PublicationClock)
        clock = SimpleNamespace(datetime=PublicationClock, timezone=datetime.timezone)
        for module in (core, excel):
            patch.setattr(module, "datetime", clock)
        # ZIP members can come from temporary worksheet files with their own mtimes.
        wall_clock = SimpleNamespace(time=lambda: stamp, localtime=lambda *args: time.localtime(stamp))
        patch.setattr(zipfile, "time", wall_clock)
        _stub_map_figures(patch)  # Isolate bundle publication from unrelated renderer metadata.
        for route in ("single", "batch", "plan"):
            folder = work / route
            folder.mkdir(parents=True)
            if route == "single":
                args = _prepared_and_result(folder)
                publish = exports.export_free_harmonic_run
            elif route == "batch":
                args = _batch_fixture(folder)
                publish = exports.export_repeated_session_batch
            else:
                args = (planned_result.__wrapped__(folder, patch),)
                publish = planned_exports.export_analysis_plan_result
            for path in folder.rglob("*.xlsx"):
                os.utime(path, (stamp, stamp))
            receipt = publish(*args, run_id="parity")
            order = []
            for item in receipt.artifacts:
                name = item.path.relative_to(receipt.output_directory).as_posix()
                data = item.path.read_bytes()
                digest = hashlib.sha256(data).hexdigest()
                if digest != item.sha256 or len(data) != item.size_bytes:
                    raise ValueError(f"Receipt does not match {name}")
                hashes[f"{route}/{name}"] = digest
                order.append((name, item.role))
            inventory = {p.relative_to(receipt.output_directory).as_posix()
                         for p in receipt.output_directory.rglob("*") if p.is_file()}
            if inventory != {name for name, _ in order}:
                raise ValueError(f"Receipt omits or adds files in {route}")
            hashes[f"{route}/receipt-order"] = hashlib.sha256(json.dumps(order).encode()).hexdigest()
    return hashes
