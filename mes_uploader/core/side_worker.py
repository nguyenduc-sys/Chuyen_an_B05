# -*- coding: utf-8 -*-
"""Máy trạng thái lưu trình cho 1 bên (Trái / Phải) — chạy trên luồng riêng.

Lưu trình (giống nhau cho cả 2 bên, nhưng độc lập):

  1. Người dùng chọn mã liệu + loại đầu (8X / 16X) rồi bấm "Bắt đầu" (arm).
  2. Quét SN bằng tay scan của bên đó  -> submit_sn(sn).
  2b. KIỂM TRA SN bằng GET (nếu bật): body phải BẰNG ĐÚNG chuỗi cho phép thì
      mới chạy; nếu không -> CHẶN, báo lỗi, chờ quét mã khác. Kết quả kiểm tra
      được ghi về PLC: OK = 1, NG = 2 (nếu có cấu hình thanh ghi).
  3. Số lần chạy = số đầu của loại đã chọn (vd ABC có 2 đầu 8X -> 2 lần).
  4. Mỗi lần PLC bật bit trigger (sườn lên 0->1):
        - đọc DÒNG MỚI NHẤT trong file của bên (CCD1 trái / CCD2 phải)
        - ghi bit 'done' = 1 báo hoàn thành về PLC; RESET tín hiệu trigger đã
          nhận về 0; hạ done = 0
  5. Khi đủ số đầu -> GỘP dữ liệu -> POST 1 lần lên MES (chỉ thành công khi
     body chứa chuỗi mong đợi) -> quay lại chờ quét.

Trong suốt bước 2b → 5, mọi mã quét mới đều bị bỏ qua: CHỈ sau khi POST xong
(quay về WAIT_SCAN) mới nhận SN tiếp theo.

Module này KHÔNG phụ thuộc PySide6: phát sự kiện qua callback on_event(type,
**data). Lớp giao diện sẽ marshal các sự kiện này về luồng GUI bằng signal.
"""

import datetime
import os
import queue
import threading
import time

from .. import audit, data_reader, excel_export, image_uploader, mes_api
from ..config import side_addresses, head_count, head_api, head_image
from ..hardware.plc_client import MockPlcClient, is_word_for
from ..i18n import tr


# Các trạng thái
ST_IDLE = "IDLE"            # chưa bật (chưa arm)
ST_WAIT_SCAN = "WAIT_SCAN"  # đã bật, đang chờ quét SN
ST_RUNNING = "RUNNING"      # đã có SN, đang chờ/tiếp nhận tín hiệu chạy

# Giá trị ghi về PLC cho kết quả kiểm tra SN (theo yêu cầu: OK=1, NG=2)
SN_RESULT_OK = 1
SN_RESULT_NG = 2


class SideWorker:
    def __init__(self, side_key, cfg, plc_client, on_event, owns_plc=True,
                 sn_registry=None):
        self.side_key = side_key            # 'left' | 'right'
        self.cfg = cfg
        self.plc = plc_client
        self.on_event = on_event            # callable(event_type, **data)
        self._owns_plc = owns_plc           # False = kết nối PLC DÙNG CHUNG (không tự đóng)
        self._sn_registry = sn_registry     # chặn 2 bên trùng mã (None = không kiểm)
        # Nhãn bên cho file log (CCD1 = trái, CCD2 = phải).
        self._audit_side = getattr(getattr(cfg, side_key, None),
                                   "ccd_prefix", side_key) or side_key

        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._sn_queue = queue.Queue()
        self._img_queue = queue.Queue(maxsize=64)   # hàng đợi tải ảnh (nền)
        self._img_thread = None
        self._xl_queue = queue.Queue(maxsize=256)   # hàng đợi lưu Excel (nền)
        self._xl_thread = None
        self._last_plc_err = None        # gộp log lỗi PLC trùng (tránh spam)

        self._armed = False
        self._state = ST_IDLE
        self._material = None
        self._head_type = "8X"
        self._sn = ""
        self._readings = []
        self._runs = 0
        self._total = 0
        self._last_row_key = None         # khóa dòng đo đã đọc gần nhất (chờ dòng mới)

    # ------------------------------------------------------------------ #
    #  Điều khiển từ giao diện (luồng GUI)                                #
    # ------------------------------------------------------------------ #
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._release_sn()                   # dừng -> bỏ giữ mã (nếu đang chạy)
        if self._thread:
            self._thread.join(timeout=2.0)
        if self._img_thread:
            # chờ ảnh đang tải xong (có giới hạn); nếu đích treo, luồng nền
            # daemon sẽ tự kết thúc cùng tiến trình, không chặn việc dừng.
            self._img_thread.join(timeout=2.0)
        if self._xl_thread:
            # chờ ghi nốt các dòng Excel còn trong hàng đợi (có giới hạn).
            self._xl_thread.join(timeout=2.0)
        if self._owns_plc:                   # chỉ đóng nếu SỞ HỮU (không phải kết nối chung)
            try:
                self.plc.close()
            except Exception:                # noqa: BLE001
                pass

    def set_selection(self, material, head_type):
        """Đổi mã liệu / loại đầu (chỉ khi đang chờ, không khi đang chạy)."""
        with self._lock:
            if self._state == ST_RUNNING:
                running = True
            else:
                running = False
                self._material = material
                self._head_type = head_type
        if running:
            self._emit("log", text=tr("Đang chạy — không đổi được lựa chọn."))

    def arm(self, material, head_type):
        self._drain_sn_queue()
        with self._lock:
            self._material = material
            self._head_type = head_type
            self._armed = True
            self._state = ST_WAIT_SCAN
            self._sn = ""
            self._readings = []
            self._runs = 0
        self._emit("state", state=ST_WAIT_SCAN)
        self._emit("status", text=tr("Đã bật. Chờ quét mã (loại %s).") % head_type)

    def disarm(self):
        self._release_sn()                   # bỏ bật -> bỏ giữ mã (nếu đang chạy)
        with self._lock:
            self._armed = False
            self._state = ST_IDLE
        self._emit("state", state=ST_IDLE)
        self._emit("status", text=tr("Đã dừng."))

    def submit_sn(self, sn):
        sn = (sn or "").strip()
        if not sn:
            return
        with self._lock:
            ready = self._armed and self._state == ST_WAIT_SCAN
        if ready:
            self._sn_queue.put(sn)
        else:
            self._emit("log", text=tr("Bỏ qua mã '%s' (chưa sẵn sàng quét).") % sn)

    def _drain_sn_queue(self):
        try:
            while True:
                self._sn_queue.get_nowait()
        except queue.Empty:
            pass

    def simulate_trigger(self):
        """Bấm nút giả lập tín hiệu PLC (chỉ có tác dụng ở chế độ Mock)."""
        if not isinstance(self.plc, MockPlcClient):
            return
        with self._lock:
            head_type = self._head_type
        side_cfg = getattr(self.cfg, self.side_key)
        trig, _ = side_addresses(side_cfg, head_type)
        self.plc.pulse(trig)

    # ------------------------------------------------------------------ #
    #  Vòng lặp nền                                                       #
    # ------------------------------------------------------------------ #
    def _run_loop(self):
        self._connect_plc()
        side_cfg = getattr(self.cfg, self.side_key)
        interval = max(0.02, self.cfg.poll_interval_ms / 1000.0)
        prev_trig = 1     # khởi tạo mức cao để chỉ bắt sườn lên 0->1

        while not self._stop.is_set():
            try:
                with self._lock:
                    armed = self._armed
                    state = self._state
                    material = self._material
                    head_type = self._head_type

                if not armed:
                    prev_trig = 1
                    time.sleep(interval)
                    continue

                # --- Đang chờ quét SN ---
                if state == ST_WAIT_SCAN:
                    sn = self._poll_sn()
                    if sn is not None:
                        self._begin_sn(side_cfg, material, head_type, sn)
                        trig = None
                        with self._lock:
                            if self._state == ST_RUNNING:
                                trig, _ = side_addresses(side_cfg, head_type)
                        if trig is not None:
                            prev_trig = self._safe_read_signal(trig)
                            if prev_trig is None:
                                prev_trig = 1
                    time.sleep(interval)
                    continue

                # --- Đang chạy: poll trigger, bắt sườn lên ---
                trig, done = side_addresses(side_cfg, head_type)
                cur = self._safe_read_signal(trig)
                if cur is None:              # lỗi PLC -> thử lại vòng sau
                    time.sleep(interval)
                    continue
                if prev_trig == 0 and cur == 1:
                    self._handle_one_run(side_cfg, head_type, trig, done)
                    nxt = self._safe_read_signal(trig)
                    prev_trig = 0 if nxt is None else nxt
                else:
                    prev_trig = cur
                time.sleep(interval)
            except Exception as ex:          # noqa: BLE001  (chạy dài: KHÔNG để worker chết)
                self._emit("log", text=tr("Lỗi vòng lặp worker: %s") % ex)
                prev_trig = 1
                time.sleep(interval)

    # ------------------------------------------------------------------ #
    #  Các bước                                                           #
    # ------------------------------------------------------------------ #
    def _begin_sn(self, side_cfg, material, head_type, sn):
        total = head_count(material, head_type)
        mat_name = material.name if material else "?"
        if total <= 0:
            self._emit("log", text=tr("Mã liệu '%s' không có đầu %s — bỏ qua SN %s.")
                       % (mat_name, head_type, sn))
            return

        # --- Chặn 2 bên TRÙNG mã: bên kia đang chạy đúng mã này -> không nhận ---
        if (self._sn_registry is not None
                and self._sn_registry.taken_by_other(self.side_key, sn)):
            self._emit("log", text=tr("  [CHẶN] Mã %s đang chạy ở BÊN KIA — 2 bên phải khác mã.") % sn)
            self._write_sn_result(side_cfg, False)     # ghi NG về PLC
            self._emit("sn_rejected", sn=sn,
                       message=tr("Bên kia đang chạy mã này (2 bên phải khác mã)"))
            self._emit("status", text=tr("SN %s bị chặn: trùng mã bên kia.") % sn)
            return

        # --- Bước 2b: kiểm tra SN bằng GET trước khi cho chạy (theo API loại đầu) ---
        sn_ok = self._check_sn(sn, head_type)
        # ghi kết quả kiểm tra SN về PLC: OK = 1, NG = 2 (nếu có cấu hình thanh ghi)
        self._write_sn_result(side_cfg, sn_ok)
        if not sn_ok:
            return        # SN không hợp lệ -> ở lại WAIT_SCAN, chờ quét mã khác

        with self._lock:
            self._sn = sn
            self._readings = []
            self._runs = 0
            self._total = total
            self._state = ST_RUNNING
        if self._sn_registry is not None:    # đánh dấu bên này đang chạy mã này
            self._sn_registry.acquire(self.side_key, sn)
        # 'Mốc' đầu SN = dòng cuối hiện có; mỗi đầu sẽ chờ DÒNG MỚI khác mốc này
        # (đầu #1 chờ measurement đầu tiên, đầu #2 chờ dòng kế tiếp...).
        self._last_row_key = self._current_last_key(side_cfg, head_type)
        self._emit("state", state=ST_RUNNING)
        self._emit("sn", sn=sn)
        self._emit("progress", done=0, total=total)
        self._emit("status", text=tr("SN %s — chờ tín hiệu PLC (0/%d đầu %s)")
                   % (sn, total, head_type))
        self._emit("log", text=tr("── Bắt đầu SN %s | mã liệu %s | %d đầu %s ──")
                   % (sn, mat_name, total, head_type))

    def _check_sn(self, sn, head_type):
        """GET kiểm tra SN theo API của loại đầu. True=hợp lệ (chạy), False=chặn."""
        api = self.cfg.api
        head = head_api(api, head_type)
        if not head.check_enabled:
            return True
        if not (head.check_url_prefix or head.check_url_suffix):
            self._emit("log", text=tr("  (Bỏ qua kiểm tra SN: chưa cấu hình URL GET cho đầu %s)")
                       % head_type)
            return True
        self._emit("log", text=tr("Kiểm tra SN %s qua GET (API đầu %s)…") % (sn, head_type))
        ok, msg = mes_api.check_sn(
            sn, head.check_url_prefix, head.check_url_suffix,
            ok_value=head.check_ok_value, timeout=api.timeout,
            verify_ssl=api.verify_ssl, use_proxy=api.use_proxy, proxy=api.proxy,
            logger=lambda m: self._emit("log", text="  " + m))
        if ok:
            self._emit("log", text=tr("  SN hợp lệ — cho phép chạy."))
            return True
        self._emit("log", text=tr("  [CHẶN] SN %s không hợp lệ: %s") % (sn, msg))
        self._emit("log", text=tr("  → Vui lòng quét mã khác."))
        self._emit("sn_rejected", sn=sn, message=msg)
        self._emit("status", text=tr("SN %s bị chặn: %s") % (sn, msg))
        return False

    @staticmethod
    def _row_key(reading):
        """Khóa nhận dạng 1 dòng đo (để phân biệt 'dòng mới' với 'dòng cũ')."""
        return tuple(reading.get("raw") or []) if reading else None

    def _current_last_key(self, side_cfg, head_type):
        """Khóa của dòng CUỐI hiện có (None nếu chưa có/đọc lỗi). Dùng làm 'mốc'
        đầu SN: mỗi đầu sẽ chờ đúng DÒNG MỚI của lần đo của nó."""
        try:
            r = data_reader.get_latest_for_side(
                self.cfg.paths, side_cfg, head_type,
                require_today=self.cfg.paths.require_today)
        except Exception:                    # noqa: BLE001 (chưa có dữ liệu -> mốc None)
            return None
        return self._row_key(r)

    def _file_stat(self, side_cfg, head_type):
        """(mtime, size) của file đo hiện tại — để biết máy đã NGỪNG ghi (ổn định).

        Trả None nếu chưa có file / lỗi. os.stat lấy được metadata CẢ khi file đang
        bị khóa ghi, nên dùng để theo dõi file còn thay đổi hay đã ghi xong.
        """
        try:
            path = data_reader.resolve_side_file(
                self.cfg.paths, side_cfg, head_type,
                require_today=self.cfg.paths.require_today)
            st = os.stat(path)
            return (st.st_mtime, st.st_size)
        except Exception:                    # noqa: BLE001 (chưa có file)
            return None

    def _read_new_reading(self, side_cfg, head_type):
        """Đọc dòng đo của bên này — ĐỢI MÁY GHI XONG FILE rồi mới đọc.

        Máy đo ghi file TRỄ hơn tín hiệu PLC; đọc ngay dễ lấy nhầm dòng cũ hoặc
        gặp file đang ghi dở / bị khóa. Vì vậy (khi có cấu hình chờ > 0):
          - Theo dõi (mtime, size): CHỈ đọc khi file ĐÃ ỔN ĐỊNH (không đổi giữa 2
            lần kiểm = máy đã ghi xong & đóng file).
          - Đọc xong phải là DÒNG MỚI (khác mốc đầu SN / đầu trước) mới nhận.
          - Trong lúc đợi phát 'acquiring' để giao diện báo ĐANG LẤY DỮ LIỆU.
          - QUÁ THỜI GIAN chưa lấy được -> NÉM lỗi để HỦY (KHÔNG dùng dữ liệu cũ).
        Không cấu hình chờ (=0) -> đọc NGAY 'dòng hiện có' (hành vi cũ).
        Trả None nếu đang DỪNG worker.
        """
        max_ms = max(0, int(getattr(self.cfg, "trigger_delay_ms", 0) or 0))
        if max_ms <= 0:                      # không chờ -> đọc ngay
            reading = data_reader.get_latest_for_side(
                self.cfg.paths, side_cfg, head_type,
                require_today=self.cfg.paths.require_today)
            self._last_row_key = self._row_key(reading)
            return reading

        deadline = time.monotonic() + max_ms / 1000.0
        settle = 0.3                         # file phải đứng yên >= khoảng này = ghi xong
        last_stat = None
        read_stat = None                     # stat của lần đã ĐỌC (tránh đọc lại y nguyên)
        last_err = None
        announced = False
        while True:
            if self._stop.is_set():
                return None
            stat = self._file_stat(side_cfg, head_type)
            # ỔN ĐỊNH (không đổi từ lần trước) VÀ có thay đổi kể từ lần đọc -> đọc
            if stat is not None and stat == last_stat and stat != read_stat:
                try:
                    reading = data_reader.get_latest_for_side(
                        self.cfg.paths, side_cfg, head_type,
                        require_today=self.cfg.paths.require_today)
                    last_err = None
                    read_stat = stat
                    if self._row_key(reading) != self._last_row_key:   # ĐÃ có dòng mới
                        self._last_row_key = self._row_key(reading)
                        return reading
                except Exception as ex:      # noqa: BLE001 (bị khóa/đọc dở -> chờ tiếp)
                    last_err = ex
            last_stat = stat
            if time.monotonic() >= deadline:
                break
            if not announced:
                self._emit("acquiring", sn=self._sn)
                self._emit("log", text=tr("  Đợi máy ghi xong DỮ LIỆU (tối đa %d ms)…") % max_ms)
                announced = True
            self._stop.wait(settle)
        # Quá thời gian: KHÔNG dùng dữ liệu cũ -> báo lỗi để HỦY + cảnh báo.
        if isinstance(last_err, PermissionError):
            msg = tr("Quá thời gian (%d ms): file đang bị KHÓA do máy đang ghi "
                     "— tăng 'Chờ dòng mới' hoặc kiểm tra máy đo") % max_ms
        else:
            msg = tr("Quá thời gian (%d ms) chưa lấy được DỮ LIỆU MỚI (máy ghi chậm/"
                     "chưa ghi xong) — tăng 'Chờ dòng mới' hoặc kiểm tra máy đo") % max_ms
        raise data_reader.DataNotAvailableError(msg)

    def _handle_one_run(self, side_cfg, head_type, trig, done):
        with self._lock:
            idx = self._runs + 1
            total = self._total
        self._emit("log", text=tr("Nhận tín hiệu chạy — đầu %d/%d") % (idx, total))

        # Đọc dòng đo của bên này, nhưng CHỜ tới khi có DÒNG MỚI (máy ghi file trễ
        # hơn tín hiệu -> nếu đọc ngay sẽ lấy nhầm dòng cũ). NGẮT ĐƯỢC khi dừng.
        try:
            reading = self._read_new_reading(side_cfg, head_type)
        except Exception as ex:              # noqa: BLE001
            # Thiếu dữ liệu ngày hôm nay / lỗi đọc -> BÁO LỖI và HỦY SN này
            # (không upload nhầm, không tính NG giả).
            self._abort_sn(trig, done, sn=self._sn, head_type=head_type,
                           index=idx, total=total, message=str(ex))
            return
        if reading is None:                  # đang dừng worker -> bỏ run này
            return
        self._emit("log", text=tr("  Đọc %s: judge=%s, %d giá trị")
                   % (os.path.basename(reading["file"]),
                      reading["judge"], len(reading["values"])))

        with self._lock:
            self._readings.append(reading)
            self._runs += 1
            runs = self._runs
            total = self._total
            sn = self._sn
            readings = list(self._readings)
        self._emit("progress", done=runs, total=total)
        # gửi chi tiết đầu vừa đọc lên bảng dữ liệu
        self._emit("reading", sn=sn, head_type=head_type, index=idx, total=total,
                   judge=reading.get("judge", ""), time=reading.get("time", ""),
                   values=reading.get("values", []),
                   file=os.path.basename(reading.get("file", "") or ""))

        # tải ảnh AOI (theo bên CCD + OK/NG) lên link đích — xếp hàng, nền.
        # idx = thứ tự đầu của SN (1,2,…) -> tên ảnh có hậu tố _#idx.
        self._enqueue_image_upload(sn, head_type, side_cfg.ccd_prefix,
                                   reading.get("judge", ""), idx)

        # lưu giá trị đo ra Excel (kèm cột SN) — xếp hàng, nền.
        self._enqueue_excel(sn, reading, head_type)

        # bắt tay 'done' về PLC
        self._handshake_done(trig, done)

        if runs >= total:
            self._finish(sn, readings, head_type)
        else:
            # Còn đầu tiếp theo của SN này: PLC đã reset thanh ghi kết quả SN
            # (vd D4200 trái / D4202 phải) về 0 sau đầu vừa xong, nên GHI LẠI = 1
            # (OK) để PLC chạy đầu kế tiếp. Đầu CUỐI xong thì thôi (chờ SN mới).
            self._rearm_sn_signal(side_cfg, runs + 1, total)

    def _abort_sn(self, trig, done, sn, head_type, index, total, message):
        """Hủy SN đang chạy do thiếu dữ liệu: báo lỗi, KHÔNG upload, chờ quét lại.

        Vẫn nhả handshake với PLC để dây chuyền không bị treo; thao tác viên
        thấy lỗi trên giao diện và xử lý (vd file ngày hôm nay chưa được xuất).
        """
        self._emit("log", text=tr("  [LỖI] %s") % message)
        self._emit("log", text=tr("  → Hủy SN %s, KHÔNG tải lên MES. Vui lòng kiểm tra dữ liệu.")
                   % sn)
        self._emit("error", sn=sn, head_type=head_type, index=index,
                   total=total, message=message)

        # nhả handshake để PLC tiếp tục
        self._handshake_done(trig, done)

        self._release_sn()                   # bỏ giữ mã (bên kia có thể dùng lại)
        with self._lock:
            self._state = ST_WAIT_SCAN
            self._sn = ""
            self._readings = []
            self._runs = 0
        self._emit("state", state=ST_WAIT_SCAN)
        self._emit("status", text=tr("LỖI thiếu dữ liệu — đã hủy SN %s. Chờ quét mã tiếp theo.")
                   % sn)

    def _release_sn(self):
        """Bỏ đánh dấu 'đang chạy mã' của bên này trong registry (nếu có)."""
        if self._sn_registry is not None:
            self._sn_registry.release(self.side_key)

    def _enqueue_image_upload(self, sn, head_type, ccd, judge, index):
        """Xếp yêu cầu tải ảnh (theo bên CCD) vào HÀNG ĐỢI cho 1 luồng nền.

        Tuần tự hóa giúp: không sinh vô số luồng khi đích (share) chậm/chết, và
        2 đầu cùng SN không ghi đè tên file của nhau. Bỏ qua im lặng nếu tắt
        tính năng ảnh hoặc loại đầu chưa cấu hình đường dẫn (nguồn/đích). Hàng
        đợi đầy (đích quá chậm) -> bỏ ảnh + ghi nhật ký, KHÔNG chặn dây chuyền.
        'when' + require_today chốt theo thời điểm nhận tín hiệu (copy diễn ra
        sau ở luồng nền).
        """
        images = getattr(self.cfg, "images", None)
        if not images or not images.enabled:
            return
        head_img = head_image(images, head_type)
        if not head_img.source_dir or not head_img.upload_dir:
            return
        job = (head_img, images, ccd, sn, judge, index, datetime.datetime.now(),
               self.cfg.paths.require_today)
        try:
            self._img_queue.put_nowait(job)
        except queue.Full:
            self._emit("log", text=tr("  [ẢNH] Bỏ qua: hàng đợi tải ảnh đầy (đích chậm?)"))
            return
        if self._img_thread is None or not self._img_thread.is_alive():
            self._img_thread = threading.Thread(target=self._image_loop,
                                                daemon=True)
            self._img_thread.start()

    def _image_loop(self):
        """Luồng nền DUY NHẤT: tải ảnh tuần tự theo hàng đợi tới khi dừng."""
        while not self._stop.is_set():
            try:
                job = self._img_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            self._do_image_upload(*job)

    def _do_image_upload(self, head_img, images, ccd, sn, judge, index, when,
                         require_today):
        try:
            ok, msg, _dest = image_uploader.upload_latest_image(
                head_img.source_dir, head_img.upload_dir, ccd, sn, judge,
                when=when, sub_image=images.sub_image, ok_dir=images.ok_dir,
                ng_dir=images.ng_dir, extensions=images.extensions,
                require_today=require_today, index=index,
                jpeg_quality=getattr(images, "jpeg_quality", 85))
        except Exception as ex:              # noqa: BLE001 (luồng nền: không được chết)
            self._emit("log", text=tr("  [ẢNH] Bỏ qua: %s") % ex)
            return
        if ok:
            self._emit("log", text=tr("  [ẢNH] %s") % msg)
        else:
            self._emit("log", text=tr("  [ẢNH] Bỏ qua: %s") % msg)

    # ------------------------------------------------------------------ #
    #  Lưu giá trị đo ra Excel (kèm cột SN) — luồng nền                   #
    # ------------------------------------------------------------------ #
    def _enqueue_excel(self, sn, reading, head_type):
        """Xếp 1 việc 'append dòng cuối file gốc + cột SN' vào hàng đợi luồng nền.

        Bỏ qua im lặng nếu tắt tính năng. ĐÓNG BĂNG nội dung file gốc NGAY (đọc
        bytes) để luồng nền lấy đúng dòng cuối + giữ định dạng (màu chữ, in đậm,
        number format) và tránh đua ghi khi nền chạy sau. Thư mục lưu CHỌN THEO
        LOẠI ĐẦU (4X/8X/16X). Hàng đợi đầy / lỗi đọc -> bỏ + ghi nhật ký, KHÔNG
        chặn dây chuyền.
        """
        excel = getattr(self.cfg, "excel", None)
        if not excel or not excel.enabled:
            return
        source_file = reading.get("file", "")
        out_path = excel_export.output_path(
            excel_export.resolve_output_dir(self.cfg, head_type), source_file)
        try:
            with open(source_file, "rb") as f:
                source_bytes = f.read()
        except OSError as ex:
            self._emit("log", text=tr("  [EXCEL] Bỏ qua: không đọc được file gốc (%s)") % ex)
            return
        try:
            self._xl_queue.put_nowait((out_path, sn, source_bytes))
        except queue.Full:
            self._emit("log", text=tr("  [EXCEL] Bỏ qua: hàng đợi đầy"))
            return
        if self._xl_thread is None or not self._xl_thread.is_alive():
            self._xl_thread = threading.Thread(target=self._excel_loop,
                                               daemon=True)
            self._xl_thread.start()

    def _excel_loop(self):
        """Luồng nền: ghi Excel tuần tự; KHI DỪNG vẫn ghi nốt hàng đợi (giữ dữ liệu)."""
        while True:
            try:
                out_path, sn, source_bytes = self._xl_queue.get(timeout=0.2)
            except queue.Empty:
                if self._stop.is_set():
                    return
                continue
            try:
                excel_export.append_reading(out_path, sn, source_bytes)
                self._emit("log", text=tr("  [EXCEL] Đã lưu %s vào %s")
                           % (sn, os.path.basename(out_path)))
            except Exception as ex:          # noqa: BLE001 (luồng nền: không được chết)
                self._emit("log", text=tr("  [EXCEL] Lỗi lưu: %s") % ex)

    def _other_side_key(self):
        return "right" if self.side_key == "left" else "left"

    def _single_side_active(self):
        """Đang ở chế độ CHỈ CHẠY 1 BÊN và bên này CHÍNH LÀ bên được chọn."""
        return getattr(self.cfg, "run_side", "both") == self.side_key

    def _write_sn_reg(self, value, what):
        """Ghi thanh ghi 'hoàn thành scan' (sn_result_reg) = value cho bên này.

        Chế độ CHỈ CHẠY 1 BÊN -> ghi LUÔN cho bên kia (cùng giá trị) để PLC không
        chờ bên còn lại. Chỉ ghi bên nào có cấu hình thanh ghi.
        """
        targets = [(getattr(self.cfg, self.side_key, None), False)]
        if self._single_side_active():
            targets.append((getattr(self.cfg, self._other_side_key(), None), True))
        for side_cfg, other in targets:
            reg = (getattr(side_cfg, "sn_result_reg", "") or "").strip()
            if reg and self._safe_write_word(reg, value):
                tag = (tr("%s [ghi hộ bên kia]") % what) if other else what
                self._emit("log", text=tr("  Ghi %s về PLC %s = %d") % (tag, reg, value))

    def _write_sn_result(self, side_cfg, ok):
        """Ghi kết quả kiểm tra SN về PLC: OK -> 1, NG -> 2 (chế độ 1 bên: cả 2)."""
        self._write_sn_reg(SN_RESULT_OK if ok else SN_RESULT_NG, tr("kết quả SN"))

    def _rearm_sn_signal(self, side_cfg, next_idx, total):
        """Ghi LẠI thanh ghi kết quả SN = OK (1) để PLC chạy ĐẦU KẾ TIẾP.

        SN nhiều đầu: PLC reset thanh ghi này (vd D4200/D4202) về 0 sau mỗi đầu
        nên app phải ghi lại 1 trước mỗi đầu tiếp theo (đầu cuối xong thì thôi).
        Chế độ CHỈ CHẠY 1 BÊN: ghi lại cho cả 2 bên.
        """
        self._emit("log", text=tr("  Chuẩn bị đầu kế tiếp %d/%d") % (next_idx, total))
        self._write_sn_reg(SN_RESULT_OK, tr("tín hiệu chạy"))

    def _handshake_done(self, trig, done):
        """Báo done về PLC rồi RESET tín hiệu trigger đã nhận về 0.

        Theo yêu cầu: tín hiệu nhận từ PLC, sau khi nhận xong, app GHI LẠI = 0
        (PLC pulse trigger rồi chờ app reset). Vẫn ghi bit 'done' để tương thích
        PLC nào dùng bắt tay 2 bit.
        """
        self._safe_write_signal(done, 1)
        self._safe_write_signal(trig, 0)     # reset tín hiệu trigger đã nhận về 0
        self._safe_write_signal(done, 0)

    def _finish(self, sn, readings, head_type):
        api = self.cfg.api
        head = head_api(api, head_type)
        result = mes_api.overall_result(readings)
        result_p = "PASS" if result == "OK" else "FAIL"
        payload = mes_api.build_payload(
            sn, readings, station_name=head.station_name, emp_no=api.emp_no, result = result_p,
            include_timer=api.upload_timer)
        self._emit("log", text=tr("Đủ %d đầu → POST MES (API đầu %s): sn=%s, result=%s")
                   % (len(readings), head_type, payload["sn"], result))
        # if not api.upload_timer:
        #     self._emit("log", text=tr("  (Không gửi 'timer' theo cấu hình)"))
        # Ghi file log: DỮ LIỆU gửi lên MES (đầy đủ, gồm cả timer nếu có).
        audit.log(self._audit_side, tr("DỮ LIỆU gửi MES: url=%s | sn=%s | station=%s | timer=%s")
                  % (head.url, sn, head.station_name,
                     payload.get("timer", tr("(không gửi)"))))
        ok, code, text = mes_api.post_payload(
            head.url, payload,
            timeout=api.timeout, retries=api.retries,
            verify_ssl=api.verify_ssl,
            use_proxy=api.use_proxy, proxy=api.proxy,
            ok_contains=head.post_ok_contains,
            logger=lambda m: self._emit("log", text="  " + m))
        if ok:
            self._emit("log", text=tr("  [OK] MES nhận OK (HTTP %s)") % code)
        else:
            self._emit("log", text=tr("  [FAIL] MES THẤT BẠI: %s")
                       % mes_api.short_error(code, text))
        # Ghi file log: PHẢN HỒI MES (đầy đủ hơn nhật ký màn hình).
        audit.log(self._audit_side, tr("PHẢN HỒI MES: %s (HTTP %s) %s")
                  % (tr("OK") if ok else tr("THẤT BẠI"), code,
                     (text or "").replace("\n", " ")[:500]))
        self._emit("result", sn=sn, result=result, ok=ok)

        self._release_sn()                   # xong SN -> bỏ giữ mã
        with self._lock:
            self._state = ST_WAIT_SCAN
            self._sn = ""
            self._readings = []
            self._runs = 0
        self._emit("state", state=ST_WAIT_SCAN)
        self._emit("status", text=tr("Hoàn tất SN %s. Chờ quét mã tiếp theo.") % sn)

    # ------------------------------------------------------------------ #
    #  Tiện ích PLC + hàng đợi SN                                         #
    # ------------------------------------------------------------------ #
    def _connect_plc(self):
        if self.cfg.simulation:
            try:
                self.plc.connect()
            except Exception:                # noqa: BLE001
                pass
            self._emit("plc", connected=True)
            self._emit("log", text=tr("Chế độ GIẢ LẬP — không cần PLC/scan thật."))
            return
        if not self._owns_plc:
            # Dùng kết nối PLC CHUNG (cửa sổ chính đã/đang quản lý) -> không tự
            # mở kết nối mới, chỉ báo trạng thái.
            connected = bool(getattr(self.plc, "is_connected", False))
            self._emit("plc", connected=connected)
            self._emit("log", text=(tr("Dùng kết nối PLC chung.") if connected
                                    else tr("CHƯA kết nối PLC — hãy bấm 'Kết nối PLC'.")))
            return
        try:
            self.plc.connect()
            self._emit("plc", connected=True)
            self._emit("log", text=tr("PLC kết nối OK (%s:%s).")
                       % (getattr(self.plc, "ip", "?"),
                          getattr(self.plc, "port", "?")))
        except Exception as ex:              # noqa: BLE001
            self._emit("plc", connected=False)
            self._emit("log", text=tr("Không kết nối được PLC: %s") % ex)

    def _safe_read_signal(self, device):
        """Đọc trigger/done: bit -> 0/1; word -> coi giá trị !=0 là 'bật' (trả 1),
        =0 là 'tắt' (trả 0). Lỗi -> None (thử kết nối lại).

        BIT hay WORD do CHÍNH client quyết định (mỗi hãng viết địa chỉ 1 kiểu:
        Mitsubishi M100=bit/D100=word; Omron W100.05=bit/D100=word)."""
        try:
            if is_word_for(self.plc, device):
                v = self.plc.read_word(device)
            else:
                v = self.plc.read_bit(device)
            self._plc_ok()
            return 1 if v else 0
        except Exception as ex:              # noqa: BLE001
            self._emit("plc", connected=False)
            self._log_plc_error(tr("Lỗi đọc PLC %s: %s") % (device, ex))
            try:                              # thử kết nối lại
                self.plc.connect()
                self._emit("plc", connected=True)
            except Exception:                # noqa: BLE001
                pass
            return None

    def _safe_write_signal(self, device, value):
        """Ghi trigger/done: word -> write_word(0/1); bit -> write_bit."""
        try:
            if is_word_for(self.plc, device):
                self.plc.write_word(device, 1 if value else 0)
            else:
                self.plc.write_bit(device, 1 if value else 0)
            self._plc_ok()
            return True
        except Exception as ex:              # noqa: BLE001
            self._emit("plc", connected=False)
            self._log_plc_error(tr("Lỗi ghi PLC %s: %s") % (device, ex))
            return False

    def _plc_ok(self):
        """Giao tiếp PLC thành công -> cho phép log lỗi MỚI sau này."""
        self._last_plc_err = None

    def _log_plc_error(self, msg):
        """Ghi log lỗi PLC nhưng GỘP các lỗi trùng liên tiếp (tránh spam)."""
        if msg != self._last_plc_err:
            self._last_plc_err = msg
            self._emit("log", text=msg)

    def _safe_write_word(self, device, value):
        try:
            self.plc.write_word(device, value)
            self._plc_ok()
            return True
        except Exception as ex:              # noqa: BLE001
            self._emit("plc", connected=False)
            self._log_plc_error(tr("Lỗi ghi PLC %s: %s") % (device, ex))
            return False

    def _poll_sn(self):
        try:
            return self._sn_queue.get_nowait()
        except queue.Empty:
            return None

    def _emit(self, event_type, **data):
        # Lưu mọi dòng nhật ký ra file log (theo ngày) để truy vết.
        if event_type == "log":
            audit.log(self._audit_side, data.get("text", ""))
        if self.on_event:
            try:
                self.on_event(event_type, **data)
            except Exception:                # noqa: BLE001
                pass
