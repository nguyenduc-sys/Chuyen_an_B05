# MES Uploader — Tải nội dung đo lên hệ thống MES

Phần mềm desktop (PySide6) đọc kết quả đo từ file (CSV/Excel) và tải lên hệ
thống **MES** qua API. Giao diện gồm **2 bên Trái / Phải** hoạt động **độc
lập** nhưng cùng **một lưu trình**, mỗi bên có 1 tay scan (cổng COM) riêng và
nhận tín hiệu chạy từ **PLC Mitsubishi** (MC Protocol 3E / SLMP).

---

## 1. Lưu trình mỗi bên

```
Chọn chuyên án + mã liệu + loại đầu (4X/8X/16X)  ->  Bấm "Bắt đầu"
        │
        ▼
Quét SN bằng tay scan của bên đó  (Trái = CCD1, Phải = CCD2)
        │
        ▼
Lặp N lần  (N = số đầu của loại đã chọn theo mã liệu):
   • PLC bật bit trigger (0 -> 1)  → app đọc DÒNG MỚI NHẤT trong file
   • theo kết quả OK/NG → lấy ẢNH MỚI NHẤT (OK/NG) và tải lên link đích (nền)
   • app ghi bit "done" = 1 → RESET bit trigger đã nhận về 0 → hạ done
        │
        ▼
Đủ N đầu  ->  GỘP dữ liệu  ->  POST 1 lần lên MES
   JSON: { "sn": "...", "stationName": "...", "empNo": "...", "timer": "L1: v1 - v2 - ...; L2: ..." }
        │
        ▼
Hiện kết quả  ->  quay lại chờ quét SN tiếp theo
```

Ví dụ: mã liệu **ABC** có *2 đầu 8X* và *1 đầu 16X*. Chọn ABC + 8X → chạy 2
lần (2 tín hiệu PLC) rồi tải 1 lần. Mã **BCD** có *4 đầu 8X* → chạy 4 lần.

---

## 2. Cài đặt & chạy

```bash
pip install -r requirements.txt
python run.py
```

- Lần đầu chạy sẽ tự tạo `config.json` (mặc định **bật chế độ giả lập** + 2 mã
  liệu mẫu ABC/BCD + trỏ vào `sample_data/`), giúp thử ngay **không cần phần
  cứng**.
- Sửa cấu hình bằng nút **⚙ Setting** trên giao diện (lưu vào `config.json`).
- Xem `config.example.json` để biết toàn bộ tham số.

> **🔒 Đăng nhập Setting:** bấm **⚙ Setting** sẽ hỏi **tài khoản + mật khẩu**, nhập
> đúng mới vào được. Mặc định **tài khoản `TDH` / mật khẩu `8888`**. Đổi mật khẩu
> trong **Setting > Tài khoản** (nhập mật khẩu hiện tại + mật khẩu mới, bấm *Đổi
> mật khẩu* rồi *OK* để lưu). Mật khẩu chỉ lưu dưới dạng **mã băm** trong
> `config.json` (không lưu thô).

> **Đổi ngôn ngữ:** vào **⚙ Setting > Chung > Ngôn ngữ** chọn **Tiếng Việt /
> 中文 / English**. Toàn bộ giao diện (cửa sổ chính, 2 panel, hộp thoại Setting,
> nhật ký/trạng thái) đổi **ngay lập tức** sang ngôn ngữ đã chọn; lựa chọn được
> lưu vào `config.json` (trường `"language"`) nên lần mở sau giữ nguyên. Bấm
> **Hủy** trong hộp thoại sẽ hoàn nguyên về ngôn ngữ trước đó.

### 3 chế độ chạy (⚙ Setting > Chung > Chế độ)

| Chế độ | PLC | SN |
|--------|-----|----|
| **Giả lập** | Mock (không cần PLC) | nhập tay (ô text + **Quét**) + nút **Tín hiệu PLC (giả lập)** |
| **PLC thật + nhập SN tay** | **thật** | nhập tay (ô text + **Quét**); tín hiệu trigger lấy từ **PLC thật** |
| **Thật (PLC + tay scan)** | **thật** | đọc từ **tay scan COM** |

> Chế độ **PLC thật + nhập SN tay** dùng để **test với PLC thật mà chưa cần tay
> scan**: gõ SN vào ô rồi bấm **Quét**, còn trigger/done vẫn chạy bằng PLC thật.

#### Dùng chung 1 máy quét cho cả 2 bên (⚙ Setting > Chung)

Tích **"Dùng chung 1 máy quét"** + **chọn cổng COM** máy quét chung (ô cổng COM là
**danh sách tự dò** các cổng đang có trên máy — vẫn gõ tay được nếu chưa cắm; áp
dụng ở chế độ **Thật**). Khi đó app **không mở 2 tay scan riêng** mà mở **1 tay
scan duy nhất**, quét **luân phiên**:

- Bắt đầu tới lượt **bên TRÁI** (panel trái **sáng lên** + băng "**ĐẾN LƯỢT QUÉT**").
- Quét 1 mã → app kiểm tra SN (GET). **Hợp lệ (OK)** → **chuyển lượt sang bên PHẢI**
  (bên trái tự chạy đo bằng PLC, song song). **Không hợp lệ (NG)** → **giữ lượt**,
  quét lại bên đó.
- Cứ thế luân phiên Trái → Phải → Trái… Bên đang tới lượt luôn được làm sáng để
  biết quét bên nào. (Phải bấm **Bắt đầu** ở cả 2 bên.)
> (Tương ứng `config.json`: `simulation` + `manual_sn`.)

#### Chỉ chạy 1 bên (⚙ Setting > Chung > *Chạy bên*)

Chọn **Cả hai bên** (mặc định), **Chỉ chạy bên TRÁI**, hoặc **Chỉ chạy bên PHẢI**.
Khi chỉ chạy 1 bên:
- Bên còn lại **bị KHÓA** trên giao diện (không Bắt đầu được).
- Thanh ghi **"hoàn thành scan"** (*Setting > Bên trái/phải > Thanh ghi kết quả SN*,
  vd `D4200`/`D4202`) được **ghi cho CẢ 2 bên** với **cùng giá trị** (bên đang
  chạy OK → cả 2 = 1; NG → cả 2 = 2), để PLC **không phải chờ** tín hiệu của bên
  không dùng. (Bên nào có cấu hình thanh ghi thì mới ghi.)

#### Chặn 2 bên trùng mã (tự động)

Khi chạy **cả 2 bên**: nếu **bên này đang chạy** một SN, **bên kia quét ĐÚNG mã
đó** sẽ **bị chặn** (hiện "SN BỊ CHẶN", ghi NG về PLC), chờ quét mã khác — **2 bên
phải khác mã nhau**. Mã được "giải phóng" khi bên đang chạy **hoàn tất / hủy /
dừng** (lúc đó bên kia mới quét lại được mã đó nếu cần).

### Thử nhanh ở chế độ giả lập
1. Bấm **Bắt đầu** ở 1 bên.
2. Gõ SN vào ô *"Nhập SN giả lập"* → bấm **Quét (giả lập)**.
3. Bấm **Tín hiệu PLC (giả lập)** đúng *số đầu* lần (vd ABC+8X = 2 lần).
4. App đọc dòng mới nhất mỗi lần, gộp lại và POST (xem log).

### Đóng gói thành 1 file `.exe` (Windows)

> **Bản `.exe` phải build TRÊN WINDOWS** — PyInstaller không build chéo
> (chạy trên Linux/macOS chỉ ra file cho chính hệ đó, không ra `.exe` Windows).
> Máy build cần **Python 3.9+** (khi cài nhớ tích *Add Python to PATH*).

1. Vào thư mục `mes_uploader_app`, **bấm đúp `build_exe.bat`** (hoặc trong `cmd`
   gõ `build_exe.bat`).
2. Script tự: cài `requirements-build.txt` (PySide6, pyserial, requests,
   openpyxl, PyInstaller) → đóng gói **1 file** → chép `sample_data/` +
   `config.example.json` ra cạnh exe.
3. Kết quả: **`dist\MES_Uploader.exe`**. Copy cả thư mục `dist` sang máy chạy.

- Lần đầu chạy exe sẽ tự tạo **`config.json` ngay CẠNH exe** (giữ nguyên các
  lần sau, sửa được). Vào **⚙ Setting** để trỏ đường dẫn dữ liệu / PLC / API
  thật của nhà máy.
- App là GUI nên đóng gói ở chế độ **không hiện cửa sổ console** (`--windowed`).
- **Icon**: `assets/ninja.ico` (icon file `.exe`) + `assets/ninja.png` (icon cửa
  sổ/thanh tác vụ). Muốn ĐỔI icon: thay 2 file này (giữ tên), hoặc sửa rồi chạy
  `python assets/make_icon.py` để sinh lại từ ảnh nguồn.
- Test cấu hình đóng gói trên Linux/macOS: `./build_exe.sh` (ra file chạy cho
  hệ đó để kiểm thử, **không** phải `.exe` Windows).

---

## 3. Cấu trúc file dữ liệu

```
<base_dir>/<sub_8x>/<YYYYMMDD>/CCD1*   ← bên trái  (8X)
<base_dir>/<sub_8x>/<YYYYMMDD>/CCD2*   ← bên phải  (8X)
<base_dir>/<sub_16x>/<YYYYMMDD>/CCD1*  ← bên trái  (16X)
<base_dir>/<sub_16x>/<YYYYMMDD>/CCD2*  ← bên phải  (16X)
```

Mỗi file có cột: `Time, Judge, IspTime, Data01 … DataNN`
- **Judge** = kết quả OK/NG (phần "jugle").
- **Data01..N** = các giá trị đo (số cột tự nhận, không cố định).
- "Lấy nội dung mới nhất" = **mỗi tín hiệu PLC đọc lại file** và lấy **dòng cuối
  cùng** (mới nhất). Máy đo ghi thêm 1 dòng cho mỗi đầu nên 2 đầu của 1 SN đọc
  được 2 dòng khác nhau.

> **Chọn định dạng đọc** (⚙ Setting > Chung > *Đọc file đo*): thư mục ngày thường
> có cả `CCD1_NearStack.csv` lẫn `.xlsx`. 3 lựa chọn:
> - **Chỉ đọc `.xlsx`** (mặc định): chỉ lấy `.xlsx` (giá trị đầy đủ độ chính xác,
>   giữ màu); thiếu `.xlsx` thì báo lỗi.
> - **Ưu tiên `.xlsx`, thiếu thì `.csv`**: dùng `.xlsx`, nếu không có thì tự đọc
>   `.csv` (lưới an toàn).
> - **Đọc cả `.csv`/`.xlsx`**: lấy file mới nhất bất kể đuôi (`.csv` nhẹ/chắc
>   nhưng giá trị bị làm tròn).

### Dữ liệu cập nhật theo ngày — báo lỗi khi thiếu

File được xuất theo thư mục ngày `YYYYMMDD`. Mặc định **`require_today = true`**:
phần mềm **chỉ đọc dữ liệu của NGÀY HÔM NAY**. Nếu khi nhận tín hiệu chạy mà:

- **thiếu thư mục ngày hôm nay**, hoặc
- thư mục ngày hôm nay **chưa có file** CCD1*/CCD2*, hoặc
- file **chưa có dòng dữ liệu** nào,

thì phần mềm **BÁO LỖI rõ ràng** (banner đỏ "LỖI DỮ LIỆU" + 1 dòng LỖI trong
bảng + ghi nhật ký kèm đường dẫn còn thiếu), **HỦY SN đang chạy và KHÔNG tải
lên MES** — tránh lấy nhầm dữ liệu của ngày cũ. Vẫn nhả handshake để PLC không
bị treo; thao tác viên xử lý rồi quét lại.

> Bỏ chọn *"Chỉ lấy dữ liệu của ngày hôm nay"* trong **Setting > Chung**
> (`require_today = false`) nếu muốn cho phép lấy dữ liệu ở thư mục ngày mới
> nhất hiện có (kể cả ngày cũ).

---

## 4. Cấu hình PLC (handshake bằng bit)

> 📘 **Chưa quen tín hiệu PLC?** Xem
> [docs/HUONG_DAN_TIN_HIEU_PLC.md](docs/HUONG_DAN_TIN_HIEU_PLC.md) — giải thích
> trigger / done / thanh ghi SN và toàn bộ lưu trình bằng ngôn ngữ đời thường,
> có sơ đồ và bảng chẩn đoán lỗi.

Theo từng bên, mỗi loại đầu có 2 địa chỉ bit (đặt trong Setting > Bên trái/phải):

| Tham số | Ý nghĩa | Mặc định Trái | Mặc định Phải |
|--------|---------|--------------|--------------|
| `trig_4x`  | PLC bật =1 báo "chạy" đầu 4X (app đọc)   | M120 | M220 |
| `done_4x`  | app ghi =1 báo "hoàn thành" 4X về PLC    | M121 | M221 |
| `trig_8x`  | PLC bật =1 báo "chạy" đầu 8X (app đọc)   | M100 | M200 |
| `done_8x`  | app ghi =1 báo "hoàn thành" 8X về PLC    | M101 | M201 |
| `trig_16x` | PLC bật =1 báo "chạy" đầu 16X            | M110 | M210 |
| `done_16x` | app ghi =1 báo "hoàn thành" 16X về PLC   | M111 | M211 |
| `sn_result_reg` | app ghi **kết quả kiểm tra SN**: `1`=OK, `2`=NG (thanh ghi word, vd `D100`/`D200`; trống = không ghi) | D100 | D200 |

- **Giao thức** (Setting > PLC > *Giao thức*): chọn **Mitsubishi SLMP** (MC 3E,
  mặc định), **Omron FINS/TCP**, hoặc **Modbus TCP**.
  - **SLMP** (Mitsubishi FX5U…): *Data Code* phải khớp PLC — **Binary** (mặc
    định) hoặc **ASCII**. Cổng thường do bạn cấu hình (vd 4999/5000). Địa chỉ
    dùng tên thiết bị `D…`/`M…`.
  - **Omron FINS/TCP** (NX / NJ / CJ / CS): cổng mặc định **9600**. Hai ô *Node
    PLC* / *Node nguồn* **để 0** — app tự lấy khi bắt tay. **Cách viết địa chỉ
    KHÁC Mitsubishi** (xem mục 4.1 ngay dưới).
  - **Modbus TCP**: cổng thường **502**, *Unit ID* (FX5U thường 255). Địa chỉ:
    **`D…` → Holding Register**, **`M…` → Coil**; **số = địa chỉ Modbus** (vd
    `D4200` = Holding Register 4200). PLC phải bật **Modbus/TCP server** và map
    địa chỉ Modbus ↔ D/M (Modbus Device Assignment).
  - Dùng nút **Test đọc PLC** (Setting > PLC) để dò nhanh. Đổi giao thức thì cổng
    tự nhảy về mặc định của giao thức đó (5000 / 9600 / 502) — trừ khi bạn đã tự
    đặt cổng riêng.
- **Địa chỉ trigger/done nhận BIT hoặc WORD**: với **word**, app coi **giá trị
  ≠ 0 = "chạy"**, ghi done = 1 và reset trigger = 0. App **tự nhận** loại theo
  giao thức đang chọn:
  - Mitsubishi / Modbus: theo **tiền tố** — `M/X/Y/L/B` = bit, `D/W/R` = word.
  - Omron: theo **dấu chấm** — `W100.05` = bit, `D100` = word.

### 4.1. Cách viết địa chỉ khi dùng PLC Omron

> Chỉ áp dụng khi *Giao thức* = **Omron FINS/TCP**. Chọn SLMP/Modbus thì mọi thứ
> giữ nguyên như cũ.

Omron **KHÔNG có vùng `M`**. Quy tắc: **có dấu chấm = BIT, không chấm = WORD**.

| Viết | Nghĩa | Dùng cho |
|------|-------|----------|
| `W100.05` | Work area, word 100, bit 5 | `trig_*` / `done_*` |
| `CIO2.00` | CIO, word 2, bit 0        | `trig_*` / `done_*` |
| `H0.01`   | Holding, word 0, bit 1     | `trig_*` / `done_*` |
| `D100`    | DM word 100                | `sn_result_reg` (ghi 1 = OK, 2 = NG) |
| `A100`    | Auxiliary word 100         | (ít dùng) |

Vùng hỗ trợ: `D` (DM), `W` (WR), `H` (HR), `A` (AR), `CIO`. Viết dài cũng được
(`DM100`, `WR100.05`, `HR0.01`). Bỏ tiền tố (`100`) = vùng DM.

> ⚠️ Nếu đổi sang Omron mà **quên sửa các ô địa chỉ** trong *Setting > Bên
> trái/phải* (vẫn để `M100`, `M101`…), app sẽ báo lỗi rõ trong nhật ký:
> *"Omron khong co vung 'M'… Dung D/W/H/A/CIO"*. Đổi hết `M…` sang `W…`/`CIO…`
> có kèm số bit là chạy.

**Phía PLC (Sysmac Studio, dòng NX/NJ):**
1. Cổng **EtherNet/IP** tích hợp: đặt IP cho PLC (vd 192.168.1.250).
2. Bật **FINS/TCP** (cổng mặc định **9600**).
3. Các vùng CIO/WR/HR/DM trên NX/NJ là "bộ nhớ kiểu CJ": cần **cấp phát** trong
   phần *Memory Settings for CJ-series Units* rồi khai báo biến có **AT
   specification** (vd biến gán `%D100`, `%W100.05`) thì FINS mới đọc/ghi được.
   Tên menu có thể khác đôi chút tùy phiên bản Sysmac Studio.
4. **Node address** của PLC thường = octet cuối của IP (…250 → node 250) — app
   tự lấy khi bắt tay nên bình thường **không cần nhập tay**.
- **MỘT kết nối PLC dùng chung** cho cả app (cả 2 bên + nút Test). Bấm
  **"Kết nối PLC"** trên thanh tiêu đề **một lần**; sau đó **Bắt đầu** mỗi bên
  chỉ đọc/ghi qua kết nối đó, **không mở thêm kết nối**. (FX5U mỗi cổng/slot chỉ
  cho 1 kết nối — nếu HMI đã dùng 1 cổng thì tạo **SLMP Connection khác** cho
  app ở cổng riêng.) IP/Port chung đặt ở tab **PLC**.
- Bắt tay: app phát hiện **sườn lên** của bit trigger → đọc dữ liệu → ghi
  `done=1` → **RESET bit trigger đã nhận về 0** → hạ `done=0` → sẵn sàng cho đầu
  tiếp theo. (App tự ghi trigger về 0 sau khi nhận — PLC pulse trigger rồi chờ
  app reset.)
- **Kiểm tra SN (GET)** xong, app ghi kết quả về `sn_result_reg`: **OK→1, NG→2**
  (xem mục API). Để PLC biết SN có hợp lệ để chạy hay không.

---

## 5. API MES

> **Mỗi loại đầu (4X / 8X / 16X) có API riêng.** Chọn loại đầu nào thì cả
> bước kiểm tra SN (GET) lẫn upload (POST) đều chạy theo **endpoint của loại
> đầu đó** (`Setting > API MES > "API đầu 4X/8X/16X"`). Mỗi loại đầu cũng có
> **`stationName` riêng**. Các tham số kết nối (timeout, retry, SSL, proxy) và
> **`empNo`** (mã nhân viên) **dùng chung** cho mọi loại đầu.

### 5.1. Kiểm tra SN bằng GET (trước khi chạy)

Ngay sau khi quét SN (trước khi nhận tín hiệu PLC), app gọi **GET** để hỏi MES
xem SN có được phép chạy không:

```
GET  <check_url_prefix> + SN + <check_url_suffix>
SN hợp lệ  ⇔  nội dung trả về BẰNG ĐÚNG `check_ok_value` (mặc định "0")
```

> Giống `main.py`: `req = requests.get(sn_link1 + SN + sn_link2)` rồi
> `if req.text == '0'`. So khớp **bằng đúng** (không phải "chứa") để tránh nhận
> nhầm phản hồi lỗi có lẫn ký tự `0` (mã lỗi, số đếm…). Để trống
> `check_ok_value` → chỉ cần HTTP 2xx.

- **Hợp lệ** → cho chạy bình thường.
- **Không hợp lệ / GET lỗi mạng / HTTP ≠ 2xx** → **CHẶN**: hiện "SN BỊ CHẶN"
  (banner hổ phách + dòng CHẶN trong bảng kèm lý do từ MES), **không chạy, không
  tải lên**, chờ **quét mã khác**.
- Tắt kiểm tra: bỏ chọn *"Bật kiểm tra SN bằng GET"* trong Setting > API
  (`check_enabled=false`).

### 5.2. Upload bằng POST (sau khi xong tất cả đầu)

`requests.post(url, json=payload)` — 1 SN gọi **1 lần** sau khi xong tất cả đầu.

```json
{
  "sn": "SN123",
  "stationName": "STATION-8X",
  "empNo": "V3081479",
  "timer": "L1: 24.8 - 22.831 - … - 0.818; L2: 22.8 - … - 10.1"
}
```

- `sn` = mã quét từ tay scan.
- `stationName` = tên trạm theo **loại đầu** đang chạy (4X / 8X / 16X mỗi loại
  một tên — đặt trong `Setting > API MES > "API đầu …" > Tên trạm`).
- `empNo` = mã nhân viên (dùng chung, đặt ở `Setting > API MES > Mã nhân viên`).
- `timer` = **toàn bộ giá trị đo** của các đầu, mỗi lần đọc là 1 nhóm
  `L<M>: v1 - v2 - … - vN`:
  - `M` = thứ tự lần đọc (đầu), bắt đầu từ 1 → `L1`, `L2`, …
  - các **giá trị trong 1 đầu** cách nhau bằng `" - "`; các **nhóm (đầu)** cách
    nhau bằng `"; "`.
  - Ví dụ 2 đầu 8X: `L1: 24.8 - 22.831 - … - 0.818; L2: 22.8 - … - 10.1`.
- **POST thành công** ⇔ HTTP 2xx **và** body CHỨA `post_ok_contains` (mặc định
  "200"). Để trống `post_ok_contains` → chỉ cần HTTP 2xx. Body không khớp →
  báo "gửi lỗi" (banner hổ phách, cột MES `✗`).
- Có retry (lùi dần 2/4/8s) khi lỗi mạng.
- **Bật/tắt gửi `timer`:** `Setting > API MES > "Tải nội dung 'timer' (giá trị
  đo) lên MES"`. Tắt → body chỉ còn `sn` + `stationName` + `empNo` (KHÔNG gửi
  `timer`).

> **Nhật ký ra file (audit):** bật ở `Setting > Chung > "Lưu nhật ký quét mã /
> tải MES ra file"`. Mỗi ngày 1 file `logs/scan_YYYYMMDD.log` ghi lại trạng thái
> quét mã, **dữ liệu đã gửi** (kèm `timer`) và **phản hồi của MES** (mã HTTP +
> nội dung trả về). Thư mục log để trống = `logs/` cạnh ứng dụng.

> **Lưu giá trị đo ra Excel:** bật ở `Setting > Chung > "Lưu giá trị đo ra Excel"`.
> Tạo **file mới** `.xlsx` **theo ngày** (KHÔNG copy cả file gốc): mỗi lần đọc chỉ
> lấy **dòng cuối** của file đo gốc (đọc nhẹ, không nạp cả file) rồi **append 1
> dòng** kèm **cột `SN` ở đầu**: `SN, Time, Judge, IspTime, Data01, … DataN`.
> **Giữ định dạng từng ô** của dòng cuối: **màu chữ** (ô đỏ = ngoài ngưỡng), **in
> đậm** (header), **number format** (vd `0.000`), màu nền nếu có.
> **Mỗi loại đầu `4X` / `8X` / `16X` lưu vào THƯ MỤC RIÊNG** (chọn trong Setting;
> để trống thì dùng "Thư mục chung", trống nữa = `excel_data/` cạnh ứng dụng).
> File: `<thư mục đầu>/<YYYYMMDD>/<tên>.xlsx`, trong đó **tên file đo gốc đổi
> `CCD1`→`Left`, `CCD2`→`Right`** (vd `CCD1_NearStack.csv` → `Left_NearStack.xlsx`);
> `SN` vẫn là **cột** bên trong. Ghi chạy ở **luồng nền**.

> **Chờ máy ghi xong (tối đa):** `Setting > Chung` (`trigger_delay_ms`). Sau khi
> nhận tín hiệu PLC, worker **ĐỢI máy đo GHI XONG file** rồi mới đọc. Máy đo
> thường **ghi file trễ hơn tín hiệu**, đọc ngay sẽ **lấy nhầm dòng cũ ('trước 1
> cái')** hoặc gặp **file đang ghi dở / bị khóa**. Cơ chế:
> - **Theo dõi file tới khi ỔN ĐỊNH** (`mtime`/`size` ngừng thay đổi = máy đã ghi
>   xong & đóng file), VÀ phải có **DÒNG MỚI** thì mới đọc.
> - Trong lúc đợi, ô **OK/NG** hiện **"⏳ ĐANG LẤY DỮ LIỆU…"** (đừng chạy sản phẩm
>   mới cho tới khi lấy xong).
> - **Quá thời gian mà chưa lấy được → HỦY lần đo + cảnh báo** ("LỖI DỮ LIỆU"),
>   **KHÔNG dùng dữ liệu cũ** (đặt đủ lớn để máy kịp ghi, vd 3000–5000 ms).
> - `0` = đọc ngay 'dòng hiện có', không chờ. Chờ kiểu **ngắt được**.

> **Lưu trình không đổi:** quét SN → kiểm tra GET → (nhận tín hiệu PLC → **chờ
> `trigger_delay_ms`** → đọc số liệu/ảnh) × số đầu → POST. Trong suốt quá trình
> này **mọi mã quét mới đều bị bỏ qua**; chỉ sau khi POST xong (hoặc SN bị
> chặn/lỗi) mới nhận mã tiếp theo.

---

## 6. Tải ảnh AOI lên link mạng

> Cấu hình ở **⚙ Setting > Tải ảnh**. Sau **mỗi đầu** (mỗi tín hiệu PLC), ngoài
> đọc dữ liệu, app còn lấy **ảnh mới nhất** theo kết quả OK/NG và **copy** lên
> link đích. **Mỗi loại đầu (4X / 8X / 16X) có thư mục nguồn + link đích riêng.**

**Nguồn (ở máy)** — `source_dir` trỏ tới **thư mục trạm** (chứa `Image/`):

```
<source_dir>/Image/<YYYYMMDD>/CCD1/OK|NG/   ← ảnh bên TRÁI  (vd .../20260606/CCD1/OK)
<source_dir>/Image/<YYYYMMDD>/CCD2/OK|NG/   ← ảnh bên PHẢI
```

**Đích (link mạng)** — `<upload_dir>/<YYYYMMDD>/` (**KHÔNG còn thư mục con CCD**;
phân biệt bên bằng `_Left_`/`_Right_` ngay trong **tên file**):

```
<upload_dir>/<YYYYMMDD>/   (vd //10.222.48.222/16X_RA-1/20260606/)
```

- **Bên** quyết định **CCD** (chọn thư mục nguồn) và **nhãn bên trong tên file**:
  Trái = `CCD1` → `Left`, Phải = `CCD2` → `Right` (theo *Tiền tố file* của mỗi
  bên). **Kết quả** quyết định thư mục con nguồn: `OK`/`NG` (theo judge).
- Lấy **ảnh mới nhất** (theo thời gian sửa đổi) trong `…/<CCD>/<OK|NG>` rồi tải
  **thẳng** vào `…/<YYYYMMDD>/` ở đích (cả hai bên chung 1 thư mục ngày).
- **Ảnh tải lên LUÔN là `.jpg` nén:** nguồn `.jpg` giữ nguyên (copy, không nén
  lại), nguồn PNG/BMP… được **chuyển sang `.jpg`** theo *Chất lượng nén JPG*
  (`Setting > Tải ảnh`, mặc định 85).
- **Đổi tên** khi tải lên: `<SN>_<YYYY.MM.DD HH.MM.SS>_<Left|Right>_<Passed|Failed>_#<thứ tự đầu>.jpg`
  (Left = CCD1, Right = CCD2; Passed = OK, Failed = NG; `_#1`, `_#2`… theo **từng
  đầu** của SN, vd 2 đầu 8X → `_#1`, `_#2`). Ví dụ:
  `123456_2026.06.09 18.34.15_Left_Passed_#1.jpg`.
- **"Tải lên"** = ghi file (copy nếu nguồn `.jpg`, nén lại nếu PNG/BMP…) sang
  đường dẫn chia sẻ mạng (UNC, vd `//10.222.48.222/<tên trạm>`). Việc tải chạy ở
  **luồng nền** nên **không làm chậm dây chuyền**; thành công/lỗi đều ghi vào
  **NHẬT KÝ** (dòng `[ẢNH]`).
- Ngày dùng định dạng **YYYYMMDD** (giống thư mục Data). Tham số chung: tên thư
  mục con ảnh (`Image`), tên thư mục `OK`/`NG`, danh sách phần mở rộng ảnh.
- Thư mục ngày nguồn theo cờ **"Chỉ lấy dữ liệu của ngày hôm nay"** (mục
  *Setting > Chung*): bật → chỉ lấy ảnh **hôm nay**; tắt → lùi về **ngày mới
  nhất** có ảnh.
- Tắt toàn bộ: bỏ chọn *"Bật tải ảnh AOI lên link đích"*. Loại đầu nào **chưa
  điền** thư mục nguồn/đích sẽ **bỏ qua im lặng**.

---

## 7. Cấu trúc mã nguồn

```
run.py                         điểm chạy (PySide6)
config.example.json            mẫu cấu hình
mes_uploader/
  config.py                    nạp/lưu cấu hình JSON, mã liệu, địa chỉ bit
  i18n.py                      đa ngôn ngữ Việt/Trung/Anh (gettext, đổi nóng)
  material_import.py           nhập danh sách mã liệu từ file Excel/CSV
  data_reader.py               tìm file mới nhất + đọc dòng mới nhất (CSV/XLSX)
  mes_api.py                   dựng payload + POST (retry)
  image_uploader.py            lấy ảnh OK/NG mới nhất + đổi tên + copy lên link
  hardware/
    mitsubishi_plc.py          MC Protocol 3E (module gốc của bạn)
    omron_fins.py              FINS/TCP cho PLC Omron NX/NJ/CJ/CS
    modbus_tcp.py              Modbus/TCP
    plc_client.py              wrapper kết nối (PlcClient / OmronPlcClient)
                               + MockPlcClient (giả lập)
    scanner.py                 đọc tay scan qua COM (pyserial)
  core/
    side_worker.py             máy trạng thái lưu trình 1 bên (độc lập Qt)
  ui/
    main_window.py             cửa sổ chính (2 panel + Setting)
    side_panel.py              panel 1 bên
    settings_dialog.py         hộp thoại Setting + quản lý mã liệu
tests/                         kiểm thử headless (không cần phần cứng)
sample_data/                   dữ liệu mẫu để chạy thử
```

Chạy test (không cần phần cứng / Qt):
```bash
python -m tests.test_data_reader          # đọc CSV/XLSX + dựng payload
python -m tests.test_worker               # lưu trình 1 bên (gộp đầu, POST)
python -m tests.test_date_required        # đọc theo ngày + báo lỗi khi thiếu
python -m tests.test_worker_missing_today # thiếu dữ liệu hôm nay -> hủy, không POST
python -m tests.test_api_check            # GET kiểm tra SN + POST theo body
python -m tests.test_worker_check_sn      # SN bị chặn -> chờ quét lại; SN tốt -> POST
python -m tests.test_material_import      # nhập mã liệu từ Excel/CSV
python -m tests.test_config_api           # API riêng theo loại đầu + migrate cấu hình cũ
python -m tests.test_i18n                 # đa ngôn ngữ Việt/Trung/Anh + lưu 'language'
python -m tests.test_image_uploader       # tải ảnh AOI: lấy ảnh mới nhất + đổi tên + copy
python -m tests.test_omron_plc            # PLC Omron FINS/TCP + lưu trình không đổi
```

> `tests/test_omron_plc.py` dựng **1 PLC Omron GIẢ** (FINS/TCP server chạy ở
> localhost, xem `tests/fake_omron.py`) nên kiểm thử được đọc/ghi word + bit, tự
> kết nối lại khi rớt mạng, và chạy trọn lưu trình 1 bên — **không cần PLC thật**.

---

## 8. Quản lý mã liệu (kèm nhập từ Excel)

Vào **⚙ Setting > Mã liệu**. Mỗi mã liệu thuộc một **Chuyên án** và gồm:
**Tên mã liệu**, **Số đầu 4X / 8X / 16X** (số đầu = số lần nhận tín hiệu PLC
trước khi gộp & POST). Ngoài giao diện chọn **Chuyên án → Mã liệu → Loại đầu**;
mỗi chuyên án có danh sách mã liệu riêng và chỉ hiện đúng các loại đầu mà mã
liệu thực sự có.

- **Thêm mã liệu / Xóa dòng chọn**: thêm/sửa/xóa trực tiếp trong bảng.
- **Nhập từ Excel…**: chọn 1 file `.xlsx`/`.xls`/`.csv` để nạp **hàng loạt**:
  - Cột: `Chuyên án | Tên mã liệu | Số đầu 4X | Số đầu 8X | Số đầu 16X`. Cột
    **Chuyên án** và **Số đầu 4X** là **tùy chọn** (thiếu Chuyên án = nhóm
    chung; thiếu cột số đầu nào = 0 đầu loại đó).
  - **Tự nhận dòng tiêu đề** (kể cả tiếng Việt có dấu, không phân biệt thứ tự
    cột); nếu file **không có tiêu đề** thì đọc theo thứ tự cột cũ (1 = tên,
    2 = số đầu 8X, 3 = số đầu 16X). Muốn nhập **Chuyên án** hoặc **Số đầu 4X**
    thì file cần có dòng tiêu đề.
  - Tự nhận diện CSV hay Excel **theo nội dung** (dùng chung bộ đọc với dữ
    liệu đo). Dòng trống và dòng **không có tên mã** sẽ bị bỏ qua.
  - **Gộp theo (chuyên án + tên)**: mã trùng sẽ được **cập nhật** số đầu, mã
    mới sẽ **thêm** vào bảng. Sau khi nhập xong, bấm **OK** để lưu vào
    `config.json`.
- File mẫu: `sample_data/mau_ma_lieu.xlsx` (5 cột như trên, gom theo chuyên án).

> Lưu ý: nút *Nhập từ Excel* chỉ đổ dữ liệu vào bảng — phải bấm **OK** ở hộp
> thoại Setting thì cấu hình mới được ghi xuống `config.json`.

---

## 9. Giả định hiện tại (báo nếu cần đổi)

1. **1 PLC dùng chung** 2 bên (vẫn hỗ trợ 2 PLC qua IP/Port riêng mỗi bên).
2. Chọn **Chuyên án → Mã liệu → Loại đầu** trên panel; chỉ hiện loại đầu
   (4X/8X/16X) mà mã liệu có; số lần chạy lấy theo mã liệu.
3. Quét SN **trước**, rồi mới tới các tín hiệu chạy của PLC.
4. Kết quả OK/NG = tổng hợp Judge (NG nếu có bất kỳ đầu NG) — chỉ dùng để
   **hiển thị** trên giao diện; body POST mới (`sn/stationName/empNo/timer`)
   không gửi trường này.
5. Tay trái → panel trái (CCD1), tay phải → panel phải (CCD2).
6. **Tải ảnh = copy file** lên thư mục chia sẻ mạng (UNC). Thư mục nguồn/đích
   đặt **theo loại đầu** (4X/8X/16X), **dùng chung cho cả 2 bên** — nếu mỗi bên
   cần thư mục ảnh riêng thì báo để tách thêm chiều Trái/Phải.
