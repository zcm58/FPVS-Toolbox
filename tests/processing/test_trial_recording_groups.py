import json
from pathlib import Path

import mne
import numpy as np
import pandas as pd
import pytest

from Main_App.io.condition_data import read_condition_sheet
from Main_App.io.spectral_data import read_spectral_sheet
from Main_App.processing import onset_epochs
from Main_App.processing.pipeline_settings_freshness import RECEIPT_KEY, pipeline_settings_identity
from Main_App.processing.trial_processing import TrialStage, run_trial_recordings
from Main_App.projects.frequency_protocol import FrequencyProtocol
from Main_App.projects.project import Project
from Main_App.projects.trial_recordings import read_trial_table, save_trial_recordings, trial_rows_for_project


def _map(tmp_path):
    source = tmp_path / "original"
    source.mkdir()
    csv = tmp_path / "trials.csv"
    header = "source_file,participant,condition,repetition,onset_code\n"
    lines = []
    for rep in [2, 1, 3]:
        (source / f"run{rep}.bdf").write_bytes(b"immutable original")
        lines.append(f"original/run{rep}.bdf,P02,Faces,{rep},{100 + rep}\n")
    csv.write_text(header + "".join(lines))
    return csv


def test_registration_integrity_and_portable_roundtrip(tmp_path):
    csv = _map(tmp_path)
    project = Project.load(tmp_path)
    rows = read_trial_table(csv)
    save_trial_recordings(project, rows)
    reloaded = Project.load(tmp_path)
    assert trial_rows_for_project(reloaded) == rows
    assert set(reloaded.participants) == {"P02"}
    assert reloaded.manifest["tools"]["trial_recordings"]["rows"][0]["source_file"] in {
        "original/run1.bdf", "original\\run1.bdf"}
    csv.write_text(csv.read_text() + csv.read_text().splitlines()[1] + "\n")
    with pytest.raises(ValueError, match="Duplicate"):
        read_trial_table(csv)
    rows[0].path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed after import"):
        trial_rows_for_project(reloaded)


@pytest.mark.parametrize(("count", "presentation_hz", "fault"), [
    (14999, 10, None), (14999, 10, "notches"), (1250, "80.5", None),
    (1250, "80.5", "onset"), (1250, "80.5", "end"), (1250, "80.5", "fractional"),
    (1250, "80.5", "rate"), (1250, "80.5", "reordered"), (1250, "80.5", "missing"),
    (1250, "80.5", "code"), (1250, "80.5", "duplicate"),
])
def test_group_export_averages_repetitions_before_undoubled_fft(tmp_path, monkeypatch, count, presentation_hz, fault):
    csv = _map(tmp_path)
    project = Project.load(tmp_path)
    rows = read_trial_table(csv)
    save_trial_recordings(project, rows)
    rng = np.random.default_rng(42)
    rate = 250
    values = rng.normal(0, 1e-6, (3, 1, count))
    info = mne.create_info(["Oz"], rate, ["eeg"])
    with info._unlock():
        info["highpass"], info["lowpass"] = .1, 100.
    spec = {"offset_seconds": 2., "source_sample_offset": 1, "sample_count": count}
    from Main_App.processing.pipeline_plan import default_pipeline_config
    pipeline = default_pipeline_config()
    pipeline["methods"].update(epoching=onset_epochs.ONSET_METHOD, spectrum="fft_amplitude_undoubled_v1")
    settings = {"frequency_protocol": FrequencyProtocol.onset_only(presentation_hz, 5), "high_pass": .1, "low_pass": 100.,
                "line_noise_filter_enabled": True, "onset_epoch": spec, "downsample_rate": 250,
                "processing_pipeline": pipeline}
    project.frequency_protocol = settings["frequency_protocol"]
    project.preprocessing.update(processing_pipeline=pipeline, onset_epoch=spec)
    project.save()
    if count == 1250:
        from Main_App.projects.pipeline_presets import PRESET_KEY, preset_settings_snapshot

        baseline = preset_settings_snapshot(project.manifest, {**settings, "low_pass": 75.})
        project.manifest["tools"][PRESET_KEY] = {"id": "toolbox_defaults", "version": 1, "baseline": baseline}
        project.save(updated_tool_namespaces=(PRESET_KEY,))

    def grid():
        return dict(crop_mode=onset_epochs.ONSET_METHOD, N_used=count, source_onset_sample=123,
                    source_first_samp=0, source_start_coordinate=624., source_last_coordinate=623. + count,
                    source_sfreq_hz=250., output_rate_hz=250., **spec)

    def prepare(path, settings, code, log):
        data = values[code - 101][None]
        md = pd.DataFrame([{**grid(), "onset_code": code}])
        evidence = {**grid(), "onset_code": code, "applied_notch_centers_hz": [60.]}
        if code == 102:
            if fault == "notches":
                evidence["applied_notch_centers_hz"] = []
            elif fault == "onset":
                for key in ("source_onset_sample", "source_start_coordinate", "source_last_coordinate"):
                    evidence[key] += 1
                    md[key] += 1
            elif fault == "end":
                md["source_last_coordinate"] -= 1
            elif fault == "fractional":
                md["source_onset_sample"] = 123.5
            elif fault == "rate":
                md["source_sfreq_hz"] = 500.
            elif fault == "code":
                md["onset_code"] = 101
        return mne.EpochsArray(data, info, events=np.array([[0, 0, code]]), event_id={"onset": code},
                               metadata=md, verbose=False), evidence

    def inspect(path, params, code):
        assert params["project_root"] == str(project.project_root)
        assert path == rows[code - 101].path
        return grid()

    monkeypatch.setattr(onset_epochs, "inspect_recording_epoch", inspect)
    monkeypatch.setattr(onset_epochs, "prepare_recording_epoch", prepare)
    stages = []
    if fault in ("reordered", "missing", "duplicate"):
        concatenate = mne.concatenate_epochs

        def altered(epochs, **kwargs):
            result = concatenate(epochs, **kwargs)
            if fault == "reordered":
                return result[[1, 0, 2]]
            if fault == "missing":
                return result[:2]
            result.metadata.loc[1, "trial_repetition"] = 1
            return result

        monkeypatch.setattr(mne, "concatenate_epochs", altered)
    if fault:
        reason = {"notches": "notch centers differ", "onset": "changed after preflight"}.get(fault, "reviewed trial")
        with pytest.raises(ValueError, match=reason):
            run_trial_recordings(project, settings, stage_changed=stages.append)
        assert stages == [TrialStage.CHECK, TrialStage.PROCESS]
        assert not (project.subfolders["excel"] / "trial_recording_run.json").exists()
        assert not list(project.subfolders["excel"].rglob("*.fpvs"))
        return
    result = run_trial_recordings(project, settings, stage_changed=stages.append)
    assert stages == [TrialStage.CHECK, TrialStage.PROCESS, TrialStage.PUBLISH]
    path = project.subfolders["excel"] / result["outputs"][0]["path"]
    frame = read_spectral_sheet(path, sheet_name="FullFFT Amplitude (uV)")
    expected = abs(np.fft.fft(values.mean(axis=0) * 1e6, axis=1)[:, :count // 2 + 1]) / count
    np.testing.assert_array_equal(frame.iloc[:, 1:].to_numpy(), expected)
    meta = frame.attrs["spectral_metadata"]
    assert result[RECEIPT_KEY] == pipeline_settings_identity(Project.load(tmp_path).manifest)
    eligibility = read_condition_sheet(path, sheet_name="Spectral Eligibility")
    assert set(eligibility["Applied Notch Centers Exact (Hz)"]) == {"60/1"}
    assert [r["trial_onset_code"] for r in meta["retained_occurrences"]] == [101, 102, 103]
    np.testing.assert_array_equal(meta["frequencies_hz"], np.fft.rfftfreq(count, 1/rate))
    assert (project.subfolders["excel"] / "trial_recording_run.json").is_file()
    if count == 1250:
        # 16.1 Hz is halfway between bins 80 and 81. All three exports must take bin 80.
        from Main_App.exports.regional_snr import Noise, Region, export_regional_snr

        assert eligibility.iloc[0]["Target FFT Bin"] == 80
        neighbors = read_condition_sheet(path, sheet_name="FFT and neighbors")
        assert set(neighbors.k0) == {80}
        assert set(neighbors.f_bin_hz) == {16.}
        regions = [Region("Midpoint", ("Oz",), (16.1,)), Region("Above", ("Oz",), (16.1001,))]
        report = export_regional_snr(tmp_path, regions, Noise())
        saved_preset = meta["pipeline_preset"]
        assert saved_preset["changes"] == {"preprocessing.low_pass": {"from": 75., "to": 100.}}
        assert result["pipeline_preset"] == result["outputs"][0]["pipeline_preset"] == saved_preset
        settings_record = json.loads((report / "method.json").read_text())
        assert settings_record["source_pipeline_presets"] == {path.relative_to(tmp_path).as_posix(): saved_preset}
        responses = pd.read_csv(report / "responses.csv").set_index("region")
        assert responses.loc["Midpoint", "fft_bin_labels_hz"] == 16.
        assert responses.loc["Above", "fft_bin_labels_hz"] == 16.2

        # A concurrent metadata-only choice must leave all previously published outputs intact.
        prior_native = path.read_bytes()
        receipt_path = project.subfolders["excel"] / "trial_recording_run.json"
        prior_receipt = receipt_path.read_bytes()

        def switch_preset(stage):
            if stage == TrialStage.PUBLISH:
                other = Project.load(tmp_path)
                other.manifest["tools"][PRESET_KEY]["id"] = "rifon_spectra"
                other.save(updated_tool_namespaces=(PRESET_KEY,))

        with pytest.raises(ValueError, match="preset changed during processing"):
            run_trial_recordings(project, settings, stage_changed=switch_preset)
        assert path.read_bytes() == prior_native
        assert receipt_path.read_bytes() == prior_receipt
        with pytest.raises(ValueError, match="preset changed in another window"):
            run_trial_recordings(project, settings)


def test_nearest_bin_decision_has_explicit_physical_frequency_and_separate_domain():
    from fractions import Fraction
    from Main_App.processing.spectral_eligibility import (
        SpectralEligibilityError, resolve_spectral_eligibility, spectral_eligibility_from_rows,
    )
    protocol = FrequencyProtocol.onset_only(10, 5)
    settings = dict(protocol=protocol, sampling_rate_hz=250, analyzed_samples=14999,
                    requested_high_pass_hz=.1, requested_low_pass_hz=100,
                    applied_high_pass_hz=.1, applied_low_pass_hz=100)
    with pytest.raises(SpectralEligibilityError, match="explicit onset"):
        resolve_spectral_eligibility(**settings)
    result = resolve_spectral_eligibility(**settings, method_version="project_filter_qc14_v1_undoubled_nearest_bin_v1")
    rows = result.to_rows()
    assert result.realized_oddball_cycles == 119.992
    assert rows[0]["Target FFT Bin"] == 120
    assert Fraction(rows[0]["Measured FFT Frequency Exact (Hz)"]) == Fraction(30000,14999)
    assert spectral_eligibility_from_rows(rows, protocol=protocol) == result
    rows[0]["Measured FFT Frequency Exact (Hz)"] = "2"
    with pytest.raises(SpectralEligibilityError, match="Measured FFT Frequency"):
        spectral_eligibility_from_rows(rows, protocol=protocol)

def test_barnes_bank_choice_is_bound_to_released_recording_digests(tmp_path):
    from Main_App.projects.trial_recordings import barnes_trial_rows, _release_scalp_banks
    from Main_App.validation.barnes_release import BDF_SHA256

    for name in BDF_SHA256:
        (tmp_path / name).touch()
    (tmp_path / "p07_trail02_wpwnormal.bdf").touch()
    mapped = barnes_trial_rows(tmp_path)
    assert len(mapped) == 87
    assert len({(r.participant, r.condition) for r in mapped}) == 29
    assert {r.participant for r in mapped if r.scalp_banks} == {"P06"}
    assert sum(r.scalp_banks == "A+B" for r in mapped) == 9
    assert _release_scalp_banks("unregistered") == ""
    assert any("P02 faces" in note for note in mapped.coverage_notes)


def test_csv_explicit_bank_selection_is_per_recording(tmp_path):
    csv = _map(tmp_path)
    lines = csv.read_text().splitlines()
    lines = [lines[0] + ",scalp_banks", lines[1] + ",A+B", lines[2] + ",", lines[3] + ","]
    csv.write_text("\n".join(lines))
    rows = read_trial_table(csv)
    assert [r.scalp_banks for r in rows] == ["", "A+B", ""]
    project = Project.load(tmp_path)
    save_trial_recordings(project, rows)
    assert [r.scalp_banks for r in trial_rows_for_project(Project.load(tmp_path))] == ["", "A+B", ""]
    csv.write_text("\n".join(lines).replace("A+B", "A+C"))
    with pytest.raises(ValueError, match="scalp bank selection"):
        read_trial_table(csv)

def test_interrupted_publication_restores_previous_completed_results(tmp_path, monkeypatch):
    from Main_App.processing import trial_processing

    stage = tmp_path / "stage"
    root = tmp_path / "published"
    stage.mkdir()
    root.mkdir()
    first = Path("example.fpvs")
    last = Path("trial_recording_run.json")
    for folder, content in ((stage, "new"), (root, "old")):
        for path in (first, last):
            (folder / path).write_text(content)
    replace = trial_processing.os.replace

    def fail_receipt(source, destination):
        if source == stage / last:
            raise PermissionError("receipt is locked")
        return replace(source, destination)

    monkeypatch.setattr(trial_processing.os, "replace", fail_receipt)
    with pytest.raises(PermissionError):
        trial_processing._publish(stage, root, [first, last])
    assert (root / first).read_text() == (root / last).read_text() == "old"
