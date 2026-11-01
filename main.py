"""Giao diện desktop; không truy cập camera, serial hay phần cứng."""
import sys
import csv
import io
from config_ui import Configuration
from vaa.config import DEFAULTS
from vaa.devices.workers import DeviceConnections
from pathlib import Path
from PySide6.QtCore import Qt, QTimer, QDateTime, QRectF, QPointF, QSize, QSaveFile, QIODevice
from PySide6.QtGui import QImage, QIcon, QColor, QFont, QFontDatabase, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QFrame, QLabel,
    QPushButton, QVBoxLayout, QHBoxLayout, QGridLayout, QComboBox, QTableWidget,
    QTableWidgetItem, QHeaderView, QAbstractItemView, QDialog, QSizePolicy, QFileDialog, QMessageBox)

ROOT = Path(__file__).resolve().parent
DEMO_DETECTIONS = [
    ("10:32:15", "Đỏ", 98.6),
    ("10:32:22", "Xanh dương", 97.2),
    ("10:32:30", "Vàng", 96.8),
    ("10:32:37", "Đỏ", 99.1),
    ("10:32:45", "Xanh dương", 98.3),
]


def confidence_text(value):
    return f"{value:.1f}%".replace(".", ",")


def label(text, name="", wrap=False):
    w = QLabel(text)
    w.setObjectName(name)
    w.setWordWrap(wrap)
    w.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
    return w


def svg_icon(name):
    return QIcon(str(ROOT / "assets" / "icons" / f"{name}.svg"))


def panel(title, subtitle="", icon=""):
    w = QFrame()
    w.setObjectName("panel")
    layout = QVBoxLayout(w)
    layout.setContentsMargins(16, 12, 16, 12)
    layout.setSpacing(8)
    if title:
        heading = QFrame()
        heading.setObjectName("panelHeading")
        row = QHBoxLayout(heading)
        row.setContentsMargins(0, 0, 0, 6)
        row.setSpacing(10)
        if icon:
            image = QLabel()
            image.setPixmap(svg_icon(icon).pixmap(21, 21))
            image.setFixedSize(25, 25)
            row.addWidget(image)
        row.addWidget(label(title, "section"), 1)
        layout.addWidget(heading)
    if subtitle:
        layout.addWidget(label(subtitle, "muted", True))
    return w, layout


class CameraPreview(QWidget):
    """Preview thật khi kết nối, hình minh họa trước khi chọn thiết bị."""
    def __init__(self):
        super().__init__()
        self.image = None
        self.source_state = "demo"
        self.roi = (35, 19, 30, 62)
        self.camera_index = 0
        self.preview_enabled = True
        self.setMinimumSize(360, 170)
        self.setAccessibleName("Khung camera minh họa với sản phẩm màu đỏ")

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#15263c"))
        if self.source_state != "demo":
            if self.image is not None and self.preview_enabled:
                fitted = self.image.scaled(self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
                left = (self.width() - fitted.width()) / 2
                top = (self.height() - fitted.height()) / 2
                p.drawImage(QPointF(left, top), fitted)
                x, y, width, height = self.roi
                p.setPen(QPen(QColor("#63cfb3"), 2, Qt.DashLine))
                p.drawRect(QRectF(left + x*fitted.width()/100, top + y*fitted.height()/100,
                                 width*fitted.width()/100, height*fitted.height()/100))
                text = "Camera trực tiếp · chưa bật nhận diện"
            else:
                text = "Đã ẩn hình camera" if not self.preview_enabled else "Đang mở camera…" if self.source_state == "opening" else "Camera chưa kết nối"
            p.setPen(QColor("#ffffff"))
            p.setFont(QFont("Inter", 10))
            p.drawText(QRectF(12, 8, self.width()-24, 26), Qt.AlignLeft | Qt.AlignVCenter, text)
            return
        scale = min(self.width() / 760, self.height() / 370)
        p.save()
        p.translate((self.width() - 760 * scale) / 2, (self.height() - 370 * scale) / 2)
        p.scale(scale, scale)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#15263c"))
        p.drawRoundedRect(QRectF(0, 0, 760, 370), 12, 12)
        if not self.preview_enabled:
            p.setPen(QColor("#e0e9f2"))
            p.setFont(QFont("Inter", 15))
            p.drawText(QRectF(0, 0, 760, 370), Qt.AlignCenter, "Đã tắt hình minh họa")
            p.restore()
            return
        x, y, width, height = self.roi
        roi = QRectF(x * 7.6, y * 3.7, width * 7.6, height * 3.7)
        p.setBrush(QColor("#253950"))
        p.drawPolygon(QPolygonF([QPointF(190, 0), QPointF(570, 0), QPointF(730, 370), QPointF(30, 370)]))
        p.setPen(QPen(QColor("#40556c"), 2))
        for y in range(10, 370, 28):
            x = 190 - y * .43
            p.drawLine(QPointF(x, y), QPointF(760-x, y))
        p.setPen(QPen(QColor("#8293a6"), 12))
        p.drawLine(175, 0, 15, 370)
        p.drawLine(585, 0, 745, 370)
        p.setPen(QPen(QColor("#63cfb3"), 2, Qt.DashLine))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(roi, 5, 5)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#b93544"))
        p.drawRoundedRect(QRectF(330, 150, 102, 100), 10, 10)
        p.setBrush(QColor("#ed6870"))
        p.drawPolygon(QPolygonF([QPointF(330,150), QPointF(380,125), QPointF(432,150), QPointF(380,177)]))
        p.setBrush(QColor("#d64756"))
        p.drawPolygon(QPolygonF([QPointF(330,150), QPointF(380,177), QPointF(380,250), QPointF(330,225)]))
        p.restore()
        offset_x = (self.width() - 760 * scale) / 2
        offset_y = (self.height() - 370 * scale) / 2
        caption_x = min(offset_x + roi.x() * scale, max(0, self.width() - 200))
        caption_y = min(offset_y + roi.y() * scale, max(0, self.height() - 28))
        caption = QRectF(caption_x, caption_y, 200, 28)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#a92d41"))
        p.drawRoundedRect(caption, 5, 5)
        p.setPen(QColor("#ffffff"))
        font = QFont("Inter")
        font.setPixelSize(12)
        font.setWeight(QFont.Medium)
        p.setFont(font)
        _, color, confidence = DEMO_DETECTIONS[0]
        p.drawText(caption.adjusted(10, 0, -10, 0), Qt.AlignVCenter,
                   f"{color}  |  {confidence_text(confidence)} · mẫu")
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#132236"))
        p.drawRoundedRect(QRectF(10, 8, 166, 25), 4, 4)
        p.setPen(QColor("#e0e9f2"))
        font.setPixelSize(11)
        p.setFont(font)
        p.drawText(QRectF(18, 8, 153, 25), Qt.AlignVCenter, f"Minh họa • Camera {self.camera_index}")


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("VAA • Hệ thống phân loại sản phẩm theo màu sắc")
        self.resize(1600, 900)
        self.setMinimumSize(1280, 800)
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(18, 12, 18, 12)
        outer.setSpacing(10)
        header_frame = QFrame()
        header_frame.setObjectName("appHeader")
        header = QHBoxLayout(header_frame)
        header.setContentsMargins(12, 6, 12, 6)
        logo = QLabel()
        logo.setObjectName("universityLogo")
        logo.setPixmap(QPixmap(str(ROOT / "assets" / "vaa-logo.png")).scaled(122, 60, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        logo.setFixedSize(132, 56)
        logo.setAlignment(Qt.AlignCenter)
        header.addWidget(logo)
        brand = QVBoxLayout()
        brand.addWidget(label("Học viện Hàng không Việt Nam", "brand"))
        brand.addWidget(label("Vietnam Aerospace University", "muted"))
        header.addLayout(brand)
        header.setSpacing(14)
        header.addSpacing(32)
        heading = QVBoxLayout()
        heading.addWidget(label("Phân loại sản phẩm theo màu sắc", "title", True))
        heading.addWidget(label("Giám sát và điều khiển · Camera & Arduino", "muted"))
        header.addLayout(heading, 1)
        self.clock = label("", "brand")
        header.addWidget(self.clock)
        self.status = label("●  Đang dừng\nBản xem trước", "badge")
        header.addWidget(self.status)
        outer.addWidget(header_frame)
        self.notice = label("Bản xem trước • Chưa sẵn sàng vận hành: chưa kết nối camera và Arduino.", "notice", True)
        outer.addWidget(self.notice)
        main = QHBoxLayout()
        main.setSpacing(12)
        left = QVBoxLayout()
        left.setSpacing(12)
        students, c = panel("Nhóm sinh viên thực hiện", icon="users")
        for name, student_id in [("Nguyễn Công Trường", "2331530083"), ("Ngô Thái Sơn", "2331530104")]:
            c.addSpacing(8)
            c.addWidget(label(name, "student"))
            c.addWidget(label("MSSV: " + student_id, "muted"))
        c.addStretch()
        left.addWidget(students, 3)
        teacher, c = panel("Giáo viên hướng dẫn", icon="graduation")
        teacher.setProperty("tone", "info")
        c.addStretch()
        c.addWidget(label("ThS. Triệu Văn Trung", "teacher", True))
        c.addStretch()
        left.addWidget(teacher, 2)
        project, c = panel("Thông tin đề tài", icon="file")
        for title, text in [("Tên đề tài", "Hệ thống phân loại sản phẩm theo màu sắc"), ("Công nghệ", "Camera, OpenCV, Arduino, PLC FX3U"), ("Thiết bị", "Camera, Arduino Uno, relay, PLC FX3U")]:
            c.addSpacing(8)
            c.addWidget(label(title, "fieldLabel"))
            c.addWidget(label(text, "", True))
        c.addStretch()
        left.addWidget(project, 4)
        main.addLayout(left, 25)
        right = QVBoxLayout()
        right.setSpacing(12)
        top = QHBoxLayout()
        top.setSpacing(12)
        camera, c = panel("Hình ảnh từ Camera", icon="camera")
        self.preview = CameraPreview()
        self.preview_toggle = QPushButton("Ẩn hình minh họa")
        self.preview_toggle.setObjectName("quiet")
        self.preview_toggle.clicked.connect(self.toggle_preview)
        c.addWidget(self.preview, 1)
        row = QHBoxLayout()
        self.detection_label = label("●  Đỏ · hình minh họa", "redText")
        row.addWidget(self.detection_label)
        row.addStretch()
        row.addWidget(self.preview_toggle)
        c.addLayout(row)
        top.addWidget(camera, 66)
        operation = QVBoxLayout()
        operation.setSpacing(12)
        controls, c = panel("Điều khiển vận hành", icon="sliders")
        controls.setMinimumHeight(154)
        buttons = QHBoxLayout()
        self.start = QPushButton("START")
        self.start.setObjectName("start")
        self.start.setIcon(svg_icon("play"))
        self.start.setIconSize(QSize(21, 21))
        self.stop = QPushButton("STOP")
        self.stop.setObjectName("stop")
        self.stop.setIcon(svg_icon("stop"))
        self.stop.setIconSize(QSize(20, 20))
        for button in (self.start, self.stop):
            button.setMinimumHeight(46)
            buttons.addWidget(button)
        c.addLayout(buttons)
        self.reset = QPushButton("Xóa bộ đếm")
        self.reset.setIcon(svg_icon("reset"))
        self.reset.setIconSize(QSize(18, 18))
        self.reset.setMinimumHeight(36)
        self.reset.setObjectName("quiet")
        c.addWidget(self.reset)
        self.start.clicked.connect(lambda: self.set_running(True))
        self.stop.clicked.connect(lambda: self.set_running(False))
        self.reset.clicked.connect(self.confirm_reset_counts)
        operation.addWidget(controls)
        devices, c = panel("Trạng thái thiết bị", icon="cpu")
        devices.setMinimumHeight(122)
        c.setSpacing(6)
        self.device_labels = {}
        for text in ("Camera", "Arduino Uno R3", "PLC FX3U"):
            row = QHBoxLayout()
            row.addWidget(label("○  " + text))
            row.addStretch()
            state = label("Chưa kết nối" if text != "PLC FX3U" else "Chưa có phản hồi", "connectionState")
            state.setToolTip(state.text())
            self.device_labels[text] = state
            row.addWidget(state)
            c.addLayout(row)
        c.addStretch()
        operation.addWidget(devices, 1)
        top.addLayout(operation, 34)
        right.addLayout(top, 6)
        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        stats, c = panel("Thống kê sản phẩm", icon="chart")
        cards = QHBoxLayout()
        cards.setSpacing(8)
        self.count_labels = []
        for name, number, color, bg in [("Đỏ", "12", "#b52f42", "#fff0f1"), ("Xanh dương", "8", "#2269a8", "#eaf3fd"), ("Vàng", "6", "#8b650a", "#fff7df"), ("Không rõ", "1", "#526176", "#edf1f6")]:
            card = QFrame()
            card.setStyleSheet(f"QFrame {{background:{bg};border:none;border-top:3px solid {color};border-radius:9px;}} QLabel {{color:{color};background:transparent;border:none;}}")
            col = QVBoxLayout(card)
            col.setContentsMargins(8, 8, 8, 8)
            col.setSpacing(2)
            cube = QLabel()
            cube_pixmap = svg_icon("cube").pixmap(24, 24)
            tint = QPainter(cube_pixmap)
            tint.setCompositionMode(QPainter.CompositionMode_SourceIn)
            tint.fillRect(cube_pixmap.rect(), QColor(color))
            tint.end()
            cube.setPixmap(cube_pixmap)
            cube.setAlignment(Qt.AlignCenter)
            col.addWidget(cube)
            name_label = label(name)
            name_label.setAlignment(Qt.AlignCenter)
            col.addWidget(name_label)
            value = label(number, "number")
            self.count_labels.append(value)
            value.setAlignment(Qt.AlignCenter)
            col.addWidget(value)
            cards.addWidget(card, 1)
        c.addLayout(cards, 1)
        total = QHBoxLayout()
        total.addWidget(label("Σ   Tổng cộng", "brand"))
        total.addStretch()
        self.total_count = label("27", "number")
        total.addWidget(self.total_count)
        c.addLayout(total)
        c.addWidget(label("Lượt nhận diện · số mẫu, chưa xác nhận phân loại", "muted", True))
        bottom.addWidget(stats, 48)
        log, c = panel("Nhật ký hoạt động", icon="list")
        self.table = QTableWidget(len(DEMO_DETECTIONS), 5)
        self.table.setHorizontalHeaderLabels(["STT", "Thời gian", "Màu sắc", "Confidence", "Kết quả"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.horizontalHeaderItem(0).setTextAlignment(Qt.AlignCenter)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        self.table.setColumnWidth(0, 40)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setMinimumHeight(164)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        for i, (time, color, confidence) in enumerate(DEMO_DETECTIONS):
            self.table.setRowHeight(i, 25)
            for j, value in enumerate([str(i+1), time, color, confidence_text(confidence), "Minh họa"]):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignCenter if j == 0 else Qt.AlignLeft | Qt.AlignVCenter)
                self.table.setItem(i, j, item)
        for i, name in enumerate(["red", "blue", "yellow", "red", "blue"]):
            self.table.item(i, 2).setIcon(svg_icon(name))
        c.addWidget(self.table, 1)
        log_actions = QHBoxLayout()
        log_actions.addWidget(label("Chưa nhận dữ liệu từ hệ thống", "muted"), 1)
        self.export = QPushButton("Xuất CSV")
        self.export.setIcon(svg_icon("file"))
        self.export.clicked.connect(self.choose_export)
        log_actions.addWidget(self.export)
        c.addLayout(log_actions)
        bottom.addWidget(log, 52)
        right.addLayout(bottom, 4)
        main.addLayout(right, 75)
        dashboard = QWidget()
        dashboard.setLayout(main)
        main.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(dashboard, 1)
        footer, f = panel("")
        row = QHBoxLayout()
        row.addWidget(label("Arduino Uno", "brand"))
        self.connection_summary = label("Chưa chọn cổng · Camera 0", "muted")
        row.addWidget(self.connection_summary)
        configure = QPushButton("Cấu hình hệ thống")
        configure.setObjectName("primary")
        settings_icon = svg_icon("sliders").pixmap(20, 20)
        paint = QPainter(settings_icon)
        paint.setCompositionMode(QPainter.CompositionMode_SourceIn)
        paint.fillRect(settings_icon.rect(), Qt.white)
        paint.end()
        configure.setIcon(QIcon(settings_icon))
        configure.clicked.connect(self.open_configuration)
        row.addWidget(configure)
        row.addStretch()
        self.usb_state = label("Chưa kết nối Arduino", "connectionState")
        row.addWidget(self.usb_state)
        f.addLayout(row)
        outer.addWidget(footer)
        self.configuration_dialog = QDialog(self)
        self.configuration_dialog.setWindowTitle("Cấu hình hệ thống · VAA")
        self.configuration_dialog.resize(1120, 780)
        self.configuration_dialog.setMinimumSize(1050, 780)
        dialog_layout = QVBoxLayout(self.configuration_dialog)
        dialog_layout.setContentsMargins(18, 12, 18, 12)
        self.configuration = Configuration()
        self.configuration.applied.connect(self.apply_configuration)
        dialog_layout.addWidget(self.configuration)
        self.configuration.close_requested.connect(self.configuration_dialog.close)
        self.connections = DeviceConnections(self)
        self.connections.status.connect(self.device_status)
        self.configuration.connect_requested.connect(self.connect_devices)
        self.configuration.disconnect_requested.connect(self.connections.disconnect)
        self.frame_timer = QTimer(self)
        self.frame_timer.timeout.connect(self.update_camera_frame)
        self.frame_timer.start(33)
        self.closing = False
        self.real_camera_mode = False
        self.applied_config = dict(DEFAULTS)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_clock)
        self.timer.start(1000)
        self.update_clock()

    def open_configuration(self):
        self.configuration.refresh_devices()
        self.configuration_dialog.show()
        self.configuration_dialog.raise_()
        self.configuration_dialog.activateWindow()

    def update_clock(self):
        self.clock.setText(QDateTime.currentDateTime().toString("dd/MM/yyyy\nHH:mm:ss"))

    def set_running(self, running):
        if self.real_camera_mode:
            self.notice.setText("Camera đang xem trực tiếp. Chưa nối xử lý nhận diện thời gian thực hoặc điều khiển PLC.")
            return
        self.start.setEnabled(not running)
        self.stop.setEnabled(True)
        self.status.setText("●  Đang chạy\nMinh họa" if running else "●  Đang dừng\nBản xem trước")
        self.notice.setText("Đang chạy minh họa • Không phát tín hiệu tới phần cứng." if running else
                            "Đã dừng minh họa • Chưa kết nối camera và Arduino.")

    def toggle_preview(self):
        self.preview.preview_enabled = not self.preview.preview_enabled
        kind = "camera" if self.real_camera_mode else "hình minh họa"
        self.preview_toggle.setText(("Ẩn " if self.preview.preview_enabled else "Hiện ") + kind)
        self.preview.update()

    def apply_configuration(self, values):
        self.applied_config = values.copy()
        self.preview.roi = tuple(values[key] for key in ("x", "y", "width", "height"))
        self.preview.camera_index = values["camera"]
        self.preview.update()
        port = values["port"] or "Chưa chọn cổng"
        camera = next((item.name.split(" · ")[0] for item in self.configuration.cameras if item.identity == values["camera_identity"]), "Chưa chọn camera")
        self.connection_summary.setText(f"Đã chọn: {port} · {camera}")
        self.notice.setText("Đã cập nhật cấu hình. Nhấn Kết nối để mở hoặc đổi thiết bị đã chọn.")

    def connect_devices(self, values):
        try:
            self.connections.configure(values, self.configuration.cameras, self.configuration.ports)
        except ValueError as error:
            self.notice.setText(str(error))

    def device_status(self, kind, state, text):
        target = self.device_labels["Camera" if kind == "camera" else "Arduino Uno R3"]
        short = {"opening": "Đang mở…", "error": "Lỗi kết nối", "closed": "Chưa kết nối"}.get(state)
        if short is None:
            short = "Đang xem trực tiếp" if kind == "camera" else "USB mở · chưa xác nhận"
        target.setText(short)
        target.setToolTip(text)
        if kind == "camera":
            self.real_camera_mode = True
            self.preview.source_state = state
            self.preview.image = None
            self.preview.update()
            self.detection_label.setText("Chưa bật nhận diện")
            self.preview_toggle.setText("Ẩn camera" if self.preview.preview_enabled else "Hiện camera")
            self.start.setEnabled(False)
            self.stop.setEnabled(False)
            for value in self.count_labels:
                value.setText("0")
            self.total_count.setText("0")
            self.table.setRowCount(0)
            self.status.setText("Camera trực tiếp" if state == "open" else "Chưa sẵn sàng")
        else:
            self.usb_state.setText(short)
            self.usb_state.setToolTip(text)
        self.notice.setText(text)
        self.configuration.message.setText(text)

    def update_camera_frame(self):
        frame = self.connections.take_frame()
        if frame is not None:
            height, width = frame.shape[:2]
            self.preview.image = QImage(frame.data, width, height, frame.strides[0], QImage.Format_BGR888).copy()
            self.preview.update()
        if self.closing and not self.connections.busy() and not (self.configuration.scan_worker and self.configuration.scan_worker.isRunning()):
            self.close()

    def closeEvent(self, event):
        self.closing = True
        self.configuration.refresh.setEnabled(False)
        self.configuration.connect_button.setEnabled(False)
        self.configuration_dialog.close()
        self.connections.disconnect()
        if self.connections.busy() or (self.configuration.scan_worker and self.configuration.scan_worker.isRunning()):
            self.notice.setText("Đang đóng thiết bị…")
            event.ignore()
            return
        self.connections.timer.stop()
        self.frame_timer.stop()
        event.accept()

    def confirm_reset_counts(self):
        answer = QMessageBox.question(self, "Xóa bộ đếm", "Đưa các bộ đếm về 0? Nhật ký được giữ nguyên.",
                                      QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer == QMessageBox.Yes:
            self.reset_counts()

    def reset_counts(self):
        for value in self.count_labels:
            value.setText("0")
        self.total_count.setText("0")
        self.notice.setText("Đã xóa bộ đếm minh họa. Nhật ký được giữ nguyên.")

    def choose_export(self):
        path, _ = QFileDialog.getSaveFileName(self, "Xuất nhật ký minh họa", "nhat-ky.csv", "CSV (*.csv)")
        if not path:
            return
        try:
            self.export_csv(path)
        except OSError as error:
            QMessageBox.warning(self, "Không xuất được nhật ký", str(error))
            return
        self.notice.setText("Đã xuất nhật ký CSV (dữ liệu minh họa).")

    def export_csv(self, path):
        content = io.StringIO(newline="")
        writer = csv.writer(content)
        writer.writerow([self.table.horizontalHeaderItem(col).text() for col in range(self.table.columnCount())])
        for row in range(self.table.rowCount()):
            writer.writerow([self.table.item(row, col).text() for col in range(self.table.columnCount())])
        data = content.getvalue().encode("utf-8-sig")
        output = QSaveFile(str(path))
        if not output.open(QIODevice.WriteOnly):
            raise OSError(output.errorString())
        if output.write(data) != len(data):
            output.cancelWriting()
            raise OSError("Không ghi đủ dữ liệu nhật ký.")
        if not output.commit():
            raise OSError(output.errorString())


STYLE = """
QWidget {font-family: "Inter"; font-size:14px; font-weight:400; color:#334155; background:#f3f5f9;}
QFrame#appHeader {background:white; border:1px solid #e0e6ef; border-radius:12px;}
QFrame#panel {background:#ffffff; border:1px solid #dce4ef; border-radius:12px;}
QFrame#panel[tone="info"] {background:#173f5e; border-color:#173f5e;}
QFrame#panel[tone="info"] QLabel#section {color:#dce9f2;}
QFrame#panel[tone="info"] QLabel#teacher {color:#ffffff;}
QFrame#panel[tone="info"] QFrame#panelHeading {border-bottom-color:#35566e;}
QFrame#panelHeading {background:transparent; border:none; border-bottom:1px solid #e5ecf3; border-radius:0;}
QLabel {background:transparent; border:none;}
QLabel#title {font-size:24px; font-weight:600; color:#123654;}
QLabel#section {font-size:15px; font-weight:600; color:#183d5b;}
QLabel#student {font-size:17px; font-weight:500; color:#223b51;}
QLabel#teacher {font-size:21px; font-weight:600; color:#145978;}
QLabel#brand {font-size:14px; font-weight:600; color:#22476d;}
QLabel#fieldLabel {color:#526479; font-size:12px; font-weight:600;}
QLabel#muted {color:#64748b; font-size:13px;}
QLabel#connectionState {background:#f1f4f8; color:#617287; padding:2px 8px; border-radius:5px; font-size:12px;}
QLabel#badge {color:#526780; background:#edf2f7; border-radius:8px; padding:8px 12px; font-size:13px; font-weight:500;}
QLabel#redText {color:#b83648; font-weight:500;}
QLabel#number {font-size:34px; font-weight:600;}
QPushButton {background:#edf3fb; color:#244b78; border:1px solid #d6e2f0; border-radius:8px; padding:7px 14px; font-size:14px; font-weight:600;}
QPushButton:hover {background:#e0eaf7; border-color:#aec7e5;}
QPushButton:pressed {background:#cfdff1;}
QPushButton:focus, QComboBox:focus {border:2px solid #3875c8;}
QPushButton#start {background:#15805b; color:#ffffff; border:1px solid #15805b; font-size:16px;}
QPushButton#start:hover {background:#106b46;}
QPushButton#stop {background:#ca4357; color:#ffffff; border:1px solid #ca4357; font-size:16px;}
QPushButton#stop:hover {background:#b53140;}
QPushButton:disabled, QPushButton#start:disabled {background:#edf1f5; color:#8794a6; border:1px solid #e0e6ee;}
QComboBox {background:#f8fafd; color:#334155; border:1px solid #d6deea; border-radius:6px; padding:0 28px 0 10px;}
QComboBox QLineEdit, QSpinBox QLineEdit {background:transparent; border:none; padding:0; margin:0; color:#334155;}
QComboBox::drop-down {border:none; width:25px;}
QComboBox::down-arrow {image:url("assets/icons/chevron-down.svg"); width:14px; height:14px;}
QTableWidget {background:#ffffff; alternate-background-color:#f6f8fc; border:none; selection-background-color:#e2edfb; selection-color:#17385e; font-size:13px;}
QHeaderView::section {background:#edf3fa; color:#526983; border:none; padding:6px; font-size:12px; font-weight:600;}
QTableWidget::item {padding:4px 6px; border-bottom:1px solid #edf1f7;}
QLabel#notice {background:#eaf0f6; color:#46617a; border:1px solid #dde6ef; border-radius:8px; padding:8px 12px; font-size:13px;}
QFrame#settingsCard {background:white; border:1px solid #dce4ef; border-radius:10px;}
QLabel#settingsTitle {font-size:16px; font-weight:600; color:#183d5b;}
QSpinBox {background:#f8fafd; color:#334155; border:1px solid #d6deea; border-radius:6px; padding:0 24px 0 10px; min-width:60px;}
QSpinBox::up-button {subcontrol-origin:border; subcontrol-position:top right; width:22px; border:none;}
QSpinBox::down-button {subcontrol-origin:border; subcontrol-position:bottom right; width:22px; border:none;}
QSpinBox::up-arrow {image:url("assets/icons/chevron-up.svg"); width:11px; height:11px;}
QSpinBox::down-arrow {image:url("assets/icons/chevron-down.svg"); width:11px; height:11px;}
QSpinBox:focus {border:2px solid #3875c8;}
QPushButton#primary {background:#245e87; color:white; border-color:#245e87;}
QPushButton#primary:hover {background:#1a496b;}
QPushButton#quiet {background:#f7f9fc; color:#52677d; border-color:#e0e6ee; font-size:13px;}
QScrollBar:vertical {background:#f3f5f9; width:7px; margin:0;}
QScrollBar::handle:vertical {background:#c3cfde; min-height:25px; border-radius:3px;}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {height:0;}
"""


def create_app():
    app = QApplication.instance() or QApplication(sys.argv)
    for font_file in sorted((ROOT / "assets" / "fonts").glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(font_file))
    app.setFont(QFont("Inter", 10))
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE.replace("assets/icons/", (ROOT / "assets" / "icons").as_posix() + "/"))
    return app


if __name__ == "__main__":
    app = create_app()
    window = Window()
    window.show()
    sys.exit(app.exec())
