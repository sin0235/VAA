# Thiết bị

discovery.py liệt kê metadata camera/cổng nối tiếp, không mở thử thiết bị.
workers.py sở hữu camera/serial ngoài UI thread; DeviceConnections chuyển sự kiện
vào ProductCycle và gửi lệnh đã được điều phối. UI không tự phát lệnh màu.
handshake.py xác minh firmware 2.1.0, nonce, ACK và snapshot/cạnh hai cảm biến.
programmer.py chuẩn bị Arduino CLI chính thức, compile và nạp Uno đúng cổng khi
firmware chưa phù hợp; xác minh lại sau nạp. Chỉ mở cổng/camera người dùng chọn.

Mock lỗi nằm trong tests; check_system.py nối video/UI/SQLite với sketch C++
qua serial PTY thật. Xem docs/BACKEND.md, docs/IO_MAP.md và docs/VALIDATION.md.
