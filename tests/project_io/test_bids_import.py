"""Focused, non-Qt numerical and publication contracts for the BIDS boundary."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from types import SimpleNamespace

import mne
import numpy as np
import pytest

from Main_App.io.bids_import import prepare_bids_recording, read_bids_recording
from Main_App.io.brain_products import close_brain_products_raw, read_brain_products_raw
from tests.bdf_factory import write_bdf
from tests.test_brain_products_reader import _with_captrak_header, _write_bvcdf, _write_bvrf

BP = {"hardware_platform": "brain_products", "hardware_confirmed": True}


@pytest.mark.parametrize("damage", ["partial_record", "missing_record", "extra_byte"])
def test_biosemi_admission_rejects_incomplete_record_extent(tmp_path, damage):
    source = write_bdf(tmp_path / "recorded.bdf", variant="BDF", record_onsets=("0", "1"))
    data = source.read_bytes()
    if damage == "extra_byte":
        data += b"\x00"
    else:
        data = data[:-(3 if damage == "partial_record" else 2 * 250 * 3)]
    source.write_bytes(data)
    with pytest.raises(ValueError, match="record count/file size"):
        prepare_bids_recording(source, project_root=tmp_path)
    assert source.read_bytes() == data and not list(tmp_path.rglob("import.json"))


def test_old_shortened_bdf_cannot_be_reused_or_reopened(tmp_path, monkeypatch):
    from Main_App.io import bids_import

    source = write_bdf(tmp_path / "incomplete.bdf", variant="BDF", record_onsets=("0", "1"))
    source.write_bytes(source.read_bytes()[:-3])
    with monkeypatch.context() as prior_importer:
        prior_importer.setattr(bids_import, "validate_bdf_record_extent", lambda *args: None)
        with pytest.warns(RuntimeWarning, match="Number of records"):
            prior = prepare_bids_recording(source, project_root=tmp_path)
    receipt = json.loads(prior.manifest_path.read_bytes())
    receipt.pop("native_extent_checked")
    prior.manifest_path.write_text(json.dumps(receipt), encoding="utf-8")
    with pytest.raises(ValueError, match="truncated samples"):
        prepare_bids_recording(source, project_root=tmp_path)
    with pytest.raises(ValueError, match="truncated samples"):
        read_bids_recording(prior)


@pytest.mark.parametrize("damage", ["partial_frame", "declared_frames", "late_marker", "past_end_duration"])
def test_brainvision_partial_signal_or_marker_is_not_published(tmp_path, damage):
    source, _ = _write_bvcdf(tmp_path)
    signal = tmp_path / "signal.eeg"
    markers = tmp_path / "events.vmrk"
    if damage == "partial_frame":
        signal.write_bytes(signal.read_bytes()[:-1])
    elif damage == "declared_frames":
        source.write_bytes(source.read_bytes().replace(b"NumberOfChannels=2", b"NumberOfChannels=2\nDataPoints=11"))
    else:
        row = b"Mk5=Stimulus,S 55,12,1,0\n" if damage == "late_marker" else b"Mk5=Stimulus,S 55,10,3,0\n"
        with markers.open("ab") as file:
            file.write(row)
    before = {member: member.read_bytes() for member in (source, signal, markers)}
    with pytest.raises(ValueError, match="complete sample frames|extends outside the recording"):
        prepare_bids_recording(source, project_root=tmp_path, settings=BP)
    assert all(member.read_bytes() == data for member, data in before.items())
    assert not list(tmp_path.rglob("import.json"))


def test_ascii_brainvision_checks_markers_against_reader_sample_count(tmp_path):
    source, _ = _write_bvcdf(tmp_path)
    source.write_bytes(source.read_bytes().replace(b"DataFormat=BINARY", b"DataFormat=ASCII").replace(
        b"Binary Infos", b"ASCII Infos").replace(b"BinaryFormat=INT_16", b"DecimalSymbol=.\nSkipLines=0\nSkipColumns=0"))
    (tmp_path / "signal.eeg").write_bytes(b"0\t1\n" * 10)
    good = prepare_bids_recording(source, project_root=tmp_path, settings=BP)
    assert good.header_path.exists()
    with (tmp_path / "events.vmrk").open("ab") as file:
        file.write(b"Mk5=Stimulus,S 55,12,1,0\n")
    with pytest.warns(RuntimeWarning, match="Omitted"), pytest.raises(ValueError, match="outside the recording"):
        prepare_bids_recording(source, project_root=tmp_path, settings=BP)
    assert list(tmp_path.rglob("import.json")) == [good.manifest_path]


@pytest.mark.parametrize("late_marker", [True, False])
def test_older_brainvision_imports_require_intact_grid_at_reuse(tmp_path, monkeypatch, late_marker):
    from Main_App.io import brain_products_files

    source, _ = _write_bvcdf(tmp_path)
    if late_marker:
        with (tmp_path / "events.vmrk").open("ab") as file:
            file.write(b"Mk5=Stimulus,S 55,12,1,0\n")
    with monkeypatch.context() as prior_importer:
        prior_importer.setattr(brain_products_files, "_validate_bvcdf_extent", lambda *args: None)
        prior = prepare_bids_recording(source, project_root=tmp_path, settings=BP)
    receipt = json.loads(prior.manifest_path.read_bytes())
    receipt.pop("native_extent_checked")
    prior.manifest_path.write_text(json.dumps(receipt), encoding="utf-8")
    if late_marker:
        with pytest.raises(ValueError, match="outside the recording"):
            prepare_bids_recording(source, project_root=tmp_path, settings=BP)
    else:
        assert prepare_bids_recording(source, project_root=tmp_path, settings=BP).reused


def test_studio_bdf_replaced_after_discovery_requires_review_before_import_or_reuse(tmp_path):
    from Main_App.io.recording_sources import bdf_change_identity, recording_revision
    from Main_App.processing.processing_ledger import entry_matches_studio_approval
    from Main_App.processing.recording_discovery import RawFileInfo
    from Main_App.processing.recording_job_settings import recording_job_settings
    from Main_App.projects.studio_recording_identity import STUDIO_SOURCE_APPROVALS_KEY, studio_source_approvals

    source = write_bdf(tmp_path / "recorded.bdf", variant="BDF", record_onsets=("0", "1"))
    stat = source.stat()
    visit = {"raw_file": source.name, "decision": "matched", "protocol_version_id": "1",
             "file_identity": [stat.st_size, stat.st_mtime_ns], "bdf_change_identity": bdf_change_identity(source, stat)}
    cohort = {"raw_folder": str(tmp_path), "visits": {"visit": visit}, "versions": ["1"]}
    manifest = {"tools": {"studio_cohort": cohort}}
    (tmp_path / "project.json").write_text(json.dumps(manifest), encoding="utf-8")
    approvals = studio_source_approvals(manifest)
    settings = recording_job_settings(source, {STUDIO_SOURCE_APPROVALS_KEY: approvals})
    info = RawFileInfo(source, "P01")
    entry = {"source_revision": recording_revision(source)}
    assert entry_matches_studio_approval(approvals, info, entry)
    assert not prepare_bids_recording(source, project_root=tmp_path, settings=settings).reused
    assert prepare_bids_recording(source, project_root=tmp_path).reused

    replacement = tmp_path / "replacement.bdf"
    replacement.write_bytes(source.read_bytes())
    os.utime(replacement, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    replacement.replace(source)
    for params in (settings, {}):
        with pytest.raises(ValueError, match="differs from its Studio approval"):
            prepare_bids_recording(source, project_root=tmp_path, settings=params)
    assert not entry_matches_studio_approval(approvals, info, {})
    assert not entry_matches_studio_approval(approvals, info, {"source_revision": recording_revision(source)})


@pytest.mark.parametrize("writer", [_write_bvcdf, _write_bvrf])
def test_studio_bound_brainvision_admission_checks_every_member_hash(tmp_path, writer):
    from Main_App.io.bids_loader import read_project_bids_raw
    from Main_App.io.recording_sources import recording_content_identity, source_hashes_by_file
    from Main_App.projects.studio_recording_identity import STUDIO_SOURCE_APPROVALS_KEY, studio_source_approvals

    source, _ = writer(tmp_path)
    if source.suffix == ".bvrh":
        source.with_suffix(".bvri").write_bytes(b"Reviewed impedance")
    members = recording_content_identity(source)
    approved = source_hashes_by_file(members)
    visit = {"raw_file": source.name, "decision": "matched", "protocol_version_id": "1",
             "source_sha256_by_file": approved, "recording_sources": list(members)}
    cohort = {"raw_folder": str(tmp_path), "visits": {"visit": visit}, "versions": ["1"]}
    manifest = {"tools": {"studio_cohort": cohort}}
    settings = {**BP, "project_root": str(tmp_path)}
    app = SimpleNamespace(currentProject=SimpleNamespace(manifest=manifest, project_root=tmp_path))
    (tmp_path / "project.json").write_text(json.dumps(manifest), encoding="utf-8")
    with read_project_bids_raw(app, source, settings=settings) as raw:
        assert raw._studio_source_sha256_by_file == approved
        assert "source_sha256_by_file" not in raw._fpvs_bids_import
    approvals = studio_source_approvals(manifest)
    prepared = prepare_bids_recording(source, project_root=tmp_path, settings={
        **settings, "stim_channel": "Status", STUDIO_SOURCE_APPROVALS_KEY: approvals})
    assert prepared.reused and prepared.studio_source_sha256_by_file == approved
    member = Path(members[-1]["path"])
    content = member.read_bytes()
    member.write_bytes(content[:-1] + bytes([content[-1] ^ 1]))
    with pytest.raises(ValueError, match="differs from its Studio approval"):
        read_project_bids_raw(app, source, settings=settings)
    with pytest.raises(ValueError, match="differs from its Studio approval"):
        prepare_bids_recording(source, project_root=tmp_path, settings=BP)


@pytest.mark.parametrize("reviewed", [False, True])
def test_content_approval_uses_existing_cold_and_warm_bids_hash_passes(tmp_path, monkeypatch, reviewed):
    from collections import Counter
    import hashlib
    from Main_App.io.bids_loader import read_project_bids_raw
    from Main_App.io.recording_sources import recording_content_identity, source_hashes_by_file
    from Main_App.projects import studio_recording_identity

    source, _ = _write_bvcdf(tmp_path)
    members = recording_content_identity(source)
    expected = source_hashes_by_file(members)
    cohort = {"raw_folder": str(tmp_path), "versions": ["1"], "visits": {"visit": {
        "raw_file": source.name, "decision": "matched", "protocol_version_id": "1",
        "source_sha256_by_file": expected,
    }}}
    manifest = {"tools": {"studio_cohort": cohort}} if reviewed else {}
    app = SimpleNamespace(currentProject=SimpleNamespace(project_root=tmp_path, manifest=manifest))
    settings = {**BP, "project_root": str(tmp_path)}
    counted = Counter()
    original_hash = hashlib.file_digest

    def count(stream, *args, **kwargs):
        if getattr(stream, "name", None) in expected:
            counted[stream.name] += 1
        return original_hash(stream, *args, **kwargs)

    def unexpected_read(_):
        pytest.fail("Active project admission reread the manifest.")

    monkeypatch.setattr(hashlib, "file_digest", count)
    monkeypatch.setattr(studio_recording_identity, "read_project_studio_source_approvals", unexpected_read)
    for reused, passes in ((False, 2), (True, 1)):
        counted.clear()
        with read_project_bids_raw(app, source, settings=settings) as raw:
            assert raw._fpvs_bids_import["reused"] is reused
            assert getattr(raw, "_studio_source_sha256_by_file", None) == (expected if reviewed else None)
        assert counted == {path: passes for path in expected}


def test_bdf_import_is_byte_exact_and_restores_annotations(tmp_path):
    values = [0, -1, 8388607, -8388608] + [7] * 246
    status = [0, 123, 123, 0] + [0] * 246
    source = write_bdf(tmp_path / "native.bdf", record_onsets=("0",),
                       annotations=((b"+0.1\x15" b"0.02\x14note\x14\x00",),),
                       signal_values={"Fz": [values], "Status": [status]})
    prepared = prepare_bids_recording(source, project_root=tmp_path)
    assert prepared.header_path.read_bytes() == source.read_bytes()
    assert prepared.conversion_seconds > 0
    assert prepared.identity_seconds > 0
    with mne.io.read_raw_bdf(source, preload=False, verbose=False) as old, read_bids_recording(prepared) as new:
        np.testing.assert_array_equal(old.get_data(), new.get_data())
        np.testing.assert_array_equal(old.annotations.onset, new.annotations.onset)
        np.testing.assert_array_equal(old.annotations.duration, new.annotations.duration)
        assert list(old.annotations.description) == list(new.annotations.description)
        assert old.annotations.orig_time == new.annotations.orig_time
        assert old.info["subject_info"] == new.info["subject_info"]
        assert not new.preload
    reused = prepare_bids_recording(source, project_root=tmp_path)
    assert reused.reused and reused.conversion_seconds == 0
    assert reused.header_path == prepared.header_path


@pytest.mark.parametrize("mode", ["lazy", "ram", "memmap"])
def test_retention_off_uses_temporary_import_and_preserves_existing_cache(tmp_path, monkeypatch, mode):
    from Main_App.io import memmap_paths
    from Main_App.io.load_utils import load_eeg_file, open_preflight_eeg_file

    source, _ = _write_bvcdf(tmp_path)
    settings = {**BP, "project_root": str(tmp_path), "electrode_montage": "standard_1020"}
    persistent = prepare_bids_recording(source, project_root=tmp_path, settings={**settings, "stim_channel": "Status"})
    with read_bids_recording(persistent) as expected:
        expected_samples = expected.get_data()
    persistent_root = persistent.manifest_path.parent.parent
    existing = {path: path.read_bytes() for path in persistent_root.rglob("*") if path.is_file()}
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(memmap_paths, "process_memmap_directory", lambda: scratch)
    app = SimpleNamespace(log=lambda _message: None)
    disabled = {**settings, "enable_bids_import_cache": False}

    def verify_samples(raw):
        import_info = raw._fpvs_bids_import
        assert import_info["temporary"] is True and import_info["reused"] is False
        assert import_info["import_key"] == persistent.import_key
        path = Path(import_info["path"])
        assert path.is_relative_to(scratch)
        np.testing.assert_array_equal(raw.get_data(), expected_samples)
        return path

    if mode == "lazy":
        with pytest.raises(InterruptedError, match="review cancelled"):
            with open_preflight_eeg_file(app, str(source), acquisition_settings=disabled) as raw:
                assert verify_samples(raw).is_file()
                raise InterruptedError("review cancelled")
    else:
        preload = scratch / "preloaded.dat"
        raw = load_eeg_file(
            app, str(source), acquisition_settings=disabled,
            preload_path=preload if mode == "memmap" else None, preload_in_memory=mode == "ram",
        )
        try:
            assert not verify_samples(raw).exists()
            assert isinstance(raw._data, np.memmap) == (mode == "memmap")
        finally:
            close_brain_products_raw(raw)
            preload.unlink(missing_ok=True)

    assert list(scratch.iterdir()) == []
    assert {path: path.read_bytes() for path in persistent_root.rglob("*") if path.is_file()} == existing
    assert prepare_bids_recording(
        source, project_root=tmp_path, settings={**settings, "stim_channel": "Status"},
    ).manifest_path == persistent.manifest_path


@pytest.mark.parametrize("writer", [_write_bvcdf, _write_bvrf])
def test_brain_products_import_preserves_samples_and_all_marker_types(tmp_path, writer):
    source, _ = writer(tmp_path)
    prepared = prepare_bids_recording(source, project_root=tmp_path, settings=BP)
    with read_brain_products_raw(source) as old, read_bids_recording(prepared) as new:
        np.testing.assert_array_equal(old.get_data(), new.get_data())
        np.testing.assert_array_equal(old.annotations.onset, new.annotations.onset)
        assert list(old.annotations.description) == list(new.annotations.description)
        assert new.ch_names == old.ch_names
        assert not new.preload
        assert new._fpvs_brain_products_events.tolist() == [[0, 0, 1], [5, 0, 2]]
    if source.suffix == ".bvrh":
        assert prepared.representation == "bvrf_fif64_derivative"
        assert prepared.header_path.suffix == ".fif"
        assert (prepared.dataset_root / "dataset_description.json").is_file()


def test_bvrf_double_nonlinear_calibration_stays_bitwise_exact(tmp_path):
    source, _ = _write_bvrf(tmp_path, dtype="Double")
    header = json.loads(source.read_text())
    header["EEGModality"]["Channels"][0]["Coefficients"] = {"Num": [0.123456789, 2.234567891], "Denom": [1, 0.12345]}
    source.write_text(json.dumps(header))
    np.linspace(-0.123456789123, 12.345678912345, 20, dtype="<f8").tofile(source.with_suffix(".bvrd"))
    prepared = prepare_bids_recording(source, project_root=tmp_path, settings=BP)
    with read_brain_products_raw(source) as old, read_bids_recording(prepared) as new:
        np.testing.assert_array_equal(old.get_data(), new.get_data())


@pytest.mark.parametrize("field", ["DataFile", "MarkerFile"])
def test_import_requires_companions_in_the_selected_recording_folder(tmp_path, field):
    recording = tmp_path / "recording"
    recording.mkdir()
    source, _ = _write_bvcdf(recording)
    name = {"DataFile": "signal.eeg", "MarkerFile": "events.vmrk"}[field]
    # An operator moving just one component makes this recording incomplete.
    (recording / name).rename(tmp_path / name)
    text = source.read_text(encoding="utf-8").replace(f"{field}={name}", f"{field}=../{name}")
    source.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="inside the recording folder"):
        prepare_bids_recording(source, project_root=tmp_path, settings=BP)
    assert not list((tmp_path / ".fpvs_cache" / "bids-import").glob("*/import.json"))


def test_nested_brainvision_companions_round_trip(tmp_path):
    source, expected = _write_bvcdf(tmp_path)
    for folder in ("markers", "samples"):
        (tmp_path / folder).mkdir()
    marker = (tmp_path / "events.vmrk").rename(tmp_path / "markers" / "events.vmrk")
    (tmp_path / "signal.eeg").rename(tmp_path / "samples" / "signal.eeg")
    source.write_text(source.read_text(encoding="utf-8").replace("=signal.eeg", r"=samples\signal.eeg")
                      .replace("=events.vmrk", "=markers/events.vmrk"), encoding="utf-8")
    marker.write_text(marker.read_text().replace("=signal.eeg", "=../samples/signal.eeg"))
    prepared = prepare_bids_recording(source, project_root=tmp_path, settings=BP)
    assert prepare_bids_recording(source, project_root=tmp_path, settings=BP).reused
    with read_bids_recording(prepared) as raw:
        np.testing.assert_allclose(raw.get_data()[:2], expected, rtol=1e-14, atol=0)


def test_linked_brainvision_companion_directory_stays_within_recording_root(tmp_path):
    import sys

    recording = tmp_path / "recording"
    recording.mkdir()
    source, _ = _write_bvcdf(recording)
    moved = tmp_path / "moved"
    moved.mkdir()
    (recording / "signal.eeg").rename(moved / "signal.eeg")
    link = recording / "samples"
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(moved), str(link))
    else:
        link.symlink_to(moved, target_is_directory=True)
    source.write_text(source.read_text(encoding="utf-8").replace("=signal.eeg", "=samples/signal.eeg"), encoding="utf-8")
    with pytest.raises(ValueError, match="inside the recording folder"):
        prepare_bids_recording(source, project_root=tmp_path, settings=BP)


@pytest.mark.parametrize("writer,removed", [
    (_write_bvcdf, ".eeg"), (_write_bvrf, ".fif"), (_write_bvrf, ".bvrd"),
    (None, ".bdf"), (None, "_events.tsv"),
])
def test_cache_rebuilds_when_receipt_omits_required_recording_component(tmp_path, writer, removed):
    source = writer(tmp_path)[0] if writer else write_bdf(tmp_path / "native.bdf", record_onsets=("0",))
    settings = BP if writer else {}
    first = prepare_bids_recording(source, project_root=tmp_path, settings=settings)
    assert prepare_bids_recording(source, project_root=tmp_path, settings=settings).reused
    receipt = json.loads(first.manifest_path.read_bytes())
    receipt["outputs"] = [row for row in receipt["outputs"] if not row["path"].endswith(removed)]
    first.manifest_path.write_text(json.dumps(receipt))
    repaired = prepare_bids_recording(source, project_root=tmp_path, settings=settings)
    assert not repaired.reused and repaired.manifest_path != first.manifest_path
    assert prepare_bids_recording(source, project_root=tmp_path, settings=settings).reused


@pytest.mark.parametrize("defect", ["empty", "duplicate", "subject", "representation", "extension", "unlisted", "recording"])
def test_cache_rebuilds_with_inconsistent_publication_descriptor(tmp_path, defect):
    source = write_bdf(tmp_path / "native.bdf", record_onsets=("0",))
    first = prepare_bids_recording(source, project_root=tmp_path)
    receipt = json.loads(first.manifest_path.read_bytes())
    if defect == "empty":
        receipt["outputs"].clear()
    elif defect == "duplicate":
        receipt["outputs"][0] = receipt["outputs"][1]
    elif defect == "unlisted":
        (first.dataset_root / "unlisted.tsv").write_text("unused")
    elif defect == "recording":
        receipt["recording"] = list(receipt["recording"])
    else:
        receipt[defect] = "unknown"
    first.manifest_path.write_text(json.dumps(receipt))
    assert not prepare_bids_recording(source, project_root=tmp_path).reused


def test_bvrf_fiducials_and_native_metadata_survive_fif_precision_roundtrip(tmp_path):
    source, _ = _write_bvrf(tmp_path)
    _with_captrak_header(source)
    prepared = prepare_bids_recording(source, project_root=tmp_path, settings=BP)
    with read_brain_products_raw(source) as old, read_bids_recording(prepared) as new:
        for before, after in zip(old.info["dig"], new.info["dig"], strict=True):
            np.testing.assert_array_equal(before["r"], after["r"])
        assert old._fpvs_brain_products_header == new._fpvs_brain_products_header
        assert old._fpvs_brain_products_marker_rows == new._fpvs_brain_products_marker_rows


@pytest.mark.parametrize("writer", [_write_bvcdf, _write_bvrf])
def test_brain_products_preload_mapping_is_owned_and_releasable(tmp_path, writer):
    source, _ = writer(tmp_path)
    prepared = prepare_bids_recording(source, project_root=tmp_path, settings=BP)
    mmap = tmp_path / "samples.dat"
    raw = read_bids_recording(prepared, preload=str(mmap))
    try:
        assert isinstance(raw._data, np.memmap)
        assert raw.ch_names[-1] == "Status"
    finally:
        close_brain_products_raw(raw)
    mmap.unlink()


def test_companion_or_cached_payload_changes_cannot_reuse_old_import(tmp_path):
    source, _ = _write_bvcdf(tmp_path)
    first = prepare_bids_recording(source, project_root=tmp_path, settings=BP)
    first.header_path.with_suffix(".eeg").write_bytes(bytes(40))
    repaired = prepare_bids_recording(source, project_root=tmp_path, settings=BP)
    assert not repaired.reused
    assert repaired.header_path != first.header_path
    (tmp_path / "signal.eeg").write_bytes(bytes(40))
    changed = prepare_bids_recording(source, project_root=tmp_path, settings=BP)
    assert changed.source_identity != repaired.source_identity
    assert changed.header_path != repaired.header_path


def test_mne_bids_reader_upgrade_invalidates_import_cache(tmp_path, monkeypatch):
    import mne_bids

    source = write_bdf(tmp_path / "native.bdf", variant="BDF", record_onsets=("0",))
    first = prepare_bids_recording(source, project_root=tmp_path)
    monkeypatch.setattr(mne_bids, "__version__", "future-reader-version")
    upgraded = prepare_bids_recording(source, project_root=tmp_path)
    assert not upgraded.reused
    assert upgraded.header_path != first.header_path
    assert upgraded.source_identity == first.source_identity


def test_concurrent_imports_publish_complete_independent_datasets(tmp_path):
    source = write_bdf(tmp_path / "native.bdf", variant="BDF", record_onsets=("0",))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: prepare_bids_recording(source, project_root=tmp_path), range(2)))
    for prepared in results:
        assert prepared.header_path.read_bytes() == source.read_bytes()
        with read_bids_recording(prepared, extra_params={"include": ["Fz"]}) as raw:
            assert raw.ch_names == ["Fz"]


@pytest.mark.parametrize("failed_attempts", [1, 5])
def test_import_publication_recovers_from_brief_permission_locks(tmp_path, monkeypatch, failed_attempts):
    from Main_App.io import atomic_write as publication

    source = write_bdf(tmp_path / "native.bdf", variant="BDF", record_onsets=("0",))
    before = source.read_bytes()
    original_rename = publication.os.rename
    attempts = []
    delays = []

    def temporarily_denied(staging, target):
        attempts.append((staging, target))
        assert staging.parent == target.parent == tmp_path / ".fpvs_cache" / "bids-import"
        manifest = json.loads((staging / "import.json").read_text())
        assert manifest["outputs"]
        assert not target.exists()
        if len(attempts) <= failed_attempts:
            raise PermissionError("brief publication lock")
        original_rename(staging, target)

    monkeypatch.setattr(publication.os, "rename", temporarily_denied)
    monkeypatch.setattr(publication.time, "sleep", delays.append)
    prepared = prepare_bids_recording(source, project_root=tmp_path)
    assert len(attempts) == failed_attempts + 1
    assert len(set(attempts)) == 1
    assert delays == [0.01, 0.02, 0.05, 0.1, 0.1][:failed_attempts]
    assert source.read_bytes() == prepared.header_path.read_bytes() == before
    reused = prepare_bids_recording(source, project_root=tmp_path)
    assert reused.reused and reused.header_path == prepared.header_path
    assert not list(prepared.manifest_path.parent.parent.glob(".import-*"))


@pytest.mark.parametrize("failure", [PermissionError("persistent lock"), OSError("publication failed")])
def test_import_publication_failure_is_bounded_and_cleans_only_own_staging(tmp_path, monkeypatch, failure):
    from Main_App.io import atomic_write as publication

    source = write_bdf(tmp_path / "native.bdf", variant="BDF", record_onsets=("0",))
    before = source.read_bytes()
    cache = tmp_path / ".fpvs_cache" / "bids-import"
    preserved = cache / "independent-publication" / "payload"
    preserved.parent.mkdir(parents=True)
    preserved.write_bytes(b"another reader owns this")
    attempts = []
    delays = []

    def denied(staging, target):
        attempts.append((staging, target))
        assert (staging / "import.json").is_file()
        assert not target.exists()
        raise failure

    monkeypatch.setattr(publication.os, "rename", denied)
    monkeypatch.setattr(publication.time, "sleep", delays.append)
    with pytest.raises(type(failure)) as error:
        prepare_bids_recording(source, project_root=tmp_path)
    assert error.value is failure
    permission_failure = isinstance(failure, PermissionError)
    assert len(attempts) == (6 if permission_failure else 1)
    assert delays == ([0.01, 0.02, 0.05, 0.1, 0.1] if permission_failure else [])
    assert source.read_bytes() == before
    assert preserved.read_bytes() == b"another reader owns this"
    assert set(cache.iterdir()) == {preserved.parent}


def test_external_cache_link_is_rejected(tmp_path):
    source = write_bdf(tmp_path / "native.bdf", variant="BDF", record_onsets=("0",))
    project = tmp_path / "project"
    project.mkdir()
    try:
        (project / ".fpvs_cache").symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        pytest.skip("Host does not allow directory symlinks")
    with pytest.raises(ValueError, match="active project"):
        prepare_bids_recording(source, project_root=project)


@pytest.mark.skipif(os.name != "nt", reason="Windows extended-length path spelling")
def test_extended_windows_path_prefix_does_not_reject_contained_cache(tmp_path, monkeypatch):
    from Main_App.io.bids_import import _contained

    root = tmp_path.resolve()
    target = root / ".fpvs_cache" / "bids-import"
    extended = Path("\\\\?\\" + str(target))
    original = type(target).resolve
    monkeypatch.setattr(type(target), "resolve", lambda self, *args, **kwargs: extended if self == target else original(self, *args, **kwargs))
    assert _contained(target, root) == extended


def test_subset_preload_retains_new_disk_mapping(tmp_path):
    source = write_bdf(tmp_path / "native.bdf", variant="BDF", record_onsets=("0",), eeg_names=("Fz", "Cz"))
    prepared = prepare_bids_recording(source, project_root=tmp_path)
    mmap = tmp_path / "samples.dat"
    raw = read_bids_recording(prepared, preload=str(mmap), extra_params={"include": ["Cz", "Status"]})
    try:
        assert raw.ch_names == ["Cz", "Status"]
        assert isinstance(raw._data, np.memmap)
        assert raw._data._mmap is not None
        assert raw._data.shape == (2, 250)
    finally:
        close_brain_products_raw(raw)
    mmap.unlink()
    with pytest.raises(FileExistsError):
        read_bids_recording(prepared, preload=str(source))
