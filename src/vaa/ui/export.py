"""Xuất nhật ký đã commit, kể cả khi camera đã ngắt kết nối."""
from PySide6.QtCore import QThread, Signal
from vaa.journal import Journal


class ExportWorker(QThread):
    result = Signal(str)

    def __init__(self, database, session_id, path, parent=None):
        super().__init__(parent)
        self.database, self.session_id, self.path = database, session_id, path

    def run(self):
        try:
            Journal.export_saved_session(self.database, self.session_id, self.path)
        except Exception as error:
            self.result.emit(f"Không xuất được nhật ký: {error}")
        else:
            self.result.emit("Đã xuất toàn bộ nhật ký của phiên đang hiển thị.")
