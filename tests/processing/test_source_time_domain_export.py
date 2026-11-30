from __future__ import annotations

import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import mne
import numpy as np
import pandas as pd
import pytest

from Main_App.exports import source_time_domain_export as export_module
from Main_App.exports.source_time_domain_export import (
    SOURCE_READY_TIME_DOMAIN_FORMAT,
    SOURCE_READY_TIME_DOMAIN_PARTICIPANT_MANIFEST_FORMAT,
    SOURCE_READY_TIME_DOMAIN_RELATIVE_ROOT,
    write_source_ready_time_domain_derivatives,
)
from Main_App.io.eeg_geometry import biosemi64_geometry_identity


def _epochs(*, scale: float = 1.0) -> mne.EpochsArray:
    info = mne.create_info(
        ["Fz", "Cz", "Status"],
        sfreq=8.0,
        ch_types=["eeg", "eeg", "stim"],
    )
    info.set_montage(mne.channels.make_standard_montage("biosemi64"))
    data = np.asarray(
        [
            [
                [-4.0, -3.0, -2.0, -1.0, 1.0, 2.0, 3.0, 4.0],
                [4.0, 3.0, 2.0, 1.0, -1.0, -2.0, -3.0, -4.0],
                [21.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            ],
            [
                [-2.0, -1.5, -1.0, -0.5, 0.5, 1.0, 1.5, 2.0],
                [2.0, 1.5, 1.0, 0.5, -0.5, -1.0, -1.5, -2.0],
                [21.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            ],
        ],
        dtype=float,
    )
    events = np.asarray([[0, 0, 21], [8, 0, 21]], dtype=int)
    epochs = mne.EpochsArray(
        data * scale,
        info,
        events=events,
        event_id={"Condition A": 21},
        tmin=0.0,
        baseline=None,
        verbose=False,
    )
    epochs.metadata = pd.DataFrame(
        [
            {
                "crop_mode": "55_onbin",
                "N_step": 4,
                "N_mod_step": 0,
                "oddball_id": 55,
            },
            {
                "crop_mode": "55_onbin",
                "N_step": 4,
                "N_mod_step": 0,
                "oddball_id": 55,
            },
        ]
    )
    epochs.set_eeg_reference(ref_channels="average", projection=True, verbose=False)
    epochs.apply_proj(verbose=False)
    return epochs


def _processing_provenance() -> dict[str, object]:
    return {
        "processing_fingerprint": "processing-hash",
        "processing_fingerprint_version": "processing-v1",
        "preprocessing_order": "locked",
        "geometry": biosemi64_geometry_identity(
            retained_channels=("Fz", "Cz"),
        ),
    }


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("target", [256, 512])
def test_source_partial_merge_requires_recorded_ica_and_fir_policies(tmp_path, target):
    from Main_App.processing.pipeline_plan import PipelineConfigurationError, pipeline_fingerprint_payload

    settings = {"ica_artifact_review": {}, "downsample_rate": target, "high_pass": 1., "low_pass": 80.}
    policies = pipeline_fingerprint_payload(settings)
    epochs = {"A": _epochs(), "B": _epochs()}
    write = dict(project_root=tmp_path, participant_id="P01", condition_epochs=epochs)
    legacy = {**_processing_provenance(), "ica_artifact_review": policies["ica_artifact_review"]}
    original = write_source_ready_time_domain_derivatives(**write, processing_provenance=legacy)
    before = original.manifest_path.read_bytes()
    current = {**_processing_provenance(), **policies}
    partial = {**write, "condition_epochs": {"A": epochs["A"]}, "merge_existing": True}
    with pytest.raises(PipelineConfigurationError, match="different pipeline methods"):
        write_source_ready_time_domain_derivatives(**partial, pipeline_settings=settings, processing_provenance=current)
    assert original.manifest_path.read_bytes() == before
    write_source_ready_time_domain_derivatives(**write, pipeline_settings=settings, processing_provenance=current)
    result = write_source_ready_time_domain_derivatives(**partial, pipeline_settings=settings, processing_provenance=current)
    for artifact in result.artifacts:
        recorded = json.loads(artifact.sidecar_path.read_text())["processing"]["provenance"]
        assert recorded["ica_training_signal_policy"] == policies["ica_training_signal_policy"]
        assert recorded.get("fir_kernel_duration") == policies.get("fir_kernel_duration")


def test_focused_condition_repair_preserves_other_condition_derivative_bytes(tmp_path):
    kwargs = dict(
        project_root=tmp_path.resolve(), participant_id="P01",
        processing_provenance=_processing_provenance(),
        source_signature={"raw_file": "Input/P01.bdf", "raw_size": 1234},
    )
    original = write_source_ready_time_domain_derivatives(
        **kwargs, condition_epochs={"Condition A": [_epochs(scale=1e-6)], "Condition B": [_epochs(scale=2e-6)]},
    )
    unaffected = next(item for item in original.artifacts if item.condition_label == "Condition B")
    paths = (unaffected.fif_path, unaffected.sidecar_path)
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in paths}
    changed = next(item for item in original.artifacts if item.condition_label == "Condition A")
    previous_changed = changed.fif_path.read_bytes()
    repaired = write_source_ready_time_domain_derivatives(
        **kwargs, condition_epochs={"Condition A": [_epochs(scale=3e-6)]}, merge_existing=True,
    )
    assert {item.condition_label for item in repaired.artifacts} == {"Condition A", "Condition B"}
    assert changed.fif_path.read_bytes() != previous_changed
    assert {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in paths} == before
    manifest = json.loads(repaired.manifest_path.read_text())
    assert manifest["complete"] and manifest["artifact_count"] == 2
    for item in manifest["artifacts"]:
        assert _sha256(tmp_path / item["fif_path"]) == item["fif_sha256"]
        assert _sha256(tmp_path / item["sidecar_path"]) == item["sidecar_sha256"]


def test_focused_source_merge_rejects_changed_recording_before_writing(tmp_path):
    kwargs = dict(project_root=tmp_path.resolve(), participant_id="P01", processing_provenance=_processing_provenance())
    original = write_source_ready_time_domain_derivatives(
        **kwargs, condition_epochs={"Condition A": [_epochs()], "Condition B": [_epochs()]},
        source_signature={"raw_size": 1},
    )
    before = original.manifest_path.read_bytes()
    with pytest.raises(ValueError, match="changed recording"):
        write_source_ready_time_domain_derivatives(
            **kwargs, condition_epochs={"Condition A": [_epochs()]},
            source_signature={"raw_size": 2}, merge_existing=True,
        )
    assert original.manifest_path.read_bytes() == before


@pytest.mark.parametrize("failure", ["staging", "manifest"])
def test_failed_focused_publication_preserves_complete_generation_for_retry(tmp_path, monkeypatch, failure):
    options = dict(project_root=tmp_path, participant_id="P01", processing_provenance=_processing_provenance())
    original = write_source_ready_time_domain_derivatives(
        **options, condition_epochs={"A": _epochs(), "B": _epochs()},
    )
    paths = [original.manifest_path, *(p for a in original.artifacts for p in (a.sidecar_path, a.fif_path))]
    before = {p: p.read_bytes() for p in paths}
    focused = dict(**options, condition_epochs={"A": _epochs(scale=2)}, merge_existing=True,
                   required_condition_labels=("A", "B"))
    with monkeypatch.context() as patch:
        replace_file = export_module._replace_file

        def failing_replace(source, destination):
            if (failure == "staging" and Path(source).name.endswith("_raw.fif")
                    or failure == "manifest" and Path(destination) == original.manifest_path):
                raise OSError("write interrupted")
            replace_file(source, destination)

        patch.setattr(export_module, "_replace_file", failing_replace)
        with pytest.raises(OSError, match="write interrupted"):
            write_source_ready_time_domain_derivatives(**focused)
    assert {p: p.read_bytes() for p in paths} == before
    retried = write_source_ready_time_domain_derivatives(**focused)
    assert {a.condition_label for a in retried.artifacts} == {"A", "B"}
    published = json.loads(retried.manifest_path.read_text(encoding="utf-8"))
    assert published["complete"] and published["artifact_count"] == 2
    assert {row["condition_label"] for row in published["artifacts"]} == {"A", "B"}
    for artifact in retried.artifacts:
        assert artifact.fif_sha256 == _sha256(artifact.fif_path)
        assert artifact.sidecar_sha256 == _sha256(artifact.sidecar_path)
        if artifact.condition_label == "B":
            assert artifact.fif_path.read_bytes() == before[artifact.fif_path]
            assert artifact.sidecar_path.read_bytes() == before[artifact.sidecar_path]


def test_focused_publication_requires_a_complete_merge_base(tmp_path):
    options = dict(project_root=tmp_path, participant_id="P01", processing_provenance=_processing_provenance(),
                   condition_epochs={"A": _epochs()})
    focused = dict(**options, merge_existing=True, required_condition_labels=("A", "B"))
    with pytest.raises(ValueError, match="Regenerate all conditions"):
        write_source_ready_time_domain_derivatives(**focused)
    original = write_source_ready_time_domain_derivatives(**options)
    before = original.manifest_path.read_bytes()
    with pytest.raises(ValueError, match="missing an available condition"):
        write_source_ready_time_domain_derivatives(**focused)
    assert original.manifest_path.read_bytes() == before


def test_simultaneous_condition_repairs_preserve_both_generations(tmp_path):
    options = dict(project_root=tmp_path, participant_id="P01", processing_provenance=_processing_provenance())
    original = write_source_ready_time_domain_derivatives(
        **options, condition_epochs={"A": _epochs(), "B": _epochs()},
    )
    repairs = [{"A": _epochs(scale=2e-6)}, {"B": _epochs(scale=3e-6)}]
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(write_source_ready_time_domain_derivatives, **options, condition_epochs=inputs,
                        merge_existing=True, required_condition_labels=("A", "B"))
            for inputs in repairs
        ]
        for future in futures:
            future.result()
    committed = json.loads(original.manifest_path.read_text(encoding="utf-8"))["artifacts"]
    assert {item["condition_label"] for item in committed} == {"A", "B"}
    prior = {a.condition_label: a.fif_sha256 for a in original.artifacts}
    for item in committed:
        assert item["fif_sha256"] != prior[item["condition_label"]]
        assert item["fif_sha256"] == _sha256(tmp_path / item["fif_path"])
        assert item["sidecar_sha256"] == _sha256(tmp_path / item["sidecar_path"])


def test_export_writes_signed_eeg_mean_sidecar_and_commit_manifest(tmp_path: Path) -> None:
    project_root = (tmp_path / "Project").resolve()
    project_root.mkdir()
    epochs = _epochs(scale=1e-6)
    eeg_picks = mne.pick_types(epochs.info, eeg=True, meg=False, exclude=[])
    expected = epochs.get_data(picks=eeg_picks, copy=True).mean(axis=0)

    result = write_source_ready_time_domain_derivatives(
        project_root=project_root,
        participant_id="P01",
        group_id="control",
        group_folder="Control",
        condition_epochs={"Condition A": [epochs]},
        condition_ids={"Condition A": "condition-a"},
        crop_provenance_by_condition={
            "Condition A": {
                "crop_mode": "55_onbin",
                "N": 8,
                "N_step": 4,
                "N_mod_step": 0,
                "fs": 8.0,
            }
        },
        processing_provenance=_processing_provenance(),
        source_signature={"raw_file": "Input/P01.bdf", "raw_size": 1234},
        resolved_protocol_by_condition={
            "Condition A": {
                "presentation_rate_hz": 6.0,
                "oddball_rate_hz": 1.2,
                "contrast_modulation": {"kind": "sinusoidal", "phase_deg": 0.0},
            }
        },
    )

    expected_root = project_root / SOURCE_READY_TIME_DOMAIN_RELATIVE_ROOT
    artifact = result.artifacts[0]
    assert result.output_root == expected_root
    assert artifact.fif_path == (
        expected_root / "Condition A" / "Control" / "P01_condition-a_avg_raw.fif"
    )
    assert artifact.sidecar_path == (
        expected_root / "Condition A" / "Control" / "P01_condition-a_avg_raw.json"
    )
    assert result.manifest_path == (
        expected_root
        / "manifests"
        / "Control"
        / "P01.json"
    )

    exported_raw = mne.io.read_raw_fif(artifact.fif_path, preload=True, verbose=False)
    assert exported_raw.ch_names == ["Fz", "Cz"]
    assert exported_raw.get_channel_types() == ["eeg", "eeg"]
    np.testing.assert_allclose(exported_raw.get_data(), expected, rtol=0.0, atol=1e-12)
    assert np.any(exported_raw.get_data() < 0.0)
    assert np.any(exported_raw.get_data() > 0.0)
    assert exported_raw.get_montage() is not None
    assert any(projection["desc"] == "Average EEG reference" for projection in exported_raw.info["projs"])

    sidecar = json.loads(artifact.sidecar_path.read_text(encoding="utf-8"))
    assert sidecar["format"] == SOURCE_READY_TIME_DOMAIN_FORMAT
    assert sidecar["schema_version"] == 1
    assert sidecar["writer"]["mne_version"] == mne.__version__
    assert sidecar["writer"]["numpy_version"] == np.__version__
    assert sidecar["complete"] is True
    assert sidecar["participant_id"] == "P01"
    assert sidecar["group_id"] == "control"
    assert sidecar["condition_id"] == "condition-a"
    assert sidecar["fif_path"] == artifact.fif_path.relative_to(project_root).as_posix()
    assert sidecar["fif_sha256"] == _sha256(artifact.fif_path)
    assert sidecar["sampling"] == {
        "duration_sec": 1.0,
        "frequency_resolution_hz": 1.0,
        "n_times": 8,
        "sfreq_hz": 8.0,
    }
    assert sidecar["channels"] == {
        "bads": [],
        "count": 2,
        "eeg_only": True,
        "names": ["Fz", "Cz"],
        "types": ["eeg", "eeg"],
        "units": ["V", "V"],
    }
    assert sidecar["aggregation"] == {
        "domain": "time",
        "method": "arithmetic_mean",
        "repetition_count": 2,
        "signed_values_preserved": True,
    }
    assert sidecar["crop"]["crop_mode"] == "55_onbin"
    assert sidecar["crop"]["N"] == 8
    assert sidecar["crop"]["N_step"] == 4
    assert sidecar["crop"]["N_mod_step"] == 0
    assert sidecar["processing"]["fingerprint"] == "processing-hash"
    assert sidecar["processing"]["fingerprint_version"] == "processing-v1"
    assert sidecar["geometry"] == _processing_provenance()["geometry"]
    assert sidecar["source_signature"] == {"raw_file": "Input/P01.bdf", "raw_size": 1234}
    assert sidecar["resolved_protocol"] == {
        "contrast_modulation": {"kind": "sinusoidal", "phase_deg": 0.0},
        "oddball_rate_hz": 1.2,
        "presentation_rate_hz": 6.0,
    }
    assert sidecar["reference"]["projections"] == [
        {"active": True, "description": "Average EEG reference", "kind": 10}
    ]

    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["format"] == SOURCE_READY_TIME_DOMAIN_PARTICIPANT_MANIFEST_FORMAT
    assert manifest["schema_version"] == 1
    assert manifest["complete"] is True
    assert manifest["artifact_count"] == 1
    assert manifest["artifacts"] == [
        {
            "complete": True,
            "condition_id": "condition-a",
            "condition_label": "Condition A",
            "fif_path": artifact.fif_path.relative_to(project_root).as_posix(),
            "sidecar_path": artifact.sidecar_path.relative_to(project_root).as_posix(),
            "fif_sha256": _sha256(artifact.fif_path),
            "sidecar_sha256": _sha256(artifact.sidecar_path),
        }
    ]


def test_export_defaults_future_protocol_fields_to_null(tmp_path: Path) -> None:
    project_root = (tmp_path / "Project").resolve()
    project_root.mkdir()

    result = write_source_ready_time_domain_derivatives(
        project_root=project_root,
        participant_id="P02",
        condition_epochs={"Condition A": _epochs(scale=1e-6)},
        condition_ids={"Condition A": "condition-a"},
        processing_provenance=_processing_provenance(),
    )

    sidecar = json.loads(result.artifacts[0].sidecar_path.read_text(encoding="utf-8"))
    assert sidecar["group_id"] is None
    assert sidecar["group_folder"] is None
    assert sidecar["resolved_protocol"] == {
        "contrast_modulation": None,
        "oddball_rate_hz": None,
        "presentation_rate_hz": None,
    }
    assert sidecar["crop"]["crop_mode"] == "55_onbin"
    assert sidecar["crop"]["N_step"] == 4
    assert sidecar["crop"]["N_mod_step"] == 0


def test_export_rejects_relative_root_and_unsafe_components(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="explicit absolute path"):
        write_source_ready_time_domain_derivatives(
            project_root=Path("relative-project"),
            participant_id="P01",
            condition_epochs={"Condition A": _epochs()},
        )

    project_root = (tmp_path / "Project").resolve()
    project_root.mkdir()
    with pytest.raises(ValueError, match="unsafe in a project path"):
        write_source_ready_time_domain_derivatives(
            project_root=project_root,
            participant_id="../outside",
            condition_epochs={"Condition A": _epochs()},
        )
    assert not (tmp_path / "outside").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows extended-path namespace regression")
def test_project_relative_paths_accept_equivalent_windows_extended_prefix(
    tmp_path: Path,
) -> None:
    project_root = (tmp_path / "Project").resolve()
    project_root.mkdir()
    normal_inside = project_root / "nested" / "source.fif"
    extended_inside = Path("\\\\?\\" + str(normal_inside))

    assert export_module._canonical_resolved_path(extended_inside) == normal_inside
    assert export_module.source_ready_project_relative_path(
        project_root,
        extended_inside,
    ) == "nested/source.fif"
    assert export_module._project_path(
        project_root,
        str(extended_inside.parent),
    ) == normal_inside.parent

    extended_outside = Path("\\\\?\\" + str(tmp_path / "outside" / "source.fif"))
    with pytest.raises(ValueError, match="outside the project root"):
        export_module.source_ready_project_relative_path(
            project_root,
            extended_outside,
        )


def test_atomic_replace_retries_a_transient_permission_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str]] = []

    def _flaky_replace(source: str, destination: str) -> None:
        calls.append((source, destination))
        if len(calls) == 1:
            raise PermissionError("transient scanner lock")

    monkeypatch.setattr(export_module.os, "replace", _flaky_replace)
    monkeypatch.setattr(export_module.time, "sleep", lambda _seconds: None)

    export_module._replace_file(Path("source.tmp"), Path("destination.json"))

    assert len(calls) == 2


def test_crop_mismatch_fails_before_any_artifact_is_committed(tmp_path: Path) -> None:
    project_root = (tmp_path / "Project").resolve()
    project_root.mkdir()

    with pytest.raises(ValueError, match="does not match Epochs N"):
        write_source_ready_time_domain_derivatives(
            project_root=project_root,
            participant_id="P01",
            condition_epochs={"Condition A": _epochs()},
            crop_provenance_by_condition={"Condition A": {"N": 12}},
            processing_provenance=_processing_provenance(),
        )

    output_root = project_root / SOURCE_READY_TIME_DOMAIN_RELATIVE_ROOT
    assert not list(output_root.rglob("*.fif"))
    assert not list(output_root.rglob("*.json"))


def test_partial_condition_failure_removes_artifacts_and_never_commits_manifest(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    project_root = (tmp_path / "Project").resolve()
    project_root.mkdir()
    original_write_json = export_module._atomic_write_json
    sidecar_calls = 0

    def _fail_second_sidecar(path: Path, payload: dict) -> None:
        nonlocal sidecar_calls
        if payload.get("format") == SOURCE_READY_TIME_DOMAIN_FORMAT:
            sidecar_calls += 1
            if sidecar_calls == 2:
                raise OSError("simulated sidecar failure")
        original_write_json(path, payload)

    monkeypatch.setattr(export_module, "_atomic_write_json", _fail_second_sidecar)

    with pytest.raises(OSError, match="simulated sidecar failure"):
        write_source_ready_time_domain_derivatives(
            project_root=project_root,
            participant_id="P01",
            condition_epochs={
                "Condition A": _epochs(scale=1e-6),
                "Condition B": _epochs(scale=2e-6),
            },
            condition_ids={"Condition A": "a", "Condition B": "b"},
            processing_provenance=_processing_provenance(),
        )

    output_root = project_root / SOURCE_READY_TIME_DOMAIN_RELATIVE_ROOT
    assert not list(output_root.rglob("*.fif"))
    assert not list(output_root.rglob("*.json"))
    assert not list(output_root.rglob("*.tmp"))
