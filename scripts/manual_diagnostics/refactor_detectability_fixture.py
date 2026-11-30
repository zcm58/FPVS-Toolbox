"""Exercise participant preparation, cache reuse and publication figure output."""

import hashlib
from pathlib import Path


def detectability_outputs(work: Path) -> dict:
    import numpy as np
    from openpyxl import Workbook
    from Tools.Individual_Detectability.core import (
        ConditionInfo, DetectabilitySettings, generate_condition_figure,
    )

    work.mkdir(parents=True)
    files = []
    headers = ["Electrode", *(f"{index / 20:.4f}_Hz" for index in range(61))]
    for pid, signal in (("P12", 0), ("P2", 7)):
        workbook = Workbook()
        fft = workbook.active
        fft.title = "FullFFT Amplitude (uV)"
        snr = workbook.create_sheet("FullSNR")
        fft.append(headers)
        snr.append(headers)
        for channel_index, channel in enumerate(("Fp1", "Cz", "Pz", "O1", "Oz", "O2")):
            values = [1 + (index % 7) / 10 for index in range(61)]
            for index in (24, 48):
                values[index] = 1 + signal * (channel_index + 1) / 4
            fft.append([channel, *values])
            snr.append([channel, *(1 + value / 15 for value in values)])
        file = work / f"{pid}_Faces_Results.xlsx"
        workbook.save(file)
        files.append(file)

    condition = ConditionInfo("Faces", work, files)
    settings = DetectabilitySettings(oddball_harmonics_hz=[1.2, 2.4], grid_ncols=2)
    snapshots = {}
    for phase in ("cold", "warm"):
        folder = work / phase
        messages = []
        counts = generate_condition_figure(condition, folder, "Faces", set(), settings, True, messages.append)
        if counts != (2, 2) or messages:
            raise RuntimeError(f"{phase} detectability export returned {counts}: {messages}")
        for suffix in ("png", "pdf"):
            snapshots[f"{phase}/{suffix}"] = hashlib.sha256((folder / f"Faces.{suffix}").read_bytes()).hexdigest()
    for suffix in ("png", "pdf"):
        assert snapshots[f"cold/{suffix}"] == snapshots[f"warm/{suffix}"]

    counts = {}
    for cache in work.rglob("*.npz"):
        with np.load(cache, allow_pickle=False) as data:
            pid = str(data["pid"])
            counts[pid] = int(data["n_sig"])
            for name in data.files:
                array = data[name]
                snapshots[f"{pid}/{name}"] = (
                    array.dtype.str, list(array.shape), hashlib.sha256(array.tobytes()).hexdigest(),
                )
    assert counts["P12"] == 0 and counts["P2"] > 0
    return snapshots
