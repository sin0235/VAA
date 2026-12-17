"""Giám sát camera, lượt nhận dạng và I/O của Arduino."""
import sys
import os
import logging
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

if "--debug" in sys.argv:
    os.environ.setdefault("OPENCV_LOG_LEVEL", "DEBUG")
    os.environ.setdefault("OPENCV_VIDEOIO_DEBUG", "1")
from datetime import datetime
from config_ui import Configuration
from vaa.config import SORT_MODES
from vaa.devices.workers import DeviceConnections
from vaa.ui.export import ExportWorker
from vaa.diagnostics import configure_logging, install_exception_hooks
from PySide6.QtCore import Qt, QTimer, QDateTime, QRectF, QPointF, QSize
from PySide6.QtGui import QImage, QIcon, QColor, QFont, QFontDatabase, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QFrame, QLabel,
    QPushButton, QVBoxLayout, QHBoxLayout, QGridLayout, QComboBox, QTableWidget,
    QTableWidgetItem, QHeaderView, QAbstractItemView, QDialog, QSizePolicy, QFileDialog, QMessageBox)

TEST_CAMERA_TIP = "Xem màu/confidence từ camera; không cần cảm biến, không ghi lượt hoặc gửi relay. Ngắt Arduino trước."
log = logging.getLogger("vaa.ui")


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
    """Chỉ hiển thị frame và kết quả thật; không có ảnh thay thế."""
    def __init__(self):
        super().__init__()
        self.image = None
        self.detection = None
        self.source_state = "closed"
        self.roi = (35, 15, 30, 62)
        self.preview_enabled = True
        self.setMinimumSize(360, 170)
        self.setAccessibleName("Hình ảnh camera và vùng nhận diện")

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#15263c"))
        if self.image is None or not self.preview_enabled:
            text = "Đã ẩn camera" if self.image is not None else "Đang mở camera…" if self.source_state == "opening" else "Camera chưa kết nối"
            p.setPen(QColor("#aebed0"))
            p.drawText(self.rect(), Qt.AlignCenter, text)
            return
        fitted = self.image.scaled(self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        left, top = (self.width()-fitted.width())/2, (self.height()-fitted.height())/2
        p.drawImage(QPointF(left, top), fitted)
        x, y, width, height = self.roi
        p.setPen(QPen(QColor("#63cfb3"), 2, Qt.DashLine))
        p.drawRect(QRectF(left+x*fitted.width()/100, top+y*fitted.height()/100,
                         width*fitted.width()/100, height*fitted.height()/100))
        if self.detection is not None and self.detection.regions:
            sx, sy = fitted.width()/self.image.width(), fitted.height()/self.image.height()
            p.setPen(QPen(QColor("#e8ac50"), 2, Qt.DashLine))
            for x, y, width, height in self.detection.regions:
                p.drawRect(QRectF(left+x*sx, top+y*sy, width*sx, height*sy))
        if self.detection is not None and self.detection.label is not None and self.detection.bbox is not None:
            x, y, width, height = self.detection.bbox
            sx, sy = fitted.width()/self.image.width(), fitted.height()/self.image.height()
            box = QRectF(left+x*sx, top+y*sy, width*sx, height*sy)
            color = {"Đỏ":"#c83d52", "Xanh dương":"#236ba8", "Vàng":"#906800"}.get(self.detection.label,"#526176")
            p.setPen(QPen(QColor(color), 2))
            p.drawRect(box)
            caption = f"{self.detection.label} | {confidence_text(self.detection.score*100)}"
            font = QFont("Inter")
            font.setPixelSize(12)
            p.setFont(font)
            caption_width = p.fontMetrics().horizontalAdvance(caption) + 20
            badge = QRectF(max(0, min(box.x(), self.width()-caption_width)), max(0, box.y()-28), caption_width, 26)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(color))
            p.drawRoundedRect(badge, 4, 4)
            p.setPen(Qt.white)
            p.drawText(badge.adjusted(10, 0, -10, 0), Qt.AlignVCenter, caption)


class Window(QMainWindow):
    def __init__(self, database=None, *, sort_mode=None):
        super().__init__()
        title = "VAA • Hệ thống phân loại sản phẩm theo màu sắc"
        self.setWindowTitle(f"{title} · {SORT_MODES[sort_mode]}" if sort_mode else title)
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
        self.status = label("Chưa chạy", "badge")
        header.addWidget(self.status)
        outer.addWidget(header_frame)
        self.notice = label("Chưa kết nối camera. Chọn thiết bị trong Cấu hình hệ thống.", "notice", True)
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
        for title, text in [("Tên đề tài", "Hệ thống phân loại sản phẩm theo màu sắc"), ("Công nghệ", "Camera, OpenCV và Arduino"), ("Thiết bị", "Camera, Arduino Uno và relay/driver")]:
            c.addSpacing(8)
            c.addWidget(label(title, "fieldLabel"))
            c.addWidget(label(text, "", True))
        c.addStretch()
        left.addWidget(project, 4)
        main.addLayout(left, 19)
        right = QVBoxLayout()
        right.setSpacing(12)
        top = QHBoxLayout()
        top.setSpacing(12)
        camera, c = panel("Hình ảnh từ Camera", icon="camera")
        self.preview = CameraPreview()
        self.preview_toggle = QPushButton("Ẩn camera")
        self.preview_toggle.setEnabled(False)
        self.preview_toggle.setObjectName("quiet")
        self.preview_toggle.clicked.connect(self.toggle_preview)
        c.addWidget(self.preview, 1)
        row = QHBoxLayout()
        self.detection_label = label("Chưa có kết quả", "muted")
        row.addWidget(self.detection_label)
        row.addStretch()

        row.addWidget(self.preview_toggle)
        c.addLayout(row)
        top.addWidget(camera, 62)
        operation = QVBoxLayout()
        operation.setSpacing(12)
        controls, c = panel("Điều khiển vận hành", icon="sliders")
        controls.setMinimumHeight(154)
        buttons = QHBoxLayout()
        self.start = QPushButton("START")
        self.start.setObjectName("start")
        self.start.setEnabled(False)
        self.start.setIcon(svg_icon("play"))
        self.start.setIconSize(QSize(21, 21))
        self.stop = QPushButton("STOP")
        self.stop.setObjectName("stop")
        self.stop.setEnabled(False)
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
        self.test_camera = QPushButton("Test camera")
        self.test_camera.setObjectName("quiet")
        self.test_camera.setMinimumHeight(36)
        self.test_camera.setCheckable(True)
        self.test_camera.setToolTip(TEST_CAMERA_TIP)
        self.test_camera.clicked.connect(self.toggle_camera_test)
        camera_test_row = QHBoxLayout()
        camera_test_row.addWidget(self.reset, 1)
        camera_test_row.addWidget(self.test_camera, 1)
        c.addLayout(camera_test_row)
        self.start.clicked.connect(lambda: self.set_running(True))
        self.stop.clicked.connect(lambda: self.set_running(False))
        self.reset.clicked.connect(self.confirm_reset_counts)
        operation.addWidget(controls)
        devices, c = panel("Trạng thái thiết bị", icon="cpu")
        devices.setMinimumHeight(122)
        c.setSpacing(6)
        self.device_labels = {}
        for text in ("Camera", "Arduino Uno R3", "Vận hành · Arduino", "Cảm biến 1 · D7", "Cảm biến 2 · D8"):
            row = QHBoxLayout()
            row.addWidget(label("○  " + text))
            row.addStretch()
            state = label("Chưa kết nối" if text in ("Camera", "Arduino Uno R3") else "—", "connectionState")
            state.setToolTip(state.text())
            self.device_labels[text] = state
            row.addWidget(state)
            c.addLayout(row)
        c.addStretch()
        operation.addWidget(devices, 1)
        top.addLayout(operation, 38)
        right.addLayout(top, 9)
        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        stats, c = panel("Thống kê sản phẩm", icon="chart")
        cards = QHBoxLayout()
        cards.setSpacing(8)
        self.count_labels = []
        for name, number, color, bg in [("Đỏ", "0", "#b52f42", "#fff0f1"), ("Xanh dương", "0", "#2269a8", "#eaf3fd"), ("Vàng", "0", "#8b650a", "#fff7df"), ("Không rõ", "0", "#526176", "#edf1f6")]:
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
        total.addSpacing(16)
        self.cycle_label = label("Lượt nhận diện · chưa xác nhận phân loại cơ khí", "muted")
        self.cycle_label.setMinimumWidth(0)
        total.addWidget(self.cycle_label, 1)
        self.total_count = label("0", "number")
        total.addWidget(self.total_count)
        c.addLayout(total)
        bottom.addWidget(stats, 48)
        log, c = panel("Nhật ký hoạt động", icon="list")
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["STT", "Thời gian", "Màu sắc", "Confidence", "Kết quả"])
        self.table.horizontalHeaderItem(3).setToolTip("Tỷ lệ pixel khớp màu trong vùng vật; không phải xác suất ML.")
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
        self.table.setMinimumHeight(110)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        c.addWidget(self.table, 1)
        log_actions = QHBoxLayout()
        self.log_summary = label("Chưa có lượt nhận diện", "muted")
        log_actions.addWidget(self.log_summary, 1)
        self.export = QPushButton("Xuất CSV")
        self.export.setIcon(svg_icon("file"))
        self.export.setEnabled(False)
        self.export.clicked.connect(self.choose_export)
        log_actions.addWidget(self.export)
        c.addLayout(log_actions)
        bottom.addWidget(log, 52)
        right.addLayout(bottom, 3)
        main.addLayout(right, 81)
        dashboard = QWidget()
        dashboard.setLayout(main)
        main.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(dashboard, 1)
        footer, f = panel("")
        row = QHBoxLayout()
        row.addWidget(label("Arduino Uno", "brand"))
        self.connection_summary = label("Chưa chọn thiết bị", "muted")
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
        for sensor in (1, 2):
            state = label(f"D{6+sensor}: —", "connectionState")
            state.setToolTip(f"Cảm biến {sensor} · chưa có dữ liệu")
            self.device_labels[f"Cảm biến {sensor} · D{6+sensor}"] = state
            row.addWidget(state)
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
        self.configuration = Configuration(sort_mode=sort_mode)
        self.configuration.applied.connect(self.apply_configuration)
        dialog_layout.addWidget(self.configuration)
        self.configuration.close_requested.connect(self.configuration_dialog.close)
        self.connections = DeviceConnections(self, database=database)
        self.connections.status.connect(self.device_status)
        self.connections.recognition.connect(self.consume_events)
        self.connections.hardware.connect(self.hardware_event)
        self.configuration.connect_requested.connect(self.connect_devices)
        self.configuration.disconnect_requested.connect(self.connections.disconnect)
        self.frame_timer = QTimer(self)
        self.frame_timer.timeout.connect(self.update_camera_frame)
        self.frame_timer.start(33)
        self.closing = False
        self.serial_ready = False
        self.start_pending = False
        self.cycle_ready = False
        self.cycle_state = "STOPPED"
        self.system_running = False
        self.camera_open = False
        self.calibrated = False
        self.recognizing = False
        self.session_id = None
        self.export_worker = None
        self.detection_number = 0
        self.applied_config = self.configuration.values.copy()
        self.sync_controls()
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
        try:
            if running:
                if not self.camera_open or not self.calibrated:
                    raise ValueError("Kết nối camera và lấy nền trống trước.")
                self.connections.start_system()
                self.start_pending = True
            else:
                self.connections.stop_system()
                self.start_pending = False
        except ValueError as error:
            self.notice.setText(str(error))
        self.sync_controls()

    def hardware_event(self, event):
        if event["kind"] == "ack" and event["action"] in ("START", "STOP"):
            self.device_labels["Vận hành · Arduino"].setText("Đang chạy" if event["action"] == "START" else "Đã dừng")
        if event["kind"] in ("sensor", "snapshot"):
            target = self.device_labels[f"Cảm biến {event['sensor']} · D{6 + event['sensor']}"]
            target.setText(f"D{6+event['sensor']}: " + ("Có vật" if event["active"] else "Trống"))
            target.setToolTip(f"Arduino · phiên {event['session'][:8]} · tín hiệu {event['sequence']}")

    def toggle_camera_test(self):
        try:
            if self.connections.camera_test_requested:
                self.connections.stop_camera_test()
            else:
                self.connections.start_camera_test()
        except ValueError as error:
            self.notice.setText(str(error))
        self.sync_controls()

    def send_command(self, command, payload=None):
        try:
            self.connections.submit(command, payload)
        except ValueError as error:
            self.notice.setText(str(error))
            return False
        if command == "stop":
            self.notice.setText("Đang dừng nhận diện…")
        return True

    def toggle_preview(self):
        self.preview.preview_enabled = not self.preview.preview_enabled
        self.preview_toggle.setText("Ẩn camera" if self.preview.preview_enabled else "Hiện camera")
        self.preview.update()

    def apply_configuration(self, values):
        changed = any(values[key] != self.applied_config[key] for key in values if key not in ("port", "baud", "push_delay_ms", "push_duration_ms"))
        self.connections.update_timing(values["push_delay_ms"], values["push_duration_ms"])
        if changed and self.connections.workers["camera"] is not None:
            self.connections.disconnect_camera()
            self.device_status("camera", "closed", "Cấu hình nhận diện đã đổi. Kết nối lại và lấy nền trống mới.")
        self.applied_config = values.copy()
        self.preview.roi = tuple(values[key] for key in ("x", "y", "width", "height"))
        self.preview.update()
        port = values["port"] or "Chưa chọn cổng"
        camera = next((item.name.split(" · ")[0] for item in self.configuration.cameras if item.identity == values["camera_identity"]), "Chưa chọn camera")
        self.connection_summary.setText(f"Đã chọn: {port} · {camera}")
        self.notice.setText(f"Đã cập nhật cấu hình (trễ đẩy {values['push_delay_ms']} ms, giữ {values['push_duration_ms']} ms).")

    def connect_devices(self, values):
        try:
            self.connections.configure(values, self.configuration.cameras, self.configuration.ports)
        except ValueError as error:
            self.notice.setText(str(error))

    def sync_controls(self):
        testing = self.connections.camera_test_requested
        serial_absent = self.connections.workers["serial"] is None and self.connections.desired["serial"] is None
        self.test_camera.setChecked(testing)
        self.test_camera.setText("Dừng test" if testing else "Test camera")
        self.test_camera.setEnabled(self.camera_open and (testing or (self.calibrated and serial_absent and not self.recognizing and not self.start_pending and self.cycle_state == "STOPPED")))
        blocker = (None if testing else "Kết nối camera trước." if not self.camera_open else "Đang tự động lấy nền từ camera..."
                   if not self.calibrated else "Ngắt Arduino và để trống cổng USB trước." if not serial_absent
                   else "Dừng nhận diện/Start trước." if self.recognizing or self.start_pending or self.cycle_state != "STOPPED" else None)
        self.test_camera.setToolTip(f"Chưa test được: {blocker}" if blocker else TEST_CAMERA_TIP)
        self.start.setEnabled(not testing and self.camera_open and self.calibrated and self.serial_ready and self.cycle_ready and not self.recognizing and not self.start_pending)
        self.stop.setEnabled(testing or self.serial_ready or self.recognizing or self.start_pending)
        self.preview_toggle.setEnabled(self.camera_open)
        self.reset.setEnabled(not testing and self.camera_open and self.calibrated and self.session_id is not None)
        self.export.setEnabled(self.session_id is not None and not (self.export_worker and self.export_worker.isRunning()))

    def device_status(self, kind, state, text):
        log.info("ui.device.status kind=%s state=%s message=%s",kind,state,text)
        target = self.device_labels["Camera" if kind == "camera" else "Arduino Uno R3"]
        short = {"opening":"Đang mở…", "error":"Lỗi kết nối", "closed":"Chưa kết nối",
                 "ready":"Firmware VAA đã xác nhận", "unverified":"Firmware chưa trả lời", "programming":"Đang chuẩn bị/nạp firmware…"}.get(state)
        if short is None:
            short = "Đang xem trực tiếp" if kind == "camera" else "Cổng USB đã mở"
        target.setText(short)
        target.setToolTip(text)
        if kind == "camera":
            self.camera_open = state == "open"
            self.calibrated = self.recognizing = False
            self.cycle_ready = self.start_pending = self.system_running = False
            if state in ("opening", "open", "closed"):
                self.cycle_state = "STOPPED"
                self.cycle_label.setText("Chưa có lượt mới · cần lấy nền")
                self.cycle_label.setToolTip("Phiên camera mới không kế thừa trạng thái chu kỳ cũ.")
            self.preview.source_state = state
            self.preview.image = self.preview.detection = None
            self.preview.update()
            self.detection_label.setText("Chưa lấy nền trống" if self.camera_open else "Chưa có kết quả")
            self.status.setText("Chưa lấy nền" if self.camera_open else "Lỗi camera" if state == "error" else "Chưa kết nối")
            self.sync_controls()
        else:
            self.usb_state.setText(short)
            self.usb_state.setToolTip(text)
        if kind == "serial":
            self.serial_ready = state == "ready"
            self.device_labels["Vận hành · Arduino"].setText("Đã dừng" if self.serial_ready else "—")
        if kind == "serial" and state != "ready":
            self.cycle_ready = False
            for sensor in (1, 2):
                self.device_labels[f"Cảm biến {sensor} · D{6+sensor}"].setText(f"D{6+sensor}: —")
        self.sync_controls()
        self.notice.setText(text)
        self.configuration.message.setText(text)

    def consume_events(self, events):
        for event in events:
            if event["session_id"] and event["session_id"] != self.session_id:
                self.session_id = event["session_id"]
                self.table.setRowCount(0)
                self.detection_number = 0
                self.log_summary.setText("Chưa có lượt nhận diện")
            for value, color in zip(self.count_labels, ("Đỏ", "Xanh dương", "Vàng", "Không rõ")):
                value.setText(str(event["counts"][color]))
            self.total_count.setText(str(sum(event["counts"].values())))
            self.calibrated = self.camera_open and event["calibrated"]
            self.recognizing = self.camera_open and event["running"]
            kind = event["kind"]
            cycle = event.get("cycle")
            if cycle:
                self.cycle_ready = cycle["ready"]
                self.cycle_state = cycle["state"]
                self.start_pending = cycle["state"] == "STARTING"
                self.system_running = cycle["state"] == "RUNNING"
                product = cycle["product_id"][:8] if cycle["product_id"] else "—"
                phase = {"IDLE":"Chờ vật", "WAIT_COLOR":"Chờ màu", "COMMAND_PENDING":"Đang gửi Arduino", "WAIT_CLEAR":"Chờ vùng trống"}.get(cycle["stage"],cycle["stage"])
                self.cycle_label.setText(f"Lượt {product} · {phase} · Xung: {event.get('pulse_count',0)}")
                if event.get("camera_test"):
                    self.cycle_label.setText("TEST CAMERA · không ghi lượt, không điều khiển")
                self.cycle_label.setToolTip(f"{cycle['product_id'] or 'Chưa có lượt'} · {cycle['message']}")
                for sensor, active in cycle["sensors"].items():
                    self.device_labels[f"Cảm biến {sensor} · D{6+sensor}"].setText(f"D{6+sensor}: " + ("—" if active is None else "Có vật" if active else "Trống"))
                if cycle["state"] == "FAULT" or kind in ("starting", "cycle", "detection") or event.get("hardware_ack") or kind == "stopped":
                    self.notice.setText(cycle["message"])
            if kind == "detection":
                self.add_detection(event["row"])
            self.total_count.setToolTip(f"Đã đếm: {sum(event['counts'].values())} · Đã phát xung: {event.get('pulse_count',0)} · Chưa có phản hồi về khay")
            for index in range(self.table.rowCount()):
                item = self.table.item(index, 4)
                if cycle and cycle["state"] in ("FAULT", "STOPPING", "STOPPED") and item.text() in ("Đang chờ xung", "D7 · Chờ xung", "D8 · Chờ xung"):
                    item.setText("Chưa xác nhận")
            if kind == "hardware" and event.get("hardware_ack"):
                ack = event["hardware_ack"]
                for index in range(self.table.rowCount()):
                    item = self.table.item(index, 4)
                    if ack.get("product_id") and item.data(Qt.UserRole) == ack["product_id"]:
                        item.setText("Đã phát xung")
            messages = {"calibrated":"Đã lấy nền. Để vùng trống vài frame rồi nhấn Start.",
                        "started":"Đang chạy · chờ cảm biến vật thể và kết quả màu.",
                        "stopped":"Đã dừng nhận diện. Nhật ký được giữ nguyên.",
                        "reset":"Đã xóa bộ đếm, giữ nguyên nhật ký.", "exported":"Đã xuất toàn bộ nhật ký phiên hiện tại."}
            if kind in messages and self.camera_open and not (cycle and kind == "stopped"):
                self.notice.setText(messages[kind])
            if kind == "camera_test":
                self.notice.setText("TEST CAMERA: đưa từng vật vào ROI để xem màu/confidence; không ghi lượt, không gửi relay." if event["camera_test"] else "Đã dừng test camera.")
            if kind in ("command_error", "recognition_error"):
                self.notice.setText(event["message"])
            if self.camera_open:
                state = {"FAULT":"Lỗi vận hành", "STARTING":"Đang Start…", "STOPPING":"Đang Stop…"}.get(self.cycle_state)
                self.status.setText(state or ("Đang nhận diện" if self.recognizing else "Sẵn sàng" if self.calibrated and self.cycle_ready else "Chưa sẵn sàng" if self.calibrated else "Chưa lấy nền"))
                if event.get("camera_test"):
                    self.status.setText("TEST CAMERA")
            if kind == "recognition_error" and self.camera_open:
                self.status.setText("Lỗi nhận diện")
            self.sync_controls()

    def add_detection(self, row):
        self.detection_number += 1
        self.table.insertRow(0)
        self.table.setRowHeight(0, 25)
        timestamp = datetime.fromisoformat(row["recorded_at"]).astimezone().strftime("%H:%M:%S")
        reason_text = row.get("reason", "")
        result_text = (
            "Chưa rõ" if row["label"] == "Không rõ"
            else "D7 · Chờ xung" if reason_text == "Vật tới D7."
            else "D8 · Chờ xung" if reason_text == "Vật tới D8."
            else "Đang chờ xung" if row.get("product_id")
            else "Đã nhận diện"
        )
        values = [str(self.detection_number), timestamp, row["label"], confidence_text(row["score"]*100), result_text]
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setTextAlignment(Qt.AlignCenter if column == 0 else Qt.AlignLeft | Qt.AlignVCenter)
            item.setToolTip(f"{row['score_type']} · lượt {row.get('product_id') or 'offline'} · event {row['id']} · config {row['config_hash'][:12]}")
            item.setData(Qt.UserRole, row.get("product_id") or row["id"])
            self.table.setItem(0, column, item)
        icon = {"Đỏ":"red", "Xanh dương":"blue", "Vàng":"yellow"}.get(row["label"])
        if icon:
            self.table.item(0, 2).setIcon(svg_icon(icon))
        if self.table.rowCount() > 5:
            self.table.removeRow(5)
        self.log_summary.setText(f"{self.detection_number} lượt · hiển thị 5 lượt gần nhất")

    def update_camera_frame(self):
        sample = self.connections.take_frame()
        if sample is not None and self.camera_open:
            self.connections.touch_camera()
            frame = sample.image
            height, width = frame.shape[:2]
            self.preview.image = QImage(frame.data, width, height, frame.strides[0], QImage.Format_BGR888).copy()
            self.preview.detection = sample.detection if sample.running or sample.testing else None
            self.preview.update()
            if sample.running or sample.testing:
                result = sample.detection
                if result and result.regions:
                    self.detection_label.setText(f"{len(result.regions)} vùng · đang kiểm tra")
                    self.detection_label.setToolTip(f"Tọa độ (x, y, rộng, cao): {result.regions}")
                elif result and result.bbox:
                    x, y, w, h = result.bbox
                    center = f"({x + w//2}, {y + h//2})"
                    self.detection_label.setText(f"{result.label} · {confidence_text(result.score*100)} · {center}")
                    self.detection_label.setToolTip(f"Tâm {center} · vùng ({x}, {y}, {w}, {h}) px")
                else:
                    self.detection_label.setText("Không có vật trong vùng")
                    self.detection_label.setToolTip("")
            else:
                if not sample.calibrated:
                    self.detection_label.setText("Chưa lấy nền trống")
                elif sample.detection is not None and sample.detection.label is not None:
                    self.detection_label.setText("ROI có vùng khác nền · chờ trống")
                else:
                    self.detection_label.setText("ROI trống")
                self.detection_label.setToolTip("")
        if self.closing and not self.connections.busy() and not (self.configuration.scan_worker and self.configuration.scan_worker.isRunning()) and not (self.export_worker and self.export_worker.isRunning()):
            self.close()

    def closeEvent(self, event):
        self.closing = True
        self.configuration.refresh.setEnabled(False)
        self.configuration.connect_button.setEnabled(False)
        self.configuration_dialog.close()
        self.connections.disconnect()
        if self.connections.busy() or (self.configuration.scan_worker and self.configuration.scan_worker.isRunning()) or (self.export_worker and self.export_worker.isRunning()):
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
        self.send_command("reset")

    def choose_export(self):
        path, _ = QFileDialog.getSaveFileName(self, "Xuất nhật ký", "nhat-ky.csv", "CSV (*.csv)")
        if path:
            self.export_csv(path)

    def export_csv(self, path):
        if self.session_id is None:
            self.notice.setText("Chưa có nhật ký để xuất.")
            return
        if self.export_worker and self.export_worker.isRunning():
            return
        if self.export_worker:
            self.export_worker.deleteLater()
        self.export_worker = ExportWorker(self.connections.database, self.session_id, path, self)
        self.export_worker.result.connect(self.notice.setText)
        self.export_worker.finished.connect(self.sync_controls)
        self.export_worker.start()
        self.sync_controls()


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
QPushButton:disabled, QPushButton#start:disabled, QPushButton#stop:disabled {background:#edf1f5; color:#8794a6; border:1px solid #e0e6ee;}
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
    app.setApplicationName("VAA Color Sorter")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE.replace("assets/icons/", (ROOT / "assets" / "icons").as_posix() + "/"))
    return app


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="VAA Color Sorter")
    parser.add_argument("--debug", action="store_true", help="Ghi chi tiết và bật log OpenCV trong terminal")
    parser.add_argument("--sort-mode", choices=SORT_MODES,
                        help="Khóa chế độ phiên này: signals để test dây, physical khi có cơ cấu gạt")
    args = parser.parse_args()
    app = create_app()
    target = configure_logging(args.debug)
    install_exception_hooks()
    print(f"Log: {target}", flush=True)
    window = Window(sort_mode=args.sort_mode)
    window.show()
    sys.exit(app.exec())
