# Thiết bị

discovery.py liệt kê metadata camera/cổng nối tiếp, không mở thử thiết bị.
workers.py sở hữu camera/serial ngoài UI thread; DeviceConnections chuyển sự kiện
vào ProductCycle và gửi lệnh đã được điều phối. UI không tự phát lệnh màu.
handshake.py xác minh firmware 4.3.1, nonce, ACK, snapshot/cạnh hai cảm biến,
vật tới trạm (`VAA_ARRIVED`), xung đã hoàn tất (`VAA_PULSED`) và vật đỏ đi qua
D8 khi test (`VAA_PASSED`). SerialWorker chờ Uno xác nhận chế độ rồi báo sẵn sàng.
programmer.py chuẩn bị Arduino CLI chính thức, compile và nạp Uno đúng cổng khi
firmware chưa phù hợp; xác minh lại sau nạp. Chỉ mở cổng/camera người dùng chọn. Khi MSMF không mở được, thử DirectShow nếu metadata Windows xác nhận cùng thiết bị.

Mock lỗi nằm trong tests; không có chế độ mock trong runtime ứng dụng.
