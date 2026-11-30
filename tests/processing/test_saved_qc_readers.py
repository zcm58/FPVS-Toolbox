"""Saved results can be restored before starting review or numerical analysis."""

from importlib import import_module
from pathlib import Path
import pickle
import subprocess
import sys

import pytest


def test_readers_work_without_qc_review_or_stats_engine():
    script = """
import sys
from Main_App.processing.frequency_qc_exclusions import frequency_domain_exclusions_from_state
from Tools.Stats.analysis.harmonic_selection_metadata import group_significant_selection_from_metadata

state = {"manual_participant_exclusions": [{"participant_id": " P1 "}]}
assert frequency_domain_exclusions_from_state(state).excluded_participants == {"P1"}
assert group_significant_selection_from_metadata({"included_harmonics_hz": [1.2]}).to_metadata()["selected_columns"] == ["1.2000_Hz"]
for module in ("Main_App.processing.frequency_domain_qc", "Main_App.processing.processing_ledger",
               "Tools.Stats.analysis.dv_policy_group_significant", "Tools.Stats.data.group_harmonic_cache", "pandas"):
    assert module not in sys.modules, module
"""
    subprocess.run(
        [sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[2] / "src",
        timeout=30, check=True,
    )


@pytest.mark.parametrize("old_module,new_module,name", [
    ("Main_App.processing.frequency_domain_qc", "Main_App.processing.frequency_qc_exclusions",
     "FrequencyDomainExclusions"),
    ("Tools.Stats.analysis.dv_policy_group_significant", "Tools.Stats.analysis.harmonic_selection_domain",
     "GroupSignificantHarmonicRow"),
    ("Tools.Stats.analysis.harmonic_pooling", "Tools.Stats.analysis.harmonic_selection_domain",
     "HarmonicPoolingCell"),
    ("Tools.Stats.analysis.dv_policy_group_significant", "Tools.Stats.analysis.harmonic_selection_metadata",
     "GroupSignificantHarmonicSelection"),
])
def test_pre_refactor_pickle_globals_still_resolve_to_the_canonical_model(old_module, new_module, name):
    old_global = f"c{old_module}\n{name}\n.".encode("ascii")
    model = getattr(import_module(new_module), name)
    assert getattr(import_module(old_module), name) is model
    assert pickle.loads(old_global) is model
