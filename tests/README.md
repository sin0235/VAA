# Kiểm thử

- `uv run python -m unittest discover -s tests -v`: ảnh/video tổng hợp, trạng thái
  lượt, schema v1→v2/rollback, protocol, fault injection và sketch native.
- `QT_QPA_PLATFORM=offscreen uv run python check_ui.py`: UI một trang ở hai kích
  thước, video/OpenCV → UI → SQLite/CSV sau disconnect.
- `QT_QPA_PLATFORM=offscreen uv run python check_system.py`: POSIX + g++ mới chạy
  bài UI–video–serial–sketch C++–ACK–SQLite/CSV thật. Không phải runtime Windows.

Trên Windows PowerShell, có thể đặt `$env:QT_QPA_PLATFORM="offscreen"` trước bài
UI. Các unit test cần PTY/g++ được skip nếu môi trường không có; không dùng số
bài chạy trên một OS để khẳng định toàn bộ đã được kiểm tra trên OS khác.

Mock chỉ ở tests lỗi có kiểm soát. Fixture ảnh/video và PTY là dữ liệu/môi trường
kiểm tra, không có chế độ mock trong main.py. Không dùng kết quả tổng hợp làm
accuracy/latency camera thật hoặc xác nhận PLC/relay/xi lanh. Xem docs/VALIDATION.md.

Chạy check_system.py riêng, không song song với bộ tests hoặc check_ui.py:
fixture đồng bộ video và cảm biến theo mốc thời gian, dễ timeout khi máy bận.
Các bài này không thay kiểm thử độ trễ trên phần cứng/máy Windows đích.
