from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import warnings

import numpy as np
import pytest

from Main_App.io.eeg_geometry import BIOSEMI64_CHANNELS, biosemi64_geometry_identity
from Main_App.processing import kurtosis_qc as qc_module
from Main_App.processing.analysis_spans import (
    ANALYSIS_SPAN_COORDINATE_VERSION,
    ANALYSIS_SPAN_PLAN_VERSION,
    TARGET_SPAN_ROUNDING_VERSION,
)
from Main_App.processing.kurtosis_qc import (
    CHANNEL_DECISION_CORROBORATED_AUTO,
    CHANNEL_DECISION_EXPERIMENTAL_AUTO,
    CHANNEL_DECISION_DIRECT,
    CHANNEL_DECISION_EVALUATION_UNAVAILABLE,
    CHANNEL_DECISION_REVIEW_REQUIRED,
    CHANNEL_DECISION_USER_APPROVED,
    CHANNEL_DECISION_USER_REJECTED,
    CHANNEL_VALIDITY_NONFINITE_INPUT,
    CHANNEL_VALIDITY_REFERENCE_UNAVAILABLE,
    CHANNEL_VALIDITY_UNDEFINED_STATISTIC,
    CORROBORATOR_AUTHORITY_ELIGIBLE,
    CORROBORATOR_AUTHORITY_REVIEW_ONLY,
    CORROBORATOR_SCOPE_RECORDING_UNION,
    CURRENT_KURTOSIS_CORROBORATOR_REGISTRY,
    ELIGIBLE_KURTOSIS_CORROBORATORS,
    EVIDENCE_STATUS_PARTIAL,
    EVIDENCE_STATUS_UNAVAILABLE,
    EVIDENCE_STATUS_VALID,
    KURTOSIS_CORROBORATOR_REGISTRY_VERSION,
    KURTOSIS_DECISION_APPROVE,
    KURTOSIS_DECISION_REJECT,
    KURTOSIS_QC_METHOD_VERSION,
    KURTOSIS_REVIEW_DECISION_SCHEMA_VERSION,
    KURTOSIS_REVIEWER_IDENTITY_STATUS_NOT_COLLECTED,
    KURTOSIS_REVIEWER_STATE_EXPLICIT_GUI,
    KURTOSIS_REVIEWER_STATE_EXPERIMENTAL_AUTO,
    KURTOSIS_REVIEWER_STATE_EXPERIMENTAL_AUTO_ALL,
    KurtosisCorroboratorFinding,
    KurtosisCorroboratorMethod,
    KurtosisCorroboratorRegistry,
    KurtosisQCError,
    build_kurtosis_decision_plan,
    build_kurtosis_review_decision,
    evaluate_kurtosis_qc,
    legacy_kurtosis_audit_payload,
    normalize_kurtosis_review_decisions_by_recording,
    qualifies_for_experimental_kurtosis_auto,
    qualifies_for_experimental_kurtosis_auto_all,
    make_kurtosis_auto_all_decision_receipt,
    validate_kurtosis_review_decision_payload,
)


def _fingerprint(value: object) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()


def test_channel_validation_uses_the_explicit_calibrated_profile(monkeypatch):
    profile = replace(
        qc_module._SPATIAL_PROFILE,
        channels=("SensorB", "SensorA"),
        channel_set=frozenset({"SensorA", "SensorB"}),
    )
    monkeypatch.setattr(qc_module, "_SPATIAL_PROFILE", profile)
    assert qc_module._canonical_channels(
        ("SensorA", "SensorB"), field_name="channels",
    ) == ("SensorB", "SensorA")
    with pytest.raises(KurtosisQCError, match="outside the calibrated spatial profile"):
        qc_module._canonical_channels(("Fp1",), field_name="channels")


def test_matching_labels_do_not_qualify_a_different_geometry_schema():
    geometry = biosemi64_geometry_identity()
    geometry.update(geometry_version="recorded_eeg_geometry_v1", montage_id="recorded")
    with pytest.raises(KurtosisQCError, match="missing or stale"):
        qc_module._validated_geometry_identity(
            geometry, evaluated_channels=tuple(BIOSEMI64_CHANNELS),
        )


def _realized_plan(n_samples: int, *, occurrence_count: int = 2) -> dict[str, object]:
    boundaries = np.linspace(0, n_samples, occurrence_count + 1, dtype=int)
    spans: list[dict[str, object]] = []
    for index in range(occurrence_count):
        start = int(boundaries[index])
        stop = int(boundaries[index + 1])
        span: dict[str, object] = {
            "condition_label": f"Condition {index + 1}",
            "condition_code": index + 1,
            "repetition_index": 0,
            "occurrence_key": f"{index + 1}:0",
            "marker_plan_fingerprint": "1" * 64,
            "approved_span_fingerprint": "2" * 64,
            "marker_disposition": "automatic_clean",
            "source_span_fingerprint": f"{index + 3:x}" * 64,
            "source_coordinates": {
                "first_samp": 100,
                "start_sample": 100 + start,
                "stop_sample": 100 + stop,
                "start_relative_sample": start,
                "stop_relative_sample": stop,
            },
            "target_coordinates": {
                "first_samp": 20,
                "start_sample": 20 + start,
                "stop_sample": 20 + stop,
                "start_relative_sample": start,
                "stop_relative_sample": stop,
            },
        }
        span["fingerprint"] = _fingerprint(span)
        spans.append(span)
    plan: dict[str, object] = {
        "version": ANALYSIS_SPAN_PLAN_VERSION,
        "coordinate_version": ANALYSIS_SPAN_COORDINATE_VERSION,
        "rounding_version": TARGET_SPAN_ROUNDING_VERSION,
        "source_plan_fingerprint": "a" * 64,
        "event_plan_fingerprint": "b" * 64,
        "protocol_fingerprint": "c" * 64,
        "target_grid": {
            "sfreq_hz": 256.0,
            "n_times": n_samples,
            "first_samp": 20,
            "sample_origin": "raw.first_samp",
        },
        "spans": spans,
        "unique_relative_spans": [[0, n_samples]],
        "unique_sample_count": n_samples,
    }
    plan["fingerprint"] = _fingerprint(plan)
    return plan


def _data(
    channel_count: int = 20,
    sample_count: int = 2_000,
    *,
    outlier: bool = True,
) -> np.ndarray:
    rng = np.random.default_rng(908)
    data = rng.normal(size=(channel_count, sample_count))
    if outlier:
        data[0] = rng.normal(scale=0.05, size=sample_count)
        data[0, ::200] = 30.0
    return data


@pytest.mark.parametrize("sample_count", [5, 4097])
@pytest.mark.parametrize("kind", ["finite", "recording_nan", "infinite", "flat", "overflow"])
def test_bounded_native_batches_preserve_statistic_bits_and_full_evidence(monkeypatch, sample_count, kind):
    monkeypatch.setattr(qc_module, "KURTOSIS_BATCH_MIN_BYTES", 0)
    if qc_module.kurtosis_batch_rows(20, sample_count) == 20:
        pytest.skip("The pinned NumPy/SciPy Kurtosis batch route is unavailable")
    data = _data(20, sample_count)
    if kind == "recording_nan":
        data[-1, 2] = np.nan
    elif kind == "infinite":
        data[-1, 2] = -np.inf
    elif kind == "flat":
        data[-1] = -0.0
        data[-2] = 1e6 + np.finfo(np.float64).eps * 1e6 * data[-2]
    elif kind == "overflow":
        data[-1] *= 1e150

    native = qc_module.kurtosis
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        expected = native(data, axis=1, fisher=True, bias=False, nan_policy="propagate")

    observed = []

    def track(array, **kwargs):
        observed.append(array.shape)
        return native(array, **kwargs)

    values, finite = qc_module._kurtosis_channel_measurements(data)
    np.testing.assert_array_equal(values.view(np.uint64), expected.view(np.uint64))
    np.testing.assert_array_equal(finite, np.all(np.isfinite(data), axis=1))
    with monkeypatch.context() as diagnostic:
        diagnostic.setattr(qc_module, "kurtosis", track)
        fallback_values, _ = qc_module._kurtosis_channel_measurements(data)
    np.testing.assert_array_equal(fallback_values.view(np.uint64), expected.view(np.uint64))
    if kind == "recording_nan":
        assert observed == [(sample_count,)] * 19
    else:
        assert observed == [(8, sample_count), (8, sample_count), (4, sample_count)]

    actual_evidence = _evidence(data=data)
    with monkeypatch.context() as reference:
        reference.setattr(qc_module, "kurtosis_batch_rows", lambda count, _samples: count)
        expected_evidence = _evidence(data=data)
    assert actual_evidence.to_payload() == expected_evidence.to_payload()
    assert actual_evidence.fingerprint == expected_evidence.fingerprint
    assert build_kurtosis_decision_plan(actual_evidence).to_payload() == build_kurtosis_decision_plan(expected_evidence).to_payload()


@pytest.mark.skipif(
    np.__version__ != "2.3.1" or qc_module.scipy.__version__ != "1.16.0",
    reason="Shared-square scoring requires the pinned NumPy and SciPy versions",
)
def test_finite_kurtosis_uses_shared_squares_at_batch_cutoff(monkeypatch):
    data = _data(64, 32_768)  # 16 MiB of finite float64 samples
    score_batch = qc_module._finite_kurtosis_from_shared_squares
    batches = []

    def track_batch(array):
        batches.append(array.shape)
        return score_batch(array)

    monkeypatch.setattr(qc_module, "_finite_kurtosis_from_shared_squares", track_batch)
    with np.errstate(all="warn"):
        _evidence(data=data)

    assert batches == [(8, data.shape[1])] * 8


def test_finite_kurtosis_preserves_nondefault_numpy_error_policy(monkeypatch):
    monkeypatch.setattr(qc_module, "KURTOSIS_BATCH_MIN_BYTES", 0)
    data = _data(20, 97)
    def unexpected_fastpath(_array):
        pytest.fail("Non-default NumPy error handling must use SciPy")
    monkeypatch.setattr(qc_module, "_finite_kurtosis_from_shared_squares", unexpected_fastpath)
    with np.errstate(over="raise"):
        values, finite = qc_module._kurtosis_channel_measurements(data)
        expected = qc_module.kurtosis(data, axis=1, fisher=True, bias=False, nan_policy="propagate")
    np.testing.assert_array_equal(values.view(np.uint64), expected.view(np.uint64))
    assert finite.all()


@pytest.mark.parametrize("dependency", ["np", "scipy"])
def test_bound_uses_whole_matrix_below_cutoff_and_on_unknown_runtime(monkeypatch, dependency):
    channels = 64
    boundary = qc_module.KURTOSIS_BATCH_MIN_BYTES // (8 * channels)
    assert qc_module.kurtosis_batch_rows(channels, boundary - 1) == channels
    if qc_module.np.__version__ == "2.3.1" and qc_module.scipy.__version__ == "1.16.0":
        assert qc_module.kurtosis_batch_rows(channels, boundary) == 8
    monkeypatch.setattr(getattr(qc_module, dependency), "__version__", "99.0.0")
    assert qc_module.kurtosis_batch_rows(channels, boundary) == channels
    monkeypatch.setattr(qc_module, "KURTOSIS_BATCH_MIN_BYTES", 0)
    data = _data(20, 97)

    def unexpected_fastpath(_array):
        pytest.fail("Uncharacterized versions must use SciPy")

    monkeypatch.setattr(qc_module, "_finite_kurtosis_from_shared_squares", unexpected_fastpath)
    values, finite = qc_module._kurtosis_channel_measurements(data)
    expected = qc_module.kurtosis(data, axis=1, fisher=True, bias=False, nan_policy="propagate")
    np.testing.assert_array_equal(values.view(np.uint64), expected.view(np.uint64))
    assert finite.all()


def _evidence(
    *,
    data: np.ndarray | None = None,
    channel_names: tuple[str, ...] | None = None,
    geometry_channels: tuple[str, ...] | None = None,
    registry: KurtosisCorroboratorRegistry = CURRENT_KURTOSIS_CORROBORATOR_REGISTRY,
):
    array = _data() if data is None else data
    names = (
        tuple(BIOSEMI64_CHANNELS[: array.shape[0]])
        if channel_names is None
        else channel_names
    )
    retained = names if geometry_channels is None else geometry_channels
    return evaluate_kurtosis_qc(
        array,
        names,
        threshold=5.0,
        realized_analysis_span_plan=_realized_plan(array.shape[1]),
        filter_identity={
            "method_version": "mne_fir_zero_double_hamming_firwin_v1",
            "high_pass_hz": 0.1,
            "low_pass_hz": 50.0,
        },
        downsample_identity={
            "method_version": "mne_resample_hann_v1",
            "target_hz": 256.0,
            "realized_hz": 256.0,
        },
        geometry_identity=biosemi64_geometry_identity(retained_channels=retained),
        registry=registry,
    )


def _receipt(evidence, channel: str, path, *, decision=KURTOSIS_DECISION_APPROVE):
    channel_evidence = evidence.channel(channel)
    assert channel_evidence is not None
    return {
        "schema_version": KURTOSIS_REVIEW_DECISION_SCHEMA_VERSION,
        "decision": decision,
        "reason": "Reviewed the analyzed signal and channel evidence.",
        "reviewed_at_utc": "2026-09-04T18:22:00Z",
        "reviewer_state": KURTOSIS_REVIEWER_STATE_EXPLICIT_GUI,
        "reviewer_identity": None,
        "reviewer_identity_status": KURTOSIS_REVIEWER_IDENTITY_STATUS_NOT_COLLECTED,
        "source_file_path": str(path),
        "participant_id": "P001",
        "recording_id": "P001_session-1",
        "session_id": "session-1",
        "session_label": "Visit 1",
        "channel": channel,
        "reviewed_method_version": evidence.method_version,
        "reviewed_registry_version": evidence.corroborator_registry_version,
        "reviewed_evidence_fingerprint": evidence.fingerprint,
        "reviewed_channel_evidence_fingerprint": channel_evidence.fingerprint,
        "reviewed_analysis_span_fingerprint": (
            evidence.scoring_scope.analysis_span_fingerprint
        ),
        "reviewed_occurrence_keys": list(evidence.scoring_scope.occurrence_keys),
    }


def _scope(path) -> dict[str, object]:
    return {
        "source_file_path": str(path),
        "participant_id": "P001",
        "recording_id": "P001_session-1",
        "session_id": "session-1",
        "session_label": "Visit 1",
    }


def _future_registry() -> KurtosisCorroboratorRegistry:
    return KurtosisCorroboratorRegistry(
        version="test_future_registry_v2",
        methods=(
            KurtosisCorroboratorMethod(
                method_id="independent_channel_health",
                method_version="jointly_calibrated_v1",
                approval_reference="test-only future approval",
            ),
        ),
    )


def _finding(evidence, channel: str, **overrides) -> KurtosisCorroboratorFinding:
    values = {
        "method_id": "independent_channel_health",
        "method_version": "jointly_calibrated_v1",
        "channel": channel,
        "scope": CORROBORATOR_SCOPE_RECORDING_UNION,
        "analysis_span_fingerprint": evidence.scoring_scope.analysis_span_fingerprint,
        "occurrence_keys": evidence.scoring_scope.occurrence_keys,
        "authority": CORROBORATOR_AUTHORITY_ELIGIBLE,
        "evidence_fingerprint": "d" * 64,
        "valid": True,
    }
    values.update(overrides)
    return KurtosisCorroboratorFinding(**values)


def test_current_registry_is_versioned_and_empty() -> None:
    assert KURTOSIS_QC_METHOD_VERSION == "eeglab_inspired_trimmed_kurtosis_v1"
    assert KURTOSIS_CORROBORATOR_REGISTRY_VERSION.endswith("_empty")
    assert CURRENT_KURTOSIS_CORROBORATOR_REGISTRY.methods == ()
    assert ELIGIBLE_KURTOSIS_CORROBORATORS == ()


def test_evidence_preserves_signed_statistics_reference_and_scope() -> None:
    evidence = _evidence()

    assert evidence.status == EVIDENCE_STATUS_VALID
    assert evidence.candidate_channels == (BIOSEMI64_CHANNELS[0],)
    candidate = evidence.channel(BIOSEMI64_CHANNELS[0])
    assert candidate is not None
    assert candidate.raw_kurtosis is not None
    assert candidate.signed_z is not None and candidate.signed_z > 5.0
    assert candidate.threshold == 5.0
    assert evidence.reference_distribution.finite_channel_count == 20
    assert evidence.reference_distribution.trim_count_per_tail == 2
    assert len(evidence.reference_distribution.included_raw_kurtosis) == 16
    assert evidence.scoring_scope.unique_sample_count == 2_000
    assert evidence.scoring_scope.occurrence_keys == ("1:0", "2:0")
    assert len(evidence.fingerprint) == 64
    assert evidence.to_payload()["fingerprint"] == evidence.fingerprint


@pytest.mark.parametrize("nonfinite", [False, True])
def test_canonical_buffer_matches_reordered_and_strided_inputs(nonfinite: bool) -> None:
    data = _data(channel_count=64, sample_count=4_101)
    channels = tuple(BIOSEMI64_CHANNELS)
    data[1, 100] = -0.0
    if nonfinite:
        data[2, 17] = np.nan
        data[3, 19] = np.inf
    original = data.tobytes()
    expected = _evidence(data=data).to_payload()

    reversed_rows = _evidence(
        data=data[::-1].copy(), channel_names=channels[::-1], geometry_channels=channels,
    )
    strided = np.empty((data.shape[0], 2 * data.shape[1]))[:, ::2]
    strided[:] = data
    unaligned = np.ndarray(data.shape, dtype=data.dtype, buffer=bytearray(data.nbytes + 1), offset=1)
    unaligned[:] = data
    assert reversed_rows.to_payload() == expected
    assert _evidence(data=np.asfortranarray(data)).to_payload() == expected
    assert _evidence(data=strided).to_payload() == expected
    assert _evidence(data=unaligned).to_payload() == expected
    assert data.tobytes() == original


@pytest.mark.parametrize("threshold", [0, -1, float("nan"), float("inf"), True, "bad"])
def test_threshold_must_be_positive_and_finite(threshold) -> None:
    data = _data()
    channels = BIOSEMI64_CHANNELS[:20]
    with pytest.raises(KurtosisQCError, match="positive finite"):
        evaluate_kurtosis_qc(
            data,
            channels,
            threshold=threshold,
            realized_analysis_span_plan=_realized_plan(data.shape[1]),
            filter_identity={"method_version": "filter_v1"},
            downsample_identity={"method_version": "resample_v1"},
            geometry_identity=biosemi64_geometry_identity(retained_channels=channels),
        )


def test_nonfinite_input_is_not_converted_to_zero_or_candidate() -> None:
    data = _data(outlier=False)
    data[0, 10] = np.nan
    evidence = _evidence(data=data)
    row = evidence.channel(BIOSEMI64_CHANNELS[0])

    assert evidence.status == EVIDENCE_STATUS_PARTIAL
    assert row is not None
    assert row.validity == CHANNEL_VALIDITY_NONFINITE_INPUT
    assert row.raw_kurtosis is None
    assert row.signed_z is None
    assert not row.exceeds_threshold


def test_constant_channel_retains_undefined_state() -> None:
    data = _data(outlier=False)
    data[0] = 0.0
    evidence = _evidence(data=data)
    row = evidence.channel(BIOSEMI64_CHANNELS[0])

    assert evidence.status == EVIDENCE_STATUS_PARTIAL
    assert row is not None
    assert row.validity == CHANNEL_VALIDITY_UNDEFINED_STATISTIC
    assert row.raw_kurtosis is None
    assert row.signed_z is None


def test_small_or_degenerate_reference_is_unavailable() -> None:
    small = _data(channel_count=15, outlier=False)
    insufficient = _evidence(data=small)
    assert insufficient.status == EVIDENCE_STATUS_UNAVAILABLE
    assert not insufficient.candidate_channels
    assert all(
        item.validity == CHANNEL_VALIDITY_REFERENCE_UNAVAILABLE
        for item in insufficient.channels
    )

    repeated = np.tile(_data(channel_count=1, outlier=False), (20, 1))
    degenerate = _evidence(data=repeated)
    assert degenerate.status == EVIDENCE_STATUS_UNAVAILABLE
    assert "degenerate scale" in str(degenerate.unavailable_reason)


def test_empty_registry_keeps_kurtosis_candidate_pending_even_with_other_flag() -> None:
    evidence = _evidence()
    candidate = evidence.candidate_channels[0]
    unapproved = _finding(evidence, candidate)

    plan = build_kurtosis_decision_plan(
        evidence,
        corroborator_findings=(unapproved,),
    )

    row = next(item for item in plan.channel_decisions if item.channel == candidate)
    assert row.state == CHANNEL_DECISION_REVIEW_REQUIRED
    assert not row.interpolation_authorized
    assert row.corroborator_assessments[0].reason == "method_not_registered"
    assert plan.pending_review_channels == (candidate,)
    assert not plan.ready_for_interpolation


@pytest.mark.parametrize(
    ("finding_overrides", "expected_reason"),
    [
        (
            {"occurrence_keys": ("1:0",)},
            "occurrence_scope_does_not_match",
        ),
        (
            {"analysis_span_fingerprint": "e" * 64},
            "analysis_spans_do_not_match",
        ),
        (
            {"authority": CORROBORATOR_AUTHORITY_REVIEW_ONLY},
            "finding_is_review_only",
        ),
    ],
)
def test_future_corroborator_requires_same_full_scope_and_authority(
    finding_overrides,
    expected_reason,
) -> None:
    registry = _future_registry()
    evidence = _evidence(registry=registry)
    candidate = evidence.candidate_channels[0]
    finding = _finding(evidence, candidate, **finding_overrides)

    plan = build_kurtosis_decision_plan(
        evidence,
        corroborator_findings=(finding,),
        registry=registry,
    )

    row = next(item for item in plan.channel_decisions if item.channel == candidate)
    assert row.state == CHANNEL_DECISION_REVIEW_REQUIRED
    assert row.corroborator_assessments[0].reason == expected_reason


def test_future_eligible_same_channel_same_scope_can_authorize_automatic() -> None:
    registry = _future_registry()
    evidence = _evidence(registry=registry)
    candidate = evidence.candidate_channels[0]

    plan = build_kurtosis_decision_plan(
        evidence,
        corroborator_findings=(_finding(evidence, candidate),),
        registry=registry,
    )

    row = next(item for item in plan.channel_decisions if item.channel == candidate)
    assert row.state == CHANNEL_DECISION_CORROBORATED_AUTO
    assert row.interpolation_authorized
    assert plan.corroborated_automatic_channels == (candidate,)
    assert plan.ready_for_interpolation


def test_different_channel_finding_does_not_corroborate_candidate() -> None:
    registry = _future_registry()
    evidence = _evidence(registry=registry)
    candidate = evidence.candidate_channels[0]
    other_channel = BIOSEMI64_CHANNELS[1]

    plan = build_kurtosis_decision_plan(
        evidence,
        corroborator_findings=(_finding(evidence, other_channel),),
        registry=registry,
    )

    candidate_row = next(
        item for item in plan.channel_decisions if item.channel == candidate
    )
    other_row = next(
        item for item in plan.channel_decisions if item.channel == other_channel
    )
    assert candidate_row.state == CHANNEL_DECISION_REVIEW_REQUIRED
    assert other_row.corroborator_assessments[0].eligible
    assert not other_row.interpolation_authorized


@pytest.mark.parametrize(
    ("decision", "expected_state", "authorized"),
    [
        (KURTOSIS_DECISION_APPROVE, CHANNEL_DECISION_USER_APPROVED, True),
        (KURTOSIS_DECISION_REJECT, CHANNEL_DECISION_USER_REJECTED, False),
    ],
)
def test_current_gui_receipt_approves_or_rejects_candidate(
    tmp_path,
    decision,
    expected_state,
    authorized,
) -> None:
    evidence = _evidence()
    candidate = evidence.candidate_channels[0]
    source_path = tmp_path / "recording.bdf"
    source_path.touch()

    plan = build_kurtosis_decision_plan(
        evidence,
        review_decisions={
            candidate: _receipt(evidence, candidate, source_path, decision=decision)
        },
        review_scope=_scope(source_path),
    )

    row = next(item for item in plan.channel_decisions if item.channel == candidate)
    assert row.state == expected_state
    assert row.interpolation_authorized is authorized
    assert plan.ready_for_interpolation


def test_kurtosis_plan_hashes_current_evidence_once_for_multiple_receipts(tmp_path, monkeypatch) -> None:
    data = _data(channel_count=64)
    data[1, :] = data[0, :]
    evidence = _evidence(data=data)
    first, second = BIOSEMI64_CHANNELS[:2]
    assert {first, second} <= set(evidence.candidate_channels)
    path = tmp_path / "recording.bdf"
    receipts = {
        first: _receipt(evidence, first, path),
        second: _receipt(evidence, second, path, decision=KURTOSIS_DECISION_REJECT),
    }
    original_fingerprint = qc_module.KurtosisQCEvidence.fingerprint.fget
    fingerprint_calls = 0

    def count_fingerprint(current):
        nonlocal fingerprint_calls
        fingerprint_calls += 1
        return original_fingerprint(current)

    monkeypatch.setattr(qc_module.KurtosisQCEvidence, "fingerprint", property(count_fingerprint))
    plan = build_kurtosis_decision_plan(evidence, review_decisions=receipts, review_scope=_scope(path))
    assert first in plan.user_approved_channels
    assert second in plan.user_rejected_channels
    assert fingerprint_calls == 1

    changed = replace(evidence, processing_provenance_fingerprint="f" * 64)
    with pytest.raises(KurtosisQCError, match="evidence changed"):
        build_kurtosis_decision_plan(changed, review_decisions=receipts, review_scope=_scope(path))


def test_gui_receipt_builder_binds_cached_evidence_and_scope(tmp_path) -> None:
    evidence = _evidence()
    candidate = evidence.candidate_channels[0]
    source_path = tmp_path / "recording.bdf"
    source_path.touch()

    receipt = build_kurtosis_review_decision(
        evidence.to_payload(),
        channel=candidate,
        decision=KURTOSIS_DECISION_APPROVE,
        reason="Reviewed the filtered analyzed signal.",
        review_scope=_scope(source_path),
        reviewed_at_utc="2026-09-04T18:22:00Z",
    )
    plan = build_kurtosis_decision_plan(
        evidence,
        review_decisions={candidate: receipt},
        review_scope=_scope(source_path),
    )

    assert plan.user_approved_channels == (candidate,)
    assert receipt.reviewed_evidence_fingerprint == evidence.fingerprint
    assert receipt.reviewer_identity_status == (
        KURTOSIS_REVIEWER_IDENTITY_STATUS_NOT_COLLECTED
    )

    validated = validate_kurtosis_review_decision_payload(
        receipt,
        evidence=evidence.to_payload(),
        channel=candidate,
        review_scope=_scope(source_path),
    )
    assert validated == receipt


def test_serialized_receipt_validation_rejects_changed_evidence(tmp_path) -> None:
    evidence = _evidence()
    candidate = evidence.candidate_channels[0]
    source_path = tmp_path / "recording.bdf"
    source_path.touch()
    receipt = _receipt(evidence, candidate, source_path)
    changed = evidence.to_payload()
    changed["threshold"] = float(changed["threshold"]) + 1.0

    with pytest.raises(KurtosisQCError, match="fingerprint"):
        validate_kurtosis_review_decision_payload(
            receipt,
            evidence=changed,
            channel=candidate,
            review_scope=_scope(source_path),
        )


def test_gui_receipt_builder_rejects_tampered_or_clear_evidence(tmp_path) -> None:
    evidence = _evidence()
    candidate = evidence.candidate_channels[0]
    source_path = tmp_path / "recording.bdf"
    source_path.touch()
    tampered = evidence.to_payload()
    tampered["threshold"] = 99.0

    with pytest.raises(KurtosisQCError, match="fingerprint"):
        build_kurtosis_review_decision(
            tampered,
            channel=candidate,
            decision=KURTOSIS_DECISION_APPROVE,
            reason="Reviewed.",
            review_scope=_scope(source_path),
        )


def test_failed_kurtosis_review_is_not_committed_by_a_later_project_save(tmp_path, monkeypatch):
    from Main_App.projects import manifest_store
    from Main_App.projects.preprocessing_review import save_kurtosis_review
    from Main_App.projects.preprocessing_settings import KURTOSIS_REVIEW_DECISIONS_BY_RECORDING_KEY
    from Main_App.projects.project import Project

    source = tmp_path / "recording.bdf"
    source.touch()
    evidence = _evidence()
    channel = evidence.candidate_channels[0]
    receipt = build_kurtosis_review_decision(
        evidence.to_payload(), channel=channel, decision=KURTOSIS_DECISION_APPROVE,
        review_scope=_scope(source), reason="Reviewed.",
    ).to_payload()
    receipts = {receipt["recording_id"]: {channel: receipt}}
    project = Project.load(tmp_path)
    project.save()
    initial = project.manifest_path.read_bytes()
    original_state = deepcopy(vars(project))
    key = KURTOSIS_REVIEW_DECISIONS_BY_RECORDING_KEY

    def write_error(*_args):
        raise OSError("synthetic write failure")

    with monkeypatch.context() as patch:
        patch.setattr(manifest_store, "_replace_manifest", write_error)
        with pytest.raises(OSError, match="synthetic write failure"):
            save_kurtosis_review(project, receipts, auto_interpolate_all=True)
    assert project.manifest_path.read_bytes() == initial
    assert vars(project) == original_state
    assert project.preprocessing[key] == project.manifest["preprocessing"][key] == {}
    assert project.preprocessing["kurtosis_auto_interpolate_all"] is False

    project.name = "Unrelated edit"
    project.save()
    reloaded = Project.load(tmp_path)
    assert reloaded.name == project.name
    assert reloaded.preprocessing[key] == {}
    assert reloaded.preprocessing["kurtosis_auto_interpolate_all"] is False

    settings, changed = save_kurtosis_review(project, receipts, auto_interpolate_all=True)
    assert changed
    assert settings == {key: receipts, "kurtosis_auto_interpolate_all": True}
    assert Project.load(tmp_path).preprocessing[key] == receipts
    assert save_kurtosis_review(project, receipts) == (settings, False)


def test_persisted_receipts_normalize_by_recording_and_channel(tmp_path) -> None:
    evidence = _evidence()
    candidate = evidence.candidate_channels[0]
    source_path = tmp_path / "recording.bdf"
    source_path.touch()
    receipt = build_kurtosis_review_decision(
        evidence.to_payload(),
        channel=candidate,
        decision=KURTOSIS_DECISION_APPROVE,
        reason="Reviewed.",
        review_scope=_scope(source_path),
        reviewed_at_utc="2026-09-04T18:22:00Z",
    )

    normalized = normalize_kurtosis_review_decisions_by_recording(
        {"p001_SESSION-1": {candidate: receipt.to_payload()}}
    )

    assert list(normalized) == ["P001_session-1"]
    assert normalized["P001_session-1"][candidate] == receipt.to_payload()

    wrong_key = receipt.to_payload()
    wrong_key["channel"] = BIOSEMI64_CHANNELS[1]
    with pytest.raises(KurtosisQCError, match="channel key"):
        normalize_kurtosis_review_decisions_by_recording(
            {"P001_session-1": {candidate: wrong_key}}
        )

    clear = next(
        item.channel for item in evidence.channels if not item.exceeds_threshold
    )
    with pytest.raises(KurtosisQCError, match="not required"):
        build_kurtosis_review_decision(
            evidence.to_payload(),
            channel=clear,
            decision=KURTOSIS_DECISION_APPROVE,
            reason="Reviewed.",
            review_scope=_scope(source_path),
        )


def test_stale_or_non_gui_receipt_is_rejected(tmp_path) -> None:
    evidence = _evidence()
    candidate = evidence.candidate_channels[0]
    source_path = tmp_path / "recording.bdf"
    source_path.touch()
    receipt = _receipt(evidence, candidate, source_path)
    receipt["reviewed_evidence_fingerprint"] = "f" * 64

    with pytest.raises(KurtosisQCError, match="evidence changed"):
        build_kurtosis_decision_plan(
            evidence,
            review_decisions={candidate: receipt},
            review_scope=_scope(source_path),
        )


    receipt = _receipt(evidence, candidate, source_path)
    receipt["reviewer_state"] = "dialog_closed"
    with pytest.raises(KurtosisQCError, match="explicit GUI"):
        build_kurtosis_decision_plan(
            evidence,
            review_decisions={candidate: receipt},
            review_scope=_scope(source_path),
        )


@pytest.mark.parametrize("decision", [KURTOSIS_DECISION_APPROVE, KURTOSIS_DECISION_REJECT])
def test_authorized_signal_review_overrides_auto_all_only_with_current_evidence(tmp_path, decision):
    evidence = _evidence()
    candidate = evidence.candidate_channels[0]
    source = tmp_path / "recording.bdf"
    source.touch()
    scope = _scope(source)
    receipt = build_kurtosis_review_decision(
        evidence.to_payload(), channel=candidate, decision=decision,
        reason="User-authorized signal review; local condition repairs recorded separately.",
        review_scope=scope, reviewer_identity="authorized signal reviewer",
        authorized_signal_review=True,
    ).to_payload()
    assert receipt["reviewer_state"] == "explicit_authorized_signal_review"
    normalized = normalize_kurtosis_review_decisions_by_recording({receipt["recording_id"]: {candidate: receipt}})
    plan = build_kurtosis_decision_plan(
        evidence, review_decisions=normalized[receipt["recording_id"]],
        review_scope=scope, kurtosis_auto_interpolate_all=True,
    )
    row = next(row for row in plan.channel_decisions if row.channel == candidate)
    assert row.interpolation_authorized == (decision == KURTOSIS_DECISION_APPROVE)
    assert row.state == (CHANNEL_DECISION_USER_APPROVED if row.interpolation_authorized else CHANNEL_DECISION_USER_REJECTED)
    assert row.reasons[-1] == "explicit_authorized_signal_review"
    assert plan.ready_for_interpolation
    receipt["reviewed_evidence_fingerprint"] = "f" * 64
    with pytest.raises(KurtosisQCError, match="evidence changed"):
        build_kurtosis_decision_plan(evidence, review_decisions={candidate: receipt},
                                     review_scope=scope, kurtosis_auto_interpolate_all=True)


def test_authorized_signal_review_requires_truthful_attribution_and_reason(tmp_path):
    evidence = _evidence()
    source = tmp_path / "recording.bdf"
    source.touch()
    kwargs = dict(channel=evidence.candidate_channels[0], decision=KURTOSIS_DECISION_REJECT,
                  review_scope=_scope(source), authorized_signal_review=True)
    with pytest.raises(KurtosisQCError, match="reviewer identity and reason"):
        build_kurtosis_review_decision(evidence.to_payload(), reason="reviewed", **kwargs)
    with pytest.raises(KurtosisQCError, match="reviewer identity and reason"):
        build_kurtosis_review_decision(evidence.to_payload(), reason="", reviewer_identity="reviewer", **kwargs)


def test_authorized_review_does_not_override_qualified_corroborator(tmp_path):
    registry = _future_registry()
    evidence = _evidence(registry=registry)
    channel = evidence.candidate_channels[0]
    source = tmp_path / "recording.bdf"
    source.touch()
    receipt = build_kurtosis_review_decision(
        evidence.to_payload(), channel=channel, decision=KURTOSIS_DECISION_REJECT,
        reason="Explicit review", review_scope=_scope(source), reviewer_identity="reviewer",
        authorized_signal_review=True,
    )
    with pytest.raises(KurtosisQCError, match="corroborated automatic channel"):
        build_kurtosis_decision_plan(evidence, registry=registry,
            corroborator_findings=(_finding(evidence, channel),), review_decisions={channel: receipt},
            review_scope=_scope(source), kurtosis_auto_interpolate_all=True)


def test_authorized_review_is_recording_scoped_for_caches_and_incremental_reuse(tmp_path):
    from Main_App.processing.processing_ledger import _authorized_recording_review_changed
    from Main_App.workers import process_runner
    from types import SimpleNamespace

    evidence = _evidence()
    first, second = tmp_path / "A.bdf", tmp_path / "B.bdf"
    first.write_bytes(b"A")
    second.write_bytes(b"B")
    scope = {**_scope(first), "participant_id": "A", "recording_id": "A"}
    channel = evidence.candidate_channels[0]
    receipt = build_kurtosis_review_decision(
        evidence.to_payload(), channel=channel, decision=KURTOSIS_DECISION_REJECT,
        reason="Reviewed local condition masks", review_scope=scope,
        reviewer_identity="authorized reviewer", authorized_signal_review=True,
    ).to_payload()
    baseline = {"_fpvs_participant_id_by_file": {str(first): "A", str(second): "B"},
                "kurtosis_auto_interpolate_all": True}
    reviewed = {**baseline, "kurtosis_review_decisions_by_recording": {"A": {channel: receipt}}}

    def key(path, settings):
        local = process_runner._settings_for_file(path, settings)
        payload = process_runner._preproc_cache_payload(path, local, mne_version="test")
        return process_runner._preproc_cache_key(payload)

    assert key(first, baseline) != key(first, reviewed)
    assert key(second, baseline) == key(second, reviewed)
    project = SimpleNamespace(preprocessing=reviewed)
    assert _authorized_recording_review_changed(project, "A", {})
    assert not _authorized_recording_review_changed(project, "B", {})
    entry = {"kurtosis_decision_plan": {"channel_decisions": [{"channel": channel, "review_receipt": receipt}]}}
    assert not _authorized_recording_review_changed(project, "A", entry)
    assert _authorized_recording_review_changed(SimpleNamespace(preprocessing={}), "A", entry)
    disabled = {
        "preprocessing_qc_settings": {"kurtosis_screening_enabled": False},
        "kurtosis_qc_evidence": {"evaluation_status": "not_evaluated", "reason": "disabled_in_project_settings"},
    }
    project.experimental_qc_settings = SimpleNamespace(kurtosis_screening_enabled=False)
    assert not _authorized_recording_review_changed(project, "A", disabled)
    assert _authorized_recording_review_changed(project, "A", {**disabled, "kurtosis_qc_evidence": {}})
    project.experimental_qc_settings.kurtosis_screening_enabled = True
    assert _authorized_recording_review_changed(project, "A", disabled)


def test_nonfinite_channel_requires_review_and_unavailable_evidence_blocks(tmp_path) -> None:
    data = _data(outlier=False)
    data[0, 0] = np.inf
    evidence = _evidence(data=data)
    source_path = tmp_path / "recording.bdf"
    source_path.touch()

    pending = build_kurtosis_decision_plan(evidence)
    row = next(
        item for item in pending.channel_decisions if item.channel == BIOSEMI64_CHANNELS[0]
    )
    assert row.state == CHANNEL_DECISION_REVIEW_REQUIRED

    small = _evidence(data=_data(channel_count=15, outlier=False))
    unavailable = build_kurtosis_decision_plan(small)
    assert not unavailable.ready_for_interpolation
    assert unavailable.blocking_reasons == ("kurtosis_evidence_unavailable",)
    assert all(
        item.state == CHANNEL_DECISION_EVALUATION_UNAVAILABLE
        for item in unavailable.channel_decisions
    )


def test_confirmed_manual_channel_has_direct_authority_without_kurtosis_row() -> None:
    retained = tuple(BIOSEMI64_CHANNELS[:20])
    missing_manual = retained[0]
    evaluated = retained[1:]
    evidence = _evidence(
        data=_data(channel_count=len(evaluated)),
        channel_names=evaluated,
        geometry_channels=retained,
    )

    plan = build_kurtosis_decision_plan(
        evidence,
        direct_bad_channels={missing_manual: "User confirmed a disconnected electrode."},
    )

    row = next(item for item in plan.channel_decisions if item.channel == missing_manual)
    assert row.state == CHANNEL_DECISION_DIRECT
    assert row.interpolation_authorized
    assert missing_manual in plan.authorized_interpolation_channels


def test_scope_and_geometry_changes_invalidate_evidence() -> None:
    data = _data()
    channels = tuple(BIOSEMI64_CHANNELS[:20])
    stale_plan = _realized_plan(data.shape[1])
    stale_plan["unique_sample_count"] = data.shape[1] - 1
    with pytest.raises(KurtosisQCError, match="fingerprint"):
        evaluate_kurtosis_qc(
            data,
            channels,
            threshold=5.0,
            realized_analysis_span_plan=stale_plan,
            filter_identity={"method_version": "filter_v1"},
            downsample_identity={"method_version": "resample_v1"},
            geometry_identity=biosemi64_geometry_identity(retained_channels=channels),
        )

    stale_geometry = deepcopy(biosemi64_geometry_identity(retained_channels=channels))
    stale_geometry["coordinate_fingerprint"] = "sha256:wrong"
    with pytest.raises(KurtosisQCError, match="coordinate_fingerprint"):
        evaluate_kurtosis_qc(
            data,
            channels,
            threshold=5.0,
            realized_analysis_span_plan=_realized_plan(data.shape[1]),
            filter_identity={"method_version": "filter_v1"},
            downsample_identity={"method_version": "resample_v1"},
            geometry_identity=stale_geometry,
        )


def test_legacy_automatic_result_remains_stale_audit_only() -> None:
    payload = legacy_kurtosis_audit_payload(["Cz", "P8"])

    assert payload["method_version"] == "legacy_fpvs_kurtosis_auto_v0"
    assert payload["evidence_status"] == "legacy_unknown"
    assert payload["review_status"] == "not_recorded"
    assert payload["reuse_status"] == "stale_requires_reprocessing"
    assert len(str(payload["fingerprint"])) == 64


@pytest.mark.parametrize("score", [5.01, -5.01, 9.999, -9.999, 10.0, -10.0, 10.001, -10.001])
def test_experimental_cutoff_uses_strict_absolute_normalized_score(score, tmp_path) -> None:
    original = _evidence()
    channel = replace(original.channels[0], signed_z=score, absolute_z=abs(score), raw_kurtosis=1000.0)
    evidence = replace(original, channels=(channel, *original.channels[1:]))
    qualifies = abs(score) > 10.0
    assert qualifies_for_experimental_kurtosis_auto(channel.to_payload()) is qualifies
    # High raw kurtosis alone still has no automatic authority.
    assert build_kurtosis_decision_plan(evidence).pending_review_channels == (channel.channel,)
    kwargs = dict(
        channel=channel.channel,
        decision=KURTOSIS_DECISION_APPROVE,
        reason="Experimental automatic |z| > 10.0 rule enabled in the GUI.",
        review_scope=_scope(tmp_path / "P001.bdf"),
        experimental_auto=True,
    )
    if not qualifies:
        with pytest.raises(KurtosisQCError, match="experimental"):
            build_kurtosis_review_decision(evidence.to_payload(), **kwargs)
        return
    receipt = build_kurtosis_review_decision(evidence.to_payload(), **kwargs)
    assert receipt.reviewer_state == KURTOSIS_REVIEWER_STATE_EXPERIMENTAL_AUTO
    normalized = normalize_kurtosis_review_decisions_by_recording({receipt.recording_id: {channel.channel: receipt.to_payload()}})
    persisted = normalized[receipt.recording_id][channel.channel]
    assert validate_kurtosis_review_decision_payload(
        persisted, evidence=evidence.to_payload(), channel=channel.channel, review_scope=kwargs["review_scope"],
    ) == receipt
    plan = build_kurtosis_decision_plan(
        evidence, review_decisions={channel.channel: persisted}, review_scope=kwargs["review_scope"],
    )
    assert plan.ready_for_interpolation
    assert plan.authorized_interpolation_channels == (channel.channel,)
    assert plan.channel_decisions[0].state == CHANNEL_DECISION_EXPERIMENTAL_AUTO
    assert plan.user_approved_channels == ()
    assert plan.corroborated_automatic_channels == ()
    assert plan.channel_decisions[0].review_receipt == receipt


@pytest.mark.parametrize("overrides", [
    {"signed_z": None}, {"signed_z": float("nan")}, {"signed_z": float("inf")},
    {"signed_z": -float("inf")}, {"validity": CHANNEL_VALIDITY_UNDEFINED_STATISTIC},
    {"exceeds_threshold": False},
])
def test_experimental_auto_does_not_authorize_invalid_or_unflagged_evidence(overrides) -> None:
    row = {"signed_z": 20.0, "validity": "valid", "exceeds_threshold": True, **overrides}
    assert not qualifies_for_experimental_kurtosis_auto(row)


def test_experimental_receipt_cannot_bypass_rule_by_changing_reviewer_state(tmp_path) -> None:
    original = _evidence()
    channel = replace(original.channels[0], signed_z=8.0, absolute_z=8.0)
    evidence = replace(original, channels=(channel, *original.channels[1:]))
    scope = _scope(tmp_path / "P001.bdf")
    receipt = build_kurtosis_review_decision(
        evidence.to_payload(), channel=channel.channel, decision=KURTOSIS_DECISION_APPROVE,
        reason="Manually inspected", review_scope=scope,
    ).to_payload()
    receipt["reviewer_state"] = KURTOSIS_REVIEWER_STATE_EXPERIMENTAL_AUTO
    with pytest.raises(KurtosisQCError, match="experimental"):
        validate_kurtosis_review_decision_payload(receipt, evidence=evidence.to_payload(), channel=channel.channel, review_scope=scope)
    with pytest.raises(KurtosisQCError, match="experimental"):
        build_kurtosis_decision_plan(evidence, review_decisions={channel.channel: receipt}, review_scope=scope)


@pytest.mark.parametrize("score", [5.01, -5.01, 8.0, -8.0, 10.0, -10.0, 10.001])
def test_project_auto_all_uses_existing_flags_and_distinct_experimental_authority(score) -> None:
    original = _evidence()
    channel = replace(original.channels[0], signed_z=score, absolute_z=abs(score))
    evidence = replace(original, channels=(channel, *original.channels[1:]))
    manual = build_kurtosis_decision_plan(evidence)
    automatic = build_kurtosis_decision_plan(evidence, kurtosis_auto_interpolate_all=True)
    assert manual.pending_review_channels == (channel.channel,)
    assert automatic.ready_for_interpolation
    assert automatic.authorized_interpolation_channels == (channel.channel,)
    assert automatic.channel_decisions[0].state == CHANNEL_DECISION_EXPERIMENTAL_AUTO
    assert "experimental_all_kurtosis_flags_v1" in automatic.channel_decisions[0].reasons
    assert automatic.channel_decisions[0].review_receipt is None
    assert automatic.user_approved_channels == ()
    assert automatic.corroborated_automatic_channels == ()
    assert automatic.evidence_fingerprint == manual.evidence_fingerprint
    assert automatic.fingerprint != manual.fingerprint
    assert automatic.to_payload()["kurtosis_auto_interpolate_all"] is True
    assert build_kurtosis_decision_plan(evidence).pending_review_channels == (channel.channel,)


@pytest.mark.parametrize("score", [8.0, 20.0])
def test_auto_all_receipt_requires_current_enabled_setting_even_above_ten(score, tmp_path) -> None:
    original = _evidence()
    channel = replace(original.channels[0], signed_z=score, absolute_z=abs(score))
    evidence = replace(original, channels=(channel, *original.channels[1:]))
    scope = _scope(tmp_path / "P001.bdf")
    receipt = make_kurtosis_auto_all_decision_receipt(evidence.to_payload(), channel=channel.channel, review_scope=scope)
    assert receipt.reviewer_state == KURTOSIS_REVIEWER_STATE_EXPERIMENTAL_AUTO_ALL
    stored = normalize_kurtosis_review_decisions_by_recording({receipt.recording_id: {channel.channel: receipt.to_payload()}})
    assert stored[receipt.recording_id][channel.channel] == receipt.to_payload()
    assert validate_kurtosis_review_decision_payload(
        receipt, evidence=evidence.to_payload(), channel=channel.channel,
        review_scope=scope, kurtosis_auto_interpolate_all=True,
    ) == receipt
    with pytest.raises(KurtosisQCError, match="experimental"):
        validate_kurtosis_review_decision_payload(receipt, evidence=evidence.to_payload(), channel=channel.channel, review_scope=scope)
    with pytest.raises(KurtosisQCError, match="experimental"):
        build_kurtosis_decision_plan(evidence, review_decisions={channel.channel: receipt}, review_scope=scope)
    assert build_kurtosis_decision_plan(
        evidence, review_decisions={channel.channel: receipt}, review_scope=scope,
        kurtosis_auto_interpolate_all=True,
    ).ready_for_interpolation


@pytest.mark.parametrize("overrides", [
    {"signed_z": None}, {"signed_z": float("nan")}, {"signed_z": float("inf")},
    {"signed_z": True}, {"validity": CHANNEL_VALIDITY_UNDEFINED_STATISTIC}, {"exceeds_threshold": False},
])
def test_auto_all_cannot_authorize_invalid_or_unflagged_values(overrides) -> None:
    assert not qualifies_for_experimental_kurtosis_auto_all({"signed_z": 8.0, "validity": "valid", "exceeds_threshold": True, **overrides})


def test_auto_all_leaves_invalid_statistics_for_manual_review() -> None:
    evidence = _evidence()
    invalid = replace(evidence.channels[0], validity=CHANNEL_VALIDITY_UNDEFINED_STATISTIC, signed_z=None, absolute_z=None, exceeds_threshold=False)
    evidence = replace(evidence, channels=(invalid, *evidence.channels[1:]), status=EVIDENCE_STATUS_PARTIAL)
    plan = build_kurtosis_decision_plan(evidence, kurtosis_auto_interpolate_all=True)
    assert not plan.ready_for_interpolation
    assert plan.pending_review_channels == (invalid.channel,)
    assert plan.authorized_interpolation_channels == ()


@pytest.mark.parametrize("reason", [None, "", " \n "])
def test_manual_reason_is_optional_and_normalized_before_fingerprinting(reason, tmp_path) -> None:
    evidence = _evidence()
    channel = evidence.channels[0].channel
    scope = _scope(tmp_path / "P001.bdf")
    receipt = build_kurtosis_review_decision(evidence.to_payload(), channel=channel, decision=KURTOSIS_DECISION_APPROVE, reason=reason, review_scope=scope)
    assert receipt.reason == "No reason provided"
    blank_payload = {**receipt.to_payload(), "reason": reason}
    blank_plan = build_kurtosis_decision_plan(evidence, review_decisions={channel: blank_payload}, review_scope=scope)
    named_plan = build_kurtosis_decision_plan(evidence, review_decisions={channel: receipt}, review_scope=scope)
    assert blank_plan.fingerprint == named_plan.fingerprint
    assert blank_plan.channel_decisions[0].review_receipt.reason == "No reason provided"


def test_qc_serialization_matches_original_payload_and_builds_each_channel_once(monkeypatch):
    evidence = _evidence(data=_data(channel_count=64))
    objects = (
        CURRENT_KURTOSIS_CORROBORATOR_REGISTRY, evidence.reference_distribution,
        evidence.channels[0], evidence,
        build_kurtosis_decision_plan(evidence, kurtosis_auto_interpolate_all=False),
        build_kurtosis_decision_plan(evidence, kurtosis_auto_interpolate_all=True),
    )
    # Original to_payload assembled the core and independently recalculated
    # the property fingerprint from a second full identity-payload traversal.
    expected = [{**item._identity_payload(), "fingerprint": item.fingerprint} for item in objects]
    assert [item.to_payload() for item in objects] == expected

    calls = []
    original_identity = qc_module.KurtosisChannelEvidence._identity_payload

    def counted_identity(item):
        calls.append(item.channel)
        return original_identity(item)

    monkeypatch.setattr(qc_module.KurtosisChannelEvidence, "_identity_payload", counted_identity)
    assert evidence.to_payload() == expected[3]
    assert calls == [item.channel for item in evidence.channels]


def test_qc_serialization_revalidates_mutable_evidence_each_call():
    evidence = _evidence()
    original = evidence.to_payload()
    # Frozen evidence still owns nested mappings; no fingerprint may persist
    # across calls after their content changes.
    evidence.filter_identity["high_pass_hz"] = 0.2
    changed = evidence.to_payload()

    assert original["filter_identity"]["high_pass_hz"] == 0.1
    assert changed["filter_identity"]["high_pass_hz"] == 0.2
    assert changed["fingerprint"] != original["fingerprint"]
    assert changed["fingerprint"] == _fingerprint({key: value for key, value in changed.items() if key != "fingerprint"})
    changed["channels"][0]["raw_kurtosis"] = -100.0
    assert evidence.to_payload()["channels"][0]["raw_kurtosis"] == evidence.channels[0].raw_kurtosis
