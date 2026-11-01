# Kiểm thử

`uv run python -m unittest discover -s tests -v` chạy backend bằng ảnh/video tổng hợp.
`QT_QPA_PLATFORM=offscreen uv run python check_ui.py` kiểm tra UI.
Không dùng kết quả này làm accuracy/latency thực tế.
