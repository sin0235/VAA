"""Cấu hình và thao tác kết nối thiết bị thật."""
import logging
import sys
from PySide6.QtCore import Signal, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QFrame, QSpinBox, QComboBox, QLabel, QPushButton, QFileDialog)

from vaa.config import DEFAULTS, SORT_MODES, load_config, save_config, validate_config
from vaa.devices.workers import DiscoveryWorker
from vaa.diagnostics import log_path

log = logging.getLogger("vaa.ui.configuration")


def settings_card(title):
    card = QFrame()
    card.setObjectName("settingsCard")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(16)
    heading = QLabel(title)
    heading.setObjectName("settingsTitle")
    heading.setFixedHeight(24)
    heading.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    layout.addWidget(heading)
    grid = QGridLayout()
    grid.setContentsMargins(0, 0, 0, 0)
    layout.addLayout(grid)
    return card, grid


class Configuration(QWidget):
    applied = Signal(dict)
    close_requested = Signal()
    connect_requested = Signal(dict)
    disconnect_requested = Signal()

    def __init__(self, *, sort_mode=None):
        super().__init__()
        self.locked_sort_mode = sort_mode
        self.fields = {}
        self.values = validate_config({})
        self.cameras = []
        self.ports = []
        self.scan_worker = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)
        note = QLabel("Chọn camera và Uno. App tự xác nhận/nạp firmware; xem sơ đồ D2–D8 trước khi đấu dây.")
        note.setObjectName("notice")
        note.setWordWrap(True)
        note.setFixedHeight(42)
        outer.addWidget(note)
        grid = QGridLayout()
        grid.setSpacing(12)
        source, form = settings_card("Camera và kết nối")
        form.setAlignment(Qt.AlignTop)
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(12)
        camera = QComboBox()
        camera.addItem("Chưa chọn camera", None)
        self.fields["camera"] = camera
        self.add_field(form, "Camera", camera, 0, 0)
        self.combo(form, "Độ phân giải", "resolution", ["640 × 480", "1280 × 720", "1920 × 1080"], 0, 1)
        port = QComboBox()
        port.addItem("Chưa chọn cổng USB", "")
        self.fields["port"] = port
        self.add_field(form, "Vi điều khiển · Arduino Uno R3", port, 1, 0)
        self.combo(form, "Baud rate", "baud", ["115200"], 1, 1)
        self.spin(form, "Độ trễ đẩy (ms)", "push_delay_ms", 0, 3000, 2, 0)
        self.spin(form, "Thời gian đẩy (ms)", "push_duration_ms", 50, 2000, 2, 1)
        mode = QComboBox()
        for value, title in SORT_MODES.items():
            mode.addItem(title, value)
        if sort_mode is not None:
            mode.setEnabled(False)
            mode.setToolTip("Đã khóa bằng --sort-mode khi mở VAA.")
        self.fields["sort_mode"] = mode
        self.add_field(form, "Chế độ phân loại", mode, 3, 0)
        device_actions = QHBoxLayout()
        device_actions.setSpacing(8)
        self.refresh = QPushButton("Làm mới")
        self.refresh.clicked.connect(self.refresh_devices)
        device_actions.addWidget(self.refresh)
        self.connect_button = QPushButton("Kết nối")
        self.connect_button.setObjectName("primary")
        self.connect_button.clicked.connect(self.request_connect)
        device_actions.addWidget(self.connect_button)
        disconnect = QPushButton("Ngắt kết nối")
        disconnect.clicked.connect(self.disconnect_requested.emit)
        device_actions.addWidget(disconnect)
        form.addLayout(device_actions, 6, 0, 1, 2, Qt.AlignBottom)
        grid.addWidget(source, 0, 0)
        roi, form = settings_card("Vùng nhận diện")
        form.setAlignment(Qt.AlignTop)
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(12)
        for index, (title, key) in enumerate([("Vị trí X (%)", "x"), ("Vị trí Y (%)", "y"),
                ("Chiều rộng (%)", "width"), ("Chiều cao (%)", "height"),
                ("Diện tích tối thiểu (px²)", "area"), ("Khung hình ổn định", "frames")]):
            low = 0 if key in ("x", "y") else 1
            high = 10000000 if key == "area" else 60 if key == "frames" else 100
            self.spin(form, title, key, low, high, index // 2, index % 2)
        grid.addWidget(roi, 0, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        colors, color_grid = settings_card("Hiệu chỉnh màu HSV")
        color_grid.setHorizontalSpacing(16)
        color_grid.setVerticalSpacing(8)
        for col, title in enumerate(["Màu", "H min", "H max", "S min", "S max", "V min", "V max"]):
            text = QLabel(title)
            text.setObjectName("fieldLabel")
            text.setAlignment(Qt.AlignCenter if col else Qt.AlignLeft | Qt.AlignVCenter)
            if col:
                text.setContentsMargins(0, 0, 24, 0)
            color_grid.addWidget(text, 0, col)
        self.colors = {}
        for row, color in enumerate(["Đỏ", "Xanh dương", "Vàng"], 1):
            color_grid.addWidget(QLabel(color), row, 0)
            self.colors[color] = []
            for col in range(6):
                field = QSpinBox()
                field.setRange(0, 179 if col < 2 else 255)
                field.setAlignment(Qt.AlignCenter)
                field.lineEdit().setTextMargins(6, 0, 6, 0)
                field.setFixedHeight(36)
                self.colors[color].append(field)
                color_grid.addWidget(field, row, col + 1)
        explanation = QLabel("H: 0–179; S/V: 0–255. Khi H min > H max, khoảng màu đi qua mốc 0 (dùng cho đỏ). Confidence là tỷ lệ màu trên vùng vật, không phải xác suất ML.")
        explanation.setObjectName("muted")
        explanation.setWordWrap(True)
        color_grid.addWidget(explanation, 4, 0, 1, 7)
        grid.addWidget(colors, 1, 0, 1, 2)
        outer.addLayout(grid)
        self.message = QLabel("Chưa áp dụng thay đổi.")
        self.message.setObjectName("muted")
        self.message.setWordWrap(True)
        self.message.setFixedHeight(34)
        outer.addWidget(self.message)
        buttons = QHBoxLayout()
        self.restore = QPushButton("Khôi phục mặc định")
        self.restore.clicked.connect(self.restore_defaults)
        buttons.addWidget(self.restore)
        self.load_button = QPushButton("Mở JSON")
        self.load_button.clicked.connect(self.choose_load)
        buttons.addWidget(self.load_button)
        self.save_button = QPushButton("Lưu JSON")
        self.save_button.clicked.connect(self.choose_save)
        buttons.addWidget(self.save_button)
        self.debug_log = QPushButton("Mở log")
        self.debug_log.setToolTip(str(log_path()))
        self.debug_log.clicked.connect(self.open_log)
        buttons.addWidget(self.debug_log)
        if sys.platform == "win32":
            permissions = QPushButton("Quyền camera")
            permissions.clicked.connect(self.open_camera_permissions)
            buttons.addWidget(permissions)
        buttons.addStretch()
        self.close_button = QPushButton("Đóng")
        self.close_button.clicked.connect(self.close_requested.emit)
        buttons.addWidget(self.close_button)
        self.apply = QPushButton("Áp dụng thay đổi")
        self.apply.setObjectName("primary")
        self.apply.clicked.connect(self.apply_config)
        buttons.addWidget(self.apply)
        outer.addLayout(buttons)
        self.restore_defaults()

    def add_field(self, form, title, field, row, col):
        caption = QLabel(title)
        caption.setObjectName("fieldLabel")
        caption.setFixedHeight(18)
        caption.setBuddy(field)
        caption.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        form.addWidget(caption, row * 2, col)
        field.setFixedHeight(38)
        form.addWidget(field, row * 2 + 1, col)
        form.setColumnStretch(col, 1)

    def spin(self, form, title, key, low, high, row, col):
        field = QSpinBox()
        field.setRange(low, high)
        field.lineEdit().setTextMargins(10, 0, 6, 0)
        self.fields[key] = field
        self.add_field(form, title, field, row, col)

    def combo(self, form, title, key, values, row, col, editable=False):
        field = QComboBox()
        field.addItems(values)
        field.setEditable(editable)
        if editable:
            field.lineEdit().setTextMargins(10, 0, 6, 0)
        self.fields[key] = field
        self.add_field(form, title, field, row, col)

    def set_values(self, values):
        values = validate_config(values)
        if self.locked_sort_mode is not None:
            values["sort_mode"] = self.locked_sort_mode
        for key, field in self.fields.items():
            if key == "camera":
                index = field.findData(values["camera_identity"])
                if index < 0 and values["camera_identity"]:
                    field.addItem("Camera đã lưu · chưa tìm thấy", values["camera_identity"])
                    index = field.count() - 1
                field.setCurrentIndex(max(0, index))
            elif key == "port":
                index = field.findData(values[key])
                if index < 0 and values[key]:
                    field.addItem(f"{values[key]} · chưa tìm thấy", values[key])
                    index = field.count() - 1
                field.setCurrentIndex(max(0, index))
            elif key == "sort_mode":
                field.setCurrentIndex(field.findData(values[key]))
            elif isinstance(field, QSpinBox):
                field.setValue(values[key])
            else:
                field.setCurrentText(values[key])
        for color, fields in self.colors.items():
            for field, value in zip(fields, values[color]):
                field.setValue(value)
        self.values = values

    def restore_defaults(self):
        self.set_values(DEFAULTS)
        self.message.setText("Đã điền mặc định. Nhấn Áp dụng để cập nhật cấu hình.")

    def read_values(self):
        values = self.values.copy()
        values.update({key: field.value() if isinstance(field, QSpinBox) else field.currentText().strip()
                       for key, field in self.fields.items() if key not in ("camera", "port", "sort_mode")})
        values["sort_mode"] = self.locked_sort_mode or self.fields["sort_mode"].currentData()
        identity = self.fields["camera"].currentData() or ""
        values["camera_identity"] = identity
        selected = next((item for item in self.cameras if item.identity == identity), None)
        if selected is not None:
            values["camera"] = selected.index
        values["port"] = self.fields["port"].currentData() or ""
        values.update({color: tuple(field.value() for field in fields) for color, fields in self.colors.items()})
        return validate_config(values)

    def apply_config(self):
        try:
            values = self.read_values()
        except ValueError as error:
            self.message.setText(str(error))
            return
        self.values = values
        self.applied.emit(values)
        self.message.setText("Đã áp dụng cấu hình. Kết nối lại và lấy nền mới nếu thay đổi nhận diện.")

    def choose_load(self):
        path, _ = QFileDialog.getOpenFileName(self, "Mở cấu hình", "", "JSON (*.json)")
        if not path:
            return
        try:
            self.set_values(load_config(path))
        except (OSError, ValueError) as error:
            self.message.setText(f"Không mở được cấu hình: {error}")
            return
        self.message.setText("Đã mở file. Nhấn Áp dụng để cập nhật cấu hình.")

    def choose_save(self):
        path, _ = QFileDialog.getSaveFileName(self, "Lưu cấu hình", "cau-hinh.json", "JSON (*.json)")
        if not path:
            return
        try:
            save_config(path, self.read_values())
        except (OSError, ValueError) as error:
            self.message.setText(f"Không lưu được cấu hình: {error}")
            return
        self.message.setText("Đã lưu JSON. Không tự kết nối phần cứng hoặc thay đổi trạng thái chạy.")

    def refresh_devices(self):
        if self.scan_worker is not None and self.scan_worker.isRunning():
            return
        if self.scan_worker is not None:
            self.scan_worker.deleteLater()
        self.refresh.setEnabled(False)
        self.message.setText("Đang tìm camera và cổng USB…")
        self.scan_worker = DiscoveryWorker(self)
        self.scan_worker.found.connect(self.update_devices)
        self.scan_worker.start()

    def update_devices(self, cameras, ports, error=""):
        selected_camera = self.fields["camera"].currentData()
        selected_port = self.fields["port"].currentData()
        self.cameras, self.ports = cameras, ports
        camera, port = self.fields["camera"], self.fields["port"]
        camera.clear()
        camera.addItem("Chưa chọn camera" if cameras else "Không tìm thấy camera", None)
        for item in cameras:
            camera.addItem(item.name, item.identity)
            camera.setItemData(camera.count()-1, item.name, Qt.ToolTipRole)
        port.clear()
        port.addItem("Chưa chọn cổng USB" if ports else "Không tìm thấy cổng USB", "")
        for item in ports:
            port.addItem(item.name, item.port)
            port.setItemData(port.count()-1, item.name, Qt.ToolTipRole)
        camera.setCurrentIndex(max(0, camera.findData(selected_camera)))
        port.setCurrentIndex(max(0, port.findData(selected_port)))
        self.refresh.setEnabled(True)
        self.message.setText(error or f"Tìm thấy {len(cameras)} camera, {len(ports)} cổng. Chỉ thiết bị bạn chọn mới được mở.")

    def request_connect(self):
        try:
            values = self.read_values()
            if not values["camera_identity"] and not values["port"]:
                raise ValueError("Hãy chọn camera hoặc cổng USB trước.")
            if values["camera_identity"] and not any(item.identity == values["camera_identity"] for item in self.cameras):
                raise ValueError("Camera đã lưu không còn hiện diện. Hãy làm mới và chọn thiết bị.")
            if values["port"] and not any(item.port == values["port"] for item in self.ports):
                raise ValueError("Cổng đã lưu không còn hiện diện. Hãy làm mới và chọn thiết bị.")
        except ValueError as error:
            self.message.setText(str(error))
            return
        self.values = values
        log.info("ui.connect.request camera=%s port=%s",values["camera_identity"],values["port"])
        self.applied.emit(values)
        self.connect_requested.emit(values)
        self.message.setText("Đang mở thiết bị; Arduino sẽ được xác nhận hoặc tự nạp firmware hệ thống.")

    def open_log(self):
        path = log_path()
        if not path.is_file():
            self.message.setText(f"Chưa có file log. Chạy app bằng --debug. Đường dẫn: {path}")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.message.setText(f"Không mở được bằng ứng dụng mặc định: {path}")

    def open_camera_permissions(self):
        log.info("ui.camera_permissions.open")
        if not QDesktopServices.openUrl(QUrl("ms-settings:privacy-webcam")):
            self.message.setText("Mở Settings > Privacy & security > Camera, bật quyền cho desktop apps.")
