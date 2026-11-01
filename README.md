# VAA Color Sorter

Ứng dụng desktop cho mô hình phân loại sản phẩm theo màu sắc bằng camera,
Arduino Uno và PLC. Không sử dụng cảm biến màu.

Hiện có giao diện PySide6 và backend nhận màu offline. Backend nhận màu chưa được nối
với màn hình giám sát: trước khi chọn thiết bị, hình và số liệu là minh họa;
sau khi mở camera chỉ hiển thị preview thật, chưa có kết quả nhận diện realtime.
Đã có tự liệt kê camera/cổng USB và preview camera trực tiếp. Không có lệnh
điều khiển Arduino, relay hoặc PLC.

## Cài đặt và chạy

Dự án dùng uv, có uv.lock và .python-version. Đã kiểm tra trên Python 3.14.6/Linux.

```bash
uv sync --locked
uv run python main.py
```

Màn hình chính không cuộn, tối thiểu 1280 × 800. Cấu hình mở trong cửa sổ riêng;
ngưỡng ROI/HSV được kiểm tra chung với backend, có thể mở/lưu JSON có phiên bản.
Start/Stop và xóa bộ đếm trên UI vẫn tác động vào phần minh họa.
Trong cấu hình, chọn tên camera/cổng USB rồi Kết nối; không nhập camera index/COM.
Khi camera thật được mở, app bỏ dữ liệu mẫu và khóa Start/Stop minh họa.
USB mở chỉ là kết nối cổng, chưa xác nhận firmware hay điều khiển relay.

Theo ảnh mô hình được cung cấp, bộ màu mặc định là đỏ, xanh dương/cyan và vàng;
nền băng tải là xanh lá. Đây là cấu hình khởi đầu, chưa hiệu chỉnh với camera thật.

## Backend đã có

- Nhận màu HSV trên vùng vật so với ảnh nền trống, có unknown và score rõ nghĩa.
- Ổn định theo chuỗi frame, mỗi lượt một sự kiện, chống lặp khi vật đứng yên.
- Điều phối stopped/running/fault; Stop/restart không đếm lại vật đang nằm sẵn.
- Nhật ký SQLite, bộ đếm theo phiên, reset giữ lịch sử, xuất CSV UTF-8.
- Replay video local qua CLI; không truy cập serial hay tự bật camera.

Cần video và ảnh nền trống cùng camera/kích thước. Lệnh ví dụ sau chỉ chạy sau khi
người dùng đặt dữ liệu thực vào các đường dẫn tương ứng:

```bash
uv run python -m vaa.replay data/raw/video.avi \
  --background data/raw/background.png \
  --config configs/default.json \
  --database artifacts/logs/replay.sqlite3 \
  --csv artifacts/logs/replay.csv
```

Score HSV là tỷ lệ màu trên mask vật, không phải xác suất ML đã hiệu chuẩn.
Baseline hiện chỉ hỗ trợ tối đa một vật trong ROI và đủ frame trống giữa lượt.
Chưa có bằng chứng về độ chính xác/tốc độ trên băng tải thật.

## Kiểm tra

```bash
uv run python -m unittest discover -s tests -v
QT_QPA_PLATFORM=offscreen uv run python check_ui.py
```

Backend được kiểm tra bằng ảnh/video tổng hợp, gồm replay CLI thật, đọc lại
SQLite/CSV, màu đỏ qua mốc 0, cyan, unknown, hai lượt cùng màu, Stop, lỗi cấu hình
và lỗi ghi file. UI được kiểm tra ở hai kích thước, không tab/scroll, căn hàng,
font, SVG và logo trong suốt. Chưa có kiểm thử phần cứng.

## Tài liệu

- [Backend và cách replay](docs/BACKEND.md)
- [Kế hoạch triển khai](docs/PLAN.md)
- [Đã chốt và còn cần xác nhận](docs/DECISIONS.md)
- [Thu thập và đánh giá dữ liệu](docs/DATASET.md)

Mã backend trong src/vaa; UI hiện vẫn ở main.py/config_ui.py. Data raw, trọng số
và kết quả chạy không được commit mặc định. Dependency do pyproject.toml/uv.lock
quản lý; requirements.txt giữ cùng các phiên bản trực tiếp để tham khảo.

Logo, báo cáo nguồn và thông tin sinh viên được giữ trong repo private; không
mặc định cấp giấy phép tái sử dụng các tài sản đó. Font Inter có giấy phép trong
assets/fonts/LICENSE.txt, icon SVG trong assets/icons.

Thông số mô hình đã được cung cấp: Uno R3, camera cao 35 cm, cách cảm biến đầu
5 cm, hai cảm biến cách nhau 10 cm. Chưa dùng để tính thời điểm gạt vì chiều chạy,
tốc độ băng tải và trigger chưa được xác nhận. Xem docs/DECISIONS.md.
