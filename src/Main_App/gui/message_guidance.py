"""Translate technical failures without changing ordinary instructions or decisions."""

from __future__ import annotations

import re

_DIAGNOSTIC = re.compile(
    r"Traceback \(most recent call last\)|\b[A-Za-z]+(?:Error|Exception)\b|"
    r"\[(?:WinError|Errno) \d+\]|object has no attribute|NoneType|"
    r"could not convert string to float|not enough values to unpack|"
    r"HTTP(?: Error)? [45]\d\d\b|No such file or directory|Permission denied|"
    r"Access is denied|No space left on device|not enough space on the disk|"
    r"being used by another process|No module named|DLL load failed|"
    r"Connection refused|Max retries exceeded|BadZipFile|"
    r"database is locked|Expecting value: line \d+|list index out of range"
)

_ACTIONS = (
    ("export", "export the results", "Check the selected results and the export folder."),
    ("save", "save the changes", "Check the destination folder before saving again."),
    ("updat", "complete the update", "Check for updates again before installing."),
    ("hardware", "apply the EEG hardware settings", "Check that the selected hardware matches the recording."),
    ("electrode", "apply the electrode list", "Check each name against the recording's channel list."),
    ("review", "complete the review", "Check the selected recording and your review choices."),
    ("processing", "finish processing", "Review the affected recordings before using these results."),
    ("analysis", "finish the analysis", "Check the selected conditions and participants."),
    ("settings", "apply these settings", "Check the values you entered."),
    ("scan", "check the files", "Check that the project folder is available."),
    ("project", "complete this project action", "Check that you can open the project folder."),
    ("recording", "read the recording", "Check the selected recording and its location."),
)


def failure_guidance(title: str, message: str) -> tuple[str, str] | None:
    """Return None to retain an existing human-readable message verbatim."""
    if not _DIAGNOSTIC.search(message):
        return None
    # Keep the effect of a partial operation visible, including any recovery steps.
    summary, divider, detail = message.partition("\n\n")
    if divider and not _DIAGNOSTIC.search(summary) and _DIAGNOSTIC.search(detail):
        return summary, ""
    action, advice = next(
        ((operation, step) for term, operation, step in _ACTIONS if term in title.casefold()),
        ("finish this action", "If this happens again, share the details with support."),
    )
    text = message.casefold()
    for markers, step in (
        (("winerror 32", "being used by another process", "database is locked"),
         "Another program may be using the file. Close any open copy and try again."),
        (("permissionerror", "permission denied", "access is denied", "winerror 5]"),
         "Access was denied. Close any open copy and check your permission to use this folder."),
        (("filenotfounderror", "no such file", "winerror 2]", "winerror 3]"),
         "A file or folder is missing. Check that the drive is connected and the files are still in the selected folder."),
        (("no space left", "not enough space", "errno 28]"),
         "There isn't enough free space. Free up space on the drive before trying again."),
        (("jsondecodeerror", "expecting value: line", "unicodedecodeerror", "badzipfile"),
         "The file couldn't be read. Check that you selected the right file and that the copy is complete."),
        (("no module named", "dll load failed", "importerror"),
         "A required part of Toolbox couldn't load. Restart Toolbox. If this continues, contact support."),
        (("http error 401", "http error 403", "http 401", "http 403"),
         "The service denied access. Check your account and ask the study administrator to confirm your access."),
        (("timeouterror", "timed out", "connection refused", "max retries exceeded", "connectionerror"),
         "Check the connection and try again when the service is available."),
        (("memoryerror",), "Close other programs to free memory, then try again."),
    ):
        if any(marker in text for marker in markers):
            advice = step
            break
    return f"Toolbox couldn't {action}.", advice
