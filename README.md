# MT5 Copy Trade (Python + WebSocket)

Hệ thống copy lệnh MetaTrader 5 theo mô hình **Host → WebSocket → nhiều Slave**, hỗ trợ kết nối qua mạng LAN / VPN bằng IP máy Host và giao diện Web (UI) trên Host để cấu hình riêng từng Slave.

## Tính năng chính

- **Host (`Host/`)**:
  - Theo dõi vị thế MT5 Host (`OPEN` / `CLOSE`) theo thời gian thực (mặc định 150ms/lần).
  - Gửi tín hiệu qua WebSocket (`/ws/slave`) đến các Slave đang bật copy.
  - **Web Dashboard UI** (`http://localhost:8000` hoặc `http://<HOST_IP>:8000`):
    - Tự động hiển thị địa chỉ IP LAN của máy Host để copy dán vào Slave.
    - Cấu hình **riêng cho từng Slave**:
      - Bật / Tắt copy
      - **Lot** (khối lượng giao dịch cố định)
      - **SL (point)** (`0` = không đặt SL)
      - **TP (point)** (`0` = không đặt TP)
      - **Khoảng nghỉ (Delay)**: `Không nghỉ`, `Cố định (ms)`, hoặc `Ngẫu nhiên (min - max ms)`
      - **Suffix symbol** (nếu broker Slave có đuôi như `.m`, `c`)
    - Khi bấm **Lưu**, cấu hình được lưu vào `Host/host_config.json` **và** đồng bộ ngay xuống Slave qua WebSocket mà không cần khởi động lại.
    - Có nút **Test Gửi Lệnh / Test Đóng Lệnh** và **Live Log** theo thời gian thực.

- **Slave (`Slave/`)**:
  - Nhập **Host IP** (và Port, Tên Slave, ID, Token tùy chọn) khi khởi động — tự lưu vào `Slave/slave_config.json` cho lần sau.
  - Nhận tín hiệu, áp dụng **delay ngẫu nhiên hoặc cố định** theo cấu hình từ Host rồi vào lệnh **theo giá thị trường hiện tại (market execution)**.
  - Tự tính giá SL/TP theo `point` của symbol trên broker Slave.
  - Lưu bảng ánh xạ `host_ticket -> slave_ticket` vào `Slave/ticket_map.json` để đóng đúng lệnh.
  - Tự động kết nối lại khi mất mạng.

- **Chế độ Simulation (Mô phỏng)**:
  - Nếu máy chưa cài thư viện `MetaTrader5` (hoặc chạy kèm cờ `--simulate`), Host và Slave tự chạy chế độ mô phỏng để bạn test kết nối mạng, UI, delay và SL/TP trước khi chạy thật.

---

## Cài đặt

> **Lưu ý:** Gói `MetaTrader5` trên Windows thường yêu cầu Python **3.10 – 3.13** (64-bit). Trong máy cần mở sẵn **MT5 Terminal** và bật nút **Algo Trading**.

Trên máy **Host**:
```bash
cd Host
pip install -r requirements.txt
```

Trên máy **Slave**:
```bash
cd Slave
pip install -r requirements.txt
```

---

## Cách chạy

### 1. Chạy Host
```bash
cd Host
python host_server.py
```
Hoặc chạy file `Host/start_host.bat`.

Mở trình duyệt vào `http://localhost:8000` (hoặc địa chỉ `LAN UI URL` in trên console). Ghi lại **Host IP** hiển thị ở góc trên bên phải.

### 2. Chạy Slave
```bash
cd Slave
python slave_client.py
```
Hoặc chạy file `Slave/start_slave.bat`.

Nhập **Host IP** của máy Host (ví dụ `192.168.1.10`) và đặt tên Slave. Lần sau bạn có thể chạy thẳng bằng tham số:
```bash
python slave_client.py --host 192.168.1.10 --port 8000 --name May-01
```

### 3. Test nhanh không cần MT5 (Simulation mode)
Mở 2 terminal:
```bash
# Terminal 1 (Host)
python Host/host_server.py --simulate

# Terminal 2 (Slave)
python Slave/slave_client.py --host 127.0.0.1 --port 8000 --id slave-test --name Test-01 --simulate
```
Sau đó mở `http://localhost:8000`, chỉnh **Lot / SL / TP / Delay (Ngẫu nhiên 200-1000ms)** → bấm **Lưu** → bấm **Test Gửi Lệnh** để xem log khớp lệnh kèm delay thực tế.

---

## Mở port Firewall trên máy Host (khi dùng qua mạng LAN)

Chạy PowerShell với quyền **Administrator** trên máy Host:
```powershell
New-NetFirewallRule -DisplayName "MT5Copy Host 8000" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow
```
Nếu dùng qua Internet khác mạng, hãy dùng VPN (như Tailscale / ZeroTier) hoặc NAT/Port Forward TCP port `8000` về máy Host, đồng thời đặt **Token** trên UI Host để bảo mật.
