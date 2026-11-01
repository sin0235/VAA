# Arduino Uno R3 — firmware hệ thống

Source: `vaa_bridge/vaa_bridge.ino`. App Windows kiểm tra firmware 2.1.0 ở 9600 baud.
Nếu không nhận được phản hồi đúng phiên, app đóng COM, tải Arduino CLI chính thức
(có kiểm SHA-256), cài Arduino AVR 1.8.8, biên dịch rồi nạp vào đúng cổng đã chọn.
Nạp sẽ thay chương trình cũ trên Uno. Không rút USB trong lúc nạp. Đóng Serial Monitor
và mọi app đang giữ cổng Uno được chọn trước khi kết nối. Lần đầu cần Internet.

## Đấu chân theo mapping đã giao

| Chân Uno | Chức năng | Mức |
|---|---|---|
| D2 | Relay đỏ | LOW kích, xung 150 ms |
| D3 | Relay xanh dương | LOW kích, xung 150 ms |
| D4 | Relay vàng | LOW kích, xung 150 ms |
| D5 | Relay START | LOW kích, xung 150 ms |
| D6 | Relay STOP | LOW kích, xung 150 ms |
| D7 | Cảm biến vật thể đầu | LOW có vật, INPUT_PULLUP |
| D8 | Cảm biến vật thể thứ hai | LOW có vật, INPUT_PULLUP |

Cần ít nhất **5 kênh relay** cho 5 tín hiệu; một module 4 kênh không đủ.
Nguồn/GND và đầu vào relay phải tương thích Uno 5 V. D7/D8 chỉ nhận 0–5 V;
ngõ ra cảm biến 12/24 V hoặc PNP cần mạch cách ly/chuyển mức phù hợp, không nối
thẳng vào Uno. Tiếp điểm COM/NO relay đưa tín hiệu vào PLC theo sơ đồ PLC thực;
chưa có model/sơ đồ đấu nên tài liệu này không gán chân PLC hoặc điện áp tải.

## Luồng thật

1. Chọn thiết bị trong app Windows, kết nối và chờ firmware xác nhận.
2. Camera thấy ROI trống → Lấy nền trống → Start. Chỉ sau ACK START app mới chạy.
3. Arduino chống dội 20 ms, gửi snapshot D7/D8 khi bắt tay và mỗi heartbeat,
   cùng các cạnh có vật/hết vật. Snapshot không tự mở lượt; Start chỉ bật sau
   nền hợp lệ, ROI trống và trạng thái mới của hai cảm biến.
4. Cạnh có vật D7 mở một lượt nhận diện. Windows chờ màu ổn định trong ROI,
   cấp product_id, ghi SQLite rồi gửi RED/BLUE/YELLOW. Không có cạnh D7 thì
   không ghi lượt sản phẩm. Mỗi lượt chỉ gửi một màu, gắn token và command_id.
5. Arduino phát xung màu, trả ACK sau khi kết thúc xung. UI ghi **Đã phát xung**,
   không ghi phân loại cơ khí thành công vì chưa có phản hồi PLC.
6. ACK màu chưa giải phóng lượt ngay: app còn chờ D7 trống và ROI trống đủ
   exit_frames, sau đó mới nhận lượt kế. Giới hạn một lượt nhận dạng, không
   khẳng định toàn băng tải chỉ có một vật.
7. Xanh dương đi tới cuối băng tải theo xác nhận người dùng; vẫn phát BLUE/D3,
   PLC không được kích nhầm xi lanh gạt đỏ/vàng cho màu đó.
8. D8 hiện được gửi về Windows và ghi nhật ký; không mặc định là bằng chứng
   gạt đúng sản phẩm. PLC chịu trách nhiệm định thời/vị trí gạt từ tín hiệu màu.

Sau Start cần vùng trống đủ số frame cấu hình trước vật đầu và giữa hai vật.
Một lượt D7 chỉ nhận một kết quả. Vật kế tiếp đến trước ACK và khoảng trống sẽ
dừng; quá 10 giây chờ màu hoặc chờ vùng trống cũng dừng. Đây là timeout bảo vệ, không phải thời gian
vận chuyển tính từ khoảng cách 5/10 cm. Nếu camera nhìn vật trước khi D7 kích,
phải đặt lại ROI/cảm biến cho đúng thứ tự; chưa hỗ trợ ghép nhiều vật đồng thời.

STOP ưu tiên hủy lệnh đang chờ; màu không rõ/lỗi nhận diện/mất camera sẽ yêu cầu
STOP. Mất heartbeat 2 giây: firmware phát STOP và bỏ phiên. App chỉ duy trì RUN
khi nhận frame camera mới; mất frame quá 1,5 giây sẽ dừng serial. Boot/phiên mới
cũng phát STOP. Mỗi lần chỉ có một relay kích. ID lệnh chống phát lại xung trùng.
Xung STOP chỉ dừng cơ khí nếu PLC thực sự được đấu/lập trình nhận nó; watchdog
phần mềm không thay được mạch dừng khẩn phần cứng.

## Giao thức ASCII, kết thúc LF

- `VAA_HELLO <nonce16hex>` → `VAA_READY 2.1.0 <nonce> CONTROL_5_S2`
- `VAA_PING <nonce>`: heartbeat.
- `VAA_CMD <nonce> <id> START|STOP|RED|BLUE|YELLOW`
- `VAA_ACK <nonce> <id> <action>` hoặc `VAA_ERR <nonce> <id> <reason>`.
- `VAA_SENSOR <nonce> <sequence> <1|2> <0|1>`: cạnh; 1 có vật.
- `VAA_SNAPSHOT <nonce> <sequence> <1|2> <0|1>`: trạng thái ban đầu/heartbeat, không phải cạnh.
- `VAA_FAULT <nonce> WATCHDOG`.

Không tự chạy lại sau lỗi, không tự gửi lặp lệnh khi mất ACK. Kết nối lại rồi
kiểm tra camera/nền và nhấn Start. Thời gian xung 150 ms, polarity LOW và logic
PLC cần kiểm chứng với phần cứng thật trước khi chạy sản phẩm.

Khi app báo lỗi, nhấn Stop để xác nhận dừng, xử lý vật đang dở, chờ vùng/cảm biến
trống rồi mới Start. Lỗi nền/nhận diện cần lấy nền lại sau Stop. Không lấy nền để
xóa lỗi khi đang STARTING/STOPPING/FAULT. Mất trạng thái cảm biến 1,5 giây cũng
làm serial dừng và yêu cầu STOP; reconnect không tự chạy lại.

## Lưu ý sau rà bảng I/O

LOW/HIGH mô tả GPIO Uno, không phải mức tại PLC. INPUT_PULLUP có thể đọc trống
khi dây cảm biến hở; snapshot không xác nhận cảm biến đã đấu đúng. Mất nguồn Uno
không bảo đảm phát được xung STOP. Xem [bảng I/O đã rà](../../docs/IO_MAP.md) để
phân biệt IN điều khiển, tiếp điểm relay, nhãn ladder DEMO và các phép đo còn thiếu.
