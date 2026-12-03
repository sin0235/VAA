# Kiểm thử

- `uv run python -m unittest discover -s tests -v`: ảnh/video tổng hợp, trạng thái
  lượt, schema v1→v2/rollback, protocol, fault injection và sketch native.

Các unit test cần PTY/g++ được skip nếu môi trường không có; không dùng số bài
chạy trên một OS để khẳng định toàn bộ đã được kiểm tra trên OS khác.

Mock chỉ ở tests lỗi có kiểm soát. Fixture ảnh/video và PTY là dữ liệu/môi trường
kiểm tra, không có chế độ mock trong main.py. Không dùng kết quả tổng hợp làm
accuracy/latency camera thật hoặc xác nhận PLC/relay/xi lanh.
Các bài này không thay kiểm thử độ trễ trên phần cứng/máy Windows đích.
