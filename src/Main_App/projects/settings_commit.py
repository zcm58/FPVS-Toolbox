"""Guard and publish changes from an open Settings draft."""

from copy import deepcopy
from dataclasses import dataclass
import json

from .condition_trigger_maps import comparable_event_map, preserve_legacy_trigger_map
from .frequency_protocol import normalize_frequency_protocol
from .manifest_store import project_manifest_transaction


@dataclass(frozen=True)
class TriggerBaseline:
    protocol: dict
    event_map: dict
    manifest_existed: bool
    stored_protocol: dict | None


def trigger_baseline(project) -> TriggerBaseline:
    existed = getattr(project, "_manifest_was_persisted", False) or project.manifest_path.is_file()
    stored = project._trigger_configuration_baseline
    return TriggerBaseline(project.frequency_protocol.to_manifest(), deepcopy(project.event_map), existed,
                           stored["frequency_protocol"])


def require_current_triggers(project, baseline):
    """Return the current manifest, rejecting a changed live or saved protocol."""
    changed = "The project protocol or trigger maps changed. Reopen Settings before saving these edits."
    if project.frequency_protocol.to_manifest() != baseline.protocol or comparable_event_map(project.event_map) != baseline.event_map:
        raise ValueError(changed)
    path = project.manifest_path
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if baseline.manifest_existed:
            raise ValueError(f"{path.name} is missing. Restore the project manifest before saving Settings.") from None
        return
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read {path.name}. Restore a valid project manifest before saving Settings.") from exc
    if not isinstance(manifest, dict):
        raise ValueError(f"{path.name} must contain a JSON object. Restore a valid project manifest before saving Settings.")
    if not baseline.manifest_existed:
        raise ValueError(f"{path.name} was created after Settings opened. Reopen the project before saving.")
    if comparable_event_map(manifest.get("event_map", {})) != baseline.event_map:
        raise ValueError(changed)
    if "frequency_protocol" not in manifest and not project._frequency_protocol_was_persisted:
        return manifest
    protocol = manifest.get("frequency_protocol")
    if protocol != baseline.protocol and not (
        isinstance(protocol, dict) and protocol == baseline.stored_protocol
        and normalize_frequency_protocol(protocol).to_manifest() == baseline.protocol
    ):
        raise ValueError(changed)
    return manifest


def save_project_settings(
    project, baseline, *, preprocessing=None, protocol=None, experimental_qc=None, electrode_mode=None,
):
    """Apply validated changes under the manifest lock and undo failed writes in memory."""
    with project_manifest_transaction(project.manifest_path):
        current = require_current_triggers(project, baseline)
        state = deepcopy(vars(project))
        try:
            migrated = False
            if preprocessing is not None:
                project.update_preprocessing(preprocessing)
            if electrode_mode is not None:
                project.confirm_removed_electrode_detection_choice(electrode_mode)
            if protocol is not None:
                if protocol.condition_trigger_maps is not None:
                    migrated = preserve_legacy_trigger_map(
                        project.manifest, project.frequency_protocol, project.event_map, current=current,
                    )
                    project.event_map = {}
                project.update_frequency_protocol(protocol)
            if experimental_qc is not None:
                project.update_experimental_qc_settings(experimental_qc)
            if migrated:
                project.save(updated_tool_namespaces=("trigger_map_migration",))
            else:
                project.save()
        except Exception:  # noqa: BLE001 - undo every failed project mutation before re-raising
            vars(project).clear()
            vars(project).update(state)
            raise
        return project.preprocessing
