# Arduino Uno R3 điều khiển phân loại

Firmware `vaa_bridge/vaa_bridge.ino` phiên bản 4.3.2. USB serial 115200 baud.
Windows nhận diện màu từ camera. Arduino theo dõi hai cảm biến, quản lý chu kỳ
phân loại và phát xung điều khiển.

| Chân Uno | Thiết bị | Logic |
|---|---|---|
| D2 | Driver/relay gạt đỏ tại D7 | Xung LOW. Mặc định 350 ms, chỉnh được qua `VAA_CFG` |
| D3 | Driver/relay gạt xanh tại D8 | Xung LOW. Mặc định 350 ms, chỉnh được qua `VAA_CFG` |
| D4 | Đèn hoặc ngõ báo vàng tại D8 | Xung LOW 150 ms. Vật đi thẳng |
| D5 | Relay nút nhấn START của PLC | Xung LOW 150 ms, rồi trở về HIGH |
| D6 | Relay nút nhấn STOP của PLC | Xung LOW 150 ms, rồi trở về HIGH |
| D7 | Cảm biến trạm 1, sau vùng camera | INPUT_PULLUP. LOW có vật, HIGH trống |
| D8 | Cảm biến trạm 2, sau trạm 1 | INPUT_PULLUP. LOW có vật, HIGH trống |

Lọc dội cảm biến 25 ms khi có vật và 60 ms khi trống. D0/D1 dành cho USB serial.
Driver/relay phải tương thích tín hiệu 5 V và ngõ kích LOW. Cấp nguồn tải qua
driver hoặc tiếp điểm phù hợp. Ngõ cảm biến 12/24 V cần cách ly hoặc chuyển mức
trước D7/D8. PLC duy trì trạng thái chạy sau xung D5 và phải nhận xung D6 để dừng.
Cần xác minh D6 nối tới đúng ngõ STOP của PLC. Mạch dừng khẩn phải hoạt động độc lập khi Uno reset hoặc mất nguồn.

## Luồng vận hành

1. Đặt camera trước D7 để Windows gửi màu theo thứ tự vật đi vào băng, trước
   khi vật tới D7. Căn vị trí D7 và D8 theo hành trình gạt đỏ và gạt xanh.
2. Để trống ROI và hai cảm biến rồi nhấn START. Uno phát một xung D5 và tiếp tục phân loại sau khi D5 nhả.
3. Uno ACK lệnh màu khi đưa vào hàng đợi. Tại D7, Uno gạt vật đỏ qua D2 và
   chuyển vật xanh/vàng sang hàng đợi D8. Tại D8, Uno gạt xanh qua D3 hoặc
   báo vàng qua D4. App đếm vật khi Uno báo tới trạm xử lý.
4. Uno dừng nếu một cạnh cảm biến không có vật tương ứng trong hàng đợi,
   hàng đợi đầy hoặc quá hạn 15 giây ở một chặng, xung cùng ngõ bị chồng
   hoặc bỏ lỡ thời điểm phát. Mất heartbeat quá 4 giây cũng yêu cầu dừng qua D6.
5. STOP tắt D5, hủy hàng đợi và xung màu, nháy D6 rồi ACK. Kết nối lại ở
   trạng thái dừng.

Ở chế độ **Chỉ xuất tín hiệu**, cả ba màu tiếp tục qua D8 theo thứ tự. Vật đỏ
vẫn được đếm và phát D2 tại D7. Khi vật đỏ đi qua D8, Uno ghi `VAA_PASSED`
cùng ID lệnh. Bộ đếm và các chân D2/D3/D4 giữ nguyên ở cạnh D8 của vật đỏ.
Chọn chế độ khi kết nối. Uno xác nhận chế độ trước khi giao diện cho START.
Trong chế độ test, Uno để ngõ màu nghỉ ít nhất 25 ms giữa hai xung cùng chân.
Khe trống đo được từ 25 đến dưới 60 ms, sau đó có cạnh vật ổn định, sẽ
báo `SHORT_GAP_D7` hoặc `SHORT_GAP_D8` và dừng trước khi lấy vật từ hàng đợi.
Camera dừng lượt khi màu mới ổn định mà ROI chưa đủ frame trống ở giữa.
Vật chạm nhau cùng màu có thể xuất hiện như một vật duy nhất.

Hai cảm biến chỉ báo có vật. Ghép màu theo thứ tự FIFO nên camera phải chốt
đúng một màu cho mỗi vật và các vật phải qua theo thứ tự. Cần đủ khoảng cách
để cảm biến về trạng thái trống giữa hai vật và tránh hai lượt đòi cùng một
ngõ ra khi xung trước còn hiệu lực. Xung GPIO hoàn tất chỉ xác nhận tín hiệu
tại Uno. Kiểm chứng relay, van và việc vật về đúng khay trên cơ cấu thật.

## Test từng ngõ màu

Dừng băng, để D7/D8 trống và giữ vùng gạt trống. Chạy từng lệnh, sau khi đóng
tiến trình đang giữ COM9. Test giữ D5 ở trạng thái dừng.

```powershell
.\vaa-cli.cmd --port COM9 --pulse-relay red
.\vaa-cli.cmd --port COM9 --pulse-relay blue
.\vaa-cli.cmd --port COM9 --pulse-relay yellow
```

Đỏ kích D2, xanh kích D3, vàng kích D4. ACK test báo Uno đã hoàn tất xung.
Nếu cảm biến phát hiện vật trong lúc test, Uno hủy xung.

## Giao thức ASCII kết thúc LF

- `VAA_HELLO <nonce16hex>` → `VAA_READY 4.3.2 <nonce> DIRECT_5_S2`.
- `VAA_PING <nonce>` gia hạn heartbeat và yêu cầu snapshot cả hai cảm biến.
- `VAA_MODE <nonce> PHYSICAL|SIGNALS` chọn chế độ khi băng dừng. Uno phản hồi
  `VAA_MODE_OK <nonce> <mode>`.
- `VAA_CFG <nonce> <delay_ms> <pulse_ms>` cấu hình độ trễ và độ dài xung D2/D3.
- `VAA_CMD <nonce> <id> START|STOP|RED|BLUE|YELLOW|TEST_R|TEST_B|TEST_Y`.
- `VAA_ACK <nonce> <id> <action>` hoặc `VAA_ERR <nonce> <id> <reason>`.
- `VAA_SENSOR <nonce> <sequence> <1|2> <0|1>` báo cạnh.
  `VAA_SNAPSHOT` dùng cùng cấu trúc để báo trạng thái. 1 biểu thị có vật.
- `VAA_ARRIVED <nonce> <id> D7|D8` báo vật tới trạm gắn với lệnh màu.
- `VAA_PASSED <nonce> <id> D8` ghi nhận vật đỏ đi tiếp qua D8 trong chế độ test.
- `VAA_PULSED <nonce> <id> D2|D3|D4` báo xung của lệnh màu đã hoàn tất.
- `VAA_FAULT <nonce> <reason>` báo Uno đã hủy chu kỳ và kích D6 yêu cầu PLC dừng. Kết nối lại sau khi vùng trống.

App xác nhận firmware trước khi phát lệnh. Đóng tiến trình giữ cổng
serial trước khi nạp bằng
`arduino-cli compile --fqbn arduino:avr:uno --upload --port COM9 firmware/uno/vaa_bridge`.
Dùng cổng thực tế của Uno.
