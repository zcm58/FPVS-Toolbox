"""Independent numerical examples and the saved project-to-output route."""
from __future__ import annotations

import numpy as np
import pytest

from Main_App.exports.post_process import post_process
from Main_App.io.condition_data import read_condition_sheet
from Main_App.processing.baker_noise_domain import BAKER_ELIGIBILITY_VERSION, BAKER_TARGET_METRICS_METHOD
from Main_App.processing.pipeline_plan import pipeline_fingerprint_payload
from Main_App.processing.spectral_eligibility import (
    REASON_NOISE_NOTCH_COLLISION, SpectralEligibilityError, intersect_eligible_harmonics,
    resolve_spectral_eligibility, spectral_eligibility_from_rows,
)
from Main_App.projects.pipeline_setup import PipelineSetupDraft
from Main_App.projects.project import Project
from Tools.Stats.analysis.baker_noise import compute_baker_target_metrics
from tests.processing.test_post_process_output_receipts import _app, _epochs
from tests.processing.test_spectral_eligibility import _protocol


def test_tied_maxima_removed_on_each_side_before_pooled_mean():
    spectrum = np.zeros(41)
    spectrum[8:19] = [1, 2, 3, 4, 5, 6, 7, 8, 9, 9, 9]
    spectrum[22:33] = [20, 20, 8, 8, 8, 8, 8, 8, 8, 8, 7]
    spectrum[19:22] = [999, 30, 900]
    result = compute_baker_target_metrics(spectrum, target_idx=20)
    expected_mean = (sum(range(1, 9)) + 8 * 8 + 7) / 17
    assert result.method_version == BAKER_TARGET_METRICS_METHOD
    assert result.retained_bin_indices == (*range(8, 16), *range(24, 33))
    assert result.candidate_bin_indices == (*range(8, 19), *range(22, 33))
    assert result.noise_mean == pytest.approx(expected_mean, abs=1e-15)
    assert result.bca == 30 - expected_mean
    assert result.snr == 30 / expected_mean
    assert result.local_z_status == "available"


@pytest.mark.parametrize("target,kept", [
    (0, range(2, 12)), (1, range(3, 13)), (2, range(4, 14)),
    (3, (0, *range(5, 15))), (37, range(25, 35)),
    (38, range(26, 36)), (39, range(27, 37)),
])
def test_edges_preserve_original_indices(target, kept):
    spectrum = np.arange(40, dtype=float)
    result = compute_baker_target_metrics(spectrum, target_idx=target)
    assert result.target_bin_index == target
    assert result.retained_bin_indices == tuple(kept)
    assert result.bca == target - np.mean(kept)


def test_unavailable_and_missing_bins_keep_their_place():
    values = np.arange(40, dtype=float)
    values[7] = np.nan
    assert compute_baker_target_metrics(values, target_idx=0).bca is None
    assert compute_baker_target_metrics(values, target_idx=16).bca is not None
    plateau = compute_baker_target_metrics(np.ones(40), target_idx=16)
    assert plateau.bca is None and plateau.retained_bin_indices == ()
    assert plateau.reason_codes == ("no_retained_noise_bins",)
    assert compute_baker_target_metrics(np.arange(8), target_idx=1).bca is None
    assert compute_baker_target_metrics(values, target_idx=45).target_amplitude is None
    with pytest.raises(ValueError, match="incompatible frequency domain"):
        compute_baker_target_metrics(values, target_idx=20, candidate_bin_indices=(19, 21))


def test_baker_local_z_distinguishes_constant_and_nearly_constant_retained_bins():
    values = np.full(40, 0.1)
    values[6], values[16], values[26] = 2., 1., 2.
    result = compute_baker_target_metrics(values, target_idx=16)
    assert len(result.retained_bin_indices) == 20
    assert result.noise_population_sd == 0. and result.local_z is None
    assert "effectively_zero_noise_population_sd" in result.reason_codes
    assert result.bca == pytest.approx(0.9) and result.snr == pytest.approx(10.)
    values[7] = np.nextafter(0.1, 1.)
    assert compute_baker_target_metrics(values, target_idx=16).local_z is not None


def test_wider_candidate_domain_checks_real_filter_evidence_and_round_trips():
    # At 1.2 Hz and a 1/120-Hz grid, 1.3 Hz is 12 bins to the right.
    kwargs = dict(protocol=_protocol(), sampling_rate_hz=256, analyzed_samples=30720,
                  requested_high_pass_hz=0.1, applied_high_pass_hz=0.1,
                  requested_low_pass_hz=50, applied_low_pass_hz=50,
                  applied_notch_centers_hz=(1.3,), notch_half_width_hz=0.001)
    standard = resolve_spectral_eligibility(**kwargs)
    baker = resolve_spectral_eligibility(**kwargs, method_version=BAKER_ELIGIBILITY_VERSION)
    assert standard.targets[0].bca_available and not baker.targets[0].bca_available
    assert REASON_NOISE_NOTCH_COLLISION in baker.targets[0].reason_codes
    assert baker.fingerprint != standard.fingerprint
    assert spectral_eligibility_from_rows(baker.to_rows(), protocol=_protocol()) == baker
    with pytest.raises(SpectralEligibilityError, match="different target-frequency"):
        intersect_eligible_harmonics([baker, standard])


@pytest.mark.parametrize("all_tied", [False, True])
def test_saved_guided_setup_method_reaches_native_condition_export(tmp_path, all_tied):
    project = Project.load(tmp_path / "project")
    project.update_frequency_protocol(_protocol(cycles=36))
    project.save()
    draft = PipelineSetupDraft.from_project(project)
    assert BAKER_TARGET_METRICS_METHOD in dict(draft.method_choices("target_metrics"))
    assert "processing_pipeline" not in pipeline_fingerprint_payload(draft.preprocessing)
    draft.select_method("target_metrics", BAKER_TARGET_METRICS_METHOD)
    assert draft.requires_reprocessing
    draft.save(project)
    saved = Project.load(project.project_root).preprocessing["processing_pipeline"]
    assert saved["methods"]["target_metrics"] == BAKER_TARGET_METRICS_METHOD
    epochs = _epochs()
    if all_tied:
        epochs._data[:] = 0.0
    app = _app(tmp_path, epochs)
    app.settings["processing_pipeline"] = saved
    post_process(app, ["Faces"])
    assert app.export_receipts[0]["processing_pipeline"] == saved
    bundle, = tmp_path.rglob("*.fpvs")
    def sheet(name):
        return read_condition_sheet(bundle, sheet_name=name)
    eligibility = sheet("Spectral Eligibility")
    assert set(eligibility["Eligibility Method Version"]) == {BAKER_ELIGIBILITY_VERSION}
    qc = sheet("Spectral Metric QC").iloc[0]
    assert qc["Target Metric Method"] == BAKER_TARGET_METRICS_METHOD
    observed = sheet("BCA (uV)").iloc[0, 1]
    if all_tied:
        assert np.isnan(observed)
        assert qc["Reason Codes"] == "no_retained_noise_bins"
        integrity = next(x for x in app.export_receipts[0]["finite_integrity"] if x["value_category"] == "bca")
        assert integrity["skipped_method_unavailable_cell_count"] > 0
    else:
        # Independent transform of precisely the EEG sent through the GUI-owned plan.
        signal = epochs.get_data()[0, 0] * 1e6
        spectrum = 2 * np.abs(np.fft.rfft(signal)) / signal.size
        k = int(qc["Target FFT Bin"])
        left, right = spectrum[k - 12:k - 1], spectrum[k + 2:k + 13]
        expected_mean = np.r_[left[left < max(left)], right[right < max(right)]].mean()
        assert observed == pytest.approx(spectrum[k] - expected_mean, abs=1e-14)
