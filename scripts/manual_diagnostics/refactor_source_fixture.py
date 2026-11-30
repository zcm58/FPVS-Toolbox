"""Byte comparisons for the two synthetic participant-first source writers."""

import hashlib
from pathlib import Path


def source_output_hashes(work: Path) -> dict[str, str]:
    """Render both source spaces and fingerprint every expected publication file."""
    from tests.loreta import test_eloreta_volume as volume
    from tests.loreta import test_l2_mne_hauk_zscore as cortical

    cortical.test_participant_first_writer_emits_group_summaries_and_sidecar(work / "cortex")
    volume.test_eloreta_volume_writer_emits_volume_payloads_and_source_index_cluster_metadata(work / "volume")

    expected = {
        "cortex/condition_a_l2_mne_participant_zscore_mean.json",
        "cortex/condition_a_l2_mne_participant_zscore_median.json",
        "cortex/condition_a_l2_mne_participant_zscore_trimmed_mean.json",
        "cortex/l2_mne_participant_zscore_manifest.json",
        "cortex/participant_l2_mne_hauk_zscore_maps.json",
        "cortex/source_lateralization_summary.csv",
        "cortex/source_lateralization_summary.json",
        "volume/condition_a_eloreta_volume_participant_zscore_mean.json",
        "volume/eloreta_volume_participant_zscore_manifest.json",
        "volume/participant_eloreta_volume_hauk_zscore_maps.json",
    }
    hashes = {
        path.relative_to(work).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(work.rglob("*")) if path.is_file()
    }
    if hashes.keys() != expected:
        raise ValueError(
            f"Source output inventory differs. Missing {sorted(expected - hashes.keys())}. "
            f"Unexpected {sorted(hashes.keys() - expected)}."
        )
    return hashes
