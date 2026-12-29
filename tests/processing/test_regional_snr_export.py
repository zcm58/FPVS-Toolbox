import json
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from Main_App.exports.regional_snr import BARNES_ARTICLE_NOISE, Noise, Region, export_regional_snr


def _workbook(root, subject, amplitudes):
    source = root / "1 - Excel Data Files" / "Faces" / f"{subject}_Faces_Results.xlsx"
    source.parent.mkdir(parents=True, exist_ok=True)
    manifest = dict(results_folder=".", subfolders={"excel": "1 - Excel Data Files"})
    (root / "project.json").write_text(json.dumps(manifest), encoding="utf-8")
    frame = pd.DataFrame(amplitudes, index=["P7","P8"], columns=[f"{i}_Hz" for i in range(amplitudes.shape[1])])
    frame.to_excel(source, sheet_name="FullFFT Amplitude (uV)", index_label="Electrode")
    return source


def test_average_electrode_ratios_before_group_statistics_and_preserve_inputs(tmp_path):
    data = np.ones((2, 45))
    data[1] *= 10
    data[:, 16] = [2, 40]
    data[:, 24] = [4, 60]
    path = _workbook(tmp_path, "P01", data)
    _workbook(tmp_path, "P02", np.ones_like(data))
    before = path.read_bytes()
    region = Region("Posterior", ("p7","P8"), (16,24))
    report = export_regional_snr(tmp_path, [region], Noise(2,3,True,True,1))
    response = pd.read_csv(report/"responses.csv").set_index("participant")
    np.testing.assert_allclose(response.snr, [4.,1.])
    assert list(response.highest_snr) == [True,False]
    assert response.filter_support.str.contains("unavailable").all()
    group = pd.read_csv(report/"group.csv").iloc[0]
    assert group["n"] == 2 and group["median"] == 2.5 and group.highest_snr == 1
    assert path.read_bytes() == before
    assert json.loads((report/"method.json").read_text())["noise"]["first"] == 2


@pytest.mark.parametrize("decision, visits", [
    ("retain", {"visit_1", "visit_2"}),
    ("exclude_condition", {"visit_2"}),
    ("exclude_recording", {"visit_2"}),
    ("exclude_participant", set()),
])
def test_reviewed_frequency_exclusions_follow_the_correct_visit(tmp_path, decision, visits):
    from Main_App.processing import frequency_domain_qc as qc
    from Main_App.projects import Project, load_project_dataset_index
    from tests.processing.test_frequency_domain_qc import _decisions
    from tests.processing.test_repeated_session_frequency_domain_qc import _write_repeated_project

    root = _write_repeated_project(tmp_path / "Project")
    for row in load_project_dataset_index(root).workbooks:
        data = np.ones((2, 45))
        data[:, 22] = 500 if row.recording_id == "P1__visit_1" else 2
        frame = pd.DataFrame(data, index=["O2", "PZ"], columns=[f"{i}_Hz" for i in range(45)])
        with pd.ExcelWriter(row.path, mode="a", engine="openpyxl") as writer:
            frame.to_excel(writer, sheet_name="FullFFT Amplitude (uV)", index_label="Electrode")
    review = qc.run_frequency_domain_qc_review(Project.load(root))
    qc.apply_frequency_domain_qc_decision(
        root, review, review_decisions=_decisions(review, decision, reason=qc.WARNING_REASON_UNUSUAL_VALUES),
    )
    qc.mark_frequency_domain_outputs_current(root)
    regions = [Region("Posterior", ("O2", "PZ"), (22,))]
    report = export_regional_snr(root, regions, Noise())
    rows = pd.read_csv(report / "responses.csv")
    assert set(rows.session[rows.participant == "P1"]) == visits
    assert set(rows.session[rows.participant == "P2"]) == {"visit_1", "visit_2"}
    assert rows.snr.max() == (500 if decision == "retain" else 2)

    path = root / "project.json"
    saved = json.loads(path.read_bytes())
    saved["tools"]["frequency_domain_qc"]["last_review"]["decision_fingerprint"] = "0" * 64
    path.write_text(json.dumps(saved), encoding="utf-8")
    with pytest.raises(ValueError, match="frequency-domain QC"):
        export_regional_snr(root, regions, Noise())
    assert list(report.parent.iterdir()) == [report]


def test_flat_noise_is_exactly_neutral_without_rounding_small_responses(tmp_path):
    data = np.full((2, 65), 0.1)
    data[1, 26] = 0.1000000000000002
    for i in range(8):
        _workbook(tmp_path, f"P{i:02}", data)
    regions = [Region("Flat", ("P7",), (26,)), Region("Small", ("P8",), (26,))]
    report = export_regional_snr(tmp_path, regions, Noise(first=2, last=5, rank_radius=1))
    group = pd.read_csv(report / "group.csv", float_precision="round_trip").set_index("region")
    assert group.loc["Flat", ["median", "wilcoxon_v", "p_greater", "highest_snr"]].tolist() == [1, 0, 1, 0]
    assert group.loc["Small", "median"] > 1
    assert group.loc["Small", ["wilcoxon_v", "p_greater", "highest_snr"]].tolist() == [36, 1/256, 8]


def test_historical_midpoint_uses_the_lower_bin_without_rounding_nearby_requests(tmp_path):
    data = np.ones((2, 80))
    data[:, 24] = 9.0
    path = _workbook(tmp_path, "P01", data)
    frame = pd.DataFrame(data, index=["P7", "P8"], columns=[f"{i / 20:.4f}_Hz" for i in range(80)])
    frame.to_excel(path, sheet_name="FullFFT Amplitude (uV)", index_label="Electrode")
    # 1.175 Hz is exactly between 1.1500 and 1.2000 Hz on this 20-second grid.
    targets = (np.nextafter(1.175, 0), 1.175, np.nextafter(1.175, 2))
    regions = [Region(f"R{i}", ("P7", "P8"), (float(hz),)) for i, hz in enumerate(targets)]
    report = export_regional_snr(tmp_path, regions, Noise(2, 3, True, True, 1))
    rows = pd.read_csv(report / "responses.csv").set_index("region").loc[["R0", "R1", "R2"]]
    assert rows.fft_bin_labels_hz.tolist() == [1.15, 1.15, 1.2]
    assert rows.snr.tolist() == [1., 1., 9.]
    assert rows.highest_snr.tolist() == [False, False, True]


def test_seventh_image_responses_require_contiguous_noise_bins(tmp_path):
    amplitudes = np.ones((2, 80))
    amplitudes[:, 36] = 4.0
    amplitudes[:, [32, 33, 35]] = 7.0
    path = _workbook(tmp_path, "P01", amplitudes)
    # Forty-two seconds at 6 Hz, with the oddball every seventh image.
    frame = pd.DataFrame(amplitudes, index=["P7", "P8"],
                         columns=[f"{i / 42:.4f}_Hz" for i in range(80)])
    region = Region("Posterior", (" p7 ", "P8"), (6 / 7,))
    noise = Noise(2, 3, True, True, 1)
    frame.to_excel(path, sheet_name="FullFFT Amplitude (uV)", index_label="Electrode")
    report = export_regional_snr(tmp_path, [region], noise)
    assert pd.read_csv(report / "responses.csv").snr.tolist() == [4.0]

    frame = frame.drop(columns=[frame.columns[34]])
    frame.to_excel(path, sheet_name="FullFFT Amplitude (uV)", index_label="Electrode")
    with pytest.raises(ValueError, match="uniform"):
        export_regional_snr(tmp_path, [region], noise)
    assert list(report.parent.iterdir()) == [report]


def test_article_noise_and_ranking_controls_use_regional_sample_z(tmp_path):
    data = np.random.default_rng(31).uniform(1., 2., size=(2, 141))
    centers = (36, 100)
    for center in centers:
        data[:, center] = 6.
        data[:, center + 1] = 20.
        data[:, center + 5] = 50.
    _workbook(tmp_path, "P01", data)
    region = Region("Posterior", ("P7", "P8"), centers)
    report = export_regional_snr(tmp_path, [region], BARNES_ARTICLE_NOISE)
    row = pd.read_csv(report / "responses.csv").iloc[0]

    expected_z, expected_snr = [], []
    for channel in data:
        for i in centers:
            neighbors = [channel[i + k] for k in range(-11, 12) if abs(k) >= 2]
            neighbors.remove(max(neighbors))
            expected_z.append((channel[i] - np.mean(neighbors)) / np.std(neighbors, ddof=1))
            expected_snr.append(channel[i] / np.mean(neighbors))
    assert row.local_z == pytest.approx(np.mean(expected_z))
    assert row.snr == pytest.approx(np.mean(expected_snr))
    assert row.highest_local_z and "highest_snr" not in row
    group = pd.read_csv(report / "group.csv")
    assert group.highest_local_z.item() == 1
    method = json.loads((report / "method.json").read_text(encoding="utf-8"))
    assert method["individual_rank"]["retained_flank_scores"] == 19
    assert method["individual_rank"]["response_flag_and_group_count"] == "highest_local_z"

    for change in ({"rank_skip": 0}, {"rank_drop_high": False}):
        altered = export_regional_snr(tmp_path, [region], replace(BARNES_ARTICLE_NOISE, **change))
        assert not pd.read_csv(altered / "responses.csv").highest_local_z.item()

    snr = export_regional_snr(tmp_path, [region], replace(BARNES_ARTICLE_NOISE, rank_metric="snr"))
    pd.testing.assert_frame_equal(group.drop(columns="highest_local_z"),
                                  pd.read_csv(snr / "group.csv").drop(columns="highest_snr"))


def test_equal_highest_retained_z_is_not_detected(tmp_path):
    data = np.tile([1., 2., 3., 4.], (2, 20))
    _workbook(tmp_path, "P01", data)
    report = export_regional_snr(tmp_path, [Region("Posterior", ("P7",), (39,))], BARNES_ARTICLE_NOISE)
    assert not pd.read_csv(report / "responses.csv").highest_local_z.item()


@pytest.mark.parametrize(("region","noise","message"), [
    (Region("X",("missing",),(12,)), Noise(2,3,True,True,1), "missing"),
    (Region("X",("P7",),(1,)), Noise(), "cover"),
    (Region("X",("P7",),(12.,12.1)), Noise(2,3,True,True,1), "same FFT bin"),
    (Region("X",("P7",),(12.,)), Noise(1,1,True,True,1), "no comparison bins"),
    (Region("X",("P7",),(22.,)), replace(Noise(), rank_metric="unknown"), "Choose SNR or local Z"),
    (Region("X",("P7",),(22.,)), replace(Noise(), rank_skip=10), "smaller than the ranking radius"),
    (Region("X",("P7",),(True,)), Noise(), "positive frequencies"),
    (Region("X",("P7",),(22.,)), replace(Noise(), last=3.5), "integer"),
    (Region("X",("P7",),(22.,)), replace(Noise(), rank_skip=True), "integer"),
    (Region("X",("P7",),(22.,)), replace(Noise(), drop_high=2), "boolean"),
    (Region("X",("P7",),(22.,)), replace(Noise(), rank_drop_high="False"), "boolean"),
    (Region("X",("P7",),(22.,)), Noise(1,1,False,True,1,"local_z"), "at least two"),
    (Region("X",("P7",),(22.,)), BARNES_ARTICLE_NOISE, "positive sample standard deviation"),
])
def test_invalid_export_leaves_no_report(tmp_path, region, noise, message):
    _workbook(tmp_path, "P01", np.ones((2,45)))
    with pytest.raises(ValueError, match=message):
        export_regional_snr(tmp_path, [region], noise)
    assert not (tmp_path/"Regional SNR").exists()


def test_overflow_does_not_publish_infinite_snr(tmp_path):
    data = np.full((2, 65), 1.e-120)
    data[0, 26] = 1.e200
    _workbook(tmp_path, "P01", data)
    with pytest.raises(ValueError, match="invalid regional response"):
        export_regional_snr(tmp_path, [Region("X", ("P7",), (26,))], Noise())
    assert not (tmp_path / "Regional SNR").exists()


def test_trial_project_requires_complete_receipt(tmp_path):
    _workbook(tmp_path, "P01", np.ones((2,45)))
    manifest = tmp_path/"project.json"
    value = json.loads(manifest.read_text())
    value["tools"] = {"trial_recordings": {"version": 1, "rows": []}}
    manifest.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(ValueError, match="Finish processing"):
        export_regional_snr(tmp_path, [Region("X",("P7",),(22.,))], Noise())


def test_saving_different_guided_settings_blocks_an_old_trial_result(tmp_path):
    from hashlib import sha256
    from Main_App.processing.pipeline_settings_freshness import pipeline_settings_identity

    path = _workbook(tmp_path, "P01", np.ones((2,45)))
    manifest = tmp_path/"project.json"
    settings = json.loads(manifest.read_text())
    identity = {"participant":"P01", "condition":"Faces"}
    settings["tools"] = {"trial_recordings": {"version":1, "rows":[identity]}}
    receipt = {"status":"complete", "outputs":[dict(identity, path=f"Faces/{path.name}",
                                                   sha256=sha256(path.read_bytes()).hexdigest())],
               "pipeline_settings_identity":pipeline_settings_identity(settings)}
    (path.parents[1]/"trial_recording_run.json").write_text(json.dumps(receipt))
    manifest.write_text(json.dumps(settings), encoding="utf-8")
    regions = [Region("Posterior", ("P7",), (22.,))]
    assert export_regional_snr(tmp_path, regions, Noise()).is_dir()
    settings["preprocessing"] = {"low_pass":85.}
    manifest.write_text(json.dumps(settings), encoding="utf-8")
    with pytest.raises(ValueError, match="settings changed"):
        export_regional_snr(tmp_path, regions, Noise())


@pytest.mark.parametrize("seconds, index, direction, high_pass, low_pass, centers", [
    (35, 7, 1, .2, 90, ()), (75, 2250, -1, .1, 30, ()),
    (98, 4949, 1, .1, 80, (50,)), (150, 8925, -1, .1, 80, (60,)),
])
def test_native_filter_edges_use_exact_bins(monkeypatch, tmp_path, seconds, index, direction,
                                           high_pass, low_pass, centers):
    from Main_App.exports import regional_snr
    from Main_App.processing.spectral_eligibility import resolve_spectral_eligibility
    from Main_App.projects.frequency_protocol import FrequencyProtocol, EXPECTED_CYCLES_SOURCE_MANUAL

    protocol = FrequencyProtocol.from_recurrence(5, 5, expected_analyzed_oddball_cycles=seconds,
                                                expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL)
    size = seconds * 200
    domain = resolve_spectral_eligibility(protocol=protocol, sampling_rate_hz=200, analyzed_samples=size,
        requested_high_pass_hz=high_pass, requested_low_pass_hz=low_pass,
        applied_high_pass_hz=high_pass, applied_low_pass_hz=low_pass, applied_notch_centers_hz=centers)
    axis = np.fft.rfftfreq(size, 1 / 200)
    meta = dict(frequency_protocol=protocol.to_manifest(), spectral_eligibility_fingerprint=domain.fingerprint,
                sampling_frequency_hz=200, fft_sample_count=size, frequencies_hz=axis.tolist())
    columns = ["Electrode", *(f"{hz:.4f}_Hz" for hz in axis)]
    monkeypatch.setattr(regional_snr, "read_full_fft_layout", lambda path: (columns, meta))
    monkeypatch.setattr(regional_snr, "read_condition_sheet", lambda *a, **kw: pd.DataFrame(domain.to_rows()))

    def flat(path, required_columns, **kw):
        return pd.DataFrame([["Oz", *([1.] * (len(required_columns) - 1))]], columns=required_columns)

    monkeypatch.setattr(regional_snr, "read_spectral_sheet_selected_columns", flat)

    def measure(shift):
        # The outermost noise bin of the default ranking window is 20 bins away.
        hz = (index + direction * (20 + shift)) / seconds
        return regional_snr._responses(tmp_path / "P01.fpvs", [Region("Oz", ("Oz",), (hz,))], Noise())[0][0]

    assert measure(0)["snr"] == measure(1)["snr"] == 1.
    with pytest.raises(ValueError, match="notch" if centers else "passband"):
        measure(-1)


def test_native_noise_and_ranking_bins_must_also_fit_the_applied_filters(monkeypatch, tmp_path):
    from Main_App.exports import regional_snr
    from Main_App.processing.spectral_eligibility import resolve_spectral_eligibility
    from Main_App.projects.frequency_protocol import FrequencyProtocol, EXPECTED_CYCLES_SOURCE_MANUAL

    protocol = FrequencyProtocol.from_recurrence(6, 5, expected_analyzed_oddball_cycles=144,
                                                expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL)
    domain = resolve_spectral_eligibility(protocol=protocol, sampling_rate_hz=256, analyzed_samples=30720,
        requested_high_pass_hz=.1, requested_low_pass_hz=50, applied_high_pass_hz=.1, applied_low_pass_hz=50,
        applied_notch_centers_hz=(40,))
    monkeypatch.setattr(regional_snr, "read_condition_sheet", lambda *a, **kw: pd.DataFrame(domain.to_rows()))
    meta = dict(frequency_protocol=protocol.to_manifest(), spectral_eligibility_fingerprint=domain.fingerprint)
    path = tmp_path / "P01.fpvs"
    check = regional_snr._check_frequency_support
    assert "Verified" in check(path, meta, np.array([2., 5.9, 40.5]))
    for frequency, message in ((51., "passband"), (0., "passband"), (40.4, "notch")):
        with pytest.raises(ValueError, match=message):
            check(path, meta, np.array([2., frequency]))
    sampling = dict(sampling_frequency_hz=256., fft_sample_count=30720)
    assert "Verified" in check(path, {**meta, **sampling}, np.array([2.]))
    for rate, count in ((200., 30720), (256., 30721), (512., 61440)):
        with pytest.raises(ValueError, match="sampling rate or sample count"):
            check(path, dict(meta, sampling_frequency_hz=rate, fft_sample_count=count), np.array([2.]))

    cache = {}
    assert "Verified" in check(path, meta, np.array([2.]), cache)
    with pytest.raises(ValueError, match="notch"):
        check(path, meta, np.array([40.]), cache)
    table = pd.DataFrame(domain.to_rows())
    table.loc[1, "FFT Sample Count"] = 30721
    monkeypatch.setattr(regional_snr, "read_condition_sheet", lambda *a, **kw: table)
    with pytest.raises(ValueError, match="incompatible run metadata"):
        check(path, meta, np.array([2.]), cache)
