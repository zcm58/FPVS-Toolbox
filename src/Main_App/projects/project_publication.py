"""Publish a new project or a reviewed edit under its manifest lock."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from copy import copy
from pathlib import Path
from typing import TYPE_CHECKING

from .manifest_store import project_manifest_transaction

if TYPE_CHECKING:
    from .project import Project


@contextmanager
def staged_project_edit(project: Project) -> Iterator[Project]:
    """Replace fields on a draft, then publish its saved state to the live project.

    Replace complete collections or manifest entries in the draft. Nested objects
    are shared until replaced. Project.save builds new normalized collections.
    """
    with project_manifest_transaction(project.manifest_path):
        staged = copy(project)
        staged.manifest = dict(project.manifest)
        yield staged
        staged.save()
        vars(project).update(vars(staged))


def publish_new_project(project_dir: Path, project_name: str, manifest: Mapping[str, object]) -> Project:
    """Check the destination and publish together after setup completes."""
    from .project import Project

    path = project_dir / "project.json"
    with project_manifest_transaction(path):
        if path.exists():
            raise FileExistsError(f"A project already exists at {project_dir}. Choose a different project folder.")
        project = Project.load(project_dir, manifest=dict(manifest))
        project.name = project_name
        project.options["mode"] = "batch"
        project.groups_locked = False
        project.groups_locked_at = None
        project.save()
    return project
