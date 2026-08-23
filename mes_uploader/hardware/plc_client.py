# -*- coding: utf-8 -*-
"""Wrapper quản lý kết nối PLC + bản Mock để chạy giả lập (không cần PLC).

Giao diện chung (dùng trong máy trạng thái):
    connect()            -> mở kết nối (Mock luôn 'kết nối')
    close()
    is_connected         -> bool
    read_bit(device)     -> 0/1
    write_bit(device, v)
    read_word(device)    -> int
    write_word(device, v)
    is_word(device)      -> True nếu 'device' là thanh ghi WORD (xem bên dưới)

Hỗ trợ 3 loại PLC, chọn bằng `cfg.plc.protocol`:
    "slmp"   -> Mitsubishi MC Protocol 3E   (PlcClient      -> MitsubishiPLC)
    "fins"   -> Omron FINS/TCP              (OmronPlcClient -> OmronFinsPLC)
    "modbus" -> Modbus/TCP                  (ModbusTcpClient)

CÁCH VIẾT ĐỊA CHỈ KHÁC NHAU giữa các hãng, nên việc phân biệt BIT / WORD do
CHÍNH client quyết định qua `is_word(device)`:
    - Mitsubishi / Modbus : D,W,R = word;  M,X,Y,L,B = bit   (theo tiền tố)
    - Omron               : có '.bit' = bit (W100.05);  còn lại = word (D100)
Máy trạng thái gọi `is_word_for(plc, device)` nên đổi PLC KHÔNG phải sửa lưu trình.
"""

import threading

from .mitsubishi_plc import MitsubishiPLC, is_word_device


def is_word_for(plc, device):
    """'device' là thanh ghi WORD? — hỏi CHÍNH client (mỗi hãng một quy tắc).

    Client nào không khai báo `is_word` (bản cũ / bản giả lập tự viết) thì lùi
    về quy tắc Mitsubishi như trước để giữ nguyên hành vi cũ.
    """
    fn = getattr(plc, "is_word", None)
    if fn is not None:
        try:
            return fn(device)
        except Exception:                    # noqa: BLE001 (không được chặn lưu trình)
            pass
    return is_word_device(device)


class _ReconnectingClient:
    """Giữ 1 kết nối PLC bền, tự kết nối lại khi mạng/PLC chớp tắt.

    Lớp con chỉ cần cài `_new_plc()` trả về đối tượng giao thức (có connect() /
    close() / thuộc tính `sock`) và `is_word()`.
    """

    def __init__(self, ip, port, timeout):
        self.ip = ip
        self.port = port
        self.timeout = timeout
        self._plc = None
        self._lock = threading.Lock()

    # --- lớp con cài đặt ---
    def _new_plc(self):
        raise NotImplementedError

    def is_word(self, device):
        raise NotImplementedError

    # --- vòng đời kết nối ---
    @property
    def is_connected(self):
        return self._plc is not None and self._plc.sock is not None

    def connect(self):
        with self._lock:
            if self.is_connected:
                return True
            self._ensure_locked()
            return True

    def close(self):
        with self._lock:
            self._drop_locked()

    # --- đọc / ghi ---
    def read_bit(self, device):
        return self._io(lambda p: p.read_bit(device))

    def write_bit(self, device, value):
        return self._io(lambda p: p.write_bit(device, value))

    def read_word(self, device):
        return self._io(lambda p: p.read_word(device))

    def write_word(self, device, value):
        return self._io(lambda p: p.write_word(device, value))

    def _io(self, fn):
        """Thực hiện 1 thao tác PLC; nếu LỖI -> bỏ socket hỏng để lần sau TỰ
        kết nối lại (tự phục hồi khi mạng/PLC chớp tắt trong lúc chạy dài)."""
        with self._lock:
            self._ensure_locked()
            try:
                return fn(self._plc)
            except Exception:                # noqa: BLE001
                self._drop_locked()
                raise

    def _ensure_locked(self):
        """Bảo đảm có kết nối; nối HỎNG thì KHÔNG giữ lại đối tượng dở dang.

        Nếu giữ một client có socket chết, lần gọi sau tưởng là 'đang kết nối'
        rồi ghi vào socket hỏng -> lỗi nhảy qua lại giữa 'Connection refused' và
        'Broken pipe', khiến cơ chế gộp log lỗi PLC mất tác dụng.
        """
        if self._plc is not None and self._plc.sock is not None:
            return
        plc = self._new_plc()
        try:
            plc.connect()
        except Exception:                # noqa: BLE001
            try:
                plc.close()
            except Exception:            # noqa: BLE001
                pass
            self._plc = None
            raise
        self._plc = plc

    def _drop_locked(self):
        """Đóng & bỏ kết nối hiện tại (đang giữ _lock) để lần sau tạo socket mới."""
        if self._plc is not None:
            try:
                self._plc.close()
            except Exception:                # noqa: BLE001
                pass
            self._plc = None


class PlcClient(_ReconnectingClient):
    """Kết nối thật tới PLC Mitsubishi (MC Protocol 3E / SLMP)."""

    def __init__(self, ip, port=5000, timeout=3.0, ascii_mode=False):
        super().__init__(ip, port, timeout)
        self.ascii_mode = ascii_mode

    def _new_plc(self):
        return MitsubishiPLC(self.ip, self.port, self.timeout,
                             ascii_mode=self.ascii_mode)

    def is_word(self, device):
        return is_word_device(device)


class OmronPlcClient(_ReconnectingClient):
    """Kết nối thật tới PLC Omron (NX / NJ / CJ / CS) qua FINS/TCP.

    Giao diện TRÙNG PlcClient nên máy trạng thái dùng y hệt — chỉ khác cách
    viết địa chỉ: BIT phải có '.bit' (vd `W100.05`, `CIO2.00`), WORD thì không
    (vd `D100`). Xem `omron_fins.py`.
    """

    def __init__(self, ip, port=None, timeout=3.0, dest_node=0, src_node=0,
                 dest_unit=0, network=0):
        from .omron_fins import DEFAULT_PORT
        super().__init__(ip, port or DEFAULT_PORT, timeout)
        self.dest_node = dest_node
        self.src_node = src_node
        self.dest_unit = dest_unit
        self.network = network

    def _new_plc(self):
        from .omron_fins import OmronFinsPLC
        return OmronFinsPLC(self.ip, self.port, self.timeout,
                            dest_node=self.dest_node, src_node=self.src_node,
                            dest_unit=self.dest_unit, network=self.network)

    def is_word(self, device):
        from .omron_fins import is_word_device as omron_is_word
        return omron_is_word(device)

    # --- Kiểm ĐỊA CHỈ trước, rồi mới chạm tới socket -------------------- #
    # Địa chỉ viết sai (vd quên đổi 'M100' của Mitsubishi) là lỗi CẤU HÌNH,
    # không phải lỗi đường truyền: bắt lỗi TRƯỚC khi vào _io để kết nối đang
    # tốt KHÔNG bị bỏ đi rồi mở lại liên tục ở mỗi vòng poll.
    @staticmethod
    def _check_device(device, want_word=False):
        from .omron_fins import parse_device, parse_word_device
        (parse_word_device if want_word else parse_device)(device)

    def read_bit(self, device):
        self._check_device(device)
        return super().read_bit(device)

    def write_bit(self, device, value):
        self._check_device(device)
        return super().write_bit(device, value)

    def read_word(self, device):
        self._check_device(device, want_word=True)
        return super().read_word(device)

    def write_word(self, device, value):
        self._check_device(device, want_word=True)
        return super().write_word(device, value)


class MockPlcClient:
    """Giả lập PLC bằng dict bit trong bộ nhớ — phục vụ chạy thử giao diện.

    - read_bit / write_bit thao tác trên dict.
    - pulse(device): mô phỏng PLC bật bit trigger lên 1 (bấm nút trên UI).
    - protocol: để hiểu ĐÚNG cách viết địa chỉ của hãng đang chọn khi giả lập
      (vd giả lập cấu hình Omron thì 'W100.05' phải được coi là BIT).
    """

    def __init__(self, *args, **kwargs):
        self._bits = {}
        self._words = {}
        self._lock = threading.Lock()
        self._connected = False
        self.protocol = kwargs.get("protocol", "slmp")

    @property
    def is_connected(self):
        return self._connected

    def is_word(self, device):
        if self.protocol == "fins":
            from .omron_fins import is_word_device as omron_is_word
            return omron_is_word(device)
        return is_word_device(device)

    def connect(self):
        self._connected = True
        return True

    def close(self):
        self._connected = False

    def read_bit(self, device):
        with self._lock:
            return self._bits.get(device.upper(), 0)

    def write_bit(self, device, value):
        with self._lock:
            self._bits[device.upper()] = 1 if value else 0
        return True

    def read_word(self, device):
        with self._lock:
            return self._words.get(device.upper(), 0)

    def write_word(self, device, value):
        with self._lock:
            self._words[device.upper()] = int(value) & 0xFFFF
        return True

    # --- dành cho nút "giả lập tín hiệu PLC" trên giao diện ---
    def pulse(self, device):
        """PLC giả bật trigger lên 1 (bit hoặc thanh ghi word, báo 1 lần chạy)."""
        word = self.is_word(device)
        with self._lock:
            if word:
                self._words[device.upper()] = 1
            else:
                self._bits[device.upper()] = 1


def _real_client(cfg, ip, port):
    """Tạo client THẬT theo giao thức đã chọn trong cấu hình PLC chung."""
    protocol = getattr(cfg.plc, "protocol", "slmp")
    if protocol == "modbus":
        from .modbus_tcp import ModbusTcpClient
        return ModbusTcpClient(ip, port, cfg.plc.timeout,
                               unit=getattr(cfg.plc, "modbus_unit", 0xFF))
    if protocol == "fins":
        return OmronPlcClient(
            ip, port, cfg.plc.timeout,
            dest_node=getattr(cfg.plc, "fins_dest_node", 0),
            src_node=getattr(cfg.plc, "fins_src_node", 0),
            dest_unit=getattr(cfg.plc, "fins_dest_unit", 0),
            network=getattr(cfg.plc, "fins_network", 0))
    return PlcClient(ip, port, cfg.plc.timeout,
                     ascii_mode=getattr(cfg.plc, "ascii_mode", False))


def make_plc_client(cfg, side_cfg):
    """Tạo client phù hợp: Mock nếu simulation, ngược lại PLC thật.

    Ưu tiên IP/port riêng của bên (plc_ip/plc_port); nếu trống dùng PLC chung.
    """
    if cfg.simulation:
        return MockPlcClient(protocol=getattr(cfg.plc, "protocol", "slmp"))
    ip = side_cfg.plc_ip or cfg.plc.ip
    port = side_cfg.plc_port or cfg.plc.port
    return _real_client(cfg, ip, port)


def make_shared_plc(cfg):
    """Tạo 1 PLC client DÙNG CHUNG cho cả app (chỉ MỘT kết nối TCP).

    Dùng cfg.plc (PLC chung) — KHÔNG theo IP/port riêng từng bên, để cả 2 bên
    và nút Test cùng đi qua 1 kết nối (FX5U mỗi cổng/slot chỉ 1 kết nối).
    Mock nếu giả lập.
    """
    if cfg.simulation:
        return MockPlcClient(protocol=getattr(cfg.plc, "protocol", "slmp"))
    return _real_client(cfg, cfg.plc.ip, cfg.plc.port)
