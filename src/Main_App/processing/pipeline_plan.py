"""Versioned, fixed-slot processing methods without scientific or GUI imports.

Project files select IDs, never Python imports or executable code. Built-in
callables remain at their current numerical owners; replacements are explicitly
registered by application code and must accept the same slot-specific arguments.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from Main_App.projects.studio_recording_identity import STUDIO_SOURCE_APPROVALS_KEY
from Main_App.processing.experimental_settings import experimental_method_settings
from Main_App.processing.ica_settings import ICA_KEY
from Main_App.processing.iclabel_policy import ICLABEL_METHOD, ICLABEL_POLICY_VERSION
from Main_App.processing.temporal_filters import FIR_METHOD


PIPELINE_SETTINGS_KEY = "processing_pipeline"
PIPELINE_EXECUTION_POLICY_KEYS = ("ica_training_signal_policy", "iclabel_review_policy", "iclabel_classifier",
                                  "fir_kernel_duration")
PIPELINE_SCHEMA_VERSION = "1.0"
PREPARED_RAW_QC_BY_FILE = "_fpvs_prepared_raw_qc_by_file"
RECORDING_CACHE_SETTING_KEYS = (
    "enable_bids_import_cache",
    "enable_kurtosis_checkpoint_cache",
    "enable_preprocessed_cache",
)


@dataclass(frozen=True)
class PipelineStep:
    id: str
    label: str
    phase: str
    default_method: str
    parameter_keys: tuple[str, ...] = ()


PIPELINE_STEPS = (
    PipelineStep("raw_screening", "Raw signal screening", "admission", "qualified_raw_screening_v1", ("raw_signal_screening_enabled", "removed_electrode_detection_mode")),
    PipelineStep("condition_raw_screening", "Condition signal screening", "review", "qualified_condition_screening_v1", ("raw_signal_screening_enabled", "removed_electrode_detection_mode")),
    PipelineStep("raw_spectral_screening", "Raw spectral screening", "review", "condition_spectral_screening_v1", ("raw_spectral_screening",)),
    PipelineStep("initial_reference", "Initial reference", "preprocessing", "resolved_reference_v1", ("initial_reference", "initial_reference_channels", "ref_channel1", "ref_channel2")),
    PipelineStep("reference_channel_drop", "Reference channel removal", "preprocessing", "selected_reference_drop_v1", ("drop_reference_channels",)),
    PipelineStep("channel_selection", "Scalp channel selection", "preprocessing", "ordered_scalp_limit_v1", ("max_idx_keep", "max_chan_idx_keep")),
    PipelineStep("temporal_filter", "Temporal filter", "preprocessing", "fir_hamming_zero_double_v1", ("high_pass", "low_pass")),
    PipelineStep("line_noise_filter", "Line noise filter", "preprocessing", "fft_multinotch_v1", ("line_noise_filter_enabled", "line_noise_frequency_hz")),
    PipelineStep("resample", "Resampling", "preprocessing", "guarded_fft_resample_v1", ("downsample_rate",)),
    PipelineStep("bad_channel_screening", "Bad channel screening", "preprocessing", "reviewed_kurtosis_v1", ("kurtosis_screening_enabled", "reject_thresh")),
    PipelineStep("interpolation", "Interpolation", "preprocessing", "mne_spherical_spline_v1"),
    PipelineStep("final_reference", "Final reference", "preprocessing", "scalp_average_v1"),
    PipelineStep("condition_repairs", "Condition-specific repairs", "preprocessing", "reviewed_interval_repairs_v1"),
    PipelineStep("epoching", "Reviewed epochs", "epochs", "reviewed_onbin_epochs_v1"),
    PipelineStep("repetition_average", "Repetition averaging", "spectral", "float64_repetition_mean_v1"),
    PipelineStep("spectrum", "Amplitude spectrum", "spectral", "fft_amplitude_v1"),
    PipelineStep("full_snr", "Full-spectrum SNR", "spectral", "neighbor_noise_full_snr_v1"),
    PipelineStep("target_metrics", "Target-frequency metrics", "spectral", "fpvs_neighbor_noise_v1"),
    PipelineStep("occurrence_average", "Occurrence aggregation", "spectral", "equal_occurrence_mean_v1"),
)
_STEPS = {step.id: step for step in PIPELINE_STEPS}


class PipelineConfigurationError(ValueError):
    """The project selects an unavailable or incompatible processing method."""


class PipelineExecutionError(RuntimeError):
    """A selected replacement failed; incomplete numerical results are invalid."""


class PipelineCancelled(RuntimeError):
    """Cooperative cancellation remains distinct from a method failure."""


@dataclass(frozen=True)
class PipelineMethod:
    stage_id: str
    method_id: str
    label: str
    implementation: Callable[..., Any] | None = None
    required_capabilities: tuple[str, ...] = ()


_BUILTIN_METHODS = tuple(
    PipelineMethod(step.id, step.default_method, step.label) for step in PIPELINE_STEPS
)
_BUILTIN_BY_ID = {method.method_id: method for method in _BUILTIN_METHODS}


@dataclass(frozen=True)
class PipelineRegistry:
    """An immutable application-owned catalog; never serialized into a project."""
    methods: tuple[PipelineMethod, ...] = _BUILTIN_METHODS

    def __post_init__(self) -> None:
        if not isinstance(self.methods, tuple):
            raise PipelineConfigurationError("Pipeline methods must be an immutable tuple.")
        seen = set()
        for method in self.methods:
            if not isinstance(method, PipelineMethod) or method.stage_id not in _STEPS:
                raise PipelineConfigurationError("A method must belong to a known pipeline step.")
            if not isinstance(method.method_id, str) or not method.method_id.strip() or method.method_id in seen:
                raise PipelineConfigurationError("Pipeline method IDs must be nonempty and unique.")
            seen.add(method.method_id)
            builtin = _BUILTIN_BY_ID.get(method.method_id)
            if builtin is not None and method != builtin:
                raise PipelineConfigurationError("Changing a built-in method requires a new method ID/version.")
            if builtin is None and not callable(method.implementation):
                raise PipelineConfigurationError("A replacement method requires an executable implementation.")
            if not isinstance(method.required_capabilities, tuple) or any(
                not isinstance(name, str) or not name for name in method.required_capabilities
            ):
                raise PipelineConfigurationError("Capability requirements must be immutable named flags.")
        if not set(_BUILTIN_BY_ID).issubset(seen):
            raise PipelineConfigurationError("A registry must retain the historical built-in methods.")

    def with_methods(self, *methods: PipelineMethod) -> PipelineRegistry:
        return PipelineRegistry(self.methods + methods)

    def method(self, stage_id: str, method_id: str) -> PipelineMethod:
        for candidate in self.methods:
            if candidate.method_id == method_id:
                if candidate.stage_id != stage_id:
                    raise PipelineConfigurationError(f"Method {method_id!r} does not belong to step {stage_id!r}.")
                return candidate
        raise PipelineConfigurationError(f"Unavailable processing method {method_id!r} for step {stage_id!r}.")

    def available_methods(self, stage_id: str, contract: Any = None) -> tuple[PipelineMethod, ...]:
        if stage_id not in _STEPS:
            raise PipelineConfigurationError(f"Unknown processing step {stage_id!r}.")
        return tuple(method for method in self.methods if method.stage_id == stage_id and (
            contract is None or all(getattr(contract, name, False) is True for name in method.required_capabilities)
        ))


BUILTIN_PIPELINE_REGISTRY = PipelineRegistry()


@lru_cache(maxsize=1)
def get_pipeline_registry() -> PipelineRegistry:
    """Load the application-owned catalog without initializing MNE or Qt."""
    from Main_App.processing.baker_noise_domain import baker_target_method
    from Main_App.processing.amplitude_spectrum import UNDOUBLED_SPECTRUM_METHOD, undoubled_spectrum
    from Main_App.processing.onset_epochs import ACQUIRED_REFERENCE, ONSET_METHOD, _sample_epoch, keep_acquired_reference
    from Main_App.processing.trimmed_spectral_baseline import derosa_target_method
    from Main_App.processing.interpolation_methods import interpolation_methods
    from Main_App.processing.temporal_filters import temporal_filter_methods

    return BUILTIN_PIPELINE_REGISTRY.with_methods(
        *temporal_filter_methods(), *interpolation_methods(), baker_target_method(), derosa_target_method(),
        PipelineMethod("initial_reference", ACQUIRED_REFERENCE, "Keep acquired reference", keep_acquired_reference,
                       ("allows_initial_pair_override",)),
        PipelineMethod("epoching", ONSET_METHOD, "Onset-relative window · linear sampling", _sample_epoch),
        PipelineMethod("spectrum", UNDOUBLED_SPECTRUM_METHOD, "Undoubled magnitude · |FFT|/N", undoubled_spectrum),
    )


@dataclass(frozen=True)
class PipelinePlan:
    methods: tuple[PipelineMethod, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.methods, tuple) or tuple(method.stage_id for method in self.methods) != tuple(_STEPS):
            raise PipelineConfigurationError("A pipeline plan must retain every step in its fixed order.")

    @property
    def is_legacy_default(self) -> bool:
        return self.methods == _BUILTIN_METHODS

    def to_config(self) -> dict[str, Any]:
        return {"schema_version": PIPELINE_SCHEMA_VERSION,
                "methods": {method.stage_id: method.method_id for method in self.methods}}

    def validate_capabilities(self, contract: Any) -> None:
        for method in self.methods:
            missing = [name for name in method.required_capabilities if getattr(contract, name, False) is not True]
            if missing:
                raise PipelineConfigurationError(
                    f"Method {method.method_id!r} requires unavailable recording capabilities: {', '.join(missing)}."
                )

    def execute(self, stage_id: str, builtin: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Run the selected implementation with the slot owner's typed arguments."""
        method = next((method for method in self.methods if method.stage_id == stage_id), None)
        if method is None:
            raise PipelineConfigurationError(f"Unknown processing step {stage_id!r}.")
        if method.implementation is None:
            return builtin(*args, **kwargs)
        try:
            return method.implementation(*args, **kwargs)
        except (PipelineExecutionError, PipelineCancelled):
            raise
        except Exception as exc:
            raise PipelineExecutionError(f"Processing method {method.method_id!r} failed in step {stage_id!r}.") from exc


def default_pipeline_config() -> dict[str, Any]:
    return PipelinePlan(_BUILTIN_METHODS).to_config()


def normalize_pipeline_config(value: Any, *, registry: PipelineRegistry | None = None) -> dict[str, Any]:
    registry = registry or get_pipeline_registry()
    if not isinstance(value, Mapping) or set(value) != {"schema_version", "methods"}:
        raise PipelineConfigurationError("processing_pipeline requires schema_version and methods only; step order is fixed.")
    if value["schema_version"] != PIPELINE_SCHEMA_VERSION:
        raise PipelineConfigurationError("Unsupported processing pipeline schema version.")
    methods = value["methods"]
    if not isinstance(methods, Mapping) or set(methods) != set(_STEPS):
        raise PipelineConfigurationError("The processing pipeline must select exactly one method for every fixed step.")
    ordered = []
    for step in PIPELINE_STEPS:
        selected = methods[step.id]
        if not isinstance(selected, str):
            raise PipelineConfigurationError("Pipeline method selections must be registered versioned IDs.")
        ordered.append(registry.method(step.id, selected))
    return PipelinePlan(tuple(ordered)).to_config()


def resolve_pipeline_plan(settings: Mapping[str, Any] | None = None, *, registry: PipelineRegistry | None = None) -> PipelinePlan:
    registry = registry or get_pipeline_registry()
    settings = settings or {}
    config = normalize_pipeline_config(settings[PIPELINE_SETTINGS_KEY], registry=registry) if PIPELINE_SETTINGS_KEY in settings else default_pipeline_config()
    return PipelinePlan(tuple(registry.method(step.id, config["methods"][step.id]) for step in PIPELINE_STEPS))


def pipeline_fingerprint_payload(settings: Mapping[str, Any] | None = None, *, plan: PipelinePlan | None = None) -> dict[str, Any]:
    """Keep legacy identities exact; bind any genuinely different method plan."""
    plan = plan if plan is not None else resolve_pipeline_plan(settings)
    payload = _method_identity(settings or {}, plan)
    if ICA_KEY in payload:
        # A cached export could bypass the check for flat channels in an older fit.
        payload["ica_training_signal_policy"] = "within_interval_variation_v1"
        if payload[ICA_KEY]["method"] == ICLABEL_METHOD:
            from Main_App.processing.iclabel_provenance import ICLabelInstallationError, classifier_provenance

            payload["iclabel_review_policy"] = ICLABEL_POLICY_VERSION
            try:
                payload["iclabel_classifier"] = classifier_provenance()
            except ICLabelInstallationError:
                # The project must remain editable so the user can switch off an unavailable
                # method. Its incomplete identity cannot match a successfully processed export.
                payload["iclabel_classifier"] = {"status": "unavailable"}
    if settings and (settings.get("high_pass") or settings.get("low_pass")):
        target = settings.get("downsample_rate", settings.get("downsample"))
        if isinstance(target, str):
            target = float(target)
        if (not target or target > 256) and any(method.method_id == FIR_METHOD for method in plan.methods):
            # Older native/high-target runs could continue after MNE rejected
            # the short kernel. Their checkpoints and exports cannot be reused.
            payload["fir_kernel_duration"] = "minimum_33_seconds_v1"
    return payload


def _method_identity(settings: Mapping[str, Any], plan: PipelinePlan) -> dict[str, Any]:
    payload = {} if plan.is_legacy_default else {PIPELINE_SETTINGS_KEY: plan.to_config()}
    payload.update(experimental_method_settings(settings))
    return payload


def recorded_pipeline_fingerprint_payload(provenance: Mapping[str, Any], *, plan: PipelinePlan | None = None) -> dict[str, Any]:
    """Read the policies attested by an existing derivative without upgrading them."""
    payload = _method_identity(provenance, plan if plan is not None else resolve_pipeline_plan(provenance))
    payload.update({key: provenance[key] for key in PIPELINE_EXECUTION_POLICY_KEYS if key in provenance})
    return payload


def fingerprint_settings(settings: Mapping[str, Any]) -> dict[str, Any]:
    result = dict(settings)
    # The numerical identity uses effective settings independently of their origin.
    result.pop("_fpvs_run_pipeline_preset", None)
    result.pop("_fpvs_run_presets_by_recording", None)
    result.pop(PIPELINE_SETTINGS_KEY, None)
    result.pop(PREPARED_RAW_QC_BY_FILE, None)
    # Admission hashes identify an individual recording, independent of its processing method.
    result.pop(STUDIO_SOURCE_APPROVALS_KEY, None)
    for key in RECORDING_CACHE_SETTING_KEYS:
        result.pop(key, None)
    result.update(pipeline_fingerprint_payload(settings))
    return result
