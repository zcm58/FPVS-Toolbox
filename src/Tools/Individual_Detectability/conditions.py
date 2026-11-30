"""Condition identity, participant ordering and discovery for detectability grids."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import math
import re

from Main_App.processing.canonical_harmonics import CANONICAL_HARMONIC_SOURCE
from Main_App.projects import GroupInfo, list_result_files

# Participant ID parsing
_PID_SCP_RE = re.compile(r"SCP0*(\d+)", re.IGNORECASE)
_PID_P_RE = re.compile(r"(?<![A-Z0-9])P0*(\d+)(?!\d)", re.IGNORECASE)

# Filename sanitization
_ILLEGAL_FILENAME = re.compile(r'[<>:"/\\\\|?*]+')


@dataclass(frozen=True)
class DetectabilitySettings:
    # Canonical managed runs replace this with the project selection. Custom
    # exploratory runs require an explicit list rather than a legacy-rate default.
    oddball_harmonics_hz: list[float] = field(default_factory=list)
    harmonic_source: str = CANONICAL_HARMONIC_SOURCE
    harmonic_fingerprint: str = ""
    z_threshold: float = 1.64

    # Match original behavior: one-tailed positive-direction BH-FDR
    use_bh_fdr: bool = True
    fdr_alpha: float = 0.05

    # Match original behavior
    half_window_hz: float = 0.2
    snr_ymin_fixed: float = 0.0
    snr_ymax_fixed: float = 2.0
    snr_show_mid_xtick: bool = False

    # Match original output (8 columns)
    grid_ncols: int = 8

    # Keep original Word-friendly page layout
    use_letter_portrait: bool = True

    def __post_init__(self) -> None:
        if not (
            math.isfinite(self.snr_ymin_fixed) and math.isfinite(self.snr_ymax_fixed)
            and self.snr_ymin_fixed < self.snr_ymax_fixed
        ):
            raise ValueError("Set the SNR y-min below the y-max using finite values.")


@dataclass(frozen=True)
class ConditionInfo:
    name: str
    path: Path
    files: list[Path]
    group: GroupInfo | None = None
    participant_ids: tuple[str, ...] = ()

    @property
    def display_name(self) -> str:
        if self.group is None:
            return self.name
        label = self.group.label
        if self.group.group_id.casefold() != label.casefold():
            label = f"{label} ({self.group.group_id})"
        return f"{self.name} — {label}"


def parse_participant_id(filename: str) -> str | None:
    match = _PID_SCP_RE.search(filename)
    if match:
        return f"P{int(match.group(1))}"
    match = _PID_P_RE.search(filename)
    if match:
        return f"P{int(match.group(1))}"
    return None


def participant_sort_key(pid: str) -> tuple[int, str]:
    m = re.match(r"(?i)P(\d+)$", pid.strip())
    if m:
        return int(m.group(1)), pid
    return 10**9, pid


def sanitize_filename_stem(value: str) -> str:
    cleaned = _ILLEGAL_FILENAME.sub("_", value).strip().strip(".")
    return cleaned if cleaned else "output"


def discover_conditions(root: Path) -> list[ConditionInfo]:
    if not root.exists():
        return []
    subfolders = sorted([p for p in root.iterdir() if p.is_dir()])
    conditions: list[ConditionInfo] = []
    for sub in subfolders:
        files = list(list_result_files(sub))
        if files:
            conditions.append(ConditionInfo(name=sub.name, path=sub, files=files))
    if conditions:
        return conditions
    files = list(list_result_files(root))
    if files:
        return [ConditionInfo(name=root.name, path=root, files=files)]
    return []
