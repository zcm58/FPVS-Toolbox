from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from Main_App.gui.studio_cohort_review import StudioCohortReview
from Main_App.projects.studio_cohort import ReviewRow, StudyReview


def test_partial_condition_evidence_can_be_reviewed_and_deferred(qtbot, tmp_path):
    visit = {"visit_id": "partial", "participant_number": "003", "participant_session_number": 2,
             "setup_id": "incomplete", "runs": [{"condition_name": "Words"}, None, {"condition_name": None}]}
    row = ReviewRow(visit, {}, (), "exception", "new", "Incomplete or unverified as-run evidence")
    study = SimpleNamespace(project_title="Study", provenance={"setups": {"incomplete": {"toolbox": None}}})
    dialog = StudioCohortReview(study, StudyReview((row,), {}, {}, tmp_path, None, {}))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert "Conditions in order: Words, unavailable, unavailable" in dialog.details[0]
    choice = dialog.decisions["partial"]
    choice.setCurrentIndex(choice.findText("Awaiting EEG"))
    dialog._apply()
    assert dialog.result() == QDialog.Accepted


def test_manual_version_and_reason_are_shown_without_enabling_eeg_matching(qtbot, tmp_path):
    from PySide6.QtWidgets import QPlainTextEdit

    visit = {
        "visit_id": "partial", "participant_number": "003", "participant_session_number": 2,
        "manual_version_assignment": {
            "version_label": "Version 1 — Recognition pilot", "reason": "Verified in the log <A>",
        },
    }
    row = ReviewRow(visit, {}, (), "exception", "new", "Incomplete or unverified as-run evidence")
    study = SimpleNamespace(project_title="Study")
    dialog = StudioCohortReview(study, StudyReview((row,), {}, {}, tmp_path, None, {}))
    qtbot.addWidget(dialog)
    dialog.resize(720, 450)
    dialog.show()
    qtbot.waitExposed(dialog)
    item = dialog.table.item(0, 2)
    assert item.text() == "Manually assigned · Version 1 — Recognition pilot"
    assert "Verified in the log &lt;A&gt;" in item.toolTip()
    assert "Verified in the log <A>" in dialog.findChild(QPlainTextEdit).toPlainText()
    assert dialog.decisions["partial"].findText("Choose another EEG recording…") == -1


def test_unreadable_recording_keeps_its_own_details_with_or_without_omissions(qtbot, tmp_path):
    from PySide6.QtWidgets import QPlainTextEdit

    visit = {"visit_id": "new", "participant_number": "002", "participant_session_number": 1}
    row = ReviewRow(visit, {}, ("P002.bdf",), "clear", "new", "")
    previous = {"participant_number": "001", "participant_session_number": 1,
                "manual_version_assignment": {"version_label": "Pilot", "reason": "Earlier session"}}
    for omitted in ({}, {"previous": previous}):
        review = StudyReview((row,), {"P002.bdf": {}}, omitted, tmp_path, None, {},
                             unreadable={"P003.vhdr": "Missing signal file"})
        dialog = StudioCohortReview(SimpleNamespace(project_title="Study"), review)
        qtbot.addWidget(dialog)
        dialog.show()
        qtbot.waitExposed(dialog)
        detail = dialog.findChild(QPlainTextEdit)
        if omitted:
            assert "Earlier session" in detail.toPlainText()
            dialog.table.setCurrentCell(2, 4)
        assert detail.toPlainText() == "Missing signal file"
        dialog.close()


def test_long_visit_details_scroll_without_displacing_the_roster_or_actions(qtbot, tmp_path):
    from PySide6.QtWidgets import QPlainTextEdit, QPushButton

    visits = [
        {"visit_id": "one", "participant_number": "007", "participant_session_number": 1,
         "protocol_version_id": "version-one",
         "runs": [{"condition_name": f"Familiar faces with a long condition name {i}"} for i in range(96)]},
        {"visit_id": "two", "participant_number": "007", "participant_session_number": 2,
         "protocol_version_id": "version-two", "runs": [{"condition_name": "Words"}]},
    ]
    rows = tuple(ReviewRow(v, {}, (), "exception", "new", "Incomplete visit") for v in visits)
    study = SimpleNamespace(project_title="Synthetic study")
    dialog = StudioCohortReview(study, StudyReview(rows, {}, {}, tmp_path, None, {}))
    qtbot.addWidget(dialog)
    dialog.resize(720, 450)
    dialog.show()
    qtbot.waitExposed(dialog)
    submit = next(b for b in dialog.findChildren(QPushButton) if b.text() == "Apply review")
    qtbot.mouseClick(submit, Qt.LeftButton)
    assert dialog.height() <= 450 and dialog.width() <= 720
    assert dialog.table.viewport().height() >= dialog.table.rowHeight(0)
    assert dialog.rect().contains(submit.rect().translated(submit.mapTo(dialog, submit.rect().topLeft())))
    detail = dialog.findChild(QPlainTextEdit)
    assert detail is not None and detail.isReadOnly() and detail.accessibleName()
    assert "name 95" in detail.toPlainText()
    detail.verticalScrollBar().setValue(detail.verticalScrollBar().maximum())
    assert detail.verticalScrollBar().value() > 0
    dialog.table.setCurrentCell(1, 4)
    assert "Words" in detail.toPlainText() and detail.verticalScrollBar().value() == 0


def test_saved_rate_conflict_needs_a_separate_recording_choice(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QPlainTextEdit

    rows = tuple(
        ReviewRow({"visit_id": name, "participant_number": name, "participant_session_number": 1,
                   "recording": {"selected_backend": "brainproducts_triggerbox",
                                 "brainproducts_sampling_rate_hz": 1000}},
                  {}, (name,), status, "new", "")
        for name, status in (("A.vhdr", "check_rate"), ("B.vhdr", "clear"))
    )
    rates = {"A.vhdr": 500, "B.vhdr": 1000, "extra.vhdr": 250}
    review = StudyReview(rows, {name: {} for name in rates}, {}, tmp_path, None, {}, sampling_rates=rates)
    dialog = StudioCohortReview(SimpleNamespace(project_title="Study"), review)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog.bulk.click()
    assert dialog.decisions["B.vhdr"].currentData() == ("matched", "B.vhdr")
    choice = dialog.decisions["A.vhdr"]
    assert choice.currentData() is None
    assert "500 Hz" in dialog.findChild(QPlainTextEdit).toPlainText()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(tmp_path / "extra.vhdr"), ""))
    choice.setCurrentIndex(choice.findData("choose_file"))
    choice.activated.emit(choice.currentIndex())
    assert choice.currentData() == ("matched", "extra.vhdr")
    assert "250 Hz" in dialog.feedback.text() and "1000 Hz" in dialog.feedback.text()


def test_clear_visit_with_non_nominal_timing_stays_visible_during_review(qtbot, tmp_path):
    from PySide6.QtWidgets import QPlainTextEdit

    from Main_App.projects.studio_cohort import review_study
    from tests.project_io.test_studio_cohort import _set_visit_grid, make_source, write_source

    source = make_source()
    _set_visit_grid(source, 0, 60.02, 10)
    _set_visit_grid(source, 1, 60, 10)
    for name in ("P001.bdf", "P002.bdf"):
        (tmp_path / name).write_bytes(name.encode())
    imported = write_source(tmp_path, source)
    review = review_study(imported, tmp_path)
    assert [r.status for r in review.rows] == ["clear", "clear", "missing"]
    dialog = StudioCohortReview(imported, review)
    qtbot.addWidget(dialog)
    dialog.resize(720, 450)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert not dialog.table.isRowHidden(0) and dialog.table.isRowHidden(1)
    assert "timing" in dialog.table.item(0, 3).text().lower()
    dialog.table.setCurrentCell(0, 4)
    info = dialog.findChild(QPlainTextEdit).toPlainText()
    assert "6.002 Hz" in info and "1.2004 Hz" in info and "FFT" in info and "1.2 Hz" in info
    assert dialog.decisions["exec-1"].currentData() is None
    assert dialog.table.horizontalScrollBar().maximum() == 0


def test_cancel_or_invalid_recording_selection_preserves_the_previous_decision(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    visit = {"visit_id": "one", "participant_number": "007", "participant_session_number": 1,
             "protocol_version_id": "version-one"}
    row = ReviewRow(visit, {}, ("P007.bdf",), "ambiguous", "new", "")
    files = {"P007.bdf": {}, "alternate.bdf": {}}
    review = StudyReview((row,), files, {}, tmp_path, None, {})
    dialog = StudioCohortReview(SimpleNamespace(project_title="Synthetic study"), review)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    choice = dialog.decisions["one"]

    def select_file(path):
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (path, ""))
        choice.setCurrentIndex(choice.findData("choose_file"))
        choice.activated.emit(choice.currentIndex())

    for selected in ("Awaiting EEG", "P007.bdf"):
        choice.setCurrentIndex(choice.findText(selected))
        previous = choice.currentData()
        select_file("")
        assert choice.currentData() == previous
        select_file(str(tmp_path.parent / "outside.bdf"))
        assert choice.currentData() == previous and dialog.feedback.text()
    select_file(str(tmp_path / "alternate.bdf"))
    assert choice.currentData() == ("matched", "alternate.bdf")
    select_file("")
    assert choice.currentData() == ("matched", "alternate.bdf")


def test_archived_result_is_verified_before_desktop_dispatch(qtbot, tmp_path, monkeypatch):
    from hashlib import sha256
    from openpyxl import Workbook
    from PySide6.QtWidgets import QPushButton
    from Main_App.gui import open_paths
    from Main_App.gui import studio_cohort_review

    visit = {"visit_id": "visit1", "participant_number": "001", "participant_session_number": 1,
             "protocol_version_id": "version-one"}
    row = ReviewRow(visit, {}, (), "missing", "new", "")
    prior = {"roster_sequence": 1, "visits": {}, "versions": ["version-one"],
             "previous_result": ".fpvs_imports/studio/prior-results/notes.txt"}
    review = StudyReview((row,), {}, {}, tmp_path, None, {"history": [prior]})
    window = StudioCohortReview(SimpleNamespace(project_title="Study"), review, project_root=tmp_path)
    qtbot.addWidget(window)
    launched = []
    def open_verified(path):
        launched.append(path)
        return True

    monkeypatch.setattr(open_paths, "open_path_in_file_manager", open_verified)
    monkeypatch.setattr(studio_cohort_review, "run_source_registration_work", lambda _, work, label: work())
    button = next(button for button in window.findChildren(QPushButton) if button.text() == "Open previous Excel result")
    button.click()
    assert not launched
    assert "invalid workbook path" in window.feedback.text()
    relative = f".fpvs_imports/studio/prior-results/{'a' * 64}.xlsx"
    archive = tmp_path / relative
    archive.parent.mkdir(parents=True)
    Workbook().save(archive)
    prior.update(previous_result=relative, previous_result_sha256=sha256(archive.read_bytes()).hexdigest())
    button.click()
    assert launched == [archive]


def test_exception_first_and_full_roster_with_one_explicit_bulk_confirmation(qtbot, tmp_path):
    rows = []
    files = {}
    for number in range(1, 31):
        name = f"P{number:03}.bdf"
        files[name] = (128, number)
        visit = {"visit_id": str(number), "participant_number": str(number),
                 "participant_session_number": 1, "protocol_version_id": "version-one",
                 "protocol_change_reason": "Replaced low-luminance stimuli after the contributing lab's calibration review."}
        rows.append(ReviewRow(visit, {}, (name,), "ambiguous" if number == 30 else "clear", "new", ""))
    review = StudyReview(tuple(rows), files, {}, tmp_path, None, {})
    window = StudioCohortReview(SimpleNamespace(project_title="Example study"), review)
    qtbot.addWidget(window)
    window.resize(720, 450)
    window.show()
    qtbot.waitExposed(window)
    assert "29 clear" in window.summary.text() and "1 ambiguous" in window.summary.text()
    assert window.table.currentRow() == 29
    assert window.table.isRowHidden(0) and not window.table.isRowHidden(29)
    assert window.table.horizontalScrollBar().maximum() == 0
    assert window.decisions["30"].accessibleName() == "Recording for 30, visit 1"
    qtbot.mouseClick(window.full, Qt.LeftButton)
    assert not window.table.isRowHidden(0)
    window.table.setCurrentCell(0, 4)
    qtbot.mouseClick(window.full, Qt.LeftButton)
    assert window.table.currentRow() == 29
    assert all(combo.currentData() is None for combo in window.decisions.values())
    qtbot.mouseClick(window.bulk, Qt.LeftButton)
    assert tuple(window.decisions["1"].currentData()) == ("matched", "P001.bdf")
    assert window.decisions["30"].currentData() is None
    window._apply()
    assert window.isVisible()
    choice = window.decisions["30"]
    choice.setCurrentIndex(choice.findText("Awaiting EEG"))
    window._apply()
    assert window.result() == QDialog.Accepted


def test_mixing_versions_names_affected_visits_and_risk_at_each_confirmation(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    versions = ["alpha-version", "beta-version"]
    rows = []
    files = {}
    for num, version in enumerate(versions, 1):
        name = f"P{num}.bdf"
        visit = {"visit_id": str(num), "participant_number": f"P{num}", "participant_session_number": 1,
                 "protocol_version_id": version, "setup_id": "setup"}
        rows.append(ReviewRow(visit, {}, (name,), "clear", "new", ""))
        files[name] = (128, num)
    study = SimpleNamespace(project_title="Mixed experiment", provenance={
        "setups": {"setup": {"protocol": {"base_hz": 6, "oddball_every_n": 5},
                             "toolbox": {"event_map": {"Faces": 2, "Objects": 4}}}}})
    dialog = StudioCohortReview(study, StudyReview(tuple(rows), files, {}, tmp_path, None, {}))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert dialog.selected_versions() == [versions[0]]
    qtbot.mouseClick(dialog.bulk, Qt.LeftButton)
    dialog.versions.item(1).setCheckState(Qt.Checked)
    prompts = []
    def answer(_dialog, title, message, *_):
        prompts.append((title, message))
        return QMessageBox.No if len(prompts) == 2 else QMessageBox.Yes
    monkeypatch.setattr(QMessageBox, "question", answer)
    monkeypatch.setattr(QMessageBox, "warning", answer)
    dialog._apply()
    assert dialog.isVisible() and not dialog.warnings
    assert len(prompts) == 2 and prompts[0][0] != prompts[1][0]
    assert "Trigger codes: Faces 2, Objects 4" in prompts[0][1]
    for _, message in prompts:
        assert "may not be comparable" in message and "P1 visit 1" in message and "P2 visit 1" in message
    dialog._apply()
    assert dialog.result() == QDialog.Accepted and dialog.warnings == (True, True)


def test_share_dialog_only_transfers_after_click_and_holds_close(qtbot, tmp_path, monkeypatch):
    from functools import partial
    from threading import Event
    from Main_App.gui import reporting_dialog

    started, finish = Event(), Event()
    calls = []

    def deliver(action, root, *, expected_scope, retry=False):
        calls.append((action, root, expected_scope, retry))
        started.set()
        finish.wait(timeout=5)
        return "delivered"

    monkeypatch.setattr(reporting_dialog, "publish_current", partial(deliver, "share"))
    monkeypatch.setattr(reporting_dialog, "deliver_pending", partial(deliver, "retry"))
    scope = {"study_id": "synthetic", "experiment_id": "faces", "experiment_version": "1.0", "protocol_sha256": "2" * 64}
    displayed = dict(scope)
    dialog = reporting_dialog.ResultsSharingDialog(
        SimpleNamespace(project_root=tmp_path, name="Faces"), scope, None
    )
    scope["experiment_version"] = "2.0"
    qtbot.addWidget(dialog)
    dialog.show()
    assert not started.is_set()
    qtbot.mouseClick(dialog.publish_button, Qt.LeftButton)
    try:
        qtbot.waitUntil(started.is_set)
        dialog.reject()
        assert dialog.isVisible() and not dialog.retry_button.isEnabled()
    finally:
        finish.set()
    qtbot.waitUntil(lambda: dialog.thread is None)
    assert dialog.retry_button.isEnabled() and "accepted" in dialog.status.text()
    qtbot.mouseClick(dialog.retry_button, Qt.LeftButton)
    qtbot.waitUntil(lambda: len(calls) == 2 and dialog.thread is None)
    assert calls == [("share", tmp_path, displayed, False), ("retry", tmp_path, displayed, True)]
    dialog.reject()
    assert not dialog.isVisible()
