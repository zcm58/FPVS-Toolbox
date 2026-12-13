"""Keep diagnostic output behind Show Details on informational popups."""

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from Main_App.gui.message_guidance import failure_guidance


class MessageGuidance(QObject):
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        # Polish precedes the native message box's first size calculation.
        if isinstance(watched, QMessageBox) and event.type() == QEvent.Type.Polish:
            self.explain(watched)
        return False

    @staticmethod
    def explain(box: QMessageBox) -> None:
        if box.icon() not in (QMessageBox.Critical, QMessageBox.Warning, QMessageBox.Information):
            return
        # Never change a decision, a custom action or a multi-part summary.
        if box.informativeText() or box.property("fpvs_explained"):
            return
        if not box.buttons() or any(
            box.standardButton(button) not in (QMessageBox.Ok, QMessageBox.Close)
            for button in box.buttons()
        ):
            return
        original = box.text()
        guidance = failure_guidance(box.windowTitle(), original)
        if guidance is None:
            return
        box.setProperty("fpvs_explained", True)
        box.setTextFormat(Qt.PlainText)
        box.setText(guidance[0])
        box.setInformativeText(guidance[1])
        box.setDetailedText("\n\n".join(filter(None, (original, box.detailedText()))))


def install_message_guidance() -> None:
    app = QApplication.instance()
    if app is not None and not app.property("fpvs_message_guidance"):
        app.installEventFilter(MessageGuidance(app))
        app.setProperty("fpvs_message_guidance", True)
