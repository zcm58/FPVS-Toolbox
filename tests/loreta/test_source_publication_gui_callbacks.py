"""Exercise actual GUI callback bodies without importing or starting Qt."""

from __future__ import annotations

import ast
import logging
from pathlib import Path
from types import SimpleNamespace


from Tools.LORETA_Visualizer.source_build_result import (
    PROJECT_SOURCE_EXPORT_ELORETA_SOURCE_PSD,
    ProjectSourceMapExportBatchResult,
    ProjectSourceMapExportFailure,
    summarize_source_build,
)


GUI_PATH = Path(__file__).resolve().parents[2] / "src/Tools/LORETA_Visualizer/gui.py"


def _method(name, *, class_name="LoretaVisualizerWindow", extra_globals=None):
    tree = ast.parse(GUI_PATH.read_text(encoding="utf-8"))
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == class_name)
    method = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == name)
    method.decorator_list = []
    namespace = {
        "Path": Path, "SourcePayload": object, "logger": logging.getLogger(__name__),
        "summarize_source_build": summarize_source_build,
        "PROJECT_SOURCE_EXPORT_DEFAULT_MODES": ("l2", "eloreta"),
    }
    namespace.update(extra_globals or {})
    module = ast.Module(body=[method], type_ignores=[])
    exec(compile(module, str(GUI_PATH), "exec"), namespace)
    return namespace[name]


def test_partial_success_imports_only_returned_manifest_and_retains_warning(tmp_path):
    old = tmp_path / "old_volume" / "manifest.json"
    old.parent.mkdir()
    old.write_text("{}")
    new = tmp_path / "new_l2" / "manifest.json"
    new.parent.mkdir()
    new.write_text("{}")
    imports, statuses = [], []
    window = SimpleNamespace(
        _closing_requested=False, _source_build_is_obsolete=False,
        _include_flagged_subjects=True, _selected_source_method_id="l2",
        _set_source_export_status=lambda text, *, variant: statuses.append((text, variant)),
        _import_prepared_source_manifests=lambda paths, **kwargs: imports.append(paths),
    )
    result = SimpleNamespace(
        output_dir=new.parent, manifest_path=new,
        producer_result=SimpleNamespace(method_id="l2_mne_hauk_source_psd_v1", payloads=(object(),)),
    )
    _method("_on_project_source_maps_exported")(
        window, ProjectSourceMapExportBatchResult(
            requested_modes=(), results=(result,),
            failures=(ProjectSourceMapExportFailure(PROJECT_SOURCE_EXPORT_ELORETA_SOURCE_PSD, "failed"),),
        ),
    )
    assert imports == [(new,)]
    assert old.is_file()
    assert "eLORETA volume source maps failed" in window._source_build_warning
    assert statuses[-1][1] == "warning"
    _method("_set_payload_display_status")(window, object())
    assert statuses[-1] == (window._source_build_warning, "warning")


def test_build_summary_deduplicates_cohort_omissions_across_methods(tmp_path, caplog):
    missing = SimpleNamespace(participant_id="P1", condition_id="A")
    excluded = SimpleNamespace(participant_id="P2")
    inputs = SimpleNamespace(source_condition_omissions=(missing,), flagged_subjects=("P1",), excluded_subjects=("P2",))
    common = dict(
        output_dir=tmp_path, producer_result=SimpleNamespace(payloads=("A",)),
        included_participants=(" P1",), source_ineligible_participants=(excluded,),
    )
    first = SimpleNamespace(manifest_path=tmp_path / "cortex.json", project_inputs=inputs, **common)
    second = SimpleNamespace(
        manifest_path=tmp_path / "volume.json", source_condition_omissions=(missing,), **common,
    )
    with caplog.at_level(logging.INFO):
        summary = summarize_source_build(
            ProjectSourceMapExportBatchResult((), (first, second)),
            selected_method=PROJECT_SOURCE_EXPORT_ELORETA_SOURCE_PSD, include_flagged_subjects=True,
            logger=logging.getLogger(__name__),
        )
    assert summary.manifests == (first.manifest_path, second.manifest_path)
    assert summary.selected_method == PROJECT_SOURCE_EXPORT_ELORETA_SOURCE_PSD
    assert summary.status == (
        "Prepared 2 source-map condition summaries using condition-specific cohorts from 1 participant(s). "
        "Omitted 1 unavailable participant-condition input(s); excluded 1 participant(s) from every source condition. "
        "See the validation report. Loaded regenerated maps."
    )
    assert summary.variant == "warning" and not summary.partial_failure
    records = [record for record in caplog.records if record.msg == "loreta_project_source_maps_export_complete"]
    assert [(r.flagged_subject_count, r.excluded_subject_count, r.source_condition_omission_count)
            for r in records] == [(1, 1, 1), (0, 0, 1)]


def test_obsolete_discovery_cannot_replace_newly_requested_maps(tmp_path):
    imports = []
    window = SimpleNamespace(
        _closing_requested=False, _source_discovery_request_id=2,
        _refresh_project_root=lambda: tmp_path,
        _import_prepared_source_manifests=lambda *args, **kwargs: imports.append(args),
    )
    _method("_on_project_source_discovery_completed")(
        window, ((tmp_path, True, False, 1), (tmp_path / "obsolete.json",))
    )
    assert imports == []


def test_current_discovery_invalidates_project_maps_if_no_bundle_is_current(tmp_path):
    invalidations = []
    window = SimpleNamespace(
        _closing_requested=False, _source_discovery_request_id=2,
        _refresh_project_root=lambda: tmp_path,
        _invalidate_project_source_maps_after_pipeline=invalidations.append,
    )
    _method("_on_project_source_discovery_completed")(window, ((tmp_path, False, True, 2), ()))
    assert invalidations == [tmp_path]


def test_automatic_discovery_defers_when_tool_is_hidden_before_build_can_start(tmp_path):
    window = SimpleNamespace(
        _closing_requested=False, _source_discovery_request_id=1,
        _auto_project_zscore_attempted=True,
        _refresh_project_root=lambda: tmp_path,
        isVisible=lambda: False,
    )
    _method("_on_project_source_discovery_completed")(window, ((tmp_path, True, False, 1), ()))
    assert not window._auto_project_zscore_attempted


def test_reopen_keeps_method_condition_and_metric_choices_for_the_reloaded_maps(tmp_path):
    calls = []
    window = SimpleNamespace(
        _closing_requested=False, _auto_project_zscore_attempted=False,
        isVisible=lambda: True, renderer=object(), _fsaverage_dir=tmp_path,
        _source_export_thread=None, _refresh_project_root=lambda: tmp_path,
        _selected_source_method_id="eloreta", _selected_condition_id="positive",
        _selected_metric="amplitude",
        _start_project_source_discovery=lambda root, **kwargs: calls.append((root, kwargs)),
    )

    def clear_previous_maps():
        window._selected_source_method_id = "l2"
        window._selected_condition_id = ""
        window._selected_metric = "zscore"

    window._clear_loaded_project_source_maps = clear_previous_maps
    _method("_ensure_default_project_zscore_maps")(window)
    assert (window._selected_source_method_id, window._selected_condition_id, window._selected_metric) == (
        "eloreta", "positive", "amplitude",
    )
    assert calls == [(tmp_path, {"automatic": True})]


def test_superseded_build_completion_cannot_load_previous_maps():
    window = SimpleNamespace(_closing_requested=False, _source_build_is_obsolete=True)
    _method("_on_project_source_maps_exported")(window, None)


def test_discovery_failure_emits_actionable_status_and_always_finishes(tmp_path):
    request = (tmp_path, False, False, 1)
    failures, finished, discovered, statuses = [], [], [], []
    def fail(_root):
        raise OSError("Source receipt cannot be read")
    worker = SimpleNamespace(
        _request=request, failed=SimpleNamespace(emit=failures.append),
        discovered=SimpleNamespace(emit=discovered.append),
        finished=SimpleNamespace(emit=lambda: finished.append(True)),
    )
    _method("run", class_name="ProjectSourceDiscoveryWorker", extra_globals={
        "default_project_source_manifest_paths": fail,
    })(worker)
    assert discovered == []
    assert failures == [(request, "Source receipt cannot be read")]
    assert finished == [True]
    window = SimpleNamespace(
        _closing_requested=False, _source_discovery_request_id=1,
        _refresh_project_root=lambda: tmp_path,
        _set_source_export_status=lambda message, *, variant: statuses.append((message, variant)),
    )
    _method("_on_project_source_discovery_failed")(window, failures[0])
    assert statuses == [("Cannot verify project source maps: Source receipt cannot be read", "warning")]
