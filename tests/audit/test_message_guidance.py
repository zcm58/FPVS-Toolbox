"""No GUI or participant data needed for message classification."""

import pytest

from Main_App.gui.message_guidance import failure_guidance


@pytest.mark.parametrize(("title", "error", "operation", "advice"), [
    ("Export Failed", "PermissionError: [Errno 13] Permission denied", "export", "permission"),
    ("Project Save Error", "[WinError 32] in use", "save", "Close"),
    ("Processing Error", "FileNotFoundError: sample.bdf", "processing", "drive"),
    ("Analysis", "MemoryError", "analysis", "memory"),
    ("Updater", "HTTP Error 403: Forbidden", "update", "access"),
    ("Stats-Ready Export Failed", "Traceback (most recent call last):\nKeyError: 'x'", "export", "folder"),
])
def test_guidance_explains_next_action(title, error, operation, advice):
    summary, recovery = failure_guidance(title, error)
    assert operation in summary
    assert advice in recovery
    assert error not in summary + recovery


def test_keep_specific_instructions_and_partial_save():
    assert failure_guidance("Settings", "Choose a value between 1 and 10.") is None
    lead = "Your changes were saved. Recalculate before using the results."
    assert failure_guidance("Review", lead + "\n\nPermissionError: denied") == (lead, "")
