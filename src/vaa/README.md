# Backend VAA

Chạy bằng uv sync --locked và uv run python main.py.
live.py nối session/detector/journal trên worker camera; replay.py xử lý video offline.
UI ở main.py/config_ui.py chỉ hiển thị frame và sự kiện thật; ui/export.py xuất CSV.
Xem docs/BACKEND.md ở gốc dự án.
