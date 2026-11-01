# Thiết bị

discovery.py liệt kê tên camera và cổng nối tiếp mà không mở thiết bị.
workers.py quản lý scan, camera preview và serial chỉ đọc ngoài UI thread.
Chỉ mở thiết bị được người dùng chọn; chưa có lệnh điều khiển hay ACK firmware.
Kiểm tra tự động mock I/O trong tests/test_devices.py; xem docs/BACKEND.md.
