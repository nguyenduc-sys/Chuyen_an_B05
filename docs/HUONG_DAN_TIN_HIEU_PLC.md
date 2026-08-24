# Hiểu tín hiệu PLC của app MES Uploader (dành cho người KHÔNG biết code)

Tài liệu này giải thích **3 loại tín hiệu** mà app dùng để nói chuyện với PLC:

1. **Thanh ghi TRIGGER** (`trig_4x` / `trig_8x` / `trig_16x`) — PLC gọi app
2. **Thanh ghi DONE** (`done_4x` / `done_8x` / `done_16x`) — app trả lời PLC
3. **Thanh ghi SN** (`sn_result_reg`) — app báo mã hàng có hợp lệ không

Đọc xong bạn sẽ biết **toàn bộ lưu trình** của app từ lúc quét mã tới lúc gửi
dữ liệu lên MES.

---

## 1. Ý tưởng chung: PLC và app là 2 người nói chuyện qua "bảng tin"

App **không** có dây nối trực tiếp với PLC theo kiểu ra lệnh. Thay vào đó,
trong bộ nhớ PLC có vài **ô nhớ** (gọi là *thanh ghi* / *bit*). Cả hai bên
cùng nhìn vào các ô đó:

- **PLC ghi vào ô** → app đọc thấy → app biết phải làm gì.
- **App ghi vào ô** → PLC đọc thấy → PLC biết app đã làm xong.

Giống như hai người để giấy nhớ lên cùng một cái bảng. Mỗi ô nhớ có một **tên
địa chỉ**, ví dụ `M100`, `M120`, `D4200`.

Trong app, các địa chỉ này khai báo ở **Setting → Bên trái / Bên phải**, và
được lưu trong file `config.json`.

> **App đọc PLC bao lâu một lần?**
> Mỗi **200 ms** (`poll_interval_ms` trong `config.json`). Nghĩa là app liên
> tục "liếc nhìn bảng tin" 5 lần mỗi giây.

---

## 2. Ba loại tín hiệu

### 2.1. TRIGGER — "PLC gọi app: đo xong 1 đầu rồi, lấy dữ liệu đi!"

| Tên | Ai ghi | Ý nghĩa |
|-----|--------|---------|
| `trig_4x`, `trig_8x`, `trig_16x` | **PLC ghi 1**, app đọc | "Máy vừa đo xong 1 đầu — app hãy đi lấy dữ liệu" |

**Tại sao có 3 cái 4X / 8X / 16X?**
Vì máy có **3 loại đầu đo khác nhau**. Mỗi loại đầu:
- đọc file dữ liệu ở **thư mục khác nhau** (`4X/data`, `8X--AE-1/Data`, `16X_RA-1/Data`),
- gửi lên **API MES khác nhau** (`4X-AOI-B05`, `8X-AOI-B05`, `16X-AOI-B05`),
- copy ảnh lên **thư mục đích khác nhau**.

Nên PLC cần **3 ô nhớ riêng** để nói rõ "lần này là đầu 4X" hay "đầu 8X".
Trên giao diện bạn chọn loại đầu nào, app **chỉ theo dõi đúng ô của loại đó**,
2 ô còn lại bị bỏ qua.

**Địa chỉ mặc định trong `config.json` hiện tại:**

| | Bên TRÁI (CCD1) | Bên PHẢI (CCD2) |
|---|---|---|
| `trig_4x` | `M120` | `M220` |
| `trig_8x` | `M100` | `M200` |
| `trig_16x` | `M110` | `M210` |

**Điểm quan trọng nhất: app bắt "SƯỜN LÊN", không bắt "đang bằng 1".**

App chỉ hành động khi thấy ô nhớ **chuyển từ 0 sang 1**:

```
      ┌──────┐
0 ────┘      └──── 0
      ↑
      Chỗ này app mới chạy (sườn lên 0→1)
```

Nếu bit **đứng yên ở 1** mãi thì app **không** làm gì cả — vì app hiểu là
"tín hiệu cũ, đã xử lý rồi". Đây là lý do PLC phải **bật rồi tắt** (pulse),
hoặc để app tự reset về 0 (xem mục DONE bên dưới).

> ⚠️ **Lỗi thường gặp #1:** PLC bật trigger lên 1 rồi **giữ nguyên**. App chạy
> đúng 1 lần rồi im. → Phải cho trigger về 0 trước khi bật lại lần sau.

---

### 2.2. DONE — "app trả lời PLC: tôi lấy dữ liệu xong rồi"

| Tên | Ai ghi | Ý nghĩa |
|-----|--------|---------|
| `done_4x`, `done_8x`, `done_16x` | **App ghi**, PLC đọc | "App đã đọc xong dữ liệu, PLC cứ chạy tiếp" |

**Địa chỉ mặc định:**

| | Bên TRÁI | Bên PHẢI |
|---|---|---|
| `done_4x` | `M121` | `M221` |
| `done_8x` | `M101` | `M201` |
| `done_16x` | `M111` | `M211` |

**App làm đúng 3 bước, rất nhanh, liền nhau (gọi là "bắt tay" / handshake):**

```
Bước 1:  done  = 1     ← báo PLC "xong rồi"
Bước 2:  trig  = 0     ← app TỰ reset tín hiệu của PLC về 0
Bước 3:  done  = 0     ← hạ cờ xuống, sẵn sàng cho đầu tiếp theo
```

Chỗ này nhiều người bất ngờ: **chính app ghi trigger về 0**, không phải PLC.
Ý đồ là: PLC chỉ cần **bật trigger lên 1 rồi chờ**, khi nào thấy nó tự về 0
thì biết là app đã nhận và xử lý xong.

> ⚠️ **Lỗi thường gặp #2:** PLC cũng tự reset trigger về 0 quá sớm (trong
> vòng < 200 ms). App chưa kịp "liếc nhìn" thì tín hiệu đã mất → app bỏ lỡ.
> → PLC nên giữ trigger ở 1 **ít nhất ~0,5 giây**, rồi để app hạ xuống.

> ℹ️ `done` chỉ bật lên 1 trong **vài mili-giây** rồi hạ xuống ngay. Nếu PLC
> muốn bắt được nó thì phải dùng lệnh bắt sườn lên (rising edge / `SET` khi
> `M101` lên 1), đừng dùng kiểu "chờ `M101` = 1" trong 1 nhịp quét.
> Cách chắc ăn hơn: **PLC theo dõi trigger tự về 0** để biết app đã xong.

**Quan trọng: DONE vẫn được ghi ngay cả khi app gặp lỗi.**
Nếu app không đọc được dữ liệu (file chưa có, file đang bị máy đo khóa, quá
thời gian chờ...), app sẽ: báo lỗi đỏ trên màn hình → **hủy SN** → **vẫn ghi
done + reset trigger**. Lý do: để **dây chuyền không bị treo**. Bạn sẽ thấy
lỗi trên giao diện và xử lý, còn PLC vẫn chạy bình thường.

---

### 2.3. SN — "app báo PLC: mã hàng này có được phép chạy không"

| Tên | Ai ghi | Giá trị |
|-----|--------|---------|
| `sn_result_reg` | **App ghi**, PLC đọc | `1` = SN **OK** (được chạy) · `2` = SN **NG** (bị chặn) |

Đây **không phải bit 0/1** mà là một **thanh ghi số** (word), ví dụ `D100`,
`D4200`. App ghi vào đó **số 1** hoặc **số 2**.

**Khi nào app ghi?**

1. **Ngay sau khi quét mã SN.** App gọi lên MES bằng lệnh GET để hỏi
   "mã này chạy được không?".
   - MES trả về đúng chuỗi `"0"` → **hợp lệ** → app ghi **1**.
   - MES trả về khác (vd `"da test"`, `"trung SN"`) hoặc lỗi mạng → **không
     hợp lệ** → app ghi **2**, và **không chạy** — chờ bạn quét mã khác.
2. **Nếu bên kia đang chạy đúng mã đó** → app ghi **2** (chặn trùng mã 2 bên).
3. **Trước mỗi đầu tiếp theo của cùng 1 SN** → app ghi lại **1**.

Ý số 3 là chỗ hay nhầm nhất, giải thích riêng ở mục 4.

> ℹ️ **Trong `config.json` hiện tại, `sn_result_reg` đang để TRỐNG (`""`) ở
> cả 2 bên** → nghĩa là app **chưa ghi gì** về PLC cho phần này. Nếu chương
> trình PLC của bạn cần biết SN OK/NG, phải điền địa chỉ vào
> **Setting → Bên trái / Bên phải → Thanh ghi kết quả SN** (vd `D4200` cho
> bên trái, `D4202` cho bên phải).

---

## 3. Lưu trình đầy đủ — kể như một câu chuyện

Giả sử: mã liệu **`CAPD3LL-DAD01-DH`**, loại đầu **8X**. Trong `config.json`,
mã này có `heads_8x = 2` → nghĩa là **1 sản phẩm phải đo 2 lần** (2 đầu).
Đang làm ở **bên TRÁI**, nên các địa chỉ là `M100` (trig) và `M101` (done).

```
┌─────────────────────────────────────────────────────────────────────┐
│ ① CHUẨN BỊ                                                          │
│    Bấm "Kết nối PLC" → chọn mã liệu + loại đầu 8X → bấm "Bắt đầu"   │
│    Trạng thái app: CHỜ QUÉT MÃ                                      │
└─────────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────────┐
│ ② QUÉT SN bằng tay scan  →  app nhận mã, vd "SN12345"               │
└─────────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────────┐
│ ③ KIỂM TRA SN (gọi GET lên MES)                                     │
│    • Bên kia đang chạy mã này?  → GHI D4200 = 2, CHẶN, quay lại ②   │
│    • MES trả khác "0"?          → GHI D4200 = 2, CHẶN, quay lại ②   │
│    • MES trả đúng "0"           → GHI D4200 = 1  ✔ được chạy        │
│    Trạng thái app: ĐANG CHẠY (0/2 đầu)                              │
└─────────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────────┐
│ ④ CHỜ PLC — app đọc M100 mỗi 200 ms, chờ nó lên 1                   │
└─────────────────────────────────────────────────────────────────────┘
                              ↓  PLC bật M100 = 1 (đầu thứ 1 đo xong)
┌─────────────────────────────────────────────────────────────────────┐
│ ⑤ ĐẦU 1/2                                                           │
│    • Chờ máy đo GHI XONG file (tối đa 500 ms, xem mục 5)            │
│    • Đọc DÒNG MỚI NHẤT trong file CCD1 hôm nay                      │
│    • Xếp hàng: copy ảnh AOI (OK/NG) + lưu Excel  ← chạy nền         │
│    • BẮT TAY:  M101=1  →  M100=0  →  M101=0                         │
│    • Chưa đủ 2 đầu  →  GHI LẠI D4200 = 1  (cho phép đầu kế tiếp)    │
└─────────────────────────────────────────────────────────────────────┘
                              ↓  PLC bật M100 = 1 lần nữa
┌─────────────────────────────────────────────────────────────────────┐
│ ⑥ ĐẦU 2/2  — làm y hệt ⑤, nhưng lần này ĐỦ 2 đầu                    │
│    • BẮT TAY:  M101=1  →  M100=0  →  M101=0                         │
│    • KHÔNG ghi lại D4200 nữa (vì SN này xong rồi)                   │
└─────────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────────┐
│ ⑦ GỘP + GỬI MES                                                     │
│    • Gộp dữ liệu 2 đầu thành 1 gói                                  │
│    • Kết quả chung: chỉ cần 1 đầu NG → cả SN là FAIL                │
│    • POST 1 LẦN lên API của đầu 8X                                  │
│    • Ghi nhật ký ra file log                                        │
│    Trạng thái app: quay lại CHỜ QUÉT MÃ  →  về ②                    │
└─────────────────────────────────────────────────────────────────────┘
```

**Ba điều cần nhớ từ sơ đồ trên:**

- **Số lần PLC bật trigger = số đầu của mã liệu.** Mã 2 đầu → PLC phải bật
  trigger **2 lần**. App tự đếm, đủ số thì mới gửi MES.
- **App chỉ POST lên MES 1 lần cho cả SN**, không phải mỗi đầu 1 lần.
- **Từ lúc quét mã (②) tới lúc gửi MES xong (⑦), mọi mã quét thêm đều bị bỏ
  qua.** Chỉ khi quay về "CHỜ QUÉT MÃ" app mới nhận mã tiếp theo.

---

## 4. Vì sao app phải GHI LẠI thanh ghi SN = 1 giữa các đầu?

Đây là điểm khó hiểu nhất, nhưng logic thực ra đơn giản:

> Chương trình PLC được viết theo kiểu: **sau khi chạy xong 1 đầu, PLC tự xóa
> thanh ghi kết quả SN về 0.**

Nếu app không làm gì, thanh ghi sẽ là 0 → PLC hiểu "chưa có SN hợp lệ" →
**không chạy đầu tiếp theo** → dây chuyền đứng.

Nên app chủ động **ghi lại số 1** ngay sau khi bắt tay xong đầu 1, để nói với
PLC: *"cùng con hàng đó thôi, vẫn hợp lệ, chạy tiếp đi"*.

```
Đầu 1 xong  →  app ghi D4200 = 1  →  PLC chạy đầu 2
Đầu 2 xong  →  app KHÔNG ghi      →  PLC dừng, chờ SN mới
```

Đầu **cuối cùng** thì app cố tình **không ghi lại**, để PLC dừng và chờ quét
mã mới. Trong nhật ký của app bạn sẽ thấy dòng:
`Chuẩn bị đầu kế tiếp 2/2` và `Ghi tín hiệu chạy về PLC D4200 = 1`.

---

## 5. Vì sao app không đọc file ngay khi nhận trigger?

Vì **máy đo ghi file chậm hơn tín hiệu điện**. PLC bật trigger gần như tức
thì, còn máy đo có thể mất vài trăm mili-giây mới ghi xong dòng dữ liệu.

Nếu đọc ngay → lấy nhầm **dòng của lần đo trước**.

Nên app làm thế này (`trigger_delay_ms = 500` trong `config.json`):

1. Ngó kích thước + thời gian sửa của file **liên tục**.
2. Khi file **đứng yên** (không đổi trong ~0,3 s) → tức là máy đã ghi xong và
   đóng file → mới đọc.
3. Đọc xong còn phải kiểm tra: dòng này có **khác dòng lần trước** không?
   Nếu vẫn là dòng cũ → chờ tiếp.
4. Quá 500 ms mà vẫn chưa có dòng mới → **báo lỗi và HỦY SN**, tuyệt đối
   **không** lấy dữ liệu cũ để gửi lên MES.

> ⚠️ Nếu bạn thấy lỗi *"Quá thời gian (500 ms) chưa lấy được DỮ LIỆU MỚI"* →
> máy đo ghi chậm. Vào **Setting → Chung → Chờ dòng mới** tăng lên (vd 1500 ms
> hoặc 3000 ms).

---

## 6. Bảng tra nhanh — toàn bộ tín hiệu

| Ô nhớ | Kiểu | Ai ghi | Giá trị | Nghĩa |
|-------|------|--------|---------|-------|
| `trig_4x` / `trig_8x` / `trig_16x` | bit | **PLC** | 0 → **1** | "Đo xong 1 đầu, app lấy dữ liệu đi" |
| | | *app* | → 0 | app tự reset sau khi xử lý xong |
| `done_4x` / `done_8x` / `done_16x` | bit | **App** | 1 rồi 0 ngay | "App đã lấy dữ liệu xong" |
| `sn_result_reg` | word | **App** | **1** | SN hợp lệ / cho phép chạy đầu kế tiếp |
| | | | **2** | SN bị chặn (MES từ chối, hoặc trùng mã bên kia) |

**Bên TRÁI = CCD1, bên PHẢI = CCD2.** Hai bên chạy **hoàn toàn độc lập**, mỗi
bên có bộ địa chỉ riêng, cùng dùng **1 kết nối PLC chung**.

---

## 7. Vài trường hợp đặc biệt

### 7.1. Chỉ chạy 1 bên (Setting → Chung → Chạy bên)
Khi chọn "Chỉ chạy bên TRÁI", app sẽ ghi thanh ghi SN cho **cả 2 bên** cùng
một giá trị (`D4200` và `D4202` đều = 1 hoặc đều = 2). Lý do: để PLC **không
ngồi chờ** tín hiệu của bên đang không dùng.

### 7.2. Chặn 2 bên trùng mã
Khi chạy cả 2 bên: nếu bên trái đang chạy `SN12345`, bên phải quét đúng
`SN12345` sẽ **bị chặn** (ghi `2` về PLC, hiện "SN BỊ CHẶN"). Mã được thả ra
khi bên trái **hoàn tất / hủy / dừng**.

### 7.3. Mất kết nối PLC giữa chừng
App **tự kết nối lại**. Trong lúc mất kết nối, các lệnh đọc/ghi thất bại được
gộp lại thành 1 dòng log (không spam màn hình). Trạng thái "PLC" trên giao
diện sẽ chuyển sang đỏ.

### 7.4. Địa chỉ là WORD thay vì BIT
Nếu bạn điền `trig`/`done` là thanh ghi word (vd `D200`) thay vì bit (`M100`),
app vẫn chạy: coi **giá trị ≠ 0 là "bật"**, và ghi `1`/`0` khi trả lời.

### 7.5. Dùng PLC Omron thay vì Mitsubishi
Omron **không có vùng `M`**. Quy tắc viết địa chỉ: **có dấu chấm = BIT**
(`W100.05`, `CIO2.00`), **không chấm = WORD** (`D100`). Phải sửa hết các ô
`M100`, `M101`… sang `W…`/`CIO…` trong Setting, nếu không app sẽ báo lỗi.

---

## 8. Cách tự kiểm tra khi nghi ngờ (không cần biết code)

**Chạy thử không cần PLC:** Setting → Chung → Chế độ → **Giả lập**.
Bấm "Bắt đầu" → gõ SN → bấm **"Tín hiệu PLC (giả lập)"** đúng số đầu lần.
Xem nhật ký chạy đúng lưu trình không.

**Kiểm tra kết nối PLC:** Setting → PLC → nút **"Test đọc PLC"**.

**Đọc nhật ký:** app ghi log ra thư mục `log_dir` (`D:/Neo/CONG VIEC/B05/Log`),
tách riêng theo CCD1 / CCD2 và theo ngày.

### Bảng chẩn đoán lỗi

| Hiện tượng | Nguyên nhân thường gặp |
|---|---|
| App không phản ứng khi PLC báo | Trigger **giữ nguyên = 1** (thiếu sườn lên), hoặc sai địa chỉ, hoặc chưa bấm "Bắt đầu" |
| App chạy 1 đầu rồi đứng | PLC đang chờ `sn_result_reg` mà ô này để trống trong Setting |
| PLC không biết app đã xong | PLC bắt `done` kiểu "đang = 1" — nên bắt **sườn lên** hoặc theo dõi **trigger tự về 0** |
| Lỗi "Quá thời gian chưa lấy được DỮ LIỆU MỚI" | Máy đo ghi file chậm → tăng **Chờ dòng mới** |
| Lỗi "SN bị chặn" | MES trả về khác `"0"` (mã đã test/trùng), hoặc bên kia đang chạy đúng mã đó |
| Quét mã mà app bỏ qua | App đang ở giữa lưu trình — chỉ nhận mã khi ở trạng thái **CHỜ QUÉT MÃ** |

---

## 9. Tóm tắt trong 5 câu

1. **TRIGGER**: PLC bật lên 1 để gọi app đi lấy dữ liệu — app chỉ bắt lúc
   **chuyển 0→1**.
2. **DONE**: app bật lên 1 để báo đã xong, rồi **tự kéo trigger về 0** và hạ
   done xuống.
3. **SN**: app ghi **1** = mã hợp lệ được chạy, **2** = mã bị chặn.
4. **Giữa các đầu của cùng 1 SN**, app **ghi lại SN = 1** để PLC chạy tiếp;
   đầu cuối thì thôi.
5. Đủ số đầu → app **gộp dữ liệu và POST 1 lần** lên MES rồi quay về chờ quét
   mã mới.

---

## 10. Một tay scan — hai bên hàng: ghi vào thanh ghi nào?

Đây là chế độ **"Dùng chung 1 máy quét"** (`shared_scanner = true` trong
`config.json`, cổng `COM1`). Câu hỏi hay gặp: *một tay scan mà hai bên chạy hai
mã hàng khác nhau, vậy app ghi vào thanh ghi nào?*

### 10.1. Câu trả lời ngắn: MỖI BÊN CÓ BỘ THANH GHI RIÊNG

**Tay scan chung không hề ảnh hưởng tới chuyện ghi thanh ghi.** Cái "chung" ở
đây chỉ là **cổng COM** — tức phần cứng đọc mã vạch. Sau khi đọc xong dãy ký
tự, phần mềm quyết định giao mã đó cho **bên nào**; từ giây đó trở đi, mọi
tín hiệu PLC chạy trên **bộ thanh ghi riêng của bên đó**, không đụng gì bên kia.

| | Bên TRÁI (CCD1) | Bên PHẢI (CCD2) |
|---|---|---|
| `trig_4x` / `done_4x` | `M120` / `M121` | `M220` / `M221` |
| `trig_8x` / `done_8x` | `M100` / `M101` | `M200` / `M201` |
| `trig_16x` / `done_16x` | `M110` / `M111` | `M210` / `M211` |
| `sn_result_reg` | *(đang trống — nên đặt vd `D4200`)* | *(đang trống — nên đặt vd `D4202`)* |

Hai bên là **hai luồng chạy hoàn toàn độc lập**: mỗi bên tự đếm số đầu của
mình, tự đọc file của mình (CCD1 / CCD2), tự POST lên MES của mình. Chúng chỉ
dùng chung **một kết nối mạng tới PLC** (có khóa để hai luồng không chen nhau
khi gửi lệnh) và **một tay scan**.

### 10.2. Luật chia lượt quét

App giữ một biến duy nhất: **"đang tới lượt bên nào"**.

- **Mở phiên** (bên đầu tiên bấm *Bắt đầu*) → lượt bắt đầu ở **bên TRÁI**.
- **Quét 1 mã** → app đưa mã cho **bên đang tới lượt**, rồi bên đó kiểm tra SN
  bằng GET:
  - **SN hợp lệ (OK)** → ghi **1** vào `sn_result_reg` của **chính bên đó** →
    **chuyển lượt sang bên kia**.
  - **SN bị chặn (NG)** → ghi **2** vào `sn_result_reg` của **chính bên đó** →
    **GIỮ nguyên lượt**, quét lại đúng bên đó.

Bên đang tới lượt được **làm sáng panel** kèm băng chữ **"ĐẾN LƯỢT QUÉT"** —
cứ nhìn đèn mà quét, không cần nhớ.

> **Chuyển lượt xảy ra NGAY khi SN hợp lệ, không chờ đo xong.** Bên trái vừa
> nhận mã là bắt đầu chờ tín hiệu PLC để đo, trong khi tay scan đã sẵn sàng cho
> bên phải. Nhờ vậy hai bên chạy **song song**, không bên nào phải đợi bên nào.

### 10.3. Ví dụ một phiên đầy đủ

Bên trái chạy mã liệu **A** (2 đầu 8X), bên phải chạy mã liệu **B** (2 đầu 8X).

```
Bấm "Bắt đầu" cả 2 bên          →  Lượt = TRÁI   ● panel TRÁI sáng

QUÉT "SN-001"
  → giao cho bên TRÁI
  → GET kiểm tra: hợp lệ
  → GHI D4200 = 1               (thanh ghi của BÊN TRÁI)
  → Lượt = PHẢI                 ● panel PHẢI sáng
  → bên TRÁI bắt đầu chờ M100

QUÉT "SN-002"
  → giao cho bên PHẢI
  → GET kiểm tra: hợp lệ
  → GHI D4202 = 1               (thanh ghi của BÊN PHẢI)
  → Lượt = TRÁI                 ○ không đèn nào sáng (trái đang bận đo)
  → bên PHẢI bắt đầu chờ M200

─── từ đây HAI BÊN CHẠY SONG SONG, KHÔNG LIÊN QUAN NHAU ───

  TRÁI:  PLC bật M100=1  →  đọc file CCD1  →  M101=1, M100=0, M101=0
                          →  còn đầu 2  →  GHI LẠI D4200 = 1
  PHẢI:  PLC bật M200=1  →  đọc file CCD2  →  M201=1, M200=0, M201=0
                          →  còn đầu 2  →  GHI LẠI D4202 = 1

  TRÁI:  PLC bật M100=1 (lần 2)  →  đủ 2/2 đầu  →  bắt tay
                          →  KHÔNG ghi D4200  →  POST MES cho SN-001
                          →  về CHỜ QUÉT      ● panel TRÁI sáng (lượt đang ở TRÁI)

QUÉT "SN-003"  →  giao cho bên TRÁI  →  … lặp lại
```

Điều đáng chú ý: **`D4200` và `D4202` không bao giờ nhầm lẫn với nhau.** App
biết mã vừa quét thuộc bên nào ngay từ lúc chia lượt, nên chỉ ghi đúng thanh
ghi của bên đó.

### 10.4. Ba tình huống dễ nhầm

**a) Quét khi không đèn nào sáng → mã bị bỏ qua.**
Nếu bên đang tới lượt vẫn **đang đo** (chưa xong lưu trình), mã quét vào sẽ bị
bỏ, nhật ký ghi *"Bỏ qua mã '…' (chưa sẵn sàng quét)"*. Không có thanh ghi nào
được ghi. **Quy tắc: chỉ quét khi có panel sáng.**

**b) Hai bên không được trùng mã.**
Nếu bên trái đang chạy `SN-001` mà bạn quét lại đúng `SN-001` khi tới lượt bên
phải → bị chặn: app ghi **`D4202 = 2`** (thanh ghi bên phải), hiện "SN BỊ CHẶN",
và **giữ lượt ở bên phải** để bạn quét mã khác.

**c) Chế độ "Chỉ chạy 1 bên" thì không có luân phiên nữa.**
Khi chọn *Chỉ chạy bên TRÁI* (hoặc PHẢI), cơ chế chia lượt **bị bỏ qua hoàn
toàn** — mọi mã quét đều đưa thẳng cho bên được chọn. Đổi lại, app ghi
`sn_result_reg` cho **CẢ HAI** bên cùng một giá trị (`D4200` và `D4202` đều = 1,
hoặc đều = 2), để chương trình PLC không ngồi chờ tín hiệu của bên không dùng.

### 10.5. Tóm tắt

| Câu hỏi | Trả lời |
|---|---|
| Một tay scan làm sao biết mã thuộc bên nào? | App giữ biến "đang tới lượt", bắt đầu từ bên TRÁI, đổi lượt mỗi khi một mã được chấp nhận |
| Ghi vào thanh ghi nào? | Thanh ghi của **bên đang tới lượt** — bên trái ghi `D4200`, bên phải ghi `D4202` |
| Hai bên có phải chờ nhau không? | **Không.** Lượt chuyển ngay khi SN hợp lệ; hai bên đo song song trên hai bộ `M…` riêng |
| Quét sai lúc thì sao? | Mã bị bỏ qua, không ghi thanh ghi nào. Cứ nhìn panel sáng mà quét |
| Quét trùng mã bên kia? | Bị chặn, ghi **2** vào thanh ghi của bên vừa quét, giữ lượt để quét lại |
