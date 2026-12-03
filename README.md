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
Màu Không rõ vẫn được hiển thị để hiệu chỉnh. Khi thấy nhiều vùng trong test,
preview chọn vật lớn nhất. Kiểm tra nền trống và vị trí ROI trước khi vận hành.

## Luồng sử dụng thật

Khởi động từ thư mục dự án với chế độ phù hợp:

```powershell
uv run main.py --sort-mode signals
uv run main.py --sort-mode physical
```

`signals` dành cho test khi chưa gắn xi lanh. `physical` dành cho cơ cấu gạt thật.
Cờ khóa lựa chọn chế độ cho đến khi thoát app. Với `uv run main.py`, chọn chế độ
trong Cấu hình hệ thống.

1. Mở Cấu hình hệ thống, chọn camera và cổng USB rồi nhấn **Kết nối**.
2. Đặt ROI tại đoạn chỉ có một vật đi qua, không bao toàn bộ băng tải.
3. Để trống ROI, nhấn Lấy nền trống. Không lấy nền khi trong vùng còn sản phẩm.
4. Chờ firmware 4.3.1 và D7/D8 cùng ROI trống, rồi nhấn START. Arduino giữ RUN trên D5. Camera chốt màu trước D7.
5. STOP tắt D5 và hủy lệnh màu. Chờ Arduino xác nhận STOP. Nhật ký được giữ khi dừng hoặc xóa bộ đếm.

Chưa kết nối camera: khung ảnh trống với trạng thái chưa kết nối, tất cả bộ đếm
bằng 0 và nhật ký rỗng. Không có ảnh mẫu, dữ liệu demo, confidence dựng sẵn hoặc
nhánh giả lập trong luồng ứng dụng. Không tự mở camera trước khi người dùng chọn.

Camera → Windows chốt màu và gửi lệnh → Uno ACK xếp hàng → cảm biến xác nhận vật tới trạm → Uno báo hoàn tất xung.
Preview giữ một frame mới nhất nhưng nhận diện xử lý các frame đọc được trước
khi cập nhật preview. Một vật đứng yên không được tính liên tục theo từng frame.

Confidence là tỷ lệ pixel khớp màu trong mask vật, không phải xác suất ML đã
hiệu chuẩn. Màu không đủ rõ trả Không rõ. Bảng hiển thị tối đa 5 lượt gần nhất;
Xuất CSV lấy toàn bộ sự kiện của phiên đang hiển thị, kể cả sau khi ngắt camera.

Mất camera: dừng đọc/xử lý, xóa ảnh cuối, khóa Start/Stop; giữ kết quả đã ghi.
Đổi ROI/HSV/nguồn ảnh sẽ yêu cầu kết nối và lấy nền lại. Các mảnh gần nhau được
nối trước khi tính vùng vật. VAA hiển thị vị trí các vùng khi ảnh mơ hồ. Nếu
nhiều vùng trong ROI, VAA hiển thị trạng thái mơ hồ. Vật cần có màu hợp lệ được
xếp hàng trước khi D7 phát hiện vật.
CLI ghi tọa độ các vùng phát hiện để đối chiếu với camera.

## Nhật ký và phần cứng

SQLite lưu trong thư mục dữ liệu ứng dụng của hệ điều hành qua QStandardPaths,
tên live.sqlite3. Schema v2 liên kết product_id/command_id; DB v1 được backup trước migration.
Mỗi kết nối camera có phiên mới khi lấy nền; các phiên cũ vẫn
trong database. UI khởi động ở trạng thái mới, không tự nạp số đếm phiên cũ.
Không gửi ảnh ra mạng; chỉ lưu metadata và hash ảnh nền, không tự ghi hình camera.

App xác nhận firmware bằng nonce, tự nạp Uno nếu chưa đúng firmware, rồi mới
cho START/STOP/màu. D2 gạt đỏ tại D7, D3 gạt xanh tại D8, D4 báo vàng tại D8.
D5 giữ RUN và D6 báo STOP. Các ngõ ra kích LOW.
Xem [đấu dây/firmware](firmware/uno/README.md).
Cổng USB có thể làm Uno reset do hành vi DTR/RTS của OS/driver.

Camera đặt trước D7. D7 là mốc của cơ cấu gạt đỏ, D8 là mốc của cơ cấu gạt xanh.
Vật vàng đi thẳng. Uno báo `VAA_ARRIVED` để app đếm vật tại trạm và `VAA_PULSED`
sau khi hoàn tất xung. Cần quan sát cơ cấu thật để xác nhận vật về đúng khay.

## Debug qua CLI

Dùng `vaa-cli.cmd` trong `C:\Users\VIP\Projects\VAA`. Launcher nạp source từ
chính thư mục chứa nó. Bản `D:\VAA` vẫn có firmware 2.1.0 và có thể nạp lại bản cũ
nếu được mở. Để liệt kê camera và backend:

```powershell
.\vaa-cli.cmd
```

Giữ ROI trống trong lúc lấy nền. Ví dụ dùng webcam index 1 với DirectShow:

```powershell
.\vaa-cli.cmd --live-camera 60 --camera-index 1 --camera-backend 700 --resolution 640x480
```

Thêm `--port COM9 --no-start` để đối chiếu camera với D7/D8 khi băng dừng.
Chế độ này không nạp lại firmware hoặc gửi START. Thêm riêng `--port COM9`
để thử cả chu kỳ Arduino. Lượt thử sẽ gửi START khi ROI và
D7/D8 trống ổn định, sau đó gửi STOP khi kết thúc. Đóng ứng dụng đang dùng camera hoặc
cổng serial trước khi chạy. CLI xuất JSON từng dòng với lý do nhận diện, tọa độ
`(x, y, rộng, cao)`, các vùng trước khi lọc, thời gian xử lý, cạnh cảm biến,
ACK xếp hàng, vật đến trạm và xung Uno đã hoàn tất.

Khi chưa gắn xi lanh, chạy cả băng với `--signals-only`. Cho cả ba màu qua D7
và D8 để giữ đúng thứ tự. Vật đỏ vẫn phát D2 tại D7 và có sự kiện `passed` tại D8.

```powershell
.\vaa-cli.cmd --live-camera 120 --camera-index 1 --camera-backend 700 --resolution 640x480 --port COM9 --signals-only
```

## Replay offline và kiểm tra

Với video và ảnh nền trống cùng kích thước do người dùng chuẩn bị:

```bash
uv run python -m vaa.replay data/raw/video.avi \
  --background data/raw/background.png \
  --config configs/default.json \
  --database artifacts/logs/replay.sqlite3 \
  --csv artifacts/logs/replay.csv

uv run python -m unittest discover -s tests -v
```

Video kiểm thử là dữ liệu tổng hợp. Các unit test thiết bị có mock để kiểm tra lỗi
cổng/driver có kiểm soát; mock chỉ nằm trong tests, không phải chế độ sử dụng app.
Kiểm tra tổng hợp không phải benchmark độ chính xác hay tốc độ của mô hình băng
tải thực tế.

## Cấu trúc dự án

Mã backend trong src/vaa; UI trong main.py/config_ui.py. Dependency do
pyproject.toml/uv.lock quản lý. Dữ liệu gốc, model và kết quả chạy không commit
mặc định. Logo/báo cáo nguồn/thông tin sinh viên nằm trong repo private; không
mặc định cấp phép tái sử dụng. Inter kèm giấy phép trong assets/fonts/LICENSE.txt.
