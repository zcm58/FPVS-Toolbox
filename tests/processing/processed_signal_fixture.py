"""Construct the already-referenced sample stage for cache and epoch tests."""

from Main_App.io.acquisition_metadata import resolve_recording_contract


def finish_signal_fixture(raw, settings):
    """Model the removed initial pair and apply a real final projector."""
    refs = resolve_recording_contract(settings).initial_reference_channels
    settings["_fpvs_initial_ref_ok"] = bool(refs)
    settings["_fpvs_initial_ref_pair"] = refs
    raw.set_eeg_reference(ref_channels="average", projection=True, verbose=False)
    raw.apply_proj(verbose=False)
    settings["_fpvs_average_reference_applied"] = True
