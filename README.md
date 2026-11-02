# VAA Color Sorter

App desktop nhận màu đỏ, xanh dương/cyan và vàng từ camera, dùng OpenCV và PySide6.
Nền băng tải xanh lá; không sử dụng cảm biến màu.

## Chạy

```bash
uv sync --locked
uv run python main.py
```

Môi trường đã kiểm tra: Python 3.14.6/Linux. Màn hình chính một trang không cuộn,
cấu hình là cửa sổ riêng. Chưa đóng gói hoặc xác nhận runtime Windows.

## Test riêng camera, không cần Arduino

1. Trong Cấu hình, chọn camera và để cổng Arduino ở Chưa chọn cổng, rồi Kết nối.
   Nếu Arduino đang kết nối trong app, ngắt kết nối trước và chỉ kết nối lại camera.
2. Chỉnh ROI, để vùng trống và nhấn Lấy nền trống.
3. Nhấn **Test camera**, đưa từng vật vào ROI để xem màu, khung vật và confidence.
4. Nhấn **Dừng test** khi xong. Sau đó mới kết nối Arduino nếu muốn vận hành thật.

Không cần nhấn Start hoặc kích D7. Chế độ test dùng ảnh camera thật và detector
hiện có, không cộng bộ đếm/ghi lượt nhận dạng và không tạo lệnh relay. App chặn
vào test khi cổng Arduino còn mở/đang đóng, và chặn kết nối Arduino khi đang test.
Màu Không rõ vẫn được hiển thị để hiệu chỉnh; lỗi ảnh/nhiều vật sẽ dừng test,
cho lấy nền lại. Không mô phỏng cảm biến hoặc trạng thái PLC.

## Luồng sử dụng thật

1. Mở Cấu hình hệ thống; chọn camera/cổng USB từ danh sách rồi Kết nối.
2. Đặt ROI tại đoạn chỉ có một vật đi qua, không bao toàn bộ băng tải.
3. Để trống ROI, nhấn Lấy nền trống. Không lấy nền khi trong vùng còn sản phẩm.
4. Chờ firmware 2.1.0, D7/D8 có dữ liệu và D7/ROI trống rồi nhấn Start. Sau ACK START, cạnh D7 mở lượt màu; mỗi lượt cần ACK màu và khoảng trống trước vật tiếp.
5. Stop gửi xung STOP và dừng nhận diện nhưng giữ nhật ký. Xóa bộ đếm cần xác nhận và không xóa lịch sử.

Chưa kết nối camera: khung ảnh trống với trạng thái chưa kết nối, tất cả bộ đếm
bằng 0 và nhật ký rỗng. Không có ảnh mẫu, dữ liệu demo, confidence dựng sẵn hoặc
nhánh giả lập trong luồng ứng dụng. Không tự mở camera trước khi người dùng chọn.

Cảm biến → Arduino → Windows; camera → nhận màu → ghi SQLite → gửi màu về Arduino → ACK xung relay.
Preview giữ một frame mới nhất nhưng nhận diện xử lý các frame đọc được trước
khi cập nhật preview. Một vật đứng yên không được tính liên tục theo từng frame.

Confidence là tỷ lệ pixel khớp màu trong mask vật, không phải xác suất ML đã
hiệu chuẩn. Màu không đủ rõ trả Không rõ. Bảng hiển thị tối đa 5 lượt gần nhất;
Xuất CSV lấy toàn bộ sự kiện của phiên đang hiển thị, kể cả sau khi ngắt camera.

Mất camera: dừng đọc/xử lý, xóa ảnh cuối, khóa Start/Stop; giữ kết quả đã ghi.
Đổi ROI/HSV/nguồn ảnh sẽ yêu cầu kết nối và lấy nền lại. Lỗi nhiều vật trong ROI
dừng nhận diện, vẫn giữ camera preview và cho lấy nền mới.

## Nhật ký và phần cứng

SQLite lưu trong thư mục dữ liệu ứng dụng của hệ điều hành qua QStandardPaths,
tên live.sqlite3. Schema v2 liên kết product_id/command_id; DB v1 được backup trước migration.
Mỗi kết nối camera có phiên mới khi lấy nền; các phiên cũ vẫn
trong database. UI khởi động ở trạng thái mới, không tự nạp số đếm phiên cũ.
Không gửi ảnh ra mạng; chỉ lưu metadata và hash ảnh nền, không tự ghi hình camera.

App xác nhận firmware bằng nonce, tự nạp Uno nếu chưa đúng firmware, rồi mới
cho Start/Stop/màu. Mapping: D2 đỏ, D3 xanh dương, D4 vàng, D5 Start, D6 Stop;
D7/D8 là đầu vào cảm biến vật thể. Relay kích LOW, xung 150 ms.
Xem [hướng dẫn Windows](docs/WINDOWS.md) và [đấu dây/firmware](firmware/uno/README.md).
Cổng USB có thể làm Uno reset do hành vi DTR/RTS của OS/driver.

Đã ghi nhận Uno R3, camera cao 35 cm, cách cảm biến đầu 5 cm và hai cảm biến cách
nhau 10 cm. Xanh dương được xác nhận đi tới cuối băng tải. Chưa tự tính thời điểm gạt;
PLC phụ trách cơ cấu theo I/O thực cần đối chiếu. ACK không chứng minh về khay.

## Replay offline và kiểm tra

Với video và ảnh nền trống cùng kích thước do người dùng chuẩn bị:

```bash
uv run python -m vaa.replay data/raw/video.avi \
  --background data/raw/background.png \
  --config configs/default.json \
  --database artifacts/logs/replay.sqlite3 \
  --csv artifacts/logs/replay.csv

uv run python -m unittest discover -s tests -v
QT_QPA_PLATFORM=offscreen uv run python check_ui.py
# Chỉ máy phát triển POSIX có g++, không phải lệnh chạy app Windows:
QT_QPA_PLATFORM=offscreen uv run python check_system.py
```

Video kiểm thử là dữ liệu tổng hợp. Bài kiểm tra UI đọc video bằng OpenCV thật,
chạy worker/nhận diện/SQLite/CSV thật, không thay thế I/O trong bài đó. Các unit
test thiết bị vẫn có mock để kiểm tra lỗi cổng/driver có kiểm soát; mock chỉ nằm
trong tests, không phải chế độ sử dụng app. Kiểm tra tổng hợp không phải benchmark
độ chính xác hay tốc độ của mô hình băng tải thực tế.

## Tài liệu

- [Windows, camera, cổng Arduino và debug](docs/WINDOWS.md)
- [Bảng I/O, các chân PLC chưa xác minh](docs/IO_MAP.md)
- [Bằng chứng và giới hạn kiểm chứng](docs/VALIDATION.md)
- [Backend, giới hạn và kết nối](docs/BACKEND.md)
- [Kế hoạch phát triển](docs/PLAN.md)
- [Các nội dung đã chốt và còn thiếu](docs/DECISIONS.md)
- [Quy ước dữ liệu](docs/DATASET.md)

Mã backend trong src/vaa; UI trong main.py/config_ui.py. Dependency do
pyproject.toml/uv.lock quản lý. Dữ liệu gốc, model và kết quả chạy không commit
mặc định. Logo/báo cáo nguồn/thông tin sinh viên nằm trong repo private; không
mặc định cấp phép tái sử dụng. Inter kèm giấy phép trong assets/fonts/LICENSE.txt.
